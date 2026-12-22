import pytest

import fetch_biggo as f
import price_utils as p
from scripts.biggo_observation import classify

MODEL = '42QHE009VS/38QHE009VS'
BASE = MODEL + ' 1 匹 R32 變頻分體機'
FEATURE = BASE + ' [冷暖遙控型]'


def offer(title, **fields):
    return {'title': title, 'price': 3183, 'nindex': 'hk_mall_hktvmall', **fields}


@pytest.mark.parametrize('suffix', [
    ' [冷暖遙控型]', ' [淨冷遙控型]', '［净冷遥控型］', ' [冷暖遙控型] 連遙控器',
    ' 連遙控器', ' 連搖控器', ' 隨機附原裝遙控器', ' 附送原裝遙控器',
    '（連原裝無線遙控器）', ' 连无线遥控器', ' 連遙控', ' with remote control',
    ' [淨冷遙控型] 連遙控器及標準保養', ' [淨冷遙控型] 連原裝遙控器 包標準安裝',
])
def test_remote_is_a_feature(suffix):
    title = BASE + suffix
    data = {'list': [offer(title)]}
    result = f._extract_price(data, MODEL)
    assert p.verified_price(result, MODEL) == '$3,183起'
    assert p.verified_amounts(result, MODEL, installed='包標準安裝' in suffix) == [3183]
    assert result['quotes'][0]['matchedTitle'] == p.model_excerpt(title, MODEL)
    assert classify(MODEL, data)['decisions'][0]['price'] == 3183


def test_repeated_label_and_original_pair():
    m = '42KWS18VS/38KWS18VS'
    t = '42KWS18VS 2匹 R32 變頻窗口式分體機 [淨冷遙控型][原裝行貨] 42KWS18VS / 38KWS18VS'
    result = f._extract_price({'list': [offer(t, price=4830), offer(t, price=5050)]}, m)
    assert p.verified_amounts(result, m) == [4830, 5050]


@pytest.mark.parametrize('suffix', [
    '遙控器', '萬用遙控器', '遙控型遙控器', '遙控器套', '附送遙控器套', '連遙控器殼',
    '連遙控器套', '連遙控器架', '連原裝遙控器保護套', '連遙控器矽膠套', '連遙控器掛架',
    '連遙控器電池', '遙控器替換件', '單售遙控器', 'with remote control case',
    'with remote only', 'with remote control only', 'with remote control holder',
    '連遙控器 二手', '連遙控器 只售室外機', '連遙控器 配件', '連遙控器 42QHE012VS',
    '連原裝遙控器 翻新機', '連遙控器 陳列品', '連遙控器 維修', '遙控器專用',
])
def test_real_accessory_or_exclusion_still_wins(suffix):
    for title in (BASE + ' ' + suffix, FEATURE + ' ' + suffix):
        assert not f._extract_price({'list': [offer(title)]}, MODEL)


@pytest.mark.parametrize('title,model', [
    (BASE + ' [遙控型]', MODEL), (BASE + ' [淨冷遙控器]', MODEL),
    (FEATURE, '42QHE009VS'), (FEATURE.replace('/', ' '), MODEL),
    (FEATURE.replace('38QHE009VS', '38QHE012VS'), MODEL),
    ('RA-08RF 分體機 [淨冷遙控型]', 'RA-08RF'),
    ('42QHE009VS 分體機 連遙控器', MODEL),
    (MODEL + ' 單售遙控器 [冷暖遙控型]', MODEL),
])
def test_no_general_remote_exception(title, model):
    assert not f._extract_price({'list': [offer(title)]}, model)


@pytest.mark.parametrize('fields', [
    {'nindex': 'hk_bid_carousellhk'}, {'nindex': 'hk_ec_unknown'}, {'price': 1199.99},
    {'is_offline': True}, {'isUsed': True}, {'condition': 'refurbished'}, {'currency': 'USD'},
])
def test_other_gates_unchanged(fields):
    assert not f._extract_price({'list': [offer(FEATURE + ' 連遙控器', **fields)]}, MODEL)


def test_rejected_evidence_points_to_actual_cause():
    decision = classify(MODEL, {'list': [offer(FEATURE + ' 連遙控器 二手')]})['decisions'][0]
    assert decision['reason'] == 'excluded-product'
    assert decision['evidence'] == ['二手']
