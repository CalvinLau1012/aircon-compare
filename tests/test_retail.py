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
