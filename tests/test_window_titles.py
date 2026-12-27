"""Keep exact identity and all product checks when interpreting a feature or size."""
import pytest
import fetch_biggo as f
import price_utils as p
from scripts.biggo_observation import classify


def row(title, **other):
    return dict({'nindex': 'hk_ec_yoho', 'title': title, 'price': 3780}, **other)


@pytest.mark.parametrize('model,title', [
    ('RAK-XH09HDK/RAC-XH09HDK', 'Hitachi 日立 RAK-XH09HDK 1匹 纖巧型(420mm) 分體冷氣機 (RAK-XH09HDK/RAC-XH09HDK)'),
    ('RAK-XH18HDK/RAC-XH18HDK', 'HITACHI日立 RAK-XH18HDK 纖巧型（420mm）冷氣機 (RAK-XH18HDK/RAC-XH18HDK)'),
    ('GIMC09UZE/GIMC09UZC', 'GIMC09UZ 迷你室外機系列 分體式冷氣機 (GIMC09UZE/GIMC09UZC)'),
    ('CHK018FBVX', 'CHK018FBVX 變頻淨冷遙控窗口式冷氣機 2匹 香港行貨'),
    ('RA-08RF', 'RA08RF -3/4匹 窗口冷氣機 R32環保雪種 (RA-08RF)'),
    ('RA-13RF', 'RA-13RF 1.5匹 窗口式冷氣機 [RA13RF]'),
    ('RC-N2421E', 'RC-N2421E-2.5匹-窗口式冷氣機(淨冷型)'),
    ('CW-N2421EA', 'CW-N2421EA R32 雪種 窗口式冷氣機'),
    ('CW-N2421EA', 'CW-N2421EA (2.5匹) R32雪種窗口式空調機'),
    ('RC-N2421E', 'RC-N2421E R32 環保雪種 定頻淨冷窗口式冷氣機'),
])
def test_window_and_split_features(model, title):
    data = {'list': [row(title)]}
    price = f._extract_price(data, model)
    assert price and p.verified_price(price, model) == '$3,780起'
    assert price['matchedTitle'] == p.model_excerpt(title, model)
    for bad in (' 二手', ' 單售遙控器', ' 電源線', ' 雪種補充', ' 或 XYZ123'):
        assert not p.new_unit(title + bad, model, row(title + bad))


@pytest.mark.parametrize('model,title', [
    ('RA-08RF', 'RA-08RF 3/4匹 窗口式冷氣機 [RA10RF]'),
    ('RA-08RF', 'RA-08RF 3/4匹 窗口式冷氣機 [RA08RFX]'),
    ('RA-08RF', 'RA08RF 窗口式冷氣機 (RA-13RF)'),
    ('RC-N2421E', 'RC-N2421E-2.5X-窗口式冷氣機'),
    ('RC-N2421E', 'RC-N2421E-2.5匹-PAC窗口式冷氣機'),
    ('CHK018FBVX', 'CHK018FBVX 淨冷遙控器 窗口式冷氣機'),
    ('CHK018FBVX', 'CHK018FBVX 淨冷遙控窗口式冷氣機 遙控器'),
    ('GIMC09UZE/GIMC09UZC', 'GIMC18UZ 分體冷氣機 (GIMC09UZE/GIMC09UZC)'),
    ('GIMC09UZE/GIMC18UZC', 'GIMC09UZ 分體冷氣機 (GIMC09UZE/GIMC18UZC)'),
    ('RAK-XH09HDK/RAC-XH09HDK', '日立 RAK-XH12HDK 纖巧型(420mm) 冷氣機 (RAK-XH09HDK/RAC-XH09HDK)'),
    ('CW-N2421EA', 'CW-N2421EA 窗口式冷氣機 R32雪種補充'),
    ('CW-N2421EA', 'CW-N2421EA 加注R32雪種 窗口式冷氣機'),
    ('CW-N2421EA', 'CW-N2421EA R32雪種罐 窗口式冷氣機'),
])
def test_ambiguous_and_service_listings(model, title):
    assert not f._extract_price({'list': [row(title)]}, model)


def test_installation_and_floor_kept_separate():
    title = 'RA13RF 窗口冷氣機 R32環保雪種 (RA-13RF)'
    data = {'list': [row(title), row('(包基本安裝) ' + title, price=4150),
                     row(title, price=1199.99), row(title, is_offline=True),
                     row(title, nindex='hk_bid_carousellhk')]}
    doc = classify('RA-13RF', data)
    assert [d.get('reason') for d in doc['decisions']] == [
        None, None, 'below-minimum', 'invalid-facts', 'resale-channel']
    price = f._extract_price(data, 'RA-13RF')
    assert p.verified_amounts(price, 'RA-13RF', installed=True) == [4150]
    assert p.verified_amounts(price, 'RA-13RF', installed=False) == [3780]


@pytest.mark.parametrize('code', ['TS12R', 'TS18R', 'BU9DK', 'BU12DK', 'BU18DK', 'LZ9DK', 'LZ12DK', 'LZ18DK'])
def test_search_key_is_not_model_identity(code):
    model = f'RS-{code} / RU-{code}'
    assert f.unit_search_query(model) == 'Rasonic RS-' + code
    response = dict(list=[row(f'樂信 RS-{code} 全新 變頻分體冷氣機', nindex='hk_ec_unknown')],
                    is_suggest_query=True, q_suggest='not the requested item', total=531, total_page=22)
    observed = classify(model, response)
    assert observed['outcome'] == 'all-rejected'
    assert observed['response'] == dict(returned=1, suggestedQuery=True, reportedTotal=531, reportedPages=22)
    response['list'].append(row(model + ' 分體冷氣機'))
    offer = f._extract_price(response, model)
    assert len(offer['quotes']) == 1 and p.verified_price(offer, model) == '$3,780起'
    assert 'response' not in offer and 'q_suggest' not in offer


def test_other_queries_and_invalid_hints():
    assert f.unit_search_query('RS-TS12R/RU-TS18R') == 'RS-TS12R'
    assert f.unit_search_query('RS-TS12R') == 'RS-TS12R'
    assert f.unit_search_query('CS-LU12DKA / CU-LU12DKA') == 'CS-LU12DKA'
    assert f.unit_search_query('RS-PV12VK/RU-PV12VK') == 'RS-PV12VK'
    assert f.unit_search_query('ASW-09B6/CAR3') == 'ASW-09B6 CAR3'
    response = classify('RA-13RF', dict(list=[], total=-1, total_page=True, is_suggest_query='true'))
    assert response['response'] == dict(returned=0, suggestedQuery=None, reportedTotal=None, reportedPages=None)
