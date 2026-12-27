import pytest
import fetch_biggo as f
import price_utils as p

MODEL = 'RA-08RF'

def row(text='', source='hk_ec_yoho', amount=2500, **facts):
    return dict(title=MODEL+' 窗口式冷氣機 '+text, price=amount, nindex=source, **facts)

@pytest.mark.parametrize('source',sorted(p.RETAIL))
def test_channel(source):
    product=row(source=source)
    assert f.unit_search_query(MODEL)==MODEL
    result=f._extract_price({'list':[product]},MODEL)
    assert p.verified_price(result,MODEL)=='$2,500起'
    del result['quotes']
    assert not p.verified_price(result,MODEL)

@pytest.mark.parametrize('bad',[row('全新',source) for source in
    ('hk_bid_carousellhk','hk_ec_carousell','hk_bid_other','hk_mall_dcfever','hk_auction_other')]+
    [row(t) for t in ('開箱','已用','翻新','2手','陳列','維修','隔塵網','二手','遙控器','淨安裝','安裝費','支架','室外機','RA-13RF','open box','used')]+
    [row(isUsed=True),row(condition='refurbished'),row(currency='USD'),row(source='hk_ec_unknown')])
def test_exclude(bad):
    assert not f._extract_price({'list':[bad]},MODEL)
    assert not p.verified_price(dict(price='$2,500起',matchedTitle=bad['title'],nindex=bad['nindex']),MODEL)

def test_bundles():
    data=f._extract_price({'list':[row(),row(),row('包基本安裝',amount=3200),row('淨安裝',amount=100)]},MODEL)
    assert p.verified_amounts(data,MODEL,installed=True)==[3200]
    assert p.verified_amounts(data,MODEL,installed=False)==[2500]
    assert p.verified_price(data,MODEL)==data['price']=='$2,500起'
    data['quotes'][0]['nindex']='hk_bid_carousellhk'
    assert 3200 in p.verified_amounts(data,MODEL)


@pytest.mark.parametrize('model,title,source', [
    ('RAC-07G3CVRG-HK1', 'TOSHIBA 東芝 RAC-07G3CVRG-HK1 3/4匹 R32變頻窗口式冷氣系列', 'hk_ec_fortress'),
    ('MW-09CM8C', 'MW-09CM8C-+基本安裝', 'hk_mall_hktvmall'),
    ('AKWB7NIC', 'AKWB7NIC 3/4匹 R32雪種變頻淨冷窗口式 (無線遙控)', 'hk_mall_hktvmall'),
    ('KA-W072M', '3/4匹 定頻窗口式冷氣機  KA-W072M  KAW072M', 'hk_mall_hktvmall'),
    ('RC-S24HR', 'RCS24HR -2.5匹 變頻淨冷窗口機 -(RC-S24HR)', 'hk_mall_hktvmall'),
    ('RC-X9HA', 'RCX9HA -1匹 淨冷無線遙控型 窗口式冷氣機 (RC-X9HA)', 'hk_mall_hktvmall'),
    ('CHK18EAVX', 'CHK18EAVX 2匹 R32變頻窗口機 [淨冷抽濕遙控型]', 'hk_mall_hktvmall'),
    ('W12R5A', 'TOSOT 1.5匹R32搖控定頻淨冷窗口式冷氣機 - W12R5A', 'hk_ec_fortress'),
    ('CW-N721JA', '3/4匹 扭制淨冷無遙控R32雪種 窗口式冷氣機 CWN721JA CW-N721JA', 'hk_mall_hktvmall'),
    ('AWV07300R', 'AWV07300R 3/4匹 變頻窗口式冷氣機+遙控器', 'hk_mall_hktvmall'),
    ('CW-N921JA', 'PANASONIC CW-N921JA 1匹', 'hk_ec_jd'),
])
def test_retail_keyword_free_and_features(model, title, source):
    assert f.unit_search_query(model) == model
    assert p.unit_search_query(model) == model
    product = dict(title=title, price=3200, nindex=source)
    result = f._extract_price({'list': [product]}, model)
    assert result and p.verified_price(result, model) == '$3,200起'


@pytest.mark.parametrize('model,title,source', [
    ('MW-09CRF8B', 'MW09CRF8E -1匹 遙控變頻淨冷型 窗口式冷氣機(MW-09CRF8B)', 'hk_mall_hktvmall'),
    ('RC-X9HA', '樂信 窗口式冷氣機遙控器 RC-X9HA', 'hk_ec_yoho'),
    ('RA-08RF', 'RA-08RF 單售遙控器', 'hk_ec_yoho'),
    ('RA-08RF', 'RA-08RF 遙控器套', 'hk_ec_yoho'),
    ('CW-N721JA', 'CW-N721JA 窗口式冷氣機 R32雪種補充', 'hk_ec_fortress'),
    ('RA-08RF', 'RA-08RF 1匹 二手窗口式冷氣機', 'hk_ec_hksuning'),
    ('RA-08RF', 'RA-08RF 1匹 陳列品', 'hk_ec_fortress'),
    ('CW-N921JA', 'PANASONIC CW-N921JA 1匹', 'hk_ec_unknown'),
])
def test_retail_still_rejects_bad_offers(model, title, source):
    assert not f._extract_price({'list': [dict(title=title, price=3200, nindex=source)]}, model)


@pytest.mark.parametrize('model,title,source,expected_query', [
    ('CS-LU12ZKA / CU-LU12ZKA', 'PANASONIC 樂聲牌 1.5匹R32 420 變頻Wi-Fi智能分體式冷氣機 - CS-LU12ZKA', 'hk_ec_fortress', 'CS-LU12ZKA'),
    ('42QHE009VS/38QHE009VS', '開利 42QHE009VS 1匹 變頻冷暖分體式冷氣機', 'hk_ec_yoho', '42QHE009VS'),
    ('RAK-XH09HDK/RAC-XH09HDK', 'Hitachi 日立 RAK-XH09HDK 纖巧型(420mm) 冷氣機', 'hk_mall_hktvmall', 'RAK-XH09HDK'),
])
def test_retail_unique_indoor_split_match(model, title, source, expected_query):
    assert f.unit_search_query(model) == expected_query
    result = f._extract_price({'list': [dict(title=title, price=5200, nindex=source)]}, model)
    assert result and p.verified_price(result, model) == '$5,200起'
    assert result['matchedTitle']


@pytest.mark.parametrize('model,title,source', [
    ('ASW-09B6/CAR3', 'ASW-09B6 1匹 分體式冷氣機', 'hk_ec_yoho'),
    ('ASW-09B6/CDR3', 'ASW-09B6 1匹 分體式冷氣機', 'hk_ec_fortress'),
    ('42QHE009VS/38QHE009VS', '42QHE009VS / 38QHE012VS 1匹 變頻冷暖分體式冷氣機', 'hk_ec_yoho'),
    ('CS-LU12ZKA / CU-LU12ZKA', 'CS-LU12ZKA 單售室內機', 'hk_ec_fortress'),
    ('CS-LU12ZKA / CU-LU12ZKA', 'CS-LU12ZKA 淨室內機', 'hk_ec_yoho'),
    ('CS-LU12ZKA / CU-LU12ZKA', 'CS-LU12ZKA indoor unit only', 'hk_mall_hktvmall'),
    ('CS-LU12ZKA / CU-LU12ZKA', 'CS-LU12ZKA 全新 分體式冷氣機', 'hk_ec_unknown'),
    ('CS-LU12ZKA / CU-LU12ZKA', 'CS-LU12ZKA 全新 分體式冷氣機', 'hk_bid_carousellhk'),
])
def test_split_indoor_negative_guards(model, title, source):
    assert not f._extract_price({'list': [dict(title=title, price=5200, nindex=source)]}, model)
    assert f.unit_search_query('ASW-09B6/CAR3') == 'ASW-09B6 CAR3'
