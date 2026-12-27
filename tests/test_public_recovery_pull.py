import datetime
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))

import generate_html as gh
import price_utils
import private_price_store
import receive_completed_chain as rcc
from biggo_canonical import sha256_json


def _offer(model, amount, title=None, nindex='hk_mall_hktvmall'):
    return {
        'amount': amount,
        'matchedTitle': title or f'{model} 窗口式冷氣機',
        'nindex': nindex,
    }


def _entry(model, amount, updated='2026-12-25', title=None, nindex='hk_mall_hktvmall'):
    offer = _offer(model, amount, title, nindex)
    return {
        'price': f'${amount:,}起',
        'merchants': 1,
        'quotes': [offer],
        'url': 'https://biggo.hk/s/?q=' + model,
        'updated': updated,
        'matchedTitle': offer['matchedTitle'],
        'nindex': nindex,
    }


def _overlay(prices, reinstated=None, valid_until='2027-01-31', **extra):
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
        'modelCount': len(prices),
        'offerCount': sum(
            len(price_utils.verified_amounts(e, m, installed=False))
            + len(price_utils.verified_amounts(e, m, installed=True))
            for m, e in prices.items()
        ),
        'acceptedProductRows': sum(len(e['quotes']) for e in prices.values()),
        'installedModels': sum(
            bool(price_utils.verified_amounts(e, m, installed=True))
            for m, e in prices.items()
        ),
        'multiAmountModels': 0,
        'allRetailChannels': True,
        'pricesSnapshotHash': sha256_json(prices),
        'prices': prices,
        'reinstated': reinstated or [],
    }
    doc.update(extra)
    return doc


def test_sync_price_recovery_ok_none_unavailable_and_skip(tmp_path, monkeypatch):
    valid = _overlay({'TEST-AC12': _entry('TEST-AC12', 2500)})
    today = datetime.date(2026, 12, 27)
    target = tmp_path / 'price_recovery.json'

    calls = []
    def fake_ok(path, payload):
        calls.append((path, payload))
        return {'status': 'ok', 'recovery': valid}

    monkeypatch.setattr(private_price_store, 'request_private', fake_ok)
    monkeypatch.delenv('AIRCON_SKIP_RECOVERY_SYNC', raising=False)
    assert rcc.sync_price_recovery(tmp_path, today=today) == 'ok'
    assert calls == [('/recovery', {})]
    assert json.loads(target.read_text(encoding='utf-8')) == valid

    # AIRCON_SKIP_RECOVERY_SYNC leaves file untouched without network calls.
    monkeypatch.setenv('AIRCON_SKIP_RECOVERY_SYNC', '1')
    monkeypatch.setattr(private_price_store, 'request_private',
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError('must not call')))
    assert rcc.sync_price_recovery(tmp_path, today=today) == 'skipped'
    monkeypatch.delenv('AIRCON_SKIP_RECOVERY_SYNC', raising=False)

    # Network error keeps valid local overlay.
    monkeypatch.setattr(private_price_store, 'request_private',
                        lambda *a, **k: (_ for _ in ()).throw(OSError('offline')))
    assert rcc.sync_price_recovery(tmp_path, today=today) == 'unavailable'
    assert json.loads(target.read_text(encoding='utf-8')) == valid

    # Network error after expiry writes retired marker instead of leaving expired overlay.
    expired = _overlay({'TEST-AC12': _entry('TEST-AC12', 2500)}, valid_until='2026-12-26')
    target.write_text(json.dumps(expired, ensure_ascii=False), encoding='utf-8')
    assert rcc.sync_price_recovery(tmp_path, today=today) == 'unavailable'
    assert json.loads(target.read_text(encoding='utf-8')) == price_utils.RETIRED_RECOVERY_MARKER

    # Explicit 'none' writes retired marker (never deletes file).
    target.write_text(json.dumps(valid, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(private_price_store, 'request_private',
                        lambda path, payload: {'status': 'none'})
    assert rcc.sync_price_recovery(tmp_path, today=today) == 'none'
    assert target.exists()
    assert json.loads(target.read_text(encoding='utf-8')) == price_utils.RETIRED_RECOVERY_MARKER


def test_main_migration_hold_pulls_recovery_without_touching_chain(tmp_path, monkeypatch):
    valid = _overlay({'TEST-AC12': _entry('TEST-AC12', 2500)})
    monkeypatch.setattr(rcc, 'ROOT', tmp_path)
    monkeypatch.setattr(rcc.price_cycle, 'cycle_month', lambda: '2026-12')
    monkeypatch.setenv('AIRCON_PRIVATE_USAGE_URL', 'https://private.example/internal/aircon-price')
    monkeypatch.setenv('AIRCON_PRIVATE_USAGE_SECRET', 'x' * 40)
    monkeypatch.delenv('AIRCON_SKIP_RECOVERY_SYNC', raising=False)

    verified = []
    monkeypatch.setattr(rcc, 'verify_archived_month', lambda cfg, out: verified.append(True))

    def fake_private(path, payload):
        assert payload == {}
        if path == '/public-route':
            return {'route': 'migration-hold'}
        if path == '/recovery':
            return {'status': 'ok', 'recovery': valid}
        raise AssertionError(f'unexpected path: {path}')

    monkeypatch.setattr(private_price_store, 'request_private', fake_private)
    rcc.main()
    assert verified == [True]
    assert json.loads((tmp_path / 'price_recovery.json').read_text(encoding='utf-8')) == valid
    assert not (tmp_path / 'biggo_prices.json').exists()


def test_load_biggo_and_blacklist_merge_and_supersede(tmp_path, monkeypatch):
    monkeypatch.setattr(gh, 'BASE', str(tmp_path))
    monkeypatch.setattr(gh, '_hkt_today', lambda: datetime.date(2026, 12, 27))
    model_a, model_b = 'TEST-AC12', 'TEST-AC18'
    key_a = gh.canonical_model_key('TEST', model_a)
    (tmp_path / 'biggo_prices.json').write_text(json.dumps({
        model_a: {'matchedTitle': 'TEST-AC12 冷氣機', 'price': '$1,999起',
                  'nindex': 'hk_bid_car', 'updated': '2026-12-03', 'merchants': 1, 'url': ''},
        model_b: _entry(model_b, 3300, updated='2026-12-26'),
    }, ensure_ascii=False), encoding='utf-8')
    (tmp_path / 'model_blacklist.json').write_text(json.dumps({
        'models': {key_a: {'status': 'auto_discontinued', 'source': 'biggo'}},
    }), encoding='utf-8')
    (tmp_path / 'price_recovery.json').write_text(json.dumps(_overlay({
        model_a: _entry(model_a, 2400, updated='2026-12-25'),
        model_b: _entry(model_b, 3100, updated='2026-12-20'),
    }, reinstated=[{'key': key_a, 'model': model_a}]), ensure_ascii=False), encoding='utf-8')

    biggo = gh.load_biggo()
    assert biggo[model_a]['price'] == '$2,400起'
    assert biggo[model_b]['price'] == '$3,300起'
    canonical, _ = gh.load_blacklist()
    assert key_a not in canonical


def test_stage_artifacts_allows_price_recovery_json(tmp_path):
    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'config', 'user.email', 't@example.com'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'config', 'user.name', 't'], cwd=tmp_path, check=True)
    (tmp_path / 'deploy_payload.json').write_text(json.dumps({'files': ['index.html']}), encoding='utf-8')
    (tmp_path / 'index.html').write_text('v1', encoding='utf-8')
    subprocess.run(['git', 'add', '-A'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'commit', '-q', '-m', 'init'], cwd=tmp_path, check=True)

    (tmp_path / 'price_recovery.json').write_text(
        json.dumps(price_utils.RETIRED_RECOVERY_MARKER), encoding='utf-8')
    res = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'stage_artifacts.py'), '--repo', str(tmp_path)],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
    )
    assert res.returncode == 0, res.stderr
    staged = subprocess.run(
        ['git', 'diff', '--cached', '--name-only'], cwd=tmp_path,
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    assert staged == ['price_recovery.json']
