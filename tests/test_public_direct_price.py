from contextlib import closing
import datetime as dt
from io import BytesIO
import json
import sqlite3
import sys
from pathlib import Path
import urllib.error
import urllib.parse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import fetch_biggo
import price_cycle
from private_price_store import MIGRATION_PATH, prepare, usage_app


def test_public_provider_dispatch_is_metered_and_rechecks_private_priority(tmp_path, monkeypatch):
    import http.client

    path = tmp_path / 'meter.db'
    monkeypatch.setattr(fetch_biggo, 'OUT_PATH', tmp_path / 'missing.json')
    last_second = dt.datetime(2027, 1, 1, 16, 59, 59, tzinfo=dt.timezone.utc)
    next_day = dt.datetime(2027, 1, 1, 17, 0, tzinfo=dt.timezone.utc)
    clock = [dt.datetime(2026, 12, 31, 15, tzinfo=dt.timezone.utc)]
    real_now = price_cycle.hkt_now
    monkeypatch.setattr(price_cycle, 'hkt_now',
                        lambda now=None: real_now(clock[0] if now is None else now))
    prepare(path, {MIGRATION_PATH: b'{"firstMonth":"2027-01"}'})
    secret = 'fixture-secret-' * 3
    application = usage_app(path, secret, lambda: ('2027-01', None))

    class Response(BytesIO):
        def __init__(self, status, body):
            super().__init__(body)
            self.status = int(status.split()[0])

    class LoopbackHTTPS:
        def __init__(self, hostname, port, timeout):
            assert hostname == 'private.fixture'

        def request(self, method, route, body, headers):
            assert headers['User-Agent'].startswith('Aircon-Price-Accounting/')
            response_status = []
            response = application(
                {'REQUEST_METHOD': method, 'PATH_INFO': route,
                 'CONTENT_LENGTH': str(len(body.encode())), 'wsgi.input': BytesIO(body.encode()),
                 'HTTP_AUTHORIZATION': headers['Authorization']},
                lambda status, _: response_status.append(status),
            )
            self.response = Response(response_status[0], b''.join(response))

        def getresponse(self):
            return self.response

        def close(self):
            pass

    monkeypatch.setattr(http.client, 'HTTPSConnection', LoopbackHTTPS)
    monkeypatch.setenv('AIRCON_PRIVATE_USAGE_URL', 'https://private.fixture')
    monkeypatch.setenv('AIRCON_PRIVATE_USAGE_SECRET', secret)
    monkeypatch.setenv('GITHUB_RUN_ID', '123')
    monkeypatch.setenv('GITHUB_RUN_ATTEMPT', '1')
    monkeypatch.setenv('BIGGO_CLIENT_ID', 'fixture-client')
    monkeypatch.setenv('BIGGO_CLIENT_SECRET', 'fixture-credential')
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0})
    outbound = []

    def provider(request, timeout):
        outbound.append(request.full_url)
        if request.full_url == fetch_biggo.AUTH_URL:
            return BytesIO(b'{"access_token":"fixture-token"}')
        assert request.get_header('Authorization') == 'Bearer fixture-token'
        if len(outbound) == 2:
            return BytesIO(b'{"products":[{"price":3000}]}')
        raise urllib.error.HTTPError(request.full_url, 429, 'limited', {'Retry-After': '60'}, None)

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', provider)
    with pytest.raises(fetch_biggo.BigGoAbortedError):
        fetch_biggo._get_access_token()
    assert outbound == []

    clock[0] = last_second
    with pytest.raises(fetch_biggo.BigGoAbortedError):
        fetch_biggo._get_access_token()
    assert outbound == []

    clock[0] = next_day
    def search():
        return fetch_biggo._api_search('GWA2107BR', max_attempts=1, use_cooldown=False,
                                      use_pace=False, sleep_on_error=False)

    assert search() == ({'products': [{'price': 3000}]}, True)
    assert search() == (None, False)
    assert outbound == [fetch_biggo.AUTH_URL, *[fetch_biggo.API_URL.format(q=urllib.parse.quote('GWA2107BR', safe=''))] * 2]
    from private_price_store import request_private
    assert request_private('/batch-status', dict(batch='123:1', token=1, search=2,
                                                 status='limited')) == {'status': 'recorded'}
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT kind FROM attempts ORDER BY rowid").fetchall() == [('token',), ('search',), ('search',)]
        assert db.execute('SELECT status FROM batch_reports').fetchone() == ('limited',)
        assert request_private('/batch-status', dict(batch='123:1', token=1, search=2,
                                                     status='completed')) == {'status': 'needs-review'}
        assert db.execute('SELECT COUNT(*) FROM objects').fetchone() == (1,)
        digest = 'sha256:' + 'a' * 64
        anchor = {
            'formatVersion': price_cycle.SCHEMA_VERSION, 'protocol': price_cycle.PROTOCOL,
            'month': '2027-01', 'cycle': '2027-01-01:1/7', 'stage': 0, 'status': 'active',
            'startedAt': '2027-01-01', 'initialBaseHash': digest, 'cycleBaseHash': digest,
            'updatedAt': '2027-01-01T01:00:00+08:00',
        }
        assert not price_cycle.validate_anchor(anchor)
        db.execute('INSERT INTO objects VALUES (?, ?, 1)', (price_cycle.ANCHOR_PATH, json.dumps(anchor)))
    assert search() == (None, False)
    assert fetch_biggo.LAST_SEARCH_REASON == 'aborted'
    assert len(outbound) == 3
