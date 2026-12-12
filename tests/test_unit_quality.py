"""End-to-end HK offer tests, including misleading titles carrying positive keywords."""
import pytest
import fetch_biggo
import price_utils as prices

MODEL = 'MS-12CRF1B'


def offer(title, amount=50, **facts):
    return dict(title=MODEL+' '+title, price=amount, nindex='hk_store', **facts)


@pytest.mark.parametrize('suffix', [
    '遥控器', '电路板', '安裝支撐架', '再生機', '已用一年', '展銷示範機',
    '已安裝半年', '室内机', '外机', '二 手', '2手', '隔 塵 網', '隔塵網',
    '只剩包裝盒', '只限包裝盒', '安裝人工', '只賣底架', '冷凝器', '送風滾筒',
    '只賣蒸發器', 'indoor-unit only', '配件 連遙控器', '連遙控器 二手', '遙控器專用',
])
def test_bad_low_offer_cannot_enter_range(suffix):
    bad = offer('全新冷氣機 '+suffix)
    legit = [offer('全新冷氣機', n) for n in (4100, 3300, 3550)]
    result = fetch_biggo._extract_price({'list':[bad]+legit}, MODEL)
    assert result['price'] == '$3,300-4,100'
    result['quotes'].append({'amount':50, 'matchedTitle':bad['title'], 'nindex':'hk_shop'})
    assert prices.verified_amounts(result, MODEL) == [3300,3550,4100]
    assert prices.verified_price(result, MODEL) == '$3,300-4,100'


@pytest.mark.parametrize('text', [
    '全新分體式冷氣機 室內機及室外機套裝', '全新冷氣機 原裝行貨 連遙控器',
    '全新冷氣機 原裝行貨 連搖控器', '全新冷氣機 1.5匹 連標準安裝',
    'brand new split air conditioner with remote control',
    'brand new split air conditioner with free standard installation',
])
def test_allow_included_extra_only_on_complete_unit(text):
    row=offer(text, 3300, isUsed=False, isNew=True, currency='HKD')
    result=fetch_biggo._extract_price({'list':[row]}, MODEL)
    assert prices.verified_price(result, MODEL)=='$3,300起'


@pytest.mark.parametrize('facts', [
    {'isSecondHand':True}, {'is_second_hand':'yes'}, {'isNew':False}, {'is_new':'0'},
    {'priceCurrency':'USD'}, {'currency':'CNY'}, {'currencyCode':None}, {'isRefurbished':True},
])
def test_reject_conflicting_flags_at_both_levels(facts):
    bad=offer('全新冷氣機', **facts)
    assert fetch_biggo._extract_price({'list':[bad]},MODEL) is None
    quotes=[dict(amount=50,matchedTitle=bad['title'])]
    assert not prices.verified_amounts(dict(quotes=quotes, **facts), MODEL)
    quotes[0].update(facts)
    assert not prices.verified_amounts(dict(quotes=quotes), MODEL)
