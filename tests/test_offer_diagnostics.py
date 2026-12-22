import json
import pytest
import fetch_biggo
from price_utils import new_unit

@pytest.mark.parametrize('text,allowed', [
    ('全新 未開箱', True), ('全新 未 开 箱', True), ('未開箱', False),
    ('全新 已開箱', False), ('全新 開箱', False), ('全新 未開箱 二手', False),
    ('全新 未開箱 遙控器', False), ('全新 未開箱 RA-13RF', False),
    ('全新 未開箱 已開箱', False), ('香港行貨 保用三年', False)])
def test_unopened_is_not_open_box(text,allowed):
    assert new_unit(text+' 日立 3/4匹 Ra-08RF 窗口式冷氣機','RA-08RF',{}) is allowed

def test_filter_diagnostics(capsys):
    rows=[dict(title=t,price=2150,nindex='hk_shop') for t in [
        '全新 未開箱 日立 3/4匹 Ra-08RF 窗口式冷氣機',
        'RA-08RF 窗口機 行貨','全新 RA-13RF 窗口機','全新 RA-08RF 窗口機 隔塵網']]
    assert fetch_biggo._extract_price({'list':rows},'RA-08RF')['price']=='$2,150起'
    text=capsys.readouterr().out
    assert '日立' not in text
    assert json.loads(text.split('BigGo offers ')[-1])['rejected']=={
        'new-unconfirmed':1,'different-model':1,'excluded-product':1}
