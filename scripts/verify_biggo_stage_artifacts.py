#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BigGo stage artifact CI 守門／警報（P0）。

用法：
  python scripts/verify_biggo_stage_artifacts.py --repo . --status <status.json>
      → 四個 canonical 檔有 diff 時，必須有 runner status 證明已完成（published／
        imported ＋ localApply applied/noop）；否則 rc=1，push 前阻斷。
  python scripts/verify_biggo_stage_artifacts.py --alert-only --status <status.json>
      → needs_review／publish uncertain／apply failure 等必須人手處理的狀態 → rc=1
        （可見紅色；EMSD 日常發布不受影響）。
  python scripts/verify_biggo_stage_artifacts.py --repo . --expect-clean
      → 網絡階段前檢查四檔必須乾淨（regression tripwire）。

輸出只含狀態、計數、hash 短碼，唔含 secrets／私人識別。
"""
from __future__ import annotations

import hashlib
import argparse
import json
import os
import subprocess
import sys
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import make_biggo_failure_status as failure_status

PATHS = ['biggo_prices.json', 'prices_meta.json', 'model_blacklist.json',
         'model_status.json']
CONFIRMED_STATUSES = {'completed', 'completed-recovered', 'completed-idempotent-applied'}
ALERT_STATUSES = {'needs-review', 'blocked-intent-persist', 'completed-apply-failed',
                  'completed-legacy-manual', 'completed-bundle-unavailable',
                  'blocked-incomplete', 'blocked-diagnostic-pending',
                  'blocked-quota-window-unsupported',
                  'blocked-stage-gap', 'blocked-force-cycle-incomplete', 'blocked-stale',
                  'blocked-upstream', 'blocked-provider-unknown'}
LEGAL_SKIP_MODES = {'repair_release', 'rebuild_verified_snapshot'}


def _changed_paths(repo):
    r = subprocess.run(['git', '-C', repo, 'status', '--porcelain', '-z', '--'] + PATHS,
                       capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f'git status 失敗（rc={r.returncode}）')
    out = []
    for token in r.stdout.split(b'\0'):
        if not token:
            continue
        text = token.decode('utf-8', 'replace')
        out.append(text)
    return out


def _load_status(path):
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _summary(status):
    return {
        'status': status.get('status'),
        'localApply': status.get('localApply'),
        'published': bool(status.get('published')),
        'imported': bool(status.get('imported')),
        'alert': bool(status.get('alert')),
        'requests': status.get('requests'),
        'mode': status.get('mode'),
        'sourceRunId': status.get('sourceRunId'),
        'headSha': status.get('headSha'),
    }


def _verified_received_files(repo, path):
    receipt = _load_status(path)
    if not receipt or receipt.get('schemaVersion') != 2 or receipt.get('mode') != 'sync-completed':
        return False
    if receipt.get('ok') is not True or receipt.get('postStateVerified') is not True:
        return False
    if receipt.get('reason') not in ('applied', 'already-applied'):
        return False
    # augment_sync_report adds run identity without rewriting the receiver's
    # original content hash. Verify that envelope separately, then its body.
    identity = ('sourceRunId', 'headSha', 'sourceEvent')
    if any(k in receipt for k in identity):
        if (not all(k in receipt for k in identity)
                or str(receipt['sourceRunId']) != os.environ.get('GITHUB_RUN_ID')
                or receipt['headSha'] != os.environ.get('GITHUB_SHA')
                or receipt['sourceEvent'] != os.environ.get('GITHUB_EVENT_NAME')):
            return False
    body = {k: v for k, v in receipt.items()
            if k not in ('receiptId', *identity)}
    expected = 'sha256:' + hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    if receipt.get('receiptId') != expected:
        return False
    hashes = receipt.get('postFileHashes')
    if not isinstance(hashes, dict) or set(hashes) != set(PATHS):
        return False
    try:
        for name in PATHS:
            with open(os.path.join(repo, name), 'rb') as stream:
                actual = 'sha256:' + hashlib.sha256(stream.read()).hexdigest()
            if hashes[name] != actual:
                return False
    except OSError:
        return False
    return True


def run_guard(repo, status_path, expect_clean=False, completed_sync=None):
    changed = _changed_paths(repo)
    if expect_clean:
        if changed:
            print(f'❌ 網絡階段前 canonical 檔已被改動：{changed}')
            return 1
        print('✅ BigGo canonical 四檔乾淨（pre-network check）')
        return 0
    if not changed:
        print('✅ BigGo canonical 四檔無 diff；guard pass')
        return 0
    status = _load_status(status_path)
    if status is None:
        print(f'::error::BigGo canonical 四檔有 diff 但冇有效 status artifact：{changed}')
        return 1
    detail = _summary(status)
    print(f'BigGo guard：diff={changed} status={detail}')
    if status.get('status') in ('skip-receive-only', 'skip-not-active') and status.get('alert') is False \
            and status.get('requests') == {'token': 0, 'search': 0} \
            and _verified_received_files(repo, completed_sync):
        print('✅ Received result: verified receipt and all four current file hashes match')
        return 0
    if status.get('status') not in CONFIRMED_STATUSES:
        print(f"::error::BigGo diff 未確認（status={status.get('status')}）；阻止 push")
        return 1
    if status.get('localApply') not in ('applied', 'noop'):
        print(f"::error::BigGo localApply={status.get('localApply')}；阻止 push")
        return 1
    if not (status.get('published') or status.get('imported')):
        print('::error::BigGo status 冇 published／imported 證據；阻止 push')
        return 1
    print('✅ BigGo canonical 四檔 diff 已確認；guard pass')
    return 0


def _legal_skip(status, expected_run_id, expected_head):
    if status.get('status') != 'skipped-no-provider':
        return False, 'not-skip'
    if status.get('mode') not in LEGAL_SKIP_MODES:
        return False, 'mode'
    if expected_run_id is None or str(status.get('sourceRunId')) != str(expected_run_id):
        return False, 'run-id'
    if not isinstance(expected_head, str) or status.get('headSha') != expected_head:
        return False, 'head'
    if status.get('providerPhaseEntered') is not False \
            or status.get('leaseAcquired') is not False:
        return False, 'provider-or-lease'
    req = status.get('requests') or {}
    if req != {'token': 0, 'search': 0}:
        return False, 'requests'
    if status.get('alert') is True:
        return False, 'alert'
    return True, None


def run_alert(status_path, expected_run_id=None, expected_head=None):
    status = _load_status(status_path)
    if status is None:
        print('❌ BigGo alert：status artifact 缺失／無效（fail-closed）')
        return 1
    if not isinstance(status.get('status'), str) or not status.get('status').strip():
        print('❌ BigGo alert：status artifact 冇有效 status（fail-closed）')
        return 1
    detail = _summary(status)
    print(f'BigGo alert：{detail}')
    legal, why = _legal_skip(status, expected_run_id, expected_head)
    if legal:
        print('✅ BigGo provider skipped by explicitly authorized mode '
              '(zero provider/lease; run/head bound)')
        return 0
    if status.get('status') == 'skipped-no-provider':
        print(f'::error::BigGo provider-skip receipt invalid：{why}')
        return 1
    if status.get('status') == 'blocked-upstream':
        ok, why = failure_status.validate_upstream_receipt(
            status, expected_run_id, expected_head)
        if not ok:
            print(f'::error::BigGo upstream receipt is invalid/untrusted ({why}); '
                  'no zero-request claim is trusted')
            return 1
        print('::error::BigGo provider phase was not started because an upstream workflow step failed; '
              'requests=0, lease=false, providerPhaseEntered=false; this is not a provider 429')
        return 1
    if status.get('status') == 'blocked-provider-unknown':
        ok, why = failure_status.validate_provider_unknown_receipt(
            status, expected_run_id, expected_head)
        if not ok:
            print(f'::error::BigGo provider-unknown receipt is invalid/untrusted ({why}); '
                  'facts remain UNKNOWN')
            return 1
        print('::error::BigGo provider phase outcome is UNKNOWN (status missing/invalid); '
              'cannot claim zero requests or success')
        return 1
    if status.get('alert') is True or status.get('status') in ALERT_STATUSES:
        print(f"::error::BigGo 需要人手覆核：status={status.get('status')} "
              f"rerun={status.get('rerun')}")
        return 1
    print('✅ BigGo 無需人手覆核')
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser(description='BigGo stage artifact guard／alert')
    ap.add_argument('--repo', default='.')
    ap.add_argument('--status', default=None)
    ap.add_argument('--completed-sync', default=None)
    ap.add_argument('--alert-only', action='store_true')
    ap.add_argument('--expected-run-id', default=None)
    ap.add_argument('--expected-head', default=None)
    ap.add_argument('--expect-clean', action='store_true')
    args = ap.parse_args(argv)
    try:
        if args.alert_only:
            return run_alert(args.status, args.expected_run_id, args.expected_head)
        return run_guard(args.repo, args.status, expect_clean=args.expect_clean,
                         completed_sync=args.completed_sync)
    except RuntimeError as e:
        print(f'❌ guard 執行錯誤：{e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
