import datetime
from io import BytesIO
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))

import generate_html as gh
import price_utils
from biggo_canonical import sha256_json
from private_price_store import MIGRATION_PATH, prepare, recovery_export, usage_app


SECRET = 'test-recovery-secret-' * 2


def _make_overlay(valid_until='2027-01-31', **overrides):
    model = 'TEST-AC12'
    offer = {
        'amount': 2500,
        'matchedTitle': f'{model} 窗口式冷氣機',
        'nindex': 'hk_mall_hktvmall',
    }
    prices = {
        model: {
            'price': '$2,500起',
            'merchants': 1,
            'quotes': [offer],
            'url': 'https://biggo.hk/s/?q=' + model,
            'updated': '2026-12-25',
            'matchedTitle': offer['matchedTitle'],
            'nindex': offer['nindex'],
        }
    }
    doc = {
        'schemaVersion': 1,
        'kind': price_utils.OBSERVATION_RECOVERY_KIND,
        'notOfficialBatch': True,
        'sourceRevision': '76ffad1732bf62b361dd6ab3bd55c7d8a6e44b14',
        'generatedAt': '2026-12-25T12:00:00Z',
        'observedFrom': '2026-12-17',
        'observedTo': '2026-12-25',
        'validFrom': '2026-12-17',
        'validUntil': valid_until,
        'modelCount': 1,
        'offerCount': 1,
        'acceptedProductRows': 1,
        'installedModels': 0,
        'multiAmountModels': 0,
        'allRetailChannels': True,
        'pricesSnapshotHash': sha256_json(prices),
        'prices': prices,
        'reinstated': [],
    }
    doc.update(overrides)
    return doc


def _call_app(app, method, path, body=None, auth=f'Bearer {SECRET}'):
    raw = json.dumps({} if body is None else body).encode('utf-8')
    status_box = []
    headers_box = []
    env = {
        'REQUEST_METHOD': method,
        'PATH_INFO': path,
        'CONTENT_LENGTH': str(len(raw)),
        'wsgi.input': BytesIO(raw),
    }
    if auth is not None:
        env['HTTP_AUTHORIZATION'] = auth
    payload = b''.join(app(env, lambda s, h: (status_box.append(s), headers_box.append(h))))
    return status_box[0], dict(headers_box[0]), json.loads(payload)


def test_recovery_endpoint_auth_method_and_payload_guards(tmp_path):
    db = tmp_path / 'coordinator.db'
    prepare(db, {MIGRATION_PATH: b'{"firstMonth":"2027-01"}'})
    app = usage_app(db, SECRET, lambda: ('2026-12', None))

    status, _, _ = _call_app(app, 'POST', '/recovery', auth=None)
    assert status == '401 Unauthorized'
    status, _, _ = _call_app(app, 'POST', '/recovery', auth='Bearer wrong-token')
    assert status == '401 Unauthorized'
    status, _, _ = _call_app(app, 'GET', '/recovery')
    assert status == '405 Method Not Allowed'
    status, _, _ = _call_app(app, 'POST', '/recovery', body={'extra': 1})
    assert status == '400 Bad Request'


def test_recovery_endpoint_missing_retired_expired_and_valid(tmp_path):
    db = tmp_path / 'coordinator.db'
    prepare(db, {MIGRATION_PATH: b'{"firstMonth":"2027-01"}'})
    app = usage_app(db, SECRET, lambda: ('2026-12', None))
    recovery_file = tmp_path / 'price_recovery.json'

    status, headers, body = _call_app(app, 'POST', '/recovery')
    assert status == '200 OK'
    assert headers['Cache-Control'] == 'no-store'
    assert body == {'status': 'none'}

    recovery_file.write_text(json.dumps(price_utils.RETIRED_RECOVERY_MARKER), encoding='utf-8')
    status, _, body = _call_app(app, 'POST', '/recovery')
    assert status == '200 OK'
    assert body == {'status': 'none'}

    # Expired overlay returns none instead of failing open or serving stale quotes.
    recovery_file.write_text(json.dumps(_make_overlay(valid_until='2026-12-26')), encoding='utf-8')
    assert recovery_export(recovery_file, today=datetime.date(2026, 12, 27)) == {'status': 'none'}

    valid = _make_overlay(valid_until='2027-01-31')
    recovery_file.write_text(json.dumps(valid, ensure_ascii=False), encoding='utf-8')
    status, _, body = _call_app(app, 'POST', '/recovery')
    assert status == '200 OK'
    assert body['status'] == 'ok'
    assert body['recovery'] == valid


def test_recovery_endpoint_rejects_tampered_or_noncompliant_overlay(tmp_path):
    db = tmp_path / 'coordinator.db'
    prepare(db, {MIGRATION_PATH: b'{"firstMonth":"2027-01"}'})
    app = usage_app(db, SECRET, lambda: ('2026-12', None))
    recovery_file = tmp_path / 'price_recovery.json'

    tampered = _make_overlay(pricesSnapshotHash='sha256:' + '0' * 64)
    recovery_file.write_text(json.dumps(tampered, ensure_ascii=False), encoding='utf-8')
    status, _, _ = _call_app(app, 'POST', '/recovery')
    assert status == '409 Conflict'

    bad_quote = _make_overlay()
    bad_quote['prices']['TEST-AC12']['quotes'][0]['matchedTitle'] = 'TEST-AC12 窗口式冷氣機 二手'
    bad_quote['pricesSnapshotHash'] = sha256_json(bad_quote['prices'])
    recovery_file.write_text(json.dumps(bad_quote, ensure_ascii=False), encoding='utf-8')
    status, _, _ = _call_app(app, 'POST', '/recovery')
    assert status == '409 Conflict'


def test_recovery_export_handles_real_769_overlay_when_present():
    real = ROOT.parent / 'evidence/split-requery-20261225/price_recovery.json'
    if not real.exists():
        pytest.skip('real overlay evidence file not present')
    exported = recovery_export(real, today=datetime.date(2026, 12, 27))
    assert exported['status'] == 'ok'
    assert exported['recovery']['modelCount'] == 769
    assert len(exported['recovery']['prices']) == 769


def test_generate_html_accepts_retired_marker_and_rejects_expired_active(tmp_path, monkeypatch):
    monkeypatch.setattr(gh, 'BASE', str(tmp_path))
    monkeypatch.setattr(gh, '_hkt_today', lambda: datetime.date(2026, 12, 27))
    (tmp_path / 'price_recovery.json').write_text(
        json.dumps(price_utils.RETIRED_RECOVERY_MARKER), encoding='utf-8')
    assert gh.load_price_recovery() == {}

    (tmp_path / 'price_recovery.json').write_text(
        json.dumps(_make_overlay(valid_until='2026-12-26'), ensure_ascii=False), encoding='utf-8')
    with pytest.raises(ValueError, match='expired'):
        gh.load_price_recovery()
