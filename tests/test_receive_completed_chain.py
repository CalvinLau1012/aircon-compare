import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import receive_completed_chain as receiver


def state(root='coordinator/snapshots'):
    return {'cycleId': '2026-11-03:2/7',
            'snapshotPath': root + '/2026-11-03-2-7/biggo_prices.json',
            'stageResultPath': root + '/2026-11-03-2-7/stage-result.json'}


def test_published_root_dynamic():
    assert receiver.published_root(state()) == 'coordinator/snapshots'
    assert receiver.published_root(state('new/archive')) == 'new/archive'


@pytest.mark.parametrize('path', ['/absolute', '../escape', 'bad/../escape',
                                 'https://host/file', 'other/2026-11-03-1-7/biggo_prices.json'])
def test_rejects_unsafe_or_wrong_stage(path):
    d = state(); d['snapshotPath'] = path
    with pytest.raises(ValueError):
        receiver.published_root(d)


def test_receiver_cannot_write_coordinator():
    with pytest.raises(RuntimeError):
        receiver.ReadOnlyContents.put_file(None, 'anything', b'anything')


def test_cooldown_does_not_block_completed_receiving(tmp_path, monkeypatch):
    import json
    doc = state()
    doc.update(status='completed', stage=2, bundleHash='sha256:new', cooldownUntil=9999999999)
    (tmp_path / 'price-policy.json').write_text(json.dumps({'sourceRevision': 'a' * 40}))
    monkeypatch.setattr(receiver, 'ROOT', tmp_path)
    cfg = type('Config', (), {'snapshot_dir': 'old-path'})()
    monkeypatch.setattr(receiver.coord.CoordinatorConfig, 'from_env', lambda: cfg)
    contents = type('Contents', (), {'read_state': lambda self: (doc, 'sha')})()
    monkeypatch.setattr(receiver, 'ReadOnlyContents', lambda config: contents)
    monkeypatch.setattr(receiver.price_cycle, 'CoordinatorAnchorStore', lambda c: object())
    monkeypatch.setattr(receiver.price_cycle, '_read_store', lambda store: (
        {'cycle': doc['cycleId'], 'stage': 2}, 'sha', {}))
    monkeypatch.setattr(receiver.batch_utils, 'load_meta', lambda path: {'price_batch_idx': 0})
    monkeypatch.setattr(receiver.verify_price_source_pin, 'verify_git', lambda *a: None)
    monkeypatch.setattr(receiver.coord, 'CoordinatorClient', type('NoProviderClient', (), {
        '__init__': lambda self, *a, **kw: None,
        '_safe_published_path': lambda self, v: v}))
    output = tmp_path / 'outputs'
    monkeypatch.setenv('GITHUB_OUTPUT', str(output))
    received = []
    def reconcile(*args, **kwargs):
        received.append(cfg.snapshot_dir)
        return {'cycle': doc['cycleId'], 'applied': [1, 2]}
    monkeypatch.setattr(receiver.price_cycle, 'reconcile_shared', reconcile)
    receiver.main()
    assert received == ['coordinator/snapshots']
    assert output.read_text() == 'snapshot_dir=coordinator/snapshots\n'
    assert doc['cooldownUntil'] == 9999999999


def test_workflow_propagates_verified_archive_to_normal_entry_and_runner():
    text = (Path(__file__).resolve().parents[1] / '.github/workflows/daily-update.yml').read_text()
    assert text.count('steps.completed_sync.outputs.snapshot_dir || secrets.AIRCON_BIGGO_COORDINATOR_SNAPSHOT_DIR') == 2


@pytest.mark.parametrize('root', ['unsafe\nkey=value', 'unsafe\rkey=value'])
def test_output_path_cannot_inject_workflow_outputs(root):
    with pytest.raises(ValueError):
        receiver.published_root(state(root))


@pytest.mark.parametrize('bad', [None, 'month','stage','bundle','price','tracking','blacklist'])
def test_hold_rechecks_local_material(monkeypatch, tmp_path, bad):
    import json
    import private_price_store
    from biggo_canonical import sha256_json
    pc = receiver.price_cycle
    monkeypatch.setattr(receiver, 'ROOT', tmp_path)
    monkeypatch.setattr(pc, 'cycle_month', lambda: '2026-12')
    cfg = receiver.coord.CoordinatorConfig('example/public', 'fixture')
    monkeypatch.setattr(receiver.coord.CoordinatorConfig, 'from_env', lambda: cfg)
    monkeypatch.setenv('AIRCON_PRIVATE_USAGE_URL', 'https://example.invalid')
    output = tmp_path / 'outputs'
    monkeypatch.setenv('GITHUB_OUTPUT', str(output))
    calls = []
    def route(path, body):
        calls.append(path)
        if path == '/recovery':
            return {'status': 'none'}
        return {'route': 'migration-hold'}
    monkeypatch.setattr(private_price_store, 'request_private', route)
    cycle = '2026-12-01:7/7'
    digest = sha256_json({'ok': True})
    transition = json.loads(pc.transition_ack_bytes('a'*40, 'b'*40, digest, digest))
    anchor = dict(formatVersion=pc.SCHEMA_VERSION, protocol=pc.PROTOCOL, cycle=cycle,
                  stage=7, month='2026-12', startedAt='2026-12-01', status='completed',
                  initialBaseHash=digest, cycleBaseHash=digest, lastBundleHash=digest,
                  updatedAt='2026-12-04T00:36:17+08:00')
    root = 'coordinator/snapshots/' + receiver.coord.cycle_slug(cycle)
    doc = dict(cycleId=cycle, status='completed', stage=6 if bad=='stage' else 7,
               bundleHash=digest, snapshotPath=root+'/biggo_prices.json',
               stageResultPath=root+'/stage-result.json')
    monkeypatch.setattr(receiver.ReadOnlyContents, 'read_state', lambda self: (doc,'rev'))
    monkeypatch.setattr(pc, '_read_store', lambda store: (anchor,'rev',transition))
    bundle = dict(bundleHash=digest, newSnapshotHash=digest,
                  stageResult={'postState':dict(trackingHash=digest,blacklistHash=digest)})
    monkeypatch.setattr(receiver.coord.CoordinatorClient,'import_historic_bundle',lambda *args: bundle)
    meta = dict(last_price_month='2026-11' if bad=='month' else '2026-12', price_batch_idx=7,
                last_applied_cycle=cycle, appliedSnapshotHash=digest,
                appliedBundleHash='wrong' if bad=='bundle' else digest)
    (tmp_path/'prices_meta.json').write_text(json.dumps(meta))
    for key,name in [('price','biggo_prices'),('tracking','model_status'),('blacklist','model_blacklist')]:
        value = {'ok':bad!=key}
        (tmp_path/(name+'.json')).write_text(json.dumps({'models':value} if key=='blacklist' else value))
    if bad:
        with pytest.raises(ValueError):
            receiver.main()
        assert not output.exists()
        assert calls == ['/public-route']
    else:
        receiver.main()
        assert output.read_text() == 'verified_public_basis=true\n'
        assert calls == ['/public-route', '/recovery']
