# -*- coding: utf-8 -*-
"""BigGo CI guard／alert（P0）離線回歸。"""
import json
import pytest
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, 'scripts'))

import verify_biggo_stage_artifacts as guard  # noqa: E402


def _status(tmp_path, obj):
    path = tmp_path / 'status.json'
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
    return str(path)


def test_guard_passes_when_no_diff(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, '_changed_paths', lambda repo: [])
    assert guard.run_guard('.', None) == 0


def test_guard_blocks_diff_without_status(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, '_changed_paths', lambda repo: ['biggo_prices.json'])
    assert guard.run_guard('.', None) == 1


def test_guard_blocks_needs_review_status(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, '_changed_paths', lambda repo: ['prices_meta.json'])
    path = _status(tmp_path, {'status': 'needs-review', 'localApply': 'none'})
    assert guard.run_guard('.', path) == 1


def test_guard_blocks_apply_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, '_changed_paths', lambda repo: ['biggo_prices.json'])
    path = _status(tmp_path, {'status': 'completed-apply-failed', 'localApply': 'failed',
                              'published': True})
    assert guard.run_guard('.', path) == 1


def test_guard_passes_confirmed_status(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, '_changed_paths', lambda repo: ['biggo_prices.json',
                                                               'prices_meta.json'])
    path = _status(tmp_path, {'status': 'completed', 'localApply': 'applied',
                              'published': True, 'imported': False})
    assert guard.run_guard('.', path) == 0


def test_guard_passes_idempotent_imported(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, '_changed_paths', lambda repo: ['biggo_prices.json'])
    path = _status(tmp_path, {'status': 'completed-idempotent-applied',
                              'localApply': 'noop', 'imported': True})
    assert guard.run_guard('.', path) == 0


def test_expect_clean_blocks_any_diff(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, '_changed_paths', lambda repo: ['model_status.json'])
    assert guard.run_guard('.', None, expect_clean=True) == 1


def test_alert_missing_status_is_red(tmp_path):
    assert guard.run_alert(None) == 1


def test_alert_needs_review_is_red(tmp_path):
    path = _status(tmp_path, {'status': 'needs-review', 'alert': True,
                              'rerun': 'prohibited'})
    assert guard.run_alert(path) == 1


def test_alert_apply_failed_is_red(tmp_path):
    path = _status(tmp_path, {'status': 'completed-apply-failed', 'alert': False})
    assert guard.run_alert(path) == 1


def test_alert_completed_is_green(tmp_path):
    path = _status(tmp_path, {'status': 'completed', 'alert': False})
    assert guard.run_alert(path) == 0


def test_alert_error_status_is_red(tmp_path):
    path = _status(tmp_path, {'status': 'error', 'alert': True})
    assert guard.run_alert(path) == 1


def test_alert_empty_status_is_red(tmp_path):
    path = _status(tmp_path, {'schemaVersion': 1, 'status': None})
    assert guard.run_alert(path) == 1


def test_guard_real_git_worktree(tmp_path):
    """真 git 工作樹：有 diff 冇 status → 阻斷；confirmed status → pass。"""
    repo = str(tmp_path / 'repo')
    os.makedirs(repo)
    subprocess.run(['git', 'init', '-q', repo], check=True, capture_output=True)
    subprocess.run(['git', '-C', repo, 'config', 'user.email', 'a@b.c'], check=True)
    subprocess.run(['git', '-C', repo, 'config', 'user.name', 't'], check=True)
    for name in guard.PATHS:
        with open(os.path.join(repo, name), 'w', encoding='utf-8') as f:
            f.write('{}')
    subprocess.run(['git', '-C', repo, 'add', '.'], check=True)
    subprocess.run(['git', '-C', repo, 'commit', '-qm', 'init'], check=True)
    with open(os.path.join(repo, 'biggo_prices.json'), 'w', encoding='utf-8') as f:
        json.dump({'M1': {'price': '$1起'}}, f)
    assert guard.run_guard(repo, None) == 1
    good = _status(tmp_path, {'status': 'completed', 'localApply': 'applied',
                              'published': True})
    assert guard.run_guard(repo, good) == 0


def test_alert_blocked_incomplete_is_red(tmp_path):
    path = _status(tmp_path, {'status': 'blocked-incomplete', 'alert': True,
                              'rerun': 'prohibited'})
    assert guard.run_alert(path) == 1


def test_alert_quota_window_unsupported_is_red(tmp_path):
    path = _status(tmp_path, {'status': 'blocked-quota-window-unsupported',
                              'alert': True})
    assert guard.run_alert(path) == 1


def test_alert_blocked_stage_gap_is_red(tmp_path):
    path = _status(tmp_path, {'status': 'blocked-stage-gap', 'alert': True,
                              'rerun': 'prohibited'})
    assert guard.run_alert(path) == 1


def test_alert_blocked_force_cycle_incomplete_is_red(tmp_path):
    path = _status(tmp_path, {'status': 'blocked-force-cycle-incomplete',
                              'alert': True, 'rerun': 'prohibited'})
    assert guard.run_alert(path) == 1


def test_alert_blocked_stale_is_red(tmp_path):
    path = _status(tmp_path, {'status': 'blocked-stale', 'alert': True,
                              'rerun': 'prohibited'})
    assert guard.run_alert(path) == 1


def _post_fixture(tmp_path):
    import hashlib
    from biggo_canonical import sha256_json
    digest = sha256_json({})
    identity = dict(cycleId='2026-12-01:7/7', stage=7, bundleHash=digest, stageResultHash=digest)
    meta = dict(last_applied_cycle=identity['cycleId'], price_batch_idx=7,
                appliedBundleHash=digest, appliedSnapshotHash=digest)
    files = {'biggo_prices.json': {}, 'prices_meta.json': meta,
             'model_status.json': {}, 'model_blacklist.json': {'models': {}}}
    hashes = {}
    for name, value in files.items():
        content = json.dumps(value).encode()
        (tmp_path / name).write_bytes(content)
        hashes[name] = 'sha256:' + hashlib.sha256(content).hexdigest()
    post = {k: digest for k in files if k != 'prices_meta.json'}
    return dict(schemaVersion=2, mode='sync-completed', ok=True, postStateVerified=True,
                reason='applied', postFileHashes=hashes, newSnapshotHash=digest,
                verifiedPost=dict(post, **identity, snapshotHash=digest), **identity)


@pytest.mark.parametrize("skip_status", ["skip-receive-only", "skip-not-active"])
def test_received_result_requires_exact_four_file_proof(tmp_path, monkeypatch, skip_status):
    import hashlib
    monkeypatch.setattr(guard, '_changed_paths', lambda repo: [' M biggo_prices.json'])
    status = _status(tmp_path, {'status': skip_status, 'alert': False,
                              'requests': {'token': 0, 'search': 0}})
    receipt = _post_fixture(tmp_path)
    path = tmp_path / 'receiver.json'
    monkeypatch.setenv('GITHUB_RUN_ID','123')
    monkeypatch.setenv('GITHUB_SHA', 'a' * 40)
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'schedule')
    def save():
        body = {k: v for k, v in receipt.items() if k != 'receiptId'}
        receipt['receiptId'] = 'sha256:' + hashlib.sha256(json.dumps(
            body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        path.write_text(json.dumps(dict(receipt, sourceRunId=123, headSha='a'*40, sourceEvent='schedule')))
    save()
    assert guard.run_guard(str(tmp_path), status, completed_sync=str(path)) == 0
    for name in guard.PATHS:
        original = (tmp_path / name).read_bytes()
        (tmp_path / name).write_text('{"changed":true}')
        assert guard.run_guard(str(tmp_path), status, completed_sync=str(path)) == 1
        (tmp_path / name).write_bytes(original)
    receipt['postStateVerified'] = False
    save()
    assert guard.run_guard(str(tmp_path), status, completed_sync=str(path)) == 1
    receipt['postStateVerified'] = True
    save()
    receipt['receiptId'] = 'sha256:tampered'
    path.write_text(json.dumps(dict(receipt, sourceRunId=123, headSha='a'*40, sourceEvent='schedule')))
    assert guard.run_guard(str(tmp_path), status, completed_sync=str(path)) == 1
    assert guard.run_guard(str(tmp_path), status) == 1


def test_receiver_identity_envelope_preserves_original_hash(tmp_path, monkeypatch):
    import hashlib
    from sync_biggo_completed import _write_report
    import augment_sync_report
    p = tmp_path / 'receipt.json'
    _write_report(str(p), dict(_post_fixture(tmp_path), reason='already-applied'))
    assert augment_sync_report.main(['--report', str(p), '--run-id', '123',
        '--head', 'a' * 40, '--event', 'workflow_dispatch']) == 0
    monkeypatch.setenv('GITHUB_RUN_ID', '123')
    monkeypatch.setenv('GITHUB_SHA', 'a' * 40)
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'workflow_dispatch')
    assert guard._verified_received_files(str(tmp_path), str(p))
    monkeypatch.setenv('GITHUB_RUN_ID', '124')
    assert not guard._verified_received_files(str(tmp_path), str(p))


@pytest.mark.parametrize('case', [
    'valid', 'wrong-run', 'wrong-price', 'wrong-bundle', 'missing-post',
    'missing-identity', 'different-hash', 'missing-report', 'failed-receipt', 'wrong-inner',
])
def test_receive_only_health_and_guard_agree(tmp_path, monkeypatch, case):
    from sync_biggo_completed import _write_report
    import source_status
    monkeypatch.setattr(source_status, 'BASE', str(tmp_path))
    monkeypatch.setenv('GITHUB_RUN_ID', '123')
    monkeypatch.setenv('GITHUB_SHA', 'a'*40)
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'schedule')
    doc = _post_fixture(tmp_path)
    snap = doc['newSnapshotHash']
    if case == 'missing-post':
        del doc['verifiedPost']
    if case == 'wrong-price':
        doc['verifiedPost']['biggo_prices.json'] = 'sha256:' + '0'*64
    if case == 'wrong-bundle':
        doc['bundleHash'] = 'sha256:' + '0'*64
    if case == 'wrong-inner':
        doc['verifiedPost']['stageResultHash'] = 'sha256:' + '0'*64
    if case == 'failed-receipt':
        doc.update(ok=False, reason='already-applied')
    path = tmp_path/'report.json'
    _write_report(str(path), doc)
    if case != 'missing-identity':
        doc.update(sourceRunId=124 if case=='wrong-run' else 123, headSha='a'*40, sourceEvent='schedule')
    if case == 'different-hash':
        doc.update(receiptId='sha256:' + '0'*64)
    if case == 'missing-report':
        doc=None
    path.write_text(json.dumps(doc))
    assert guard._verified_received_files(str(tmp_path), str(path)) == (case == 'valid')
    for stage in ('skip-receive-only', 'skip-not-active', 'skipped-no-provider'):
        state = source_status.build_status(
            prices_meta=json.loads((tmp_path/'prices_meta.json').read_text()),
            biggo_status={'status':stage}, completed_sync=doc, biggo_snapshot_hash=snap,
            require_bound_sync=True)['biggo']
        assert state['status'] == ('ok' if case=='valid' else 'degraded')
