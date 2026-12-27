#!/usr/bin/env python3
"""Catch up verified completed stages using GET-only coordinator access."""
import json
import os
import posixpath
import sys
import tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
import biggo_coordinator as coord
import price_cycle
import batch_utils
import verify_price_source_pin


def published_root(state):
    snap = coord.CoordinatorClient._safe_published_path(None, state.get('snapshotPath'))
    stage = coord.CoordinatorClient._safe_published_path(None, state.get('stageResultPath'))
    if not snap or not stage:
        raise ValueError('missing published bundle references')
    parent = posixpath.dirname(snap)
    if (posixpath.basename(snap) != 'biggo_prices.json'
            or posixpath.basename(stage) != 'stage-result.json'
            or posixpath.dirname(stage) != parent
            or posixpath.basename(parent) != coord.cycle_slug(state['cycleId'])):
        raise ValueError('inconsistent published bundle references')
    root = posixpath.dirname(parent)
    if not root or any(c in root for c in ('\n', '\r', '\x00')):
        raise ValueError('missing published bundle root')
    return root


class ReadOnlyContents(coord.GitHubContentsClient):
    def put_file(self, *args, **kwargs):
        raise RuntimeError('receiver must not write coordinator')


def verify_archived_month(cfg, output):
    """Select the public receiver only for the already applied terminal bundle."""
    if not output or not cfg.token:
        raise ValueError('missing archive verification configuration')
    public = ReadOnlyContents(cfg)
    state, _ = public.read_state()
    anchor, _, transition = price_cycle._read_store(price_cycle.CoordinatorAnchorStore(public))
    meta = batch_utils.load_meta(str(ROOT / 'prices_meta.json'))
    if (not state or not anchor or price_cycle.validate_anchor(anchor)
            or not transition or price_cycle.validate_transition(transition, initial_base=anchor.get('initialBaseHash'))
            or state.get('status') != 'completed' or anchor['status'] != 'completed'
            or anchor['month'] != price_cycle.cycle_month()
            or anchor['month'] != meta.get('last_price_month')
            or meta.get('price_batch_start')
            or state.get('stage') != anchor['stage'] or anchor['stage'] != batch_utils.PRICE_BATCH_DAYS
            or state.get('cycleId') != anchor['cycle'] or anchor['cycle'] != meta.get('last_applied_cycle')
            or state.get('bundleHash') != anchor.get('lastBundleHash')
            or meta.get('appliedSnapshotHash') != price_cycle._repo_snapshot_hash(str(ROOT))):
        raise ValueError('archive identity mismatch')
    cfg.snapshot_dir = published_root(state)
    client = coord.CoordinatorClient(public, owner='verify-archived-month')
    if price_cycle._verify_local_material(meta, anchor, client, str(ROOT), transition):
        raise ValueError('archive material mismatch')
    with open(output, 'a', encoding='utf-8') as stream:
        stream.write('verified_public_basis=true\n')


def _write_json_atomic(path, obj):
    path = Path(path)
    raw = (json.dumps(obj, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _retire_if_expired_local(target, today=None):
    import price_utils

    if not target.exists():
        return False
    try:
        existing = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if price_utils.is_retired_price_recovery(existing):
        return False
    try:
        price_utils.validate_price_recovery(
            existing, today=today, allow_retired=True, allow_expired=False)
    except ValueError as exc:
        if str(exc) == 'expired price recovery overlay':
            _write_json_atomic(target, price_utils.RETIRED_RECOVERY_MARKER)
            print('private recovery overlay expired while service unavailable; retired marker written')
            return True
    return False


def sync_price_recovery(root=ROOT, *, today=None):
    """Pull validated observation-recovery overlay from the private service.

    Never deletes `price_recovery.json` (which `stage_artifacts.py` forbids);
    instead writes `RETIRED_RECOVERY_MARKER` when the private endpoint returns
    `{"status": "none"}` or when a previously pulled overlay has expired while
    the private endpoint is unreachable.
    """
    if os.environ.get('AIRCON_SKIP_RECOVERY_SYNC') == '1':
        print('price recovery sync skipped: AIRCON_SKIP_RECOVERY_SYNC=1')
        return 'skipped'
    import price_utils
    from private_price_store import request_private

    target = Path(root) / price_utils.OBSERVATION_RECOVERY_FILE
    try:
        resp = request_private('/recovery', {})
    except OSError:
        print('private recovery service unavailable; retain valid local overlay')
        _retire_if_expired_local(target, today=today)
        return 'unavailable'
    if not isinstance(resp, dict) or resp.get('status') not in ('ok', 'none'):
        raise ValueError('invalid private recovery response')
    if resp['status'] == 'none':
        if target.exists():
            try:
                existing = json.loads(target.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                existing = None
            if not price_utils.is_retired_price_recovery(existing):
                _write_json_atomic(target, price_utils.RETIRED_RECOVERY_MARKER)
                print('price recovery retired: marker written')
        return 'none'
    doc = price_utils.validate_price_recovery(
        resp.get('recovery'), today=today, allow_retired=False, allow_expired=False)
    existing = None
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            existing = None
    if existing != doc:
        _write_json_atomic(target, doc)
        print(json.dumps({'syncedRecoveryModels': doc['modelCount'],
                          'observedTo': doc['observedTo']}))
    else:
        print('price recovery already up to date')
    return 'ok'


def main():
    cfg = coord.CoordinatorConfig.from_env()
    from_private = bool(os.environ.get('AIRCON_PRIVATE_USAGE_URL'))
    if cfg is None:
        if not from_private:
            raise ValueError('coordinator not configured')
        cfg = coord.CoordinatorConfig('private/export', '')
    if from_private:
        from private_price_store import ReceivedBundle, request_private, pending_packet
        try:
            if (price_cycle.cycle_month() == '2026-12'
                    and request_private('/public-route', {}) == {'route': 'migration-hold'}):
                verify_archived_month(cfg, os.environ.get('GITHUB_OUTPUT'))
                sync_price_recovery(ROOT)
                return
            packet = request_private('/chain', {})
        except OSError:
            print('private service unavailable; retain verified local files')
            sync_price_recovery(ROOT)
            return
        if packet == pending_packet(price_cycle.cycle_month()):
            print('awaiting first completed stage; no changes')
            sync_price_recovery(ROOT)
            return
        contents = ReceivedBundle(cfg, packet)
        if not contents.anchor:
            raise ValueError('missing private monthly anchor')
    else:
        contents = ReadOnlyContents(cfg)
    state, _ = contents.read_state()
    if not state or state['status'] != 'completed':
        print('chain receiver: remote not completed; no changes')
        if from_private:
            sync_price_recovery(ROOT)
        return
    store = price_cycle.CoordinatorAnchorStore(contents)
    anchor, _, transition = price_cycle._read_store(store)
    if anchor['cycle'] != state['cycleId'] or anchor['stage'] != state['stage']:
        raise ValueError('terminal state and monthly anchor disagree')
    cfg.snapshot_dir = published_root(state)
    output = os.environ.get('GITHUB_OUTPUT')
    if output and not from_private:
        with open(output, 'a', encoding='utf-8') as stream:
            stream.write('snapshot_dir=' + cfg.snapshot_dir + '\n')
    meta = batch_utils.load_meta(str(ROOT / 'prices_meta.json'))
    if meta.get('appliedBundleHash') == state.get('bundleHash'):
        print('chain receiver: already at terminal bundle; normal receiver verifies files')
        if from_private:
            sync_price_recovery(ROOT)
        return
    # The source policy and full immutable chain remain authoritative.
    policy = json.loads((ROOT / 'price-policy.json').read_text())
    revision = policy['sourceRevision']
    verify_price_source_pin.verify_git(str(ROOT), revision)
    client = coord.CoordinatorClient(contents, owner='read-only-chain-receiver')
    try:
        result = price_cycle.reconcile_shared(
            meta, anchor, transition, store, client, str(ROOT),
            meta_path=str(ROOT / 'prices_meta.json'), writer_role='github',
            actual_source=revision)
    except price_cycle.AnchorError as exc:
        if (not from_private or str(exc) != 'local-files-not-in-chain'
                or not cfg.token or not output):
            raise
        # A completed direct-public batch may have a different baseline.
        # Only accept an independently verified public post-image here.
        public_config = coord.CoordinatorConfig.from_env()
        public = ReadOnlyContents(public_config)
        public_store = price_cycle.CoordinatorAnchorStore(public)
        public_anchor, _, public_transition = price_cycle._read_store(public_store)
        public_client = coord.CoordinatorClient(public, owner='verify-direct-public')
        if (not public_anchor or price_cycle._verify_local_material(
                meta, public_anchor, public_client, str(ROOT), public_transition)):
            raise
        with open(output, 'a', encoding='utf-8') as stream:
            stream.write('verified_public_basis=true\n')
        print('private chain differs; retained verified direct-public baseline')
        sync_price_recovery(ROOT)
        return
    print(json.dumps({'receivedStages': result.get('applied'), 'cycle': result['cycle']}))
    if from_private:
        sync_price_recovery(ROOT)


if __name__ == '__main__':
    main()
