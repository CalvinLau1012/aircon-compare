import io
import json
import stat
import pytest
import fetch_biggo as f
import price_utils as p
from scripts.biggo_observation import Observation, verify, classify

PAIR = 'SRK25DDH1/SRC25DDH1'


def row(prefix='SRK25DDH1', model=PAIR, amount=2500, **facts):
    return dict(title=f'{prefix} 1匹 變頻冷暖 掛牆分體式冷氣機 ({model})',
                nindex='hk_ec_yoho', price=amount, **facts)


@pytest.mark.parametrize('prefix,model', [
    ('SRK25DDH1', PAIR), ('三菱重工 SRK25DDH1', PAIR),
    ('GSC09UZ', 'GSC09UZE/GSC09UZC'), ('GSAF12DB', 'GSAF12DBE / GSAF12DBC'),
    ('RSPV9VK', 'RS-PV9VK / RU-PV9VK'), ('42/38QHE012VS', '42QHE012VS/38QHE012VS')])
def test_valid_repeated_label(prefix, model):
    entry = f._extract_price({'list': [row(prefix, model)]}, model)
    assert entry and p.verified_price(entry, model) == '$2,500起'


@pytest.mark.parametrize('prefix,model', [
    ('XSRK25DDH1', PAIR), ('SRK25DDH1-PAC', PAIR), ('SRK25DDH1 SRK25DDH1', PAIR),
    ('SRK25DDH1 或 SRK35DDH1', PAIR), ('SRK25DDH1/35', PAIR),
    ('SRK25DDH1 二手', PAIR), ('SRK25DDH1 遙控器', PAIR),
    ('SRK25DDH1 單售室內機', PAIR), ('SRK25DDH1 安裝費', PAIR),
    ('GSC09UZ', 'GSC09UZE/GSC12UZC'), ('XYZ09UZ', 'XYZ09UZE/XYZ09UZC'),
    ('GSC09', 'GSC09UZE/GSC09UZC'), ('42/38QHE009VS', '42QHE012VS/38QHE012VS')])
def test_still_ambiguous(prefix, model):
    assert f._extract_price({'list': [row(prefix, model)]}, model) is None


def test_require_pair():
    assert not f._extract_price({'list': [dict(row(model='SRK25DDH1'), nindex='hk_ec_unknown'), row(model=PAIR+'X')]}, PAIR)
    assert not f._extract_price({'list': [row(model='SRK25DDH1/SRC25DDH1X')]}, PAIR)


def test_spread_boundaries():
    rows = [row(), row(amount=5000), row('SRK25DDH1 包安裝', amount=9999)]
    assert not classify(PAIR, {'list': rows})['review']
    rows.append(row(amount=5001))
    assert classify(PAIR, {'list': rows})['review'] == [dict(installed=False, low=2500, high=5001)]
    assert len(f._extract_price({'list': rows}, PAIR)['quotes']) == 4


def test_raw_and_replay(tmp_path, monkeypatch, capsys):
    archive = tmp_path/'private'
    observer = Observation(archive, 'rev')
    monkeypatch.setattr(f, 'SEARCH_OBSERVER', observer)
    monkeypatch.setattr(f, '_get_access_token', lambda **kw: 'test-secret')
    monkeypatch.delenv(f.BIGGO_TEST_MODE_ENV, raising=False)
    monkeypatch.setattr(f, '_TOKEN', {'value': 'test-secret', 'expires': 0})
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    data = dict(list=[row(), row(amount=1199.99), row('SRK25DDH1 遙控器'), row(isUsed=True),
                      row('SRK35DDH1'), row('SRK25DDH1 二手'), dict(row(), nindex='hk_bid_carousell')])
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
    monkeypatch.setattr(f.urllib.request, 'urlopen', lambda *a, **k: io.BytesIO(raw))
    got, ok = f._api_search(PAIR, use_pace=False, use_cooldown=False, max_attempts=1)
    assert ok and got == data
    assert (archive/'0001.raw').read_bytes() == raw
    observer.record(PAIR, 1, 200, b'{"list":[]}', {'list': []})
    observer.record(PAIR, 1, 429, None, None)
    observer.record(PAIR, 1, None, None, None)
    observer.seal(4)
    verify(archive, 4, 'rev')
    logs = [json.loads(path.read_bytes()) for path in sorted(archive.glob('0*.json'))]
    assert [l['outcome'] for l in logs] == ['priced', 'empty', 'http-error', 'transport']
    decisions = logs[0]['decisions']
    assert [x.get('reason') for x in decisions] == [None, 'below-minimum', 'excluded-product',
                                                   'invalid-facts', 'ambiguous-model',
                                                   'excluded-product', 'resale-channel']
    assert '遙控' in decisions[2]['evidence'] and decisions[3]['evidence'] == ['isUsed']
    assert decisions[5]['evidence'] == ['二手']
    assert [x['row'] for x in decisions] == list(range(7))
    assert stat.S_IMODE(archive.stat().st_mode) == 0o700
    for path in archive.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert b'test-secret' not in path.read_bytes()
    assert '遙控' not in str(f._extract_price(data, PAIR)) + capsys.readouterr().out
    with pytest.raises(FileExistsError):
        Observation(archive, 'rev')
    (archive/'0001.raw').write_bytes(b'{}')
    with pytest.raises(ValueError):
        verify(archive, 4, 'rev')


def test_no_credential_or_retry(tmp_path, monkeypatch):
    obs = Observation(tmp_path/'private', 'rev')
    monkeypatch.setattr(f, 'SEARCH_OBSERVER', obs)
    monkeypatch.delenv(f.BIGGO_TEST_MODE_ENV, raising=False)
    monkeypatch.setattr(f, '_TOKEN', {'value': 'test-secret', 'expires': 0})
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(f, '_get_access_token', lambda **kw: 'mock')
    raw = b'{"list": [], "access_token": "sensitive"}'
    calls = []
    def request(*a, **k):
        calls.append(1)
        return io.BytesIO(raw)
    monkeypatch.setattr(f.urllib.request, 'urlopen', request)
    with pytest.raises(RuntimeError):
        f._api_search(PAIR, use_pace=False, use_cooldown=False)
    assert obs.failed and not list(obs.root.iterdir())
    assert not f._api_search(PAIR, use_pace=False, use_cooldown=False)[1]
    assert len(calls) == 1
    with pytest.raises(ValueError):
        obs.seal(1)
