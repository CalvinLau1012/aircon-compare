# -*- coding: utf-8 -*-
"""Workflow 靜態安全/接線回歸（第二輪）

- 第三方 Actions 固定完整 commit（治理 §9.3）；全部已核實 runtime=node24，
  舊 Node.js 20 pin 不可回歸（無 "Node.js 20 is deprecated" 警告）
- runner 固定 `ubuntu-24.04`，避免 `ubuntu-latest` 於 2026-10-19 自動轉 Ubuntu 26
- 受信任來源限制（master）、唯讀 checkout persist-credentials:false、最小權限
- daily-update：Chromium 提前且只裝一次、精確 allowlist、privacy index 模式、
  push fail-closed、build run attempt、dispatch 只限 master
- release-archive：pipefail、GH_REPO／--repo、tag/Release 查詢錯誤區分、
  publish 前 tag 指向檢查、--release 報告閘門
"""
import glob
import os
import re

import yaml

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOWS = os.path.join(BASE, '.github', 'workflows')

# 已核實嘅官方 release：action.yml `runs.using=node24`＋GitHub refs API 完整 commit
# （GitHub 已警告 Node.js 20 deprecated／forced to run on Node.js 24）
PINNED = {
    'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1',           # v7.0.1
    'actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97',       # v7.0.0
    'actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a',    # v7.0.1
    'actions/download-artifact@3e5f45b2cfb9172054b4087a40e8e0b5a5461e7c',  # v8.0.1
    'actions/configure-pages@45bfe0192ca1faeb007ade9deae92b16b8254a0d',    # v6.0.0
    'actions/upload-pages-artifact@fc324d3547104276b827a68afc52ff2a11cc49c9',  # v5.0.0
    'actions/deploy-pages@368f82528645a54fb793d4d04e342629a3f51346',       # v5.0.1
}

# 舊 Node.js 20 runtime pin（runtime=node20，GitHub 已發出 deprecation 警告）：
# 只用作負向清單；唔可以再出現喺任何 workflow。
OLD_NODE20_PINS = {
    'actions/checkout@11d5960a326750d5838078e36cf38b85af677262',
    'actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065',
    'actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02',
    'actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093',
    'actions/configure-pages@983d7736d9b0ae728b81ab479565c72886d7745b',
    'actions/upload-pages-artifact@56afc609e74202658d3ffba0e8f6dda462b719fa',
    'actions/deploy-pages@d6db90164ac5ed86f2b6aed7e0febac5b3c0c03e',
}

# pin → 相鄰版本註釋（防止 SHA 同註釋唔一致；未經 refs API 核實唔可以新增）
PIN_COMMENTS = {
    'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1': '# v7.0.1',
    'actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97': '# v7.0.0',
    'actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a': '# v7.0.1',
    'actions/download-artifact@3e5f45b2cfb9172054b4087a40e8e0b5a5461e7c': '# v8.0.1',
    'actions/configure-pages@45bfe0192ca1faeb007ade9deae92b16b8254a0d': '# v6.0.0',
    'actions/upload-pages-artifact@fc324d3547104276b827a68afc52ff2a11cc49c9': '# v5.0.0',
    'actions/deploy-pages@368f82528645a54fb793d4d04e342629a3f51346': '# v5.0.1',
}

# 所有 Linux jobs 固定嘅 runner（避免 ubuntu-latest 2026-10-19 自動轉 Ubuntu 26）
RUNNER_PIN = 'ubuntu-24.04'

# 同 repo reusable workflow 係 job-level call，唔係第三方 Action，毋須 @SHA；
# 路徑須精確 allowlist，caller commit 自然固定被呼叫內容。
LOCAL_REUSABLE = {'./.github/workflows/postdeploy-verify.yml'}


def _all_uses(obj):
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == 'uses' and isinstance(v, str):
                out.append(v)
            else:
                out.extend(_all_uses(v))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(_all_uses(v))
    return out


def _workflow_files():
    return sorted(glob.glob(os.path.join(WORKFLOWS, '*.yml')))


def _load(name):
    with open(os.path.join(WORKFLOWS, name), encoding='utf-8') as f:
        return yaml.safe_load(f)


def _text(name):
    return open(os.path.join(WORKFLOWS, name), encoding='utf-8').read()


def _run_blocks(wf):
    out = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == 'run' and isinstance(v, str):
                    out.append(v)
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(wf)
    return out


def test_all_actions_pinned_to_full_commit():
    seen = set()
    for path in _workflow_files():
        wf = yaml.safe_load(open(path, encoding='utf-8'))
        for use in _all_uses(wf):
            seen.add(use)
            if use in LOCAL_REUSABLE:
                continue
            assert re.match(r'^[^@\s]+@[0-9a-f]{40}$', use), (
                f'{os.path.basename(path)} 有未固定嘅 action：{use}')
            assert use in PINNED, f'未知／未核實嘅 action pin：{use}'
            assert use not in OLD_NODE20_PINS, (
                f'{os.path.basename(path)} 回歸到 Node.js 20 舊 pin：{use}')
    assert {'actions/checkout', 'actions/setup-python',
            'actions/upload-artifact', 'actions/download-artifact'} <= {u.split('@')[0] for u in seen}


def test_action_version_comments_match_verified_releases():
    """每個 pinned action 嘅相鄰 `# vX.Y.Z` 註釋必須對應已核實 release。"""
    checked = 0
    for path in _workflow_files():
        for lineno, line in enumerate(open(path, encoding='utf-8'), 1):
            m = re.search(r'uses:\s*(\S+)\s*(#.*)?$', line.rstrip('\n'))
            if not m:
                continue
            use, comment = m.group(1), (m.group(2) or '').strip()
            if use in LOCAL_REUSABLE:
                assert comment == '', (
                    f'{os.path.basename(path)}:{lineno} local reusable 唔應冒充 release pin')
                continue
            assert use in PIN_COMMENTS, (
                f'{os.path.basename(path)}:{lineno} 未核實 action：{use}')
            assert comment == PIN_COMMENTS[use], (
                f'{os.path.basename(path)}:{lineno} 版本註釋 {comment!r} 唔對應 '
                f'{PIN_COMMENTS[use]!r}')
            checked += 1
    assert checked >= 7, '應該檢查到所有 pinned action 嘅版本註釋'


def test_all_jobs_pin_ubuntu_24_04_not_moving_labels():
    """公開 workflows 所有 Linux job 必須固定 runner；浮動 latest label 2026-10-19
    起會自動轉 Ubuntu 26，唔可以使用。以 YAML parser 讀實際 jobs，唔靠文字 grep。"""
    seen_jobs = 0
    for path in _workflow_files():
        name = os.path.basename(path)
        wf = _load(name)
        for job_name, job in wf.get('jobs', {}).items():
            seen_jobs += 1
            if 'uses' in job:
                assert job['uses'] in LOCAL_REUSABLE, (
                    f'{name} job {job_name} 有未核實 reusable workflow：{job["uses"]}')
                assert 'runs-on' not in job, 'reusable workflow call job 唔可以自設 runner'
                continue
            assert job.get('runs-on') == RUNNER_PIN, (
                f'{name} job {job_name} runs-on={job.get("runs-on")!r}；'
                f'必須固定 {RUNNER_PIN}')
        dumped = yaml.safe_dump(wf, allow_unicode=True)
        assert 'ubuntu-latest' not in dumped, (
            f'{name} YAML 值仍有浮動 ubuntu-latest；必須固定 {RUNNER_PIN}')
        assert 'ubuntu-26' not in dumped, f'{name} 唔應該提前改用 Ubuntu 26'
    assert seen_jobs >= len(_workflow_files()), '每個 workflow 至少要檢查到一個 job'


def test_no_action_uses_major_tag_anywhere():
    for path in _workflow_files():
        for line in open(path, encoding='utf-8'):
            m = re.search(r'uses:\s*(\S+)', line)
            if m:
                assert not re.search(r'@v\d+$', m.group(1)), (
                    f'{os.path.basename(path)} 仍然用 major tag：{m.group(1)}')


# ---------------------------------------------------------------- daily-update

def test_browser_bootstrap_uses_runner_libraries_and_requires_launch():
    expected = {'daily-update.yml': 2, 'pages-deploy.yml': 1,
                'postdeploy-verify.yml': 1, 'release-archive.yml': 1}
    for name, count in expected.items():
        jobs = yaml.safe_load(_text(name))['jobs']
        installs = [step for job in jobs.values() for step in job.get('steps', [])
                    if 'playwright install' in step.get('run', '')]
        assert len(installs) == count, name
        for step in installs:
            script = step['run']
            assert not step.get('continue-on-error')
            assert '--with-deps' not in script and 'install-deps' not in script
            assert '||' not in script and 'apt-get' not in script
            assert script.index('python -m playwright install chromium') < script.index(
                'pw.chromium.launch(headless=True)')


def test_daily_playwright_before_first_pytest_and_installed_once_per_job():
    text = _text('daily-update.yml')
    # 一個係 update job，一個係 PR bootstrap gate job；每個 job 最多一次。
    assert text.count('python -m playwright install chromium') == 2, (
        '每個 job 只應該安裝 Chromium 一次')
    assert 'pip install playwright' not in text, 'requirements-dev 已有 playwright，唔需要重複 pip install'
    update_text = text[text.index('  update:'):]
    i_install = update_text.index('playwright install chromium')
    i_first_pytest = update_text.index('python -m pytest tests/ -q --ignore=tests/browser_smoke.py')
    assert i_install < i_first_pytest, 'Chromium 必須喺第一次 pytest 之前安裝'
    pr_text = text[text.index('  pull-request-gates:'):text.index('  update:')]
    assert pr_text.index('playwright install chromium') < pr_text.index('run_acceptance.py')


def test_daily_uses_explicit_staging_allowlist_and_index_privacy():
    text = _text('daily-update.yml')
    code = '\n'.join(l for l in text.splitlines() if not l.strip().startswith('#'))
    assert 'scripts/stage_artifacts.py' in text
    assert re.search(r'^\s*git add -A', code, re.M) is None, '唔可以再用 git add -A'
    assert 'check_public_privacy.py --mode index' in text, 'privacy gate 要掃 staged index blob'


def test_daily_push_fail_closed_no_pull_rebase():
    text = _text('daily-update.yml')
    code = '\n'.join(l for l in text.splitlines() if not l.strip().startswith('#'))
    assert re.search(r'^\s*git pull --rebase', code, re.M) is None, (
        'push 失敗唔可以 pull --rebase 混入未驗證來源')
    assert 'if ! git push; then' in text
    assert '::error::push 失敗' in text


def test_daily_build_unique_and_trusted_sources():
    text = _text('daily-update.yml')
    assert '${GITHUB_RUN_ATTEMPT}' in text, 'build 要加 run attempt 保證重跑唯一'
    assert "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/master'" in text, (
        '手動 dispatch 只准 master')
    assert 'persist-credentials: true' in text, 'daily 需要 push，要明確標示憑證用途'
    assert "AIRCON_BIGGO_FORCE_STAGE: ${{ github.event.inputs.force_price_batch }}" in text, (
        'shell input 要經 env 傳入（force 亦只可以經 coordinated runner）')
    assert 'FORCE_PRICE_BATCH:' not in text, '舊 force env 唔應該再存在（會被當 bypass）'


def test_daily_stage_reader_uses_queue_contract_without_fallback():
    text = _text('daily-update.yml')
    stage_block = text[text.index('讀取更新階段'):text.index('官網核實第一批')]
    assert 'queue_utils.load_queue' in stage_block
    assert '2>/dev/null' not in stage_block, '唔可以用 2>/dev/null 掩蓋解析失敗'
    assert '|| echo 0' not in stage_block, '唔可以 fallback stage 0'
    assert 'exit 1' in stage_block


def test_daily_biggo_stage_runner_gates_and_coordinator_env():
    """approved C：workflow 入口改為 stage runner（本地階段先決、coordinator-gated）。"""
    text = _text('daily-update.yml')
    biggo = text[text.index('價錢快照分批更新'):text.index('數據驗證（防壞數據上線）')]
    # inactive／缺配置／lease／budget 全部由 runner 一個入口判斷
    assert 'python scripts/biggo_stage_runner.py' in biggo
    # coordinator 配置只可以經 Secrets；唔准寫死私人 repo 識別
    assert 'AIRCON_BIGGO_COORDINATOR_REPO: ${{ secrets.AIRCON_BIGGO_COORDINATOR_REPO }}' in biggo
    assert 'AIRCON_BIGGO_COORDINATOR_TOKEN: ${{ secrets.AIRCON_BIGGO_COORDINATOR_TOKEN }}' in biggo
    assert 'github.com/' not in biggo, 'workflow 唔可以有私人 repo URL'
    # workflow 層唔准直接 smoke／batch／force：所有網絡入口只可以經 coordinated runner
    # （只檢查實際命令列，註釋提及唔算 bypass）
    biggo_cmds = '\n'.join(line for line in biggo.splitlines()
                           if not line.strip().startswith('#'))
    assert 'fetch_biggo.py --smoke' not in biggo_cmds
    assert 'fetch_biggo.py --price-batch' not in biggo_cmds
    assert 'fetch_biggo.py --force-batch' not in biggo_cmds, 'force 唔可以繞過 coordinator'
    # force intent 只可以經 runner（env 轉發）
    assert 'AIRCON_BIGGO_FORCE_STAGE' in biggo
    # 硬失敗要阻斷，唔可以靜靜當成功
    assert '::error::BigGo 階段硬失敗' in biggo and 'exit "$rc"' in biggo
    # P0 status artifact ＋ guard（未確認價格阻斷）
    assert '--status-out' in biggo
    assert 'scripts/verify_biggo_stage_artifacts.py' in biggo


def test_daily_biggo_guard_and_alert_wired():
    """P0：guard 喺 push 前；alert 移到獨立只讀 workflow（daily 保持 success）。"""
    text = _text('daily-update.yml')
    assert '--status-out "$RUNNER_TEMP/biggo-stage-status.json"' in text
    assert 'verify_biggo_stage_artifacts.py' in text
    assert text.index('--status-out') < text.index('BigGo canonical 檔推送守門')
    assert text.index('BigGo canonical 檔推送守門') < text.index('數據驗證（防壞數據上線）')
    # daily 尾步唔可以再有 alert（否則 source run failure → Pages dispatch 被拒）
    assert '--alert-only' not in text
    assert 'biggo-alert.yml' in text


def test_biggo_alert_workflow_readonly_and_strict():
    """獨立 BigGo alert：workflow_run 只讀；嚴格來源過濾；缺 artifact fail-closed。"""
    text = _text('biggo-alert.yml')
    wf = _load('biggo-alert.yml')
    assert 'workflow_run' in wf[True] if True in wf else wf['on']
    assert wf['permissions'] == {'contents': 'read', 'actions': 'read'}
    assert list(wf['jobs']) == ['alert']
    job = wf['jobs']['alert']
    assert job.get('runs-on') == RUNNER_PIN
    assert 'conclusion' in str(job.get('if'))
    assert "'success'" in str(job.get('if'))
    assert "'failure'" in str(job.get('if'))
    assert 'schedule' in str(job.get('if')) and 'workflow_dispatch' in str(job.get('if'))
    assert 'head_branch' in str(job.get('if')) and 'master' in str(job.get('if'))
    assert 'head_repository' in str(job.get('if'))
    assert 'verify_biggo_alert_source.py' in text
    assert '--run-id' in text
    assert 'download-artifact' in text
    assert 'run-id: ${{ github.event.workflow_run.id }}' in text
    assert 'test -f' in text
    assert '--alert-only' in text
    assert 'persist-credentials: false' in text


def test_biggo_stage_runner_local_stage_first_and_no_auto_rerun():
    src = open(os.path.join(BASE, 'scripts', 'biggo_stage_runner.py'),
               encoding='utf-8').read()
    # 本地階段檢查（inactive → 零 coordinator mutation）必須喺 acquire 之前
    assert src.index("'skip-not-active'") < src.index('client.acquire(')
    # 缺 coordinator 配置 → 安全跳過、零 BigGo 呼叫（保留快照）
    assert src.index('skip-coordinator-not-configured') < src.index('fetch_mod.run_smoke(')
    # 動態候選：selector 要喺 intent／真實請求之前，且唔可以用 legacy 固定清單
    assert 'candidate_mod.select_candidate(' in src
    assert 'SMOKE_CANDIDATES' not in src
    assert src.index('candidate_mod.select_candidate(') \
        < src.index('mark_calls_may_have_started(')
    # completed idempotent；needs_review 禁止自動重跑
    assert "result == 'completed-idempotent'" in src
    assert "result == 'needs-review'" in src and 'rerun' in src
    # 只有成功先 publish；任何已呼叫但未確定 → needs_review
    assert 'publish-uncertain' in src
    # repair #2：真正 heartbeat（唔止 maybe_renew 函式存在）；finally 保證停止
    assert 'LeaseHeartbeat' in src and 'maybe_renew()' in src
    assert 'heartbeat.start()' in src and 'heartbeat.stop()' in src
    assert 'finally:' in src and 'should_abort=lambda: heartbeat.lost' in src
    # repair #1：force 亦要 acquire lease，冇 direct bypass
    assert 'run_force_batch' in src and 'AIRCON_BIGGO_FORCE_STAGE' in src
    assert src.index('client.acquire(cycle_id') < src.index('run_force_batch(')
    planner = open(os.path.join(BASE, 'scripts', 'biggo_coordinator.py'),
                   encoding='utf-8').read()
    assert 'LEASE_SECONDS = 45 * 60' in planner
    assert 'RENEW_INTERVAL_SECONDS = 5 * 60' in planner
    assert 'PROJECT_COOLDOWN_SECONDS = 48 * 3600' in planner
    assert "'project-48h'" in planner, '48h 要標示為項目 fallback，唔係 provider quota'
    assert 'delta-seconds' in planner and 'HTTP-date' in planner, \
        'Retry-After 兩種標準形式都要支援'


def test_daily_official_receipt_artifact():
    text = _text('daily-update.yml')
    assert text.count('AIRCON_OFFICIAL_RECEIPT') >= 2
    assert 'official-batch-receipt-${{ github.run_id }}' in text


def test_daily_candidate_verification_before_commit():
    text = _text('daily-update.yml')
    i_verify = text.index('scripts/verify_candidate.py')
    i_commit = text.index('提交並推送（精確 allowlist）')
    assert i_verify < i_commit, '封裝後要先驗證候選包先可以 commit'


# ---------------------------------------------------------------- postdeploy

def test_postdeploy_reusable_is_chained_to_successful_pages_deploy_securely():
    pages = _load('pages-deploy.yml')
    call = pages['jobs']['postdeploy']
    assert set(call['needs']) == {'build', 'deploy'}
    assert "needs.build.outputs.mode == 'production'" in call['if']
    assert "needs.deploy.result == 'success'" in call['if']
    assert call['uses'] in LOCAL_REUSABLE
    assert call['with']['ref'] == '${{ needs.build.outputs.commit }}'
    assert call['permissions'] == {'contents': 'read'}

    wf = _load('postdeploy-verify.yml')
    on = wf[True] if True in wf else wf['on']
    assert 'workflow_call' in on and 'workflow_dispatch' in on
    assert 'workflow_run' not in on
    assert wf['permissions'] == {'contents': 'read'}
    verify = wf['jobs']['verify']
    assert verify['if'] == "github.ref == 'refs/heads/master'"
    checkout = next(s for s in verify['steps'] if s.get('name') == '取出指定部署 commit')
    assert checkout['with'] == {
        'ref': '${{ inputs.ref || github.ref }}',
        'persist-credentials': False,
        'fetch-depth': 0,
    }
    runs = '\n'.join(s.get('run', '') for s in verify['steps'])
    assert 'git rev-parse "$INPUT_REF"^{commit}' in runs
    assert 'merge-base --is-ancestor HEAD origin/master' in runs
    assert 'postdeploy_check.py' in runs
    assert '--repro-from-commit' in runs
    assert '--no-pdf-repro' not in runs, '不可用 no-pdf-repro 繞過 PDF hash 重建'


# ---------------------------------------------------------------- release-archive

def test_release_archive_pipefail_and_release_gate():
    wf = _load('release-archive.yml')
    text = _text('release-archive.yml')
    assert text.count('set -euo pipefail') >= 3, 'tee／runner 步驟要明確 pipefail'
    assert '--release' in text, '歸檔要 release 等級（完整報告閘門）'
    join = '\n'.join(_run_blocks(wf))
    assert 'scripts/run_acceptance.py' in join, 'release 要用 machine acceptance runner'
    assert '--report "$RUNNER_TEMP/reports/acceptance.json"' in join
    assert '--log-dir "$RUNNER_TEMP/reports/logs"' in join
    assert 'postdeploy.json' in join, '歸檔報告缺 postdeploy.json'


def test_release_archive_gh_security():
    text = _text('release-archive.yml')
    assert 'GH_REPO' in text and '--repo "$GH_REPO"' in text
    assert 'not found|HTTP 404' in text, 'gh 錯誤要區分 not found 同網絡／權限錯誤'
    assert '禁止 clobber' in text
    assert "object_sha\" != \"$EXPECTED_COMMIT" in text or 'object_sha' in text
    assert 'persist-credentials: false' in text
    assert "github.ref == 'refs/heads/master'" in text


def test_release_archive_publish_has_no_untrusted_checkout():
    wf = _load('release-archive.yml')
    publish = wf['jobs']['publish']
    uses = _all_uses(publish)
    assert not any('checkout' in u for u in uses), 'publish job 唔應該 checkout 代碼'
    assert publish['permissions'] == {'contents': 'write'}


def test_release_archive_postdeploy_before_archive():
    wf = _load('release-archive.yml')
    steps = wf['jobs']['build']['steps']
    names = [s.get('name', '') for s in steps]
    i_post = next(i for i, n in enumerate(names) if '部署後核對' in n)
    i_arch = next(i for i, n in enumerate(names) if '建立不可變歸檔' in n)
    assert i_post < i_arch
    post_run = steps[i_post]['run']
    assert 'postdeploy_check.py' in post_run
    assert '--payload-dir .' in post_run
    assert 'reports/postdeploy.json' in post_run


def test_daily_workflow_actions_pinned():
    wf = _load('daily-update.yml')
    uses = _all_uses(wf)
    assert all(re.match(r'^[^@\s]+@[0-9a-f]{40}$', u) for u in uses), uses


def test_daily_raw_sink_env_wiring_secret_only_and_fail_closed():
    """D7-A：daily fetch step 必須接入 remote adapter env，私人 repo 識別只准 Secrets。

    未接入 remote env 時，即使平台設好 Secret，daily 都只會用 local／未配置；
    require 模式缺配置係 fail-closed（由 fetch_emsd.py 阻斷）。呢個測試防止接線
    再被移除、改走 `vars.*`（可能公開）或改成明文值。
    """
    wf = _load('daily-update.yml')
    fetch_step = next(s for s in wf['jobs']['update']['steps']
                      if s.get('name') == '抓取 EMSD + 新機偵測')
    env = fetch_step['env']
    for name in ('AIRCON_EMSD_REQUIRE_RAW_SINK',
                 'AIRCON_EMSD_RAW_REMOTE_REPO', 'AIRCON_EMSD_RAW_REMOTE_TOKEN',
                 'AIRCON_EMSD_RAW_REMOTE_TAG', 'AIRCON_EMSD_RAW_RETENTION_DAYS',
                 'AIRCON_EMSD_RAW_SINK_DIR'):
        ref = '${{ secrets.' + name + ' }}'
        assert env.get(name) == ref, f'{name} 必須由 Secrets 提供：{env.get(name)!r}'
    assert 'python fetch_emsd.py' in fetch_step['run']
    assert 'scripts/stage_run_evidence.py' in fetch_step['run']
    text = _text('daily-update.yml')
    assert '${{ vars.' not in text, 'raw sink／require 唔可以用 repo Variables（可能公開）'
    for name in ('AIRCON_EMSD_REQUIRE_RAW_SINK', 'AIRCON_EMSD_RAW_REMOTE_REPO',
                 'AIRCON_EMSD_RAW_REMOTE_TOKEN', 'AIRCON_EMSD_RAW_SINK_DIR'):
        values = re.findall(rf'{name}:\s*(\S.*)$', text, re.M)
        assert values, f'缺 {name} 接線'
        ref = '${{ secrets.' + name + ' }}'
        assert all(v.strip() == ref for v in values), f'{name} 有非 Secrets 值：{values}'


# ---------------------------------------------------------------- 失敗證據 upload（2026-09-29 repair）

def _update_steps():
    return _load('daily-update.yml')['jobs']['update']['steps']


def test_daily_failure_evidence_uploads_are_always_pinned_and_allowlisted():
    uploads = [s for s in _update_steps()
               if isinstance(s.get('uses'), str)
               and s['uses'].startswith('actions/upload-artifact@')]
    emsd = [s for s in uploads
            if str(s.get('with', {}).get('name', '')).startswith('emsd-evidence-')]
    official = [s for s in uploads
                if str(s.get('with', {}).get('name', '')).startswith('official-batch-receipt-')]
    assert len(emsd) == 1, 'EMSD receipt／diff 失敗證據要有一個 upload step'
    assert len(official) == 1, 'official machine receipt 要有一個 upload step'
    for step in emsd + official:
        assert str(step.get('if', '')).startswith('always()'), '失敗證據必須 always() 上載'
        assert step['uses'] in PINNED, 'upload action 必須已核實完整 SHA pin'
    emsd_paths = {line.strip() for line in str(emsd[0]['with']['path']).splitlines()
                  if line.strip()}
    assert emsd_paths == {'${{ runner.temp }}/emsd-evidence/'}, \
        'EMSD artifact 只可以上載本 run staging dir（唔可以直接上載 tracked receipt）'
    official_paths = {line.strip() for line in str(official[0]['with']['path']).splitlines()
                      if line.strip()}
    assert official_paths == {'${{ runner.temp }}/official-evidence/'}, \
        'official artifact 只可以上載本 run staging dir（唔可以直接上載 tracked status）'
    for path in emsd_paths | official_paths:
        assert 'secrets.' not in path, 'artifact path 唔可以引用 secrets 上下文'
        assert 'AIRCON_' not in path, 'artifact path 唔可以暴露 private env 值'
        assert not path.startswith('/'), 'artifact path 唔可以係任意絕對路徑'
        assert '..' not in path


def test_daily_failure_evidence_uses_freshness_staging_helper_only():
    """舊 checkout receipt／status 唔可以經 always() 上載冒充本 run 證據。"""
    steps = _update_steps()
    text = _text('daily-update.yml')
    assert 'python scripts/stage_run_evidence.py' in text, '必須用 staging helper'
    assert 'run-start.utc' in text, '必須有 run-start lower bound'
    assert '--write-baseline' in text, '必須喺 source step 前捕捉 baseline hash／absence'
    assert '--baseline "$RUNNER_TEMP/evidence-baseline' in text or \
        '--baseline' in text, 'staging 必須用 baseline 做 provenance'
    assert '--skew-seconds' not in text, '唔可以再用 skew 容忍 pre-run timestamp'
    emsd_step = [s for s in steps if s.get('name') == '抓取 EMSD + 新機偵測']
    assert len(emsd_step) == 1
    run = str(emsd_step[0].get('run', ''))
    write_pos = run.find('--write-baseline')
    fetch_pos = run.find('python fetch_emsd.py')
    baseline_pos = run.find('--baseline "$RUNNER_TEMP/evidence-baseline/emsd.json"')
    assert write_pos != -1 and fetch_pos != -1 and baseline_pos != -1
    assert write_pos < fetch_pos, 'baseline 一定要喺 fetch_emsd 之前寫'
    assert fetch_pos < baseline_pos, 'staging 一定要喺 fetch 之後行'
    assert '--source-rc "$rc"' in run
    assert 'emsd_receipt.json emsd_raw_receipt.json' in run
    official_baseline = [s for s in steps if s.get('name') == '官網核實 pre-step baseline']
    assert len(official_baseline) == 1, 'official 都要 pre-step baseline'
    brun = str(official_baseline[0].get('run', ''))
    assert '--write-baseline' in brun
    assert 'official_batch_status.json' in brun
    official_stage = [s for s in steps
                      if s.get('name') == '準備官網核實 staging（always；只 stage 本 run 檔）']
    assert len(official_stage) == 1, 'official receipt／status 要有 freshness staging step'
    assert str(official_stage[0].get('if', '')).startswith('always()')
    orun = str(official_stage[0].get('run', ''))
    assert 'stage_run_evidence.py' in orun
    assert '--baseline "$RUNNER_TEMP/evidence-baseline/official.json"' in orun
    assert 'aircon-official-receipt.json' in orun and 'official_batch_status.json' in orun
    # baseline 檔唔可以喺任何 upload path 內（唔入 artifact）
    uploads = [s for s in steps if isinstance(s.get('uses'), str)
               and s['uses'].startswith('actions/upload-artifact@')]
    for step in uploads:
        path = str(step.get('with', {}).get('path', ''))
        assert 'evidence-baseline' not in path, 'baseline 檔唔可以上載'


def test_daily_emsd_diff_report_env_is_runner_temp_only():
    emsd_step = [s for s in _update_steps() if s.get('name') == '抓取 EMSD + 新機偵測']
    assert len(emsd_step) == 1
    env = emsd_step[0]['env']
    assert env['AIRCON_EMSD_DIFF_REPORT'] == \
        '${{ runner.temp }}/emsd-evidence/aircon-emsd-diff.json'
    # 私人 raw sink 只可以經 secrets 傳入；唔可以寫死路徑／repo 識別
    for key, value in env.items():
        if key.startswith('AIRCON_EMSD_RAW_REMOTE') or key == 'AIRCON_EMSD_RAW_SINK_DIR':
            assert str(value).startswith('${{ secrets.'), f'{key} 只可以經 Secrets 配置'


# ---------------------------------------------------------------- verified snapshot rebuild

def _eval_if(cond, *, event='schedule', inputs=None, stage='',
             ref='refs/heads/master', head_repo='same'):
    """極簡 GitHub `if` 求值器：只覆蓋本 workflow 用到嘅 token；用來驗證語義，
    唔係 pretend 完整 GitHub 表達式引擎。"""
    inputs = inputs or {}
    expr = str(cond).strip()
    expr = expr.replace('always()', 'True')
    expr = expr.replace("github.event_name == 'workflow_dispatch'",
                        str(event == 'workflow_dispatch'))
    expr = expr.replace("github.event_name == 'schedule'",
                        str(event == 'schedule'))
    expr = expr.replace("github.event_name == 'pull_request'",
                        str(event == 'pull_request'))
    expr = expr.replace("github.ref == 'refs/heads/master'",
                        str(ref == 'refs/heads/master'))
    expr = expr.replace("github.ref != 'refs/heads/master'",
                        str(ref != 'refs/heads/master'))
    expr = expr.replace('github.event.pull_request.head.repo.full_name == github.repository',
                        str(head_repo == 'same'))
    for flag in ('true', 'false'):
        expr = expr.replace(
            f"github.event.inputs.rebuild_verified_snapshot == '{flag}'",
            str(inputs.get('rebuild_verified_snapshot') == flag))
        expr = expr.replace(
            f"github.event.inputs.rebuild_verified_snapshot != '{flag}'",
            str(inputs.get('rebuild_verified_snapshot') != flag))
        expr = expr.replace(
            f"github.event.inputs.repair_release == '{flag}'",
            str(inputs.get('repair_release') == flag))
        expr = expr.replace(
            f"github.event.inputs.repair_release != '{flag}'",
            str(inputs.get('repair_release') != flag))
    expr = expr.replace("steps.stage.outputs.stage == '1'", str(stage == '1'))
    expr = expr.replace("steps.stage.outputs.stage == '2'", str(stage == '2'))
    expr = expr.replace('&&', ' and ').replace('||', ' or ')
    return bool(eval(expr, {'__builtins__': {}}, {}))  # noqa: S307 - 只求值本檔測試字串


def _daily_update_steps():
    wf = _load('daily-update.yml')
    return {s.get('name'): s for s in wf['jobs']['update']['steps'] if isinstance(s, dict)}


def test_daily_rebuild_verified_snapshot_mode_contract():
    wf = _load('daily-update.yml')
    on = wf[True] if True in wf else wf['on']
    inputs = on['workflow_dispatch']['inputs']
    assert inputs['rebuild_verified_snapshot']['type'] == 'boolean'
    assert inputs['rebuild_verified_snapshot']['default'] is False
    assert inputs['force_price_batch']['default'] == 'false'
    steps = _daily_update_steps()
    # Boolean input 喺 github.event.inputs 仍然係 string form；條件式比較保持不变。
    assert "github.event.inputs.rebuild_verified_snapshot == 'true'" in str(
        steps['REBUILD 前置檢查（contradictory force）']['if'])

    emsd = steps['抓取 EMSD + 新機偵測']
    official_names = ('官網核實第一批（新機後第 1 日）',
                      '官網核實第二批（新機後第 2 日）',
                      '投影官網 pending status（D1-B；queue coverage 不足時 UI 顯示待核）',
                      '準備官網核實 staging（always；只 stage 本 run 檔）',
                      '上載官網核實 machine receipt（審計；queue 未必已推進）')
    # schedule（無 input）：所有 acquisition／enrichment step 照跑
    assert _eval_if(emsd['if'], event='schedule') is True
    assert _eval_if(steps[official_names[0]]['if'], event='schedule', stage='1') is True
    # rebuild dispatch：完全唔跑 outbound acquisition／enrichment
    rebuild = {'rebuild_verified_snapshot': 'true', 'force_price_batch': 'false'}
    assert _eval_if(emsd['if'], event='workflow_dispatch', inputs=rebuild) is False
    for name in official_names:
        assert _eval_if(steps[name]['if'], event='workflow_dispatch', inputs=rebuild,
                        stage='1') is False, name
    assert 'REBUILD 前置檢查（contradictory force）' in steps
    assert _eval_if(steps['REBUILD 前置檢查（contradictory force）']['if'],
                    event='workflow_dispatch', inputs=rebuild) is True
    assert _eval_if(steps['REBUILD 快照預檢（offline；零 provider）']['if'],
                    event='workflow_dispatch', inputs=rebuild) is True
    assert _eval_if(steps['REBUILD 快照預檢（offline；零 provider）']['if'],
                    event='schedule') is False
    assert _eval_if(steps['REBUILD 來源保留守門（offline）']['if'],
                    event='workflow_dispatch', inputs=rebuild) is True
    # guard 必須喺 commit/push 之前
    names = list(steps)
    assert names.index('REBUILD 來源保留守門（offline）') \
        < names.index('提交並推送（精確 allowlist）')
    # BigGo runner 兩個模式都保留；rebuild 加 TEST_MODE defense
    biggo = steps['價錢快照分批更新（BigGo API · coordinator lease；force 亦要 lease）']
    assert 'AIRCON_BIGGO_TEST_MODE' in biggo['env']
    mode_expr = biggo['env']['AIRCON_BIGGO_TEST_MODE']
    assert "github.event.inputs.rebuild_verified_snapshot == 'true'" in mode_expr
    assert "'1'" in mode_expr
    # preflight／guard 引用實際 verifier script
    text = _text('daily-update.yml')
    assert 'scripts/verify_snapshot_rebuild.py preflight' in text
    assert 'scripts/verify_snapshot_rebuild.py guard' in text
    # update job 仍只限 schedule／master dispatch
    job_if = wf['jobs']['update']['if']
    assert _eval_if(job_if, event='schedule') is True
    assert _eval_if(job_if, event='workflow_dispatch') is True
    assert _eval_if(job_if, event='pull_request') is False


def test_daily_update_checkout_full_history_and_no_branch_mutation():
    wf = _load('daily-update.yml')
    steps = _update_steps()
    checkouts = [s for s in steps
                 if str(s.get('uses', '')).startswith('actions/checkout@')]
    assert len(checkouts) == 1, 'update job 應該只有一次 checkout'
    checkout_with = checkouts[0].get('with', {})
    # REBUILD preflight 要驗 metadata.commit 係本地完整物件同祖先；預設 shallow
    # （fetch-depth 1）會令舊部署 commit 根本唔存在 → fresh Actions checkout 直接 fail。
    assert checkout_with.get('fetch-depth') == 0
    # push 需要憑證；但唔 set ref，沿用 exact trigger commit，唔會移動 HEAD。
    assert checkout_with.get('persist-credentials') is True
    assert 'ref' not in checkout_with
    # 冇任何 step 可以用 git 命令改 worktree／source branch。
    forbidden = re.compile(
        r'\bgit\s+(checkout|reset|rebase|pull|switch|branch|clean|stash|restore)\b')
    for step in steps:
        run = step.get('run')
        if isinstance(run, str):
            assert not forbidden.search(run), \
                f"{step.get('name')} 有改動 source branch 嘅 git 命令"
    pushes = [s.get('name') for s in steps
              if isinstance(s.get('run'), str) and 'git push' in s['run']]
    assert pushes in ([], ['提交並推送（精確 allowlist）'])


def test_daily_rebuild_preflight_uses_exact_head_and_runner_temp_baseline():
    steps = _daily_update_steps()
    pre = steps['REBUILD 快照預檢（offline；零 provider）']
    run = pre['run']
    assert 'scripts/verify_snapshot_rebuild.py preflight' in run
    assert '--expected-head "$GITHUB_SHA"' in run
    assert '--force-price-batch "${{ github.event.inputs.force_price_batch }}"' in run
    assert '--baseline-out "$RUNNER_TEMP/rebuild-snapshot-baseline.json"' in run
    assert '--report "$RUNNER_TEMP/rebuild-preflight.json"' in run
    guard = steps['REBUILD 來源保留守門（offline）']['run']
    assert 'scripts/verify_snapshot_rebuild.py guard' in guard
    assert '--baseline "$RUNNER_TEMP/rebuild-snapshot-baseline.json"' in guard
    assert '--report "$RUNNER_TEMP/rebuild-guard.json"' in guard


def test_daily_rebuild_only_master_dispatch_and_pr_job_never_runs_verifier():
    wf = _load('daily-update.yml')
    # update job（唯一會執行 rebuild 嘅 job）只限 schedule／master dispatch。
    job_if = wf['jobs']['update']['if']
    assert _eval_if(job_if, event='pull_request') is False
    assert _eval_if(job_if, event='workflow_dispatch',
                    ref='refs/heads/feature') is False
    assert _eval_if(job_if, event='workflow_dispatch',
                    ref='refs/heads/master') is True
    pr_runs = [s.get('run', '') for s in wf['jobs']['pull-request-gates']['steps']
               if isinstance(s.get('run'), str)]
    assert not any('verify_snapshot_rebuild' in r for r in pr_runs)
    update_runs = [s.get('run', '') for s in wf['jobs']['update']['steps']
                   if isinstance(s.get('run'), str)]
    assert any('verify_snapshot_rebuild.py preflight' in r for r in update_runs)
    assert any('verify_snapshot_rebuild.py guard' in r for r in update_runs)


def test_daily_rebuild_biggo_runner_real_inactive_path_no_force_or_smoke():
    steps = _daily_update_steps()
    biggo = steps['價錢快照分批更新（BigGo API · coordinator lease；force 亦要 lease）']
    # Both rebuild and repair release are zero-provider paths.  Normal
    # schedule/missing/false inputs still use the coordinated runner.
    assert _eval_if(biggo['if'], event='schedule') is True
    assert _eval_if(biggo['if'], event='workflow_dispatch') is True
    assert _eval_if(biggo['if'], event='workflow_dispatch',
                    inputs={'repair_release': 'false',
                            'rebuild_verified_snapshot': 'false'}) is True
    assert _eval_if(biggo['if'], event='workflow_dispatch',
                    inputs={'repair_release': 'true'}) is False
    assert _eval_if(biggo['if'], event='workflow_dispatch',
                    inputs={'rebuild_verified_snapshot': 'true'}) is False
    assert _eval_if(biggo['if'], event='workflow_dispatch',
                    inputs={'repair_release': 'true',
                            'rebuild_verified_snapshot': 'true'}) is False
    run = biggo['run']
    assert 'scripts/biggo_stage_runner.py' in run
    assert '--status-out' in run
    assert '--force' not in run
    assert '--smoke' not in run
    # force intent 只可以經 env 交畀 runner；rebuild 矛盾喺 provider 前已 fail-closed。
    assert biggo['env']['AIRCON_BIGGO_FORCE_STAGE'] == \
        '${{ github.event.inputs.force_price_batch }}'


# ---------------------------------------------------------------- biggo-diagnostic

def _diagnostic_steps():
    wf = _load('biggo-diagnostic.yml')
    steps = {s.get('name'): s for s in wf['jobs']['diagnostic']['steps']
             if isinstance(s, dict)}
    return wf, steps


def test_biggo_diagnostic_manual_master_only_no_schedule_or_publish():
    wf, steps = _diagnostic_steps()
    on = wf[True] if True in wf else wf['on']
    assert list(on) == ['workflow_dispatch'], '只可以人手 workflow_dispatch'
    inputs = on['workflow_dispatch']['inputs']
    assert inputs['execute_provider']['type'] == 'boolean'
    assert inputs['execute_provider']['default'] is False
    assert wf['jobs']['diagnostic']['if'] == "github.ref == 'refs/heads/master'"
    assert wf['permissions'] == {'contents': 'read'}
    assert wf['jobs']['diagnostic']['permissions'] == {'contents': 'read'}
    assert wf['concurrency'] == {'group': 'daily-production', 'cancel-in-progress': False}
    text = _text('biggo-diagnostic.yml')
    dumped = yaml.safe_dump(wf, allow_unicode=True)
    assert 'cron' not in text and 'schedule' not in dumped, '唔可以有自動排程'
    assert 'git push' not in text
    assert 'deploy-pages' not in text and 'upload-pages' not in text
    assert 'environment:' not in text and 'contents: write' not in text
    for step in steps.values():
        uses = step.get('uses')
        if isinstance(uses, str):
            assert uses in PINNED or uses in LOCAL_REUSABLE, uses


def test_biggo_diagnostic_preview_has_no_secrets_and_execute_env_only_secrets():
    _wf, steps = _diagnostic_steps()
    preview = steps['本地 preview（零 coordinator／零 provider）']
    assert 'secrets.' not in str(preview)
    assert 'env' not in preview, 'preview 唔需要任何 secrets'
    assert '--execute' not in str(preview.get('run', ''))
    execute = steps['Bounded live probe（1 token + 1 search；只在 execute_provider=true）']
    assert 'inputs.execute_provider' in str(execute['if'])
    env = execute['env']
    for name in ('BIGGO_CLIENT_ID', 'BIGGO_CLIENT_SECRET',
                 'AIRCON_BIGGO_COORDINATOR_REPO', 'AIRCON_BIGGO_COORDINATOR_TOKEN',
                 'AIRCON_BIGGO_COORDINATOR_BRANCH',
                 'AIRCON_BIGGO_COORDINATOR_STATE_PATH',
                 'AIRCON_BIGGO_COORDINATOR_SNAPSHOT_DIR',
                 'AIRCON_BIGGO_PROVIDER_QUOTA_LIMIT',
                 'AIRCON_BIGGO_PROVIDER_WINDOW_END'):
        assert env.get(name) == '${{ secrets.' + name + ' }}', name
    run = execute['run']
    assert '--execute' in run
    assert '${{' not in run, 'run 命令唔可以 shell-interpolate 任何 inputs／secrets 表達式'
    assert 'github.event.inputs' not in run


def test_biggo_diagnostic_pinned_actions_runner_and_sanitized_summary():
    text = _text('biggo-diagnostic.yml')
    assert RUNNER_PIN in text
    assert 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1' in text
    assert 'actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97' in text
    _wf, steps = _diagnostic_steps()
    summary = steps['寫入 sanitized summary（always）']
    assert str(summary['if']).startswith('always()')
    run = summary['run']
    assert 'biggo-diagnostic-preview.md' in run
    assert 'biggo-diagnostic-execute.md' in run
    assert 'biggo-diagnostic-coordinator-check.md' in run
    assert 'cat' in run
    assert 'python scripts/biggo_smoke_diagnostic.py' in text
    # 現有 daily workflow 完全不變（唔可以加入 diagnostic 或改其 trigger）。
    daily = _text('daily-update.yml')
    assert 'biggo-diagnostic' not in daily
    assert 'biggo_smoke_diagnostic' not in daily


def test_biggo_diagnostic_check_coordinator_input_reject_and_readonly_step():
    wf, steps = _diagnostic_steps()
    on = wf[True] if True in wf else wf['on']
    inputs = on['workflow_dispatch']['inputs']
    assert inputs['check_coordinator']['type'] == 'boolean'
    assert inputs['check_coordinator']['default'] is False
    reject = steps['拒絕矛盾 inputs（preview／check／execute／test grant）']
    reject_if = str(reject['if'])
    assert 'inputs.check_coordinator' in reject_if
    assert 'inputs.execute_provider' in reject_if
    check = steps['Read-only coordinator check（恰好 1 次 GET；只在 check_coordinator=true）']
    assert 'inputs.check_coordinator' in str(check['if'])
    env = check['env']
    assert set(env) == {'AIRCON_BIGGO_COORDINATOR_REPO',
                        'AIRCON_BIGGO_COORDINATOR_TOKEN',
                        'AIRCON_BIGGO_COORDINATOR_BRANCH',
                        'AIRCON_BIGGO_COORDINATOR_STATE_PATH'}
    for name in ('BIGGO_CLIENT_ID', 'BIGGO_CLIENT_SECRET'):
        assert name not in env, 'check 模式唔可以注入 provider 憑證'
    for name, value in env.items():
        assert value == '${{ secrets.' + name + ' }}', name
    run = check['run']
    assert '--check-coordinator' in run
    assert '${{' not in run, 'run 命令唔可以 shell-interpolate 任何 inputs／secrets 表達式'
    # Preview 仍然零 secrets；execute 仍然只靠 execute_provider gate。
    preview = steps['本地 preview（零 coordinator／零 provider）']
    assert 'env' not in preview and 'secrets.' not in str(preview)
    execute = steps['Bounded live probe（1 token + 1 search；只在 execute_provider=true）']
    assert 'inputs.execute_provider' in str(execute['if'])


def test_diagnostic_test_grant_is_manual_and_fixed_id_only():
    text = _text('biggo-diagnostic.yml')
    on = yaml.safe_load(text).get(True) or yaml.safe_load(text)['on']
    inputs = on['workflow_dispatch']['inputs']
    assert inputs['execute_test_grant']['type'] == 'boolean'
    assert inputs['grant_id']['default'] == ''
    assert 'python scripts/biggo_test_probe.py' in text
    assert '--grant-id "${{ inputs.grant_id }}"' not in text
    assert '--grant-id "$GRANT_ID"' in text
    assert 'GRANT_ID: ${{ inputs.grant_id }}' in text
    assert 'AIRCON_BIGGO_TEST_GRANT_PATH' not in text
    assert 'grants/' not in text
    step = next(s for s in yaml.safe_load(text)['jobs']['diagnostic']['steps']
                if s.get('name', '').startswith('Authorized test-grant'))
    assert step['if'] == '${{ inputs.execute_test_grant }}'
    assert 'biggo_test_probe.py' in step['run']
    assert 'AIRCON_BIGGO_PROVIDER_QUOTA_LIMIT' in step['env']
    assert 'AIRCON_BIGGO_PROVIDER_WINDOW_END' in step['env']


def test_daily_repair_and_rebuild_both_true_rejected_before_checkout():
    steps = _daily_update_steps()
    name = 'REBUILD 互斥模式檢查（repair + rebuild）'
    assert name in steps
    names = list(steps)
    assert names.index(name) < names.index('取出代碼')
    step = steps[name]
    assert _eval_if(step['if'], event='workflow_dispatch',
                    inputs={'repair_release': 'true',
                            'rebuild_verified_snapshot': 'true'}) is True
    assert _eval_if(step['if'], event='workflow_dispatch',
                    inputs={'repair_release': 'true',
                            'rebuild_verified_snapshot': 'false'}) is False
    assert _eval_if(step['if'], event='workflow_dispatch',
                    inputs={'repair_release': 'false',
                            'rebuild_verified_snapshot': 'true'}) is False


def test_daily_sync_report_artifact_and_provider_skip_artifact_are_wired():
    text = _text('daily-update.yml')
    assert 'name: biggo-completed-sync-${{ github.run_id }}' in text
    assert 'scripts/augment_sync_report.py' in text
    assert 'scripts/render_sync_summary.py' in text
    assert 'name: 建立 provider-skip status' in text
    assert 'scripts/make_biggo_skip_status.py' in text
    assert '--expected-run-id "${{ github.event.workflow_run.id }}"' in _text('biggo-alert.yml')
    assert '--expected-head "${{ github.event.workflow_run.head_sha }}"' in _text('biggo-alert.yml')


def test_freshness_monitor_uploads_bound_safe_report_and_summary():
    text = _text('freshness-monitor.yml')
    assert 'name: freshness-monitor-${{ github.run_id }}' in text
    assert 'scripts/render_monitor_summary.py' in text
    assert 'if-no-files-found: error' in text
