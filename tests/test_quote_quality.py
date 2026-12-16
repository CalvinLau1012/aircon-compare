import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'scripts'),
                str(Path(__file__).resolve().parents[1])]
import fetch_biggo
import generate_html
import price_utils
import private_price_store as store


@pytest.mark.parametrize('model,title', [
    ('RC-N1219V', 'RASONIC 樂信 1.5匹冷氣機 RC-N1219V 隔塵網'),
    ('CHK12LAE', '二手CARRIER 開利 CHK12LAE 1.5匹 淨冷型窗口式冷氣機'),
    ('MS-12CRF1B', '急!!!MIDEA 美的 分體式冷氣機前機 MS-12CRF1B'),
    ('AC-1234', 'AC-1234 air conditioner indoor unit only'),
    ('AC-1234', 'AC-1234 air conditioner second-hand'),
])
def test_reject_misleading_low_end_without_mutating_source(model, title):
    row = dict(price='$500-3,150', matchedTitle=title, nindex='hk_shop')
    before = row.copy()
    assert generate_html.best_price(model, {model: row}, {}, {model: {'price': '$2,988'}}) is None
    assert row == before
    raw = [dict(row, title=title, price=500)]
    assert fetch_biggo._extract_price({'list': raw}, model) is None
    raw.append(dict(title=model + ' 全新變頻冷氣機', price=3150, nindex='hk_store'))
    result = fetch_biggo._extract_price({'list': raw}, model)
    assert (result['price'], result['merchants']) == ('$3,150起', 1)


def test_complete_sets_and_low_price_review():
    for title in ['冷氣機 室內機及室外機', '分體機 前機連後機', '迷你室外機系列 變頻冷氣機']:
        assert price_utils.is_ac_title('AC-1234 ' + title, 'AC1234')
    for amount in ('$499', '$500', '$5,000'):
        assert price_utils.verified_price({'price': amount, 'pid': 'old'}, 'AC1234') is None
    assert generate_html.assign_status({'price': '待查'}, (set(), set()))['status'] == '無價'
    for value in ('$0', '$1,999-1,000', '$1,000,000', '1e100', True):
        assert price_utils.snapshot_amount(value) is None


@pytest.mark.parametrize('bad', [dict(title='  '), dict(nindex=' '), dict(nindex='hk_'),
                                 dict(price='1e100'), dict(price=1e100)])
def test_invalid_row_does_not_create_missing_price_evidence(monkeypatch, bad):
    row = dict(title='AC-1234 冷氣機', nindex='hk_shop', price=2100)
    row.update(bad)
    monkeypatch.setattr(fetch_biggo, '_api_search', lambda *a, **kw: ({'list': [row]}, True))
    monkeypatch.setattr(fetch_biggo, '_record_acquisition', lambda *a: pytest.fail('unexpected witness'))
    assert fetch_biggo._search_tri_state('AC-1234') == ('AC-1234', None, False)
    assert fetch_biggo._smoke_probe('AC-1234')[0] == 'invalid-response'


@pytest.mark.parametrize('doc,expected', [
    ({'status': 'completed-idempotent-applied'}, 'completed'),
    ({'status': 'completed-recovered'}, 'completed'),
    ({'status': 'completed-apply-failed'}, 'other'),
    ({'status': 'needs-review', 'smokeReason': 'rate-limit'}, 'limited'),
    ({'status': 'needs-review', 'smoke': {'reason': 'rate-limit'}}, 'limited'),
    ({'status': 'skip-receive-only'}, 'other'),
])
def test_report_cli(tmp_path, monkeypatch, doc, expected):
    status = tmp_path / 'status.json'
    status.write_text(json.dumps(dict(doc, requests={'token': 0, 'search': 0})))
    monkeypatch.setenv('GITHUB_RUN_ID', '123')
    monkeypatch.setenv('GITHUB_RUN_ATTEMPT', '2')
    monkeypatch.setattr(sys, 'argv', ['store', '--report-status', str(status)])
    calls = []

    def fake(path, body):
        calls.append((path, body))
        return {'status': 'recorded'}

    monkeypatch.setattr(store, 'request_private', fake)
    store.main()
    assert calls == [('/batch-status', dict(batch='123:2', token=0, search=0, status=expected))]

@pytest.mark.parametrize('description', [
    '', '行貨', '全新配件', '全新隔塵網', '全新二手', '全新展示機', '全新陳列品',
    '全新翻新', '全新前機', '全新室外機', '全新 / AC-9999', '全新遙控器',
    'like new', 'not brand new', 'new model', '全新款', '幾乎全新', '全新已開封',
    'brand new open box', 'brand new indoor unit', '全新壓縮機', '全新訂金',
    '99%全新', '95% new', '如全新', 'New Territories', '全新風隔', '全新電容', '全新窗架',
    '全新外殼', '全新淨內膽', '全新安裝優惠券', '全新淨安裝', '全新專用底盤',
    '全新出風板', '全新葉片', '全新風輪', '全新電子板', '全新近新', '全新9成半新',
    '全新有使用痕跡', 'brand new blower wheel', 'brand new housing', 'as new',
])
def test_no_unverified_market_or_legacy_price(description):
    title = 'AC-1234 冷氣機 ' + description
    offer = dict(title=title, price=3500, nindex='hk_shop')
    assert fetch_biggo._extract_price({'list': [offer]}, 'AC-1234') is None
    row = dict(price='$3,500', matchedTitle=title)
    assert generate_html.best_price('AC-1234', {'AC-1234': row}, {}, {'AC-1234': {'price': '$400'}}) is None


def test_condition_and_single_verified_minimum():
    title = 'AC-1234 brand new window air conditioner'
    offer = dict(title=title, price=3500, nindex='hk_shop')
    for bad in [dict(condition='used'), dict(isUsed=True), dict(itemCondition='refurbished')]:
        assert fetch_biggo._extract_price({'list': [dict(offer, **bad)]}, 'AC-1234') is None
    row = dict(price='$3,500-5,000', matchedTitle=title)
    assert generate_html.best_price('AC-1234', {'AC-1234': row}, {}, {}) == '$3,500起'
    assert not price_utils.verified_price(row, 'AC-1235')


def test_unknown_condition_does_not_advance_discontinuation(monkeypatch):
    listing = dict(title='AC-1234 冷氣機', nindex='hk_shop', price=3500)
    offers = [listing]
    monkeypatch.setattr(fetch_biggo, '_api_search', lambda model: ({'list': offers}, True))
    try:
        for expected in ([], []):
            assert fetch_biggo._search_tri_state('AC-1234') == ('AC-1234', None, True)
            assert fetch_biggo._lifecycle_results([], ['AC-1234']) == expected
            offers.clear()
    finally:
        fetch_biggo.reset_acquisitions()


def test_seller_condition_overrides_new_product():
    from fetch_pricesapi import extract_prices
    offer = dict(price=3100, seller='shop', condition='used')
    product = dict(title='全新 AC-1234 窗口機', currency='HKD', source='shop', price=3100, offers=[offer])
    payload = {'data': {'products': [product]}}
    assert not extract_prices(payload, 'AC-1234')
    offer['condition'] = 'new'
    assert extract_prices(payload, 'AC-1234')['matchedTitle'] == product['title']


def test_each_price_is_backed_by_a_qualifying_listing():
    offers = [dict(title='AC-1234 全新窗口機' + suffix, nindex='hk_shop', price=price)
              for price, suffix in [(50, '隔塵網'), (3500, ''), (3200, ''), (3000, ''), (9000, '陳列品')]]
    row = fetch_biggo._extract_price({'list': offers}, 'AC-1234')
    assert price_utils.verified_amounts(row, 'AC-1234') == [3000, 3200, 3500]
    assert generate_html.best_price('AC-1234', {'AC-1234': row}, {}, {}) == '$3,000-3,500'
    row['quotes'][0]['condition'] = 'used'
    row['quotes'][-1]['matchedTitle'] += ' 配件'
    assert price_utils.verified_price(row, 'AC-1234') == '$3,200起'
    row['quotes'] = []
    assert price_utils.verified_price(row, 'AC-1234') is None


def test_provider_query_scoped_before_dispatch(monkeypatch, tmp_path):
    import io
    import urllib.parse
    import fetch_pricesapi
    model = 'TAC-09CHSD/TPG31'
    monkeypatch.setattr(fetch_biggo, 'OUT_PATH', str(tmp_path/'empty.json'))
    query = model
    calls = []

    def fake_open(request, timeout):
        calls.append(request)
        return io.BytesIO(b'{"list":[]}')

    monkeypatch.delenv(fetch_biggo.BIGGO_TEST_MODE_ENV, raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_ID', raising=False)
    monkeypatch.delenv('BIGGO_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(fetch_biggo, '_get_access_token', lambda **kw: None)
    monkeypatch.setattr(fetch_biggo.urllib.request, 'urlopen', fake_open)
    monkeypatch.setattr(fetch_biggo, 'REQUEST_STATS', dict(token=0, search=0))
    result = fetch_biggo._api_search(model, use_pace=False, use_cooldown=False)
    assert result == ({'list': []}, True)
    assert len(calls) == 1 and calls[0].get_header('Region') == 'hk'
    assert calls[0].full_url.endswith('/search/' + urllib.parse.quote(query, safe='') + '/product')
    assert fetch_biggo.REQUEST_STATS['search'] == 1
    other = []
    monkeypatch.setattr(fetch_pricesapi, '_get', lambda q, k: other.append(q))
    fetch_pricesapi.fetch_pricesapi_price(model, api_key='offline')
    assert other == [model + ' 全新 冷氣機']


def test_query_uses_only_verified_product_language(tmp_path, monkeypatch):
    snapshot = tmp_path / 'biggo_prices.json'
    snapshot.write_text(json.dumps({
        'MS-24HRF8E': {'matchedTitle': '全新未開封 變頻冷暖分體機 MS-24HRF8E'},
        'MS-12CRF1B': {'matchedTitle': '全新分體機前機 MS-12CRF1B'},
        'AC-1234': {'matchedTitle': '全新 AC-1234 窗口機外殼'},
        'AC-9999': {'matchedTitle': '全新 AC-9998 窗口機'},
    }))
    monkeypatch.setattr(fetch_biggo, 'OUT_PATH', str(snapshot))
    assert fetch_biggo.unit_search_query('MS-24HRF8E') == 'MS-24HRF8E 全新'
    for model in ('MS-12CRF1B', 'AC-1234', 'AC-9999', 'AC-9998'):
        assert fetch_biggo.unit_search_query(model) == model
    snapshot.write_text('{}')
    assert fetch_biggo.unit_search_query('MS-24HRF8E') == 'MS-24HRF8E'
