#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Versioned, sanitised source-status receipts.

The UI must not infer "today" from the deployment clock.  This module records
separate facts:

  - EMSD attempt / acquisition / apply (package) timestamps and snapshot hash;
  - BigGo latest successful batch snapshot and apply time (or legacy UNKNOWN);
  - publish build / deployTime / payload hash.

No hostnames, filesystem paths, tokens, provider response bodies or private repo
identities are written.  Missing facts stay null/unknown; dates are never
fabricated.  Receipts are append-only by content hash.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import biggo_acquisition  # noqa: E402
import official_coverage  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('ok', 'pending', 'degraded', 'blocked', 'unknown')
SAFE_REASONS = {
    'fresh', 'no-fetch-needed', 'acquired', 'applied', 'legacy-unknown',
    'awaiting-source', 'sources-degraded', 'price-snapshot-preserved',
    'price-apply-failed', 'needs-review', 'quota-or-lease-blocked',
    'receipt-missing', 'receipt-invalid', 'metadata-missing',
    'official-snapshot-untrusted', 'official-success-unverified',
    'official-no-verified-snapshot', 'completed-sync-missing-history',
    'completed-sync-unavailable', 'completed-sync-invalid',
    'completed-sync-remote-not-completed',
    'baseline-accepted', 'coverage-pending',
    'official-coverage-pending-untrusted', 'official-source-failed',
}
SHA_RE = re.compile(r'^sha256:[0-9a-f]{64}$')
UTC_RE = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$')
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


class SourceStatusError(ValueError):
    pass


def _valid_ts(value):
    if value is None:
        return True
    if not isinstance(value, str) or not UTC_RE.match(value):
        return False
    try:
        _dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return True
    except ValueError:
        return False


def _valid_date(value):
    if value is None:
        return True
    if not isinstance(value, str) or not DATE_RE.match(value):
        return False
    try:
        _dt.date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _source_block(status='unknown', *, last_attempt_at=None, last_acquired_at=None,
                  last_applied_at=None, last_applied_date=None, snapshot_id=None,
                  snapshot_hash=None, safe_reason='legacy-unknown', extra=None,
                  time_provenance=None):
    block = {
        'status': status if status in STATUSES else 'unknown',
        'lastAttemptAt': last_attempt_at if _valid_ts(last_attempt_at) else None,
        'lastAcquiredAt': last_acquired_at if _valid_ts(last_acquired_at) else None,
        'lastAppliedAt': last_applied_at if _valid_ts(last_applied_at) else None,
        'lastAppliedDate': last_applied_date if _valid_date(last_applied_date) else None,
        'snapshotId': snapshot_id if isinstance(snapshot_id, str) and snapshot_id else None,
        'snapshotHash': snapshot_hash if isinstance(snapshot_hash, str)
                        and SHA_RE.match(snapshot_hash) else None,
        'safeReason': safe_reason if safe_reason in SAFE_REASONS else 'legacy-unknown',
    }
    if time_provenance in ('recorded', 'unknown', 'baseline'):
        block['timeProvenance'] = time_provenance
    if extra:
        for k, v in extra.items():
            if k in ('cycleId', 'stage', 'mode') and (
                    isinstance(v, (str, int)) and not isinstance(v, bool)):
                block[k] = v
    return block


def _is_sha(value):
    return isinstance(value, str) and bool(SHA_RE.match(value))


def _baseline_info(prices_meta):
    """Validate baseline provenance without ever using it as a success witness.

    A baseline is a local provenance record.  It becomes UI-visible only when
    the current meta still identifies that exact accepted bundle/stage and a
    separately verified receiver report proves the local post-image.  A
    malformed/old/historical baseline is not, by itself, an error either.
    """
    baseline = prices_meta.get('baselineAcceptance') if isinstance(prices_meta, dict) else None
    if not isinstance(baseline, dict) or baseline.get('kind') != 'accepted-shared-baseline-v1':
        return None
    source = baseline.get('source')
    current = False
    meta_cycle = prices_meta.get('last_applied_cycle')
    meta_stage = prices_meta.get('price_batch_idx')
    meta_bundle = prices_meta.get('appliedBundleHash')
    meta_snapshot = prices_meta.get('appliedSnapshotHash')
    snapshot_id = prices_meta.get('appliedSnapshotId')
    if isinstance(source, dict):
        current = (meta_bundle == source.get('bundleHash')
                   and meta_cycle == source.get('cycleId')
                   and meta_stage == source.get('stage'))
    if str(snapshot_id or '').startswith('biggo-baseline-'):
        current = True
    if not current:
        return {'current': False, 'valid': False, 'baseline': baseline,
                'source': source if isinstance(source, dict) else {}}
    valid = False
    if isinstance(source, dict):
        aid = baseline.get('acceptanceId')
        if _is_sha(aid):
            body = {k: v for k, v in baseline.items() if k != 'acceptanceId'}
            want = 'sha256:' + hashlib.sha256(
                json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            source_ok = (
                _is_sha(source.get('bundleHash'))
                and _is_sha(source.get('newSnapshotHash'))
                and isinstance(source.get('cycleId'), str)
                and bool(source.get('cycleId'))
                and isinstance(source.get('stage'), int)
                and not isinstance(source.get('stage'), bool)
                and (source.get('acquiredAt') is None
                     or _valid_ts(source.get('acquiredAt')))
            )
            try:
                biggo_acquisition.baseline_acquisition(source)
                if source.get('acquisitionProvenance') == 'recorded' \
                        and not _is_sha(source.get('stageResultHash')):
                    source_ok = False
            except ValueError:
                source_ok = False
            expected_id = ('biggo-baseline-' + str(source.get('cycleId'))
                           + '-stage' + str(source.get('stage')) + '-'
                           + str(source.get('newSnapshotHash'))[-12:])
            active = baseline.get('activePost')
            active_ok = (isinstance(active, dict)
                         and _is_sha(active.get('biggo_prices.json'))
                         and _is_sha(active.get('model_status.json'))
                         and _is_sha(active.get('model_blacklist.json')))
            meta_ok = (meta_bundle == source.get('bundleHash')
                       and meta_cycle == source.get('cycleId')
                       and meta_stage == source.get('stage')
                       and meta_snapshot == source.get('newSnapshotHash')
                       and snapshot_id == expected_id
                       and active.get('biggo_prices.json') == source.get('newSnapshotHash')
                       if active_ok else False)
            valid = (aid == want and source_ok and active_ok and meta_ok)
    return {'current': True, 'valid': valid, 'baseline': baseline,
            'source': source if isinstance(source, dict) else {}}


def bound_sync_report(report):
    """Validate the current Actions run and the receiver's original body separately."""
    if not isinstance(report, dict) or report.get('schemaVersion') != 2 or report.get('mode') != 'sync-completed':
        return False
    run_id = report.get('sourceRunId')
    head = os.environ.get('GITHUB_SHA', '')
    event = os.environ.get('GITHUB_EVENT_NAME')
    if (type(run_id) is not int or run_id <= 0 or str(run_id) != os.environ.get('GITHUB_RUN_ID')
            or not re.fullmatch('[0-9a-f]{40}', head) or report.get('headSha') != head
            or event not in ('schedule', 'workflow_dispatch') or report.get('sourceEvent') != event):
        return False
    body = {k: v for k, v in report.items()
            if k not in ('receiptId', 'sourceRunId', 'headSha', 'sourceEvent')}
    digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return report.get('receiptId') == 'sha256:' + digest


def received_files_match(repo, report):
    """Only accept a run-bound receipt for these exact four post-images."""
    if (not bound_sync_report(report) or report.get('ok') is not True
            or report.get('postStateVerified') is not True
            or report.get('reason') not in ('applied', 'already-applied')):
        return False
    hashes = report.get('postFileHashes')
    if not isinstance(hashes, dict) or set(hashes) != {
            'biggo_prices.json', 'prices_meta.json', 'model_status.json', 'model_blacklist.json'}:
        return False
    try:
        for name, expected in hashes.items():
            path = os.path.join(repo, name)
            if os.path.islink(path) or not os.path.isfile(path):
                return False
            with open(path, 'rb') as stream:
                if expected != 'sha256:' + hashlib.sha256(stream.read()).hexdigest():
                    return False
    except OSError:
        return False
    # A self-consistent byte digest alone does not prove that the captured
    # receipt describes the current cycle or its canonical JSON snapshots.
    import sync_biggo_completed as sync
    try:
        actual = sync._local_post(repo)
        meta = _load_json(os.path.join(repo, 'prices_meta.json'))
        verified = _verified_receiver(report, prices_meta=meta,
                                      actual_snapshot=actual['biggo_prices.json'])
    except (sync.SyncError, ValueError, OSError, TypeError):
        return False
    return (isinstance(meta, dict) and verified is not None
            and type(report.get('stage')) is int and 1 <= report['stage'] <= 7
            and isinstance(report.get('cycleId'), str) and bool(report['cycleId'])
            and _is_sha(report.get('bundleHash')) and _is_sha(report.get('stageResultHash'))
            and all(verified.get(k) == report[k] for k in ('cycleId', 'stage', 'bundleHash', 'stageResultHash'))
            and all(verified.get(k) == value for k, value in actual.items())
            and report.get('newSnapshotHash') == verified.get('snapshotHash') == actual['biggo_prices.json'])


def _verified_receiver(report, *, baseline=None, actual_snapshot=None,
                       prices_meta=None):
    """Return verified post facts only for a matching current receiver report."""
    if not isinstance(report, dict) or report.get('ok') is not True             or report.get('postStateVerified') is not True:
        return None
    verified = report.get('verifiedPost')
    if not isinstance(verified, dict):
        return None
    meta = prices_meta if isinstance(prices_meta, dict) else {}
    if report.get('cycleId') != meta.get('last_applied_cycle'):
        return None
    if report.get('stage') != meta.get('price_batch_idx'):
        return None
    if report.get('bundleHash') != meta.get('appliedBundleHash'):
        return None
    if actual_snapshot != meta.get('appliedSnapshotHash'):
        return None
    if verified.get('biggo_prices.json') != actual_snapshot:
        return None
    if not _is_sha(verified.get('model_status.json'))             or not _is_sha(verified.get('model_blacklist.json')):
        return None
    if baseline is not None:
        source = baseline.get('source') if isinstance(baseline, dict) else {}
        if not isinstance(source, dict):
            return None
        if report.get('reason') != 'already-applied':
            return None
        if verified.get('baselineAcceptanceId') != baseline.get('acceptanceId'):
            return None
        active = baseline.get('activePost') or {}
        if verified.get('model_status.json') != active.get('model_status.json'):
            return None
        if verified.get('model_blacklist.json') != active.get('model_blacklist.json'):
            return None
        if verified.get('biggo_prices.json') != source.get('newSnapshotHash'):
            return None
        if source.get('acquisitionProvenance') == 'recorded':
            if (verified.get('acquiredAt') != source.get('acquiredAt')
                    or verified.get('acquiredAtProvenance') != 'recorded'
                    or verified.get('acquisitionHash') != source.get('acquisitionHash')):
                return None
        elif source.get('acquisitionProvenance') in (None, 'unknown'):
            if verified.get('acquiredAt') is not None:
                return None
    facts = biggo_acquisition.canonical_receiver_facts(report)
    out = dict(verified)
    out.update(facts)
    return out


def validate_status(status):
    """Return a list of human-readable errors; empty means valid."""
    errors = []
    if not isinstance(status, dict):
        return ['sourceStatus 必須係 object']
    if type(status.get('schemaVersion')) is not int or status.get('schemaVersion') != SCHEMA_VERSION:
        errors.append('sourceStatus.schemaVersion 必須係 1')
    for name in ('emsd', 'biggo', 'official'):
        block = status.get(name)
        if not isinstance(block, dict):
            errors.append(f'sourceStatus.{name} 必須係 object')
            continue
        if block.get('status') not in STATUSES:
            errors.append(f'sourceStatus.{name}.status 唔合法')
        for field in ('lastAttemptAt', 'lastAcquiredAt', 'lastAppliedAt'):
            if not _valid_ts(block.get(field)):
                errors.append(f'sourceStatus.{name}.{field} 必須係 UTC Z 或 null')
        if not _valid_date(block.get('lastAppliedDate')):
            errors.append(f'sourceStatus.{name}.lastAppliedDate 必須係 date 或 null')
        if block.get('snapshotHash') is not None and not (
                isinstance(block['snapshotHash'], str)
                and SHA_RE.match(block['snapshotHash'])):
            errors.append(f'sourceStatus.{name}.snapshotHash 唔合法')
        if block.get('safeReason') not in SAFE_REASONS:
            errors.append(f'sourceStatus.{name}.safeReason 唔合法')
        for field in ('snapshotId',):
            if block.get(field) is not None and not isinstance(block[field], str):
                errors.append(f'sourceStatus.{name}.{field} 必須係 string 或 null')
        if block.get('timeProvenance') is not None \
                and block.get('timeProvenance') not in ('recorded', 'unknown', 'baseline'):
            errors.append(f'sourceStatus.{name}.timeProvenance 唔合法')
        for field in ('cycleId',):
            if block.get(field) is not None and not isinstance(block[field], str):
                errors.append(f'sourceStatus.{name}.{field} 必須係 string 或 null')
        if block.get('stage') is not None and (
                isinstance(block['stage'], bool) or not isinstance(block['stage'], int)):
            errors.append(f'sourceStatus.{name}.stage 必須係整數或 null')
    publish = status.get('publish')
    if publish is not None:
        if not isinstance(publish, dict):
            errors.append('sourceStatus.publish 必須係 object 或 null')
        else:
            for field in ('packagedAt', 'deployedAt'):
                if not _valid_ts(publish.get(field)):
                    errors.append(f'sourceStatus.publish.{field} 必須係 UTC Z 或 null')
            for field in ('build', 'releasePayloadHash', 'commit', 'deploymentReceipt'):
                if publish.get(field) is not None and not isinstance(publish[field], str):
                    errors.append(f'sourceStatus.publish.{field} 必須係 string 或 null')
    return errors


def deployment_matches(metadata, receipt):
    """True only when a deployment receipt is bound to this exact release.

    All four identity facts are mandatory and must be equal.  An old receipt
    that merely has correctly shaped liveHashes is NOT proof for a new build.
    """
    if not isinstance(receipt, dict) or receipt.get('success') is not True:
        return False
    if not _valid_ts(receipt.get('deployedAt')):
        return False
    metadata = metadata if isinstance(metadata, dict) else {}
    meta_build = metadata.get('build')
    meta_payload = metadata.get('releasePayloadHash')
    rec_build = receipt.get('build')
    rec_payload = receipt.get('releasePayloadHash')
    for value in (meta_build, meta_payload, rec_build, rec_payload):
        if not isinstance(value, str) or not value.strip():
            return False
    if rec_build != meta_build or rec_payload != meta_payload:
        return False
    rec_id = receipt.get('receiptId')
    if not isinstance(rec_id, str) or not rec_id.strip():
        return False
    live = receipt.get('liveHashes')
    required = {'index.html', '空調對比報告.pdf', 'emsd_空調能源標籤.csv', 'metadata.json'}
    if not isinstance(live, dict) or set(live) != required:
        return False
    for v in live.values():
        if not (isinstance(v, str) and SHA_RE.match(v)):
            return False
    return True


def _past_ts(value, now_dt):
    if not _valid_ts(value) or value is None:
        return None
    try:
        dt = _dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    if dt > now_dt + _dt.timedelta(minutes=5):
        return None
    return value


def _prior_acquisition(prior_metadata, prices_meta, actual_snapshot, applied_at,
                       now_dt):
    """Accept only a prior sourceStatus for the exact served snapshot.

    This is provenance only.  It never changes status/reason/apply facts and
    never borrows a timestamp from another snapshot.
    """
    if not isinstance(prior_metadata, dict):
        return None
    source = prior_metadata.get('sourceStatus')
    if not isinstance(source, dict):
        return None
    if type(source.get('schemaVersion')) is not int or source.get('schemaVersion') != 1:
        return None
    if validate_status(source):
        return None
    b = source.get('biggo')
    if not isinstance(b, dict):
        return None
    if not _is_sha(actual_snapshot) or not _is_sha(prices_meta.get('appliedSnapshotHash')):
        return None
    if b.get('snapshotHash') != actual_snapshot \
            or b.get('snapshotHash') != prices_meta.get('appliedSnapshotHash'):
        return None
    if not isinstance(prices_meta.get('appliedSnapshotId'), str) or not prices_meta['appliedSnapshotId']:
        return None
    if b.get('snapshotId') != prices_meta.get('appliedSnapshotId'):
        return None
    if b.get('lastAppliedAt') != applied_at:
        return None
    acquired = _past_ts(b.get('lastAcquiredAt'), now_dt)
    applied = _past_ts(applied_at, now_dt)
    if not acquired or not applied:
        return None
    adt = _dt.datetime.fromisoformat(acquired.replace('Z', '+00:00'))
    pdt = _dt.datetime.fromisoformat(applied.replace('Z', '+00:00'))
    if adt > pdt:
        return None
    return acquired


def _history_acquisition(repo_root, prices_meta, actual_snapshot, applied_at,
                         now_dt, limit=32):
    """Bounded read-only git metadata history fallback; no checkout/fetch."""
    if not isinstance(repo_root, str) or not repo_root:
        return None
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        return None
    if limit < 1 or limit > 32:
        return None
    try:
        shallow = subprocess.run(
            ['git', '-C', repo_root, 'rev-parse', '--is-shallow-repository'],
            capture_output=True, text=True, timeout=20)
        if shallow.returncode != 0 or shallow.stdout.strip() != 'false':
            return None
        rev = subprocess.run(
            ['git', '-C', repo_root, 'log', f'-n{limit}', '--format=%H', '--', 'metadata.json'],
            capture_output=True, text=True, timeout=20)
        if rev.returncode != 0:
            return None
        for commit in rev.stdout.splitlines():
            if not re.fullmatch(r'[0-9a-f]{40}', commit):
                continue
            show = subprocess.run(
                ['git', '-C', repo_root, 'show', f'{commit}:metadata.json'],
                capture_output=True, text=True, timeout=20)
            if show.returncode != 0:
                continue
            try:
                candidate = json.loads(show.stdout)
            except ValueError:
                continue
            got = _prior_acquisition(candidate, prices_meta, actual_snapshot,
                                     applied_at, now_dt)
            if got:
                return got
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _recovery_unknown_receiver(receiver):
    """True only for a verified current receiver that explicitly proves unknown acquisition."""
    if not isinstance(receiver, dict):
        return False
    if receiver.get('acquiredAt') is not None \
            or receiver.get('acquiredAtProvenance') != 'unknown':
        return False
    if not _is_sha(receiver.get('recoveryTimeEvidenceHash')):
        return False
    evidence = receiver.get('recoveryTimeEvidence')
    if not isinstance(evidence, dict):
        return False
    raw = json.dumps(evidence, ensure_ascii=False, sort_keys=True,
                     separators=(',', ':')).encode('utf-8')
    if receiver.get('recoveryTimeEvidenceHash') != 'sha256:' + hashlib.sha256(raw).hexdigest():
        return False
    if receiver.get('sourceCompletionBound') != '2026-10-20T07:19:53Z' \
            or receiver.get('logWindowStart') != '2026-10-20T07:13:40Z':
        return False
    if receiver.get('sourceRunId') != 39384334727 \
            or receiver.get('sourceHead') != '743a929a284adf7ae3f4321d4683b01d40e99981' \
            or receiver.get('artifactSha256') != ('sha256:0fbfd6b6a7837a73bf72c803c8a727e'
                                                   '1833f57872bba3b423ad90a9ce42a1ef5'):
        return False
    return True


def build_status(*, metadata=None, emsd_receipt=None, prices_meta=None,
                 biggo_status=None, official_status=None, deployment_receipt=None,
                 biggo_snapshot_hash=None, completed_sync=None, now=None,
                 prior_metadata=None, history_repo=None, history_limit=32, require_bound_sync=False):
    """Build a sanitised receipt from local facts.  Pure and side-effect free."""
    metadata = metadata if isinstance(metadata, dict) else {}
    receipt = emsd_receipt if isinstance(emsd_receipt, dict) else {}
    prices_meta = prices_meta if isinstance(prices_meta, dict) else {}
    biggo = biggo_status if isinstance(biggo_status, dict) else {}
    official = official_status if isinstance(official_status, dict) else {}
    deployed_at = None
    if deployment_matches(metadata, deployment_receipt):
        deployed_at = deployment_receipt.get('deployedAt')

    emsd_success = receipt.get('success') is True and receipt.get('aborted') is False \
        and not receipt.get('error')
    emsd_hash = receipt.get('datasetHash') if isinstance(receipt.get('datasetHash'), str) \
        and SHA_RE.match(receipt.get('datasetHash')) else metadata.get('datasetHash')
    emsd_acquired = receipt.get('retrievedAt') if emsd_success else metadata.get('datasetRetrievedAt')
    emsd_status = 'ok' if emsd_success or metadata.get('datasetHash') else 'unknown'
    if receipt and not emsd_success:
        emsd_status = 'degraded'
    emsd_reason = 'acquired' if emsd_success else (
        'legacy-unknown' if not receipt and not metadata else 'sources-degraded')
    emsd_block = _source_block(
        emsd_status,
        last_attempt_at=receipt.get('retrievedAt') or metadata.get('datasetRetrievedAt'),
        last_acquired_at=emsd_acquired,
        # Only an actual successful deployment receipt may claim this data was
        # applied live; a package/deployTime is not proof of a live write.
        last_applied_at=deployed_at,
        last_applied_date=(deployed_at[:10] if deployed_at else None),
        snapshot_id=metadata.get('datasetSnapshotId') or receipt.get('snapshotId'),
        snapshot_hash=emsd_hash if isinstance(emsd_hash, str) and SHA_RE.match(emsd_hash) else None,
        safe_reason=emsd_reason,
    )

    bstatus = biggo.get('status')
    cycle = biggo.get('cycle') or biggo.get('cycleId')
    stage = biggo.get('stage') if isinstance(biggo.get('stage'), int) \
        and not isinstance(biggo.get('stage'), bool) else None
    if bstatus in ('completed', 'completed-idempotent-applied', 'completed-recovered'):
        bstatus_ui, breason = 'ok', 'applied'
    elif bstatus == 'completed-apply-failed':
        bstatus_ui, breason = 'degraded', 'price-apply-failed'
    elif bstatus in ('skip-not-active',):
        bstatus_ui, breason = ('pending' if prices_meta.get('price_batch_start')
                               else 'unknown', 'no-fetch-needed')
    elif bstatus == 'skip-receive-only':
        # A legal provider skip proves nothing about receipt validity.
        bstatus_ui, breason = 'degraded', ('receipt-missing' if completed_sync is None
                                           else 'completed-sync-invalid')
    elif bstatus in ('needs-review', 'blocked-incomplete', 'blocked-needs-review',
                     'blocked-stale', 'blocked-quota-window-unsupported',
                     'blocked-diagnostic-pending'):
        bstatus_ui, breason = 'blocked', ('needs-review' if 'review' in str(bstatus)
                                          else ('completed-sync-unavailable'
                                                if bstatus == 'blocked-diagnostic-pending'
                                                else 'quota-or-lease-blocked'))
    elif not bstatus:
        if prices_meta.get('last_run'):
            # A dated snapshot is a real fact, but without a current BigGo
            # attempt/apply receipt it must not be presented as fresh.
            bstatus_ui, breason = 'degraded', 'price-snapshot-preserved'
        else:
            bstatus_ui, breason = 'unknown', 'legacy-unknown'
    else:
        bstatus_ui, breason = 'degraded', 'price-snapshot-preserved'
    # A failed/incoherent completed receive must be visible even when the
    # provider stage itself is inactive/skipped.  Snapshot bytes are preserved.
    completed_now = bstatus in ('completed', 'completed-idempotent-applied',
                                'completed-recovered')
    # A public reader must verify even with a clean git tree. A provider
    # completed later in this job has its own independent local post-image.
    check_public = (bstatus == 'skip-receive-only' or
                    (bstatus in ('skip-not-active', 'skipped-no-provider')
                     and (require_bound_sync or (isinstance(completed_sync, dict)
                          and any(k in completed_sync for k in ('sourceRunId', 'headSha', 'sourceEvent'))))))
    invalid_public = check_public and (
        not bound_sync_report(completed_sync) or
        (completed_sync.get('ok') is True and not received_files_match(BASE, completed_sync)))
    sync_reason = None
    if isinstance(completed_sync, dict) and completed_sync.get('ok') is not True:
        sync_reason = str(completed_sync.get('reason') or (completed_sync.get('plan') or {}).get('reason') or 'unknown')
        if sync_reason == 'already-applied':
            if check_public:
                bstatus_ui, breason = 'degraded', 'receipt-invalid'
        elif sync_reason == 'remote-not-completed':
            # The pre-provider receive may see an idle/remote-not-completed
            # state; a successful provider stage later in the same run is newer
            # evidence and must not be downgraded by that earlier observation.
            if not completed_now:
                bstatus_ui, breason = 'pending', 'completed-sync-remote-not-completed'
        elif sync_reason in ('missing-local-history', 'missing-intermediate-stage',
                             'cycle-mismatch', 'local-stage-invalid', 'stage-not-ahead'):
            bstatus_ui, breason = 'degraded', 'completed-sync-missing-history'
        elif sync_reason in ('private-export-unavailable', 'coordinator-not-configured', 'coordinator-read-error',
                             'remote-state-missing', 'bundle-import-error',
                             'repair-invalid'):
            bstatus_ui, breason = 'degraded', 'completed-sync-unavailable'
        else:
            bstatus_ui, breason = 'degraded', 'completed-sync-invalid'
    applied_at = prices_meta.get('appliedAt') if _valid_ts(prices_meta.get('appliedAt')) else None
    # A failed/pending bundle's snapshotHash is NOT the snapshot currently
    # served.  Prefer the locally applied snapshot hash; only use the bundle
    # hash when the status is a successful completed apply.
    actual_snapshot = biggo_snapshot_hash or prices_meta.get('appliedSnapshotHash')
    if not biggo_snapshot_hash and bstatus_ui == 'ok' and biggo.get('snapshotHash'):
        actual_snapshot = biggo.get('snapshotHash')
    now_dt = _dt.datetime.fromtimestamp(now if now is not None else time.time(),
                                        _dt.timezone.utc)
    prior_acquired = _prior_acquisition(
        prior_metadata, prices_meta, biggo_snapshot_hash, applied_at, now_dt)
    if prior_acquired is None and history_repo:
        prior_acquired = _history_acquisition(
            history_repo, prices_meta, biggo_snapshot_hash, applied_at,
            now_dt, history_limit)
    baseline_info = _baseline_info(prices_meta)
    baseline_verified = False
    # A missing/inactive provider status (including a normal repair-release run
    # with no provider step) is not a current failure.  Actual apply/receive
    # failures, blocked states, alerts and failed sync receipts remain hard
    # precedence and can never be hidden by baseline provenance.
    failure_statuses = {
        'completed-apply-failed', 'needs-review', 'blocked-incomplete',
        'blocked-needs-review', 'blocked-stale', 'blocked-quota-window-unsupported',
        'completed-sync-missing-history', 'completed-sync-unavailable',
        'completed-sync-invalid', 'blocked-diagnostic-pending',
    }
    sync_failure = (isinstance(completed_sync, dict)
                    and completed_sync.get('ok') is not True
                    and not (completed_now and sync_reason in
                             ('remote-not-completed', 'already-applied')))
    if invalid_public and bstatus_ui != 'blocked':
        bstatus_ui, breason = 'degraded', ('receipt-missing' if completed_sync is None else 'receipt-invalid')
    base_failure = (invalid_public or bstatus_ui == 'blocked' or biggo.get('alert') is True
                    or bstatus in failure_statuses or sync_failure)
    receiver = None
    receipt_invalid = False
    if not base_failure:
        baseline_arg = (baseline_info['baseline']
                        if baseline_info and baseline_info.get('current')
                        and baseline_info.get('valid') else None)
        try:
            receiver = _verified_receiver(
                completed_sync, baseline=baseline_arg,
                actual_snapshot=actual_snapshot, prices_meta=prices_meta)
            if receiver is None and not check_public and isinstance(biggo.get('localReceiver'), dict):
                receiver = _verified_receiver(
                    biggo.get('localReceiver'), baseline=baseline_arg,
                    actual_snapshot=actual_snapshot, prices_meta=prices_meta)
        except Exception as exc:
            # A redundant outer field that conflicts with the verified inner
            # witness, or a malformed witness, must not be silently ignored.
            if isinstance(exc, (ValueError, biggo_acquisition.AcquisitionError)):
                receipt_invalid = True
            else:
                raise
        if receipt_invalid or (check_public and receiver is None):
            bstatus_ui, breason = 'degraded', 'receipt-invalid'
        elif baseline_info and baseline_info.get('current'):
            if not baseline_info.get('valid'):
                bstatus_ui, breason = 'degraded', 'receipt-invalid'
            elif biggo_snapshot_hash is None \
                    or biggo_snapshot_hash != baseline_info['source'].get('newSnapshotHash'):
                bstatus_ui, breason = 'degraded', 'completed-sync-invalid'
            elif receiver is not None:
                bstatus_ui, breason = 'ok', 'baseline-accepted'
                baseline_verified = True
            else:
                bstatus_ui, breason = 'degraded', 'completed-sync-unavailable'
        elif receiver is not None:
            # A current normal stage (including a verified stage4) is a real
            # receiver success, even when the provider stage itself is now
            # inactive/skipped.
            bstatus_ui, breason = 'ok', 'applied'
    baseline_current = bool(baseline_info and baseline_info.get('current'))
    recovery_unknown = _recovery_unknown_receiver(receiver)
    acquired_at = None
    if baseline_verified:
        try:
            acquired_at = biggo_acquisition.baseline_acquisition(
                baseline_info['source'])['acquiredAt']
        except ValueError:
            acquired_at = None
    elif recovery_unknown:
        # A verified current recovery explicitly proves that exact acquisition
        # time is unknown.  Never borrow old stage4, report, publish or now.
        acquired_at = None
    else:
        # The report/stage/publication/apply clocks are not acquisition
        # witnesses.  Only a recorded receiver witness (or the bounded same-
        # snapshot prior-history fallback) may produce a time.
        if receiver is not None and receiver.get('acquiredAtProvenance') == 'recorded':
            acquired_at = _past_ts(receiver.get('acquiredAt'), now_dt)
        elif receiver is not None and receiver.get('acquiredAtProvenance') == 'unknown':
            acquired_at = prior_acquired
        else:
            acquired_at = prior_acquired
    biggo_block = _source_block(
        bstatus_ui,
        last_attempt_at=biggo.get('at'),
        last_acquired_at=acquired_at,
        last_applied_at=applied_at,
        last_applied_date=(applied_at[:10] if applied_at else None),
        snapshot_id=biggo.get('snapshotId') or prices_meta.get('appliedSnapshotId') or None,
        snapshot_hash=actual_snapshot,
        safe_reason=breason,
        extra={'cycleId': cycle, 'stage': stage} if cycle is not None or stage is not None else None,
    )
    decision = official.get('decision')
    now_dt = _dt.datetime.fromtimestamp(now if now is not None else time.time(),
                                        _dt.timezone.utc)
    def _trusted_ts(value):
        if not _valid_ts(value):
            return None
        try:
            dt = _dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except ValueError:
            return None
        if dt > now_dt + _dt.timedelta(minutes=5):
            return None
        return value
    attempt_at = _trusted_ts(official.get('generatedAt'))
    last_success = _trusted_ts(official.get('lastSuccessAt'))
    current_success = last_success or (attempt_at if decision == 'advanced' else None)
    snap_hash = official.get('snapshotHash')
    snap_id = official.get('snapshotId')
    hash_ok = isinstance(snap_hash, str) and bool(SHA_RE.match(snap_hash))
    id_ok = isinstance(snap_id, str) and bool(snap_id.strip())
    success_time_ok = current_success is not None
    coverage = None
    if decision == 'queue-kept-pending-coverage':
        coverage = official_coverage.expected_pending(
            official, repo=BASE, metadata=metadata, now=now_dt,
            require_emsd=True)
    if decision == 'advanced':
        if hash_ok and id_ok and success_time_ok:
            ostatus, oreason = 'ok', 'applied'
        else:
            ostatus = 'degraded'
            oreason = ('official-snapshot-untrusted' if not hash_ok or not id_ok
                       else 'official-success-unverified')
    elif decision == 'queue-kept-pending-coverage':
        if coverage and coverage.get('trusted'):
            ostatus, oreason = 'pending', 'coverage-pending'
            prev = coverage.get('previousSnapshot') or {}
            snap_hash = prev.get('snapshotHash')
            snap_id = prev.get('snapshotId')
            last_success = _trusted_ts(prev.get('lastSuccessAt'))
            attempt_at = _trusted_ts(coverage.get('observedAt')) or attempt_at
        else:
            ostatus, oreason = 'degraded', 'official-coverage-pending-untrusted'
            snap_hash = None
            snap_id = None
    elif decision == 'queue-kept-fail-closed':
        ostatus, oreason = 'degraded', 'official-source-failed'
    else:
        ostatus, oreason = 'unknown', 'legacy-unknown'
    # Failed/pending attempts may keep a previously verified snapshot; never
    # use this deployment's deployedAt as an official apply fact.
    hash_ok = isinstance(snap_hash, str) and bool(SHA_RE.match(snap_hash))
    id_ok = isinstance(snap_id, str) and bool(snap_id.strip())
    selected_hash = snap_hash if hash_ok else None
    selected_id = snap_id if id_ok else None
    official_applied = official.get('lastAppliedAt')
    applied_hash = official.get('appliedSnapshotHash')
    official_applied = (_trusted_ts(official_applied)
                        if selected_hash and applied_hash == selected_hash
                        and (ostatus == 'ok' or decision != 'advanced') else None)
    if decision == 'advanced':
        official_acquired = current_success if ostatus == 'ok' else None
    elif decision == 'queue-kept-pending-coverage' and ostatus == 'pending':
        official_acquired = last_success
    else:
        official_acquired = last_success
    official_block = _source_block(
        ostatus,
        last_attempt_at=attempt_at,
        last_acquired_at=official_acquired,
        last_applied_at=official_applied,
        last_applied_date=(official_applied[:10] if official_applied else None),
        snapshot_id=selected_id,
        snapshot_hash=selected_hash,
        safe_reason=oreason,
    )
    publish = {
        'build': metadata.get('build'),
        'commit': metadata.get('commit'),
        'packagedAt': metadata.get('deployTime') if _valid_ts(metadata.get('deployTime')) else None,
        'deployedAt': deployed_at,
        'deploymentReceipt': (deployment_receipt.get('receiptId')
                              if isinstance(deployment_receipt, dict) else None),
        'releasePayloadHash': metadata.get('releasePayloadHash'),
    }
    out = {
        'schemaVersion': SCHEMA_VERSION,
        'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ',
                                     time.gmtime(now if now is not None else time.time())),
    }
    # Explicit assignments (not a literal with any chance of duplicate keys).
    out['emsd'] = emsd_block
    out['biggo'] = biggo_block
    out['official'] = official_block
    out['publish'] = publish
    return out


def finalize_status(status, metadata):
    """Attach publish/apply facts from the core metadata without inventing dates."""
    import copy
    out = copy.deepcopy(status)
    metadata = metadata if isinstance(metadata, dict) else {}
    # EMSD data is applied to this site at deployTime.  BigGo is a separate
    # batch snapshot; never fill its apply time with the deployment clock.
    emsd = out.get('emsd')
    if isinstance(emsd, dict):
        if emsd.get('snapshotId') is None:
            emsd['snapshotId'] = metadata.get('datasetSnapshotId')
        if emsd.get('snapshotHash') is None:
            h = metadata.get('datasetHash')
            if isinstance(h, str) and SHA_RE.match(h):
                emsd['snapshotHash'] = h
        if emsd.get('lastAcquiredAt') is None and _valid_ts(metadata.get('datasetRetrievedAt')):
            emsd['lastAcquiredAt'] = metadata['datasetRetrievedAt']
    publish = out.get('publish') if isinstance(out.get('publish'), dict) else {}
    publish.update({
        'build': metadata.get('build'),
        'commit': metadata.get('commit'),
        'packagedAt': metadata.get('deployTime') if _valid_ts(metadata.get('deployTime')) else None,
        # deployedAt/deploymentReceipt only from an actual successful deployment receipt.
        'deployedAt': publish.get('deployedAt'),
        'deploymentReceipt': publish.get('deploymentReceipt'),
        'releasePayloadHash': metadata.get('releasePayloadHash'),
    })
    out['publish'] = publish
    return out


def _atomic_write(path, data):
    path = os.fspath(path)
    directory = os.path.dirname(os.path.abspath(path)) or '.'
    os.makedirs(directory, exist_ok=True)
    tmp = path + f'.tmp.{os.getpid()}'
    with open(tmp, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_receipt(path, status, *, history_dir=None, allow_replace=True):
    errors = validate_status(status)
    if errors:
        raise SourceStatusError('; '.join(errors))
    raw = json.dumps(status, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8') + b'\n'
    if not allow_replace and os.path.exists(path):
        raise SourceStatusError('receipt 已存在（append-only）')
    _atomic_write(path, raw)
    if history_dir:
        os.makedirs(history_dir, exist_ok=True)
        digest = hashlib.sha256(raw).hexdigest()[:16]
        stamp = str(status.get('generatedAt') or '').replace(':', '').replace('-', '')
        hist = os.path.join(history_dir, f'source-status-{stamp}-{digest}.json')
        if not os.path.exists(hist):
            try:
                fd = os.open(hist, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                with os.fdopen(fd, 'wb') as f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
            except FileExistsError:
                pass
    return raw


def _load_json(path):
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description='Build/validate sanitised source status receipt')
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build')
    b.add_argument('--metadata')
    b.add_argument('--emsd-receipt')
    b.add_argument('--prices-meta')
    b.add_argument('--biggo-status')
    b.add_argument('--official-status')
    b.add_argument('--deployment-receipt')
    b.add_argument('--biggo-snapshot-file')
    b.add_argument('--completed-sync-report')
    b.add_argument('--prior-metadata')
    b.add_argument('--recover-history', action='store_true')
    b.add_argument('--history-repo')
    b.add_argument('--history-limit', type=int, default=32)
    b.add_argument('--out', required=True)
    b.add_argument('--history-dir')
    v = sub.add_parser('validate')
    v.add_argument('path')
    args = ap.parse_args(argv)
    if args.cmd == 'build':
        snap_hash = None
        if args.biggo_snapshot_file:
            try:
                from biggo_canonical import sha256_json
                snap_hash = sha256_json(_load_json(args.biggo_snapshot_file))
            except (OSError, ValueError):
                snap_hash = None
        status = build_status(metadata=_load_json(args.metadata),
                              emsd_receipt=_load_json(args.emsd_receipt),
                              prices_meta=_load_json(args.prices_meta),
                              biggo_status=_load_json(args.biggo_status),
                              official_status=_load_json(args.official_status),
                              deployment_receipt=_load_json(args.deployment_receipt),
                              biggo_snapshot_hash=snap_hash,
                              completed_sync=_load_json(args.completed_sync_report),
                              prior_metadata=_load_json(args.prior_metadata),
                              history_repo=(args.history_repo if args.recover_history else None),
                              history_limit=args.history_limit,
                              require_bound_sync=os.environ.get('GITHUB_ACTIONS') == 'true')
        write_receipt(args.out, status, history_dir=args.history_dir)
        print(f'✅ source status：{args.out}')
        return 0
    try:
        with open(args.path, encoding='utf-8') as f:
            status = json.load(f)
    except (OSError, ValueError) as e:
        print(f'❌ 讀取 source status 失敗：{e}', file=sys.stderr)
        return 1
    errors = validate_status(status)
    if errors:
        print('❌ source status 驗證失敗：', file=sys.stderr)
        for e in errors:
            print('  -', e, file=sys.stderr)
        return 1
    print('✅ source status 有效')
    return 0


if __name__ == '__main__':
    sys.exit(main())
