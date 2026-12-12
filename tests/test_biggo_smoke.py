# -*- coding: utf-8 -*-
"""BigGo smoke 結構化事實與有界連線回歸（無外網；全部 mock）

- `SMOKE_CANDIDATES` 只保留作 legacy／兼容用途；每日路徑由
  `scripts/biggo_stage_runner.py` 注入 `biggo_candidate.select_candidate()` 動態候選
- smoke 有界：最多一個 token ＋一個 product-search request、單次 attempt、timeout=8s、
  唔等 60/90s 冷卻、錯誤後唔 sleep
- 合法空 list／合法回應無匹配價 = API 健康（ok=True, priceAvailable=False），唔等於
  「所有型號無價」，亦唔會自己推進批次
- auth／rate-limit／transport／invalid-response = ok=False（有分類 reason）
- malformed JSON／payload、矛盾 flags 唔可以冒充 clean no-price
- 批次／正常查詢路徑：每個 model 最多 2 次 attempt；403／429 唔即刻 retry
- 例外唔可以洩漏 secret
- 安全門禁不變：結構化結果 ok=False → runner needs-review／abort，唔會 blind retry
"""
import json
import os
import sys
import urllib.error

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import fetch_biggo  # noqa: E402
from crawl_utils import canonical_model_key, load_brand_lookup, norm_model  # noqa: E402
from fetch_biggo import SMOKE_CANDIDATES, run_smoke  # noqa: E402

SMOKE_KWARGS = {
    'max_attempts': 1,
    'timeout': fetch_biggo.SMOKE_TIMEOUT,
    'use_cooldown': False,
    'use_pace': False,
    'sleep_on_error': False,
}


def _key(model, brand_of):
    return canonical_model_key(brand_of.get(norm_model(model)) or 'UNKNOWN', model)


def _fake_search(calls):
    """記錄呼叫嘅 `_api_search` fake；回傳固定 (data, reachable)。"""

    def search(model, jitter=(0.2, 0.6), **kwargs):
        calls.append((model, kwargs))
        return {'list': []}, True

    return search


def test_smoke_candidates_have_local_evidence_and_cross_brand():
    assert 2 <= len(SMOKE_CANDIDATES) <= 4, 'smoke 候選數量要 2–4 個（避免無謂 API 用量）'
    assert all(isinstance(c, dict) and c.get('model') and c.get('reason') for c in SMOKE_CANDIDATES)
    brands = {c.get('brand', '').split()[0] for c in SMOKE_CANDIDATES}
    assert len(brands) >= 2, f'smoke 候選要跨至少兩個品牌：{brands}'

    with open(os.path.join(BASE, 'biggo_prices.json'), encoding='utf-8') as f:
        prices = json.load(f)
    with open(os.path.join(BASE, 'model_blacklist.json'), encoding='utf-8') as f:
        black = json.load(f)['models']
    protected = fetch_biggo.protected_models()
    brand_of = load_brand_lookup()
    for c in SMOKE_CANDIDATES:
        model = c['model']
        snap = prices.get(model)
        assert isinstance(snap, dict) and str(snap.get('price', '')).startswith('$'), (
            f'{model} 本地快照冇可靠報價，唔應該做 smoke 候選')
        key = _key(model, brand_of)
        assert key in protected, f'{model}（{key}）唔係受保護型號'
        assert key not in black, f'{model}（{key}）已入停售黑名單'


def test_extract_price_filters_non_hk_and_picks_range():
    data = {'list': [
        {'title': '全新 RA-10RF 窗口式冷氣機', 'price': 2500, 'nindex': 'hk_shop'},
        {'title': '全新 RA-10RF 窗口式冷氣機', 'price': 3000, 'nindex': 'hk_shop2'},
        {'title': '全新 RA-10RF 冷氣機', 'price': 100, 'nindex': 'us_bid_aliexpress'},
        {'title': '全新 RA-10RF 遙控器', 'price': 50, 'nindex': 'hk_shop3'},
    ]}
    r = fetch_biggo._extract_price(data, 'RA-10RF')
    assert r and r['price'] == '$2,500-3,000' and r['merchants'] == 2
    assert fetch_biggo._extract_price({'list': []}, 'RA-10RF') is None


def test_smoke_timeout_design_is_bounded():
    assert fetch_biggo.SMOKE_TIMEOUT == 8, 'smoke 每網絡階段 timeout 應為約 8 秒'
    assert SMOKE_KWARGS == {
        'max_attempts': 1,
        'timeout': 8,
        'use_cooldown': False,
        'use_pace': False,
        'sleep_on_error': False,
    }


def test_smoke_probe_passes_single_bounded_attempt_params(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch_biggo, '_api_search', _fake_search(calls))
    monkeypatch.setattr(fetch_biggo, '_extract_price',
                        lambda data, model: {'price': '$2,500', 'merchants': 1})
    res = run_smoke()
    assert res['ok'] is True and res['reason'] == 'priced' and res['priceAvailable'] is True
    assert calls == [(SMOKE_CANDIDATES[0]['model'], SMOKE_KWARGS)], (
        'smoke 必須用單次 attempt／8 秒 timeout／無冷卻無限速參數，且首個有價即停')


def test_smoke_first_candidate_success_uses_one_call(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch_biggo, '_api_search', _fake_search(calls))
    monkeypatch.setattr(fetch_biggo, '_extract_price',
                        lambda data, model: {'price': '$2,500', 'merchants': 1})
    res = run_smoke()
    assert res['ok'] is True and res['reason'] == 'priced'
    assert len(calls) == 1, '首個成功後唔應該再探測其餘候選'
    assert calls[0][0] == SMOKE_CANDIDATES[0]['model']


def test_smoke_no_price_single_request_is_healthy_not_failure(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(fetch_biggo, '_api_search', _fake_search(calls))
    monkeypatch.setattr(fetch_biggo, '_extract_price', lambda data, model: None)
    res = run_smoke()
    assert res['ok'] is True and res['reason'] == 'no-price'
    assert res['reachable'] is True and res['responseValid'] is True
    assert res['priceAvailable'] is False
    assert len(calls) == 1, 'approved C：最多一個 product-search request'
    assert calls[0][0] == SMOKE_CANDIDATES[0]['model']
    out = capsys.readouterr().out
    assert 'no-price' in out or '無匹配報價' in out
    assert 'unreachable' not in out, 'API 正常時唔應該報 unreachable'


def test_smoke_unreachable_stops_without_trying_other_candidates(monkeypatch, capsys):
    calls = []

    def fake_search(model, jitter=(0.2, 0.6), **kwargs):
        calls.append((model, kwargs))
        return None, False

    monkeypatch.setattr(fetch_biggo, '_api_search', fake_search)
    res = run_smoke()
    assert res['ok'] is False and res['reason'] == 'transport'
    assert res['reachable'] is False and res['responseValid'] is False
    assert len(calls) == 1, '第一個 unreachable 要立即結束，唔可以試其餘候選'
    assert calls[0] == (SMOKE_CANDIDATES[0]['model'], SMOKE_KWARGS)
    out = capsys.readouterr().out
    assert 'unreachable' in out and 'r24 分類：transport' in out


def test_smoke_exception_stops_without_trying_other_candidates(monkeypatch, capsys):
    calls = []

    def boom(model, jitter=(0.2, 0.6), **kwargs):
        calls.append((model, kwargs))
        raise RuntimeError('boom')

    monkeypatch.setattr(fetch_biggo, '_api_search', boom)
    res = run_smoke()
    assert res['ok'] is False and res['reason'] == 'transport'
    assert len(calls) == 1, '例外要立即結束，唔可以試其餘候選'
    out = capsys.readouterr().out
    assert 'RuntimeError' in out


def test_smoke_exception_does_not_leak_secret(monkeypatch, capsys):
    secret = 'SUPERSECRET-XYZ-123'
    monkeypatch.setenv('BIGGO_CLIENT_SECRET', secret)

    def boom(model, jitter=(0.2, 0.6), **kwargs):
        raise RuntimeError(f'boom authorization Basic {secret}')

    monkeypatch.setattr(fetch_biggo, '_api_search', boom)
    res = run_smoke()
    assert res['ok'] is False
    captured = capsys.readouterr()
    assert secret not in (captured.out + captured.err), '例外內容唔可以連 secret 一齊輸出'


def test_smoke_accepts_explicit_candidate_list(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch_biggo, '_api_search', _fake_search(calls))
    monkeypatch.setattr(fetch_biggo, '_extract_price', lambda data, model: None)
    res = run_smoke(['AAA-1', {'model': 'BBB-2', 'brand': 'X', 'reason': 'test'}])
    assert res['ok'] is True and res['reason'] == 'no-price'
    assert [m for m, _ in calls] == ['AAA-1'], 'single-request cap：只探測第一個候選'


# ---------------------------------------------------------------- 結構化 taxonomy


def test_smoke_probe_categories(monkeypatch):
    cases = [('auth', None, False), ('rate-limit', None, False),
             ('invalid-response', {'nope': 1}, True), ('transport', None, False)]
    for reason, data, reachable in cases:
        def fake(model, **kw):
            fetch_biggo.LAST_SEARCH_REASON = reason
            return data, reachable
        monkeypatch.setattr(fetch_biggo, '_api_search', fake)
        status, result = fetch_biggo._smoke_probe('M1')
        assert status == reason, (reason, status)
    monkeypatch.setattr(fetch_biggo, '_api_search', lambda m, **k: ({'list': []}, True))
    assert fetch_biggo._smoke_probe('M1')[0] == 'no-price'
    monkeypatch.setattr(fetch_biggo, '_api_search', lambda m, **k: ({'list': []}, True))
    monkeypatch.setattr(fetch_biggo, '_extract_price', lambda data, model: {'price': '$1,000'})
    assert fetch_biggo._smoke_probe('RA-10RF')[0] == 'priced'


def test_run_smoke_structured_health_vs_price(monkeypatch):
    def rl(m, **k):
        fetch_biggo.LAST_SEARCH_REASON = 'rate-limit'
        return None, False
    monkeypatch.setattr(fetch_biggo, '_api_search', rl)
    res = fetch_biggo.run_smoke()
    assert res['ok'] is False and res['reason'] == 'rate-limit'
    monkeypatch.setattr(fetch_biggo, '_api_search', lambda m, **k: ({'list': []}, True))
    res = fetch_biggo.run_smoke()
    assert res['ok'] is True and res['reason'] == 'no-price'
    assert res['responseValid'] is True and res['priceAvailable'] is False
    assert fetch_biggo.LAST_SMOKE_REASON == 'no-price'


def test_run_smoke_payload_explicit_error_and_nan(monkeypatch):
    monkeypatch.setattr(fetch_biggo, '_api_search',
                        lambda m, **k: ({'error': 'authentication failed', 'list': []}, True))
    res = fetch_biggo.run_smoke()
    assert res['ok'] is False and res['reason'] == 'invalid-response'
    monkeypatch.setattr(fetch_biggo, '_api_search',
                        lambda m, **k: ({'list': [{'title': 'x', 'price': float('nan')}]}, True))
    assert fetch_biggo.run_smoke()['reason'] == 'invalid-response'
    monkeypatch.setattr(fetch_biggo, '_api_search',
                        lambda m, **k: ({'list': [{'title': 'x'}]}, True))
    monkeypatch.setattr(fetch_biggo, '_extract_price', lambda d, m: None)
    assert fetch_biggo.run_smoke()['reason'] == 'no-price'


# ---------------------------------------------------------------- 有界連線（無 sleep 硬碰）

def test_api_search_smoke_mode_single_attempt_no_sleep_no_cooldown(monkeypatch):
    """smoke 模式：單次 urlopen、timeout=8、唔等冷卻／限速、錯誤後唔 sleep。"""
    observed = {'urlopen': 0, 'timeouts': [], 'sleeps': []}
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})

    def fake_urlopen(req, timeout=None):
        observed['urlopen'] += 1
        observed['timeouts'].append(timeout)
        raise urllib.error.HTTPError(getattr(req, 'full_url', 'https://x'), 429, 'rate',
                                     {'Retry-After': '60'}, None)

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', fake_urlopen)
    monkeypatch.setattr(fetch_biggo.time, 'sleep', lambda s: observed['sleeps'].append(s))

    def forbidden(name):
        def fail():
            raise AssertionError(f'smoke 模式唔可以呼叫 {name}')
        return fail

    monkeypatch.setattr(fetch_biggo, '_wait_cooldown', forbidden('_wait_cooldown'))
    monkeypatch.setattr(fetch_biggo, '_wait_pace', forbidden('_wait_pace'))
    monkeypatch.setattr(fetch_biggo, '_global_cooldown',
                        lambda s: (_ for _ in ()).throw(AssertionError('smoke 唔可以設冷卻')))

    data, reachable = fetch_biggo._api_search(
        'RA-10RF', max_attempts=1, timeout=fetch_biggo.SMOKE_TIMEOUT,
        use_cooldown=False, use_pace=False, sleep_on_error=False)

    assert (data, reachable) == (None, False)
    assert observed == {'urlopen': 1, 'timeouts': [8], 'sleeps': []}


def test_get_access_token_timeout_is_forwarded(monkeypatch):
    monkeypatch.setenv('BIGGO_CLIENT_ID', 'cid')
    monkeypatch.setenv('BIGGO_CLIENT_SECRET', 'csecret')
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})
    observed = {}

    class _Resp:
        def read(self):
            return b'{"access_token": "tok-123"}'

    def fake_urlopen(req, timeout=None):
        observed['timeout'] = timeout
        return _Resp()

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', fake_urlopen)
    assert fetch_biggo._get_access_token(timeout=fetch_biggo.SMOKE_TIMEOUT) == 'tok-123'
    assert observed['timeout'] == 8, 'smoke 嘅 token 階段都要用 8 秒 timeout'


def test_api_search_defaults_two_attempts_and_backoff(monkeypatch):
    """冇傳 smoke 參數時：approved C = 每個 model 最多 2 次 attempt + 原本 backoff。"""
    observed = {'urlopen': 0, 'sleeps': [], 'timeouts': []}
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})

    def fake_urlopen(req, timeout=None):
        observed['urlopen'] += 1
        observed['timeouts'].append(timeout)
        raise urllib.error.HTTPError('https://x', 500, 'boom', {}, None)

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', fake_urlopen)
    monkeypatch.setattr(fetch_biggo.time, 'sleep', lambda s: observed['sleeps'].append(s))
    monkeypatch.setattr(fetch_biggo, '_wait_cooldown', lambda: None)
    monkeypatch.setattr(fetch_biggo, '_wait_pace', lambda: None)

    data, reachable = fetch_biggo._api_search('RA-10RF')

    assert (data, reachable) == (None, False)
    assert observed['urlopen'] == 2, 'approved C：預設最多 2 次 attempt'
    assert observed['sleeps'] == [5, 10], '預設 backoff 次序不變（每 attempt 一次）'
    assert observed['timeouts'] == [20] * 2, '預設 network timeout 仍係 20 秒'


def test_api_search_defaults_429_no_immediate_retry_and_evidence(monkeypatch):
    observed = {'urlopen': 0}
    cooldowns = []
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})
    fetch_biggo.LAST_RATE_LIMIT_EVIDENCE.clear()

    def fake_urlopen(req, timeout=None):
        observed['urlopen'] += 1
        raise urllib.error.HTTPError('https://x', 429, 'rate',
                                     {'Retry-After': '75'}, None)

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', fake_urlopen)
    monkeypatch.setattr(fetch_biggo, '_global_cooldown', lambda s: cooldowns.append(s))
    monkeypatch.setattr(fetch_biggo.time, 'sleep', lambda s: None)
    monkeypatch.setattr(fetch_biggo, '_wait_cooldown', lambda: None)
    monkeypatch.setattr(fetch_biggo, '_wait_pace', lambda: None)

    data, reachable = fetch_biggo._api_search('RA-10RF')

    assert (data, reachable) == (None, False)
    assert observed['urlopen'] == 1, '429 唔可以即刻 retry'
    assert cooldowns == [75], 'honour Retry-After（一次）'
    assert fetch_biggo.LAST_RATE_LIMIT_EVIDENCE['status'] == 429
    assert fetch_biggo.LAST_RATE_LIMIT_EVIDENCE['retryAfter'] == '75'


def test_api_search_403_no_immediate_retry_and_fallback_evidence(monkeypatch):
    observed = {'urlopen': 0}
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})
    fetch_biggo.LAST_RATE_LIMIT_EVIDENCE.clear()

    def fake_urlopen(req, timeout=None):
        observed['urlopen'] += 1
        raise urllib.error.HTTPError('https://x', 403, 'forbidden', {}, None)

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', fake_urlopen)
    monkeypatch.setattr(fetch_biggo, '_global_cooldown',
                        lambda s: (_ for _ in ()).throw(AssertionError('冇 Retry-After 唔應該即時冷卻')))
    monkeypatch.setattr(fetch_biggo.time, 'sleep', lambda s: None)
    monkeypatch.setattr(fetch_biggo, '_wait_cooldown', lambda: None)
    monkeypatch.setattr(fetch_biggo, '_wait_pace', lambda: None)

    data, reachable = fetch_biggo._api_search('RA-10RF')

    assert (data, reachable) == (None, False)
    assert observed['urlopen'] == 1
    assert fetch_biggo.LAST_RATE_LIMIT_EVIDENCE.get('status') == 403
    assert 'retryAfter' not in fetch_biggo.LAST_RATE_LIMIT_EVIDENCE, \
        '冇 Retry-After 就交項目 48h fallback 處理（唔係 provider quota window）'


def test_biggo_test_mode_guard_prevents_any_network(monkeypatch):
    """AIRCON_BIGGO_TEST_MODE=1：直接 urlopen 亦唔會被呼叫。"""
    def forbidden(*args, **kwargs):
        raise AssertionError('測試模式唔可以有真實網絡呼叫')

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', forbidden)
    monkeypatch.setenv(fetch_biggo.BIGGO_TEST_MODE_ENV, '1')
    monkeypatch.setenv('BIGGO_CLIENT_ID', 'cid')
    monkeypatch.setenv('BIGGO_CLIENT_SECRET', 'csec')
    data, reachable = fetch_biggo._api_search('RA-10RF')
    assert (data, reachable) == (None, False)
    assert fetch_biggo.LAST_RATE_LIMIT_EVIDENCE.get('testMode') is True


def test_batch_tri_state_still_uses_default_search(monkeypatch):
    """批次／正常查詢行 `_search_tri_state` → `_api_search(model)`，唔會混入 smoke 參數。"""
    calls = []

    def fake_search(model, jitter=(0.2, 0.6), **kwargs):
        calls.append(kwargs)
        return {'list': []}, True

    monkeypatch.setattr(fetch_biggo, '_api_search', fake_search)
    model, result, ok = fetch_biggo._search_tri_state('RA-10RF')
    assert calls == [{}], '批次路徑必須用預設完整語義（無 smoke kwargs）'
    assert (model, result, ok) == ('RA-10RF', None, True)


# ---------------------------------------------------------------- 真 transport 分類（只 mock urlopen）


class _Resp:
    def __init__(self, body=b'{}', status=200):
        self.body = body
        self.status = status

    def read(self):
        return self.body


def _http_err(code):
    return urllib.error.HTTPError('https://api.biggo.com/x', code, 'err', None, None)


def test_api_search_http_codes_are_classified(monkeypatch):
    """401／403 → auth；429 → rate-limit；500 → transport（單次 smoke attempt）。"""
    monkeypatch.setenv('BIGGO_CLIENT_ID', 'cid')
    monkeypatch.setenv('BIGGO_CLIENT_SECRET', 'csec')
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': 'tok', 'expires': 9e9})
    for code, expected in ((401, 'auth'), (403, 'auth'), (429, 'rate-limit'),
                           (500, 'transport')):
        def fake_urlopen(req, timeout=None, code=code):
            raise _http_err(code)

        monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', fake_urlopen)
        status, result = fetch_biggo._smoke_probe('RA-10RF')
        assert (status, result) == (expected, None), (code, status)
        assert fetch_biggo.LAST_RESPONSE_RECEIVED is True
        assert fetch_biggo.LAST_HTTP_STATUS == code


def test_smoke_token_layer_401_is_auth(monkeypatch):
    monkeypatch.setenv('BIGGO_CLIENT_ID', 'cid')
    monkeypatch.setenv('BIGGO_CLIENT_SECRET', 'csec')
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})

    def token_401(timeout=None):
        raise _http_err(401)

    monkeypatch.setattr(fetch_biggo, '_get_access_token', token_401)
    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen',
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError('search 唔應該被呼叫（token 已 401）')))
    status, _ = fetch_biggo._smoke_probe('RA-10RF')
    assert status == 'auth'


def test_smoke_invalid_json_is_invalid_response(monkeypatch):
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})
    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen',
                        lambda req, timeout=None: _Resp(b'{bad'))
    status, _ = fetch_biggo._smoke_probe('RA-10RF')
    assert status == 'invalid-response'
    assert fetch_biggo.LAST_SEARCH_REASON == 'invalid-response'


def test_smoke_payload_shape_and_explicit_error_are_invalid(monkeypatch):
    for payload in ({'nope': 1}, {'error': 'nope', 'list': []},
                    {'list': 'not-a-list'}, {'list': [1, 2]},
                    {'list': [{'price': True}]}):
        monkeypatch.setattr(fetch_biggo, '_api_search', lambda m, **k: (payload, True))
        res = fetch_biggo.run_smoke([{'model': 'RA-10RF'}])
        assert res['ok'] is False and res['reason'] == 'invalid-response', payload


def test_smoke_bounded_exactly_one_auth_and_one_search(monkeypatch):
    """最多一個 token 請求＋一個 product-search；實際 counters 由 REQUEST_STATS delta。"""
    fetch_biggo.reset_request_stats()
    monkeypatch.setenv('BIGGO_CLIENT_ID', 'cid')
    monkeypatch.setenv('BIGGO_CLIENT_SECRET', 'csec')
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if 'auth/v1/token' in req.full_url:
            return _Resp(b'{"access_token": "tok-123"}')
        return _Resp(b'{"list": []}')

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', fake_urlopen)
    res = fetch_biggo.run_smoke([{'model': 'RA-10RF'}])
    assert res['ok'] is True and res['reason'] == 'no-price'
    assert res['token'] == 1 and res['search'] == 1
    assert len(calls) == 2, calls
    assert sum('auth/v1/token' in u for u in calls) == 1
    assert sum('auth/v1/token' not in u for u in calls) == 1


def test_smoke_auth_fact_anonymous_without_credentials(monkeypatch):
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})
    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen',
                        lambda req, timeout=None: _Resp(b'{"list": []}'))
    res = fetch_biggo.run_smoke([{'model': 'RA-10RF'}])
    assert res['ok'] is True and res['authFact'] == 'anonymous'


def test_smoke_partial_credentials_fail_closed_without_search(monkeypatch):
    monkeypatch.setenv('BIGGO_CLIENT_ID', 'cid')
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(fetch_biggo, '_TOKEN', {'value': None, 'expires': 0.0})

    def forbidden(req, timeout=None):
        raise AssertionError('partial 憑證唔可以發任何 HTTP 請求')

    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', forbidden)
    res = fetch_biggo.run_smoke([{'model': 'RA-10RF'}])
    assert res['ok'] is False and res['reason'] == 'auth'
    assert res['token'] == 0 and res['search'] == 0


# ---------------------------------------------------------------- run_smoke consumer audit


def test_run_force_batch_failure_dict_does_not_pass_by_truthiness(monkeypatch):
    monkeypatch.setattr(fetch_biggo, 'run_smoke', lambda: {
        'reason': 'rate-limit', 'ok': False, 'reachable': False,
        'responseValid': False, 'priceAvailable': False, 'token': 1, 'search': 0})
    assert fetch_biggo.run_force_batch(None, smoke=True, exit_on_fail=False) == {
        'status': 'smoke-failed'}


def test_run_force_batch_legacy_bool_false_still_blocks(monkeypatch):
    monkeypatch.setattr(fetch_biggo, 'run_smoke', lambda: False)
    assert fetch_biggo.run_force_batch(None, smoke=True, exit_on_fail=False) == {
        'status': 'smoke-failed'}
