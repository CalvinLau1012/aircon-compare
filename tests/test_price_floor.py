import pytest
import fetch_biggo as f
import price_utils as p
import generate_html as g

MODEL = 'RA-08RF'

def item(amount, extra=''):
    return dict(title='全新 RA-08RF 窗口冷氣機 '+extra, price=amount, nindex='hk_ec_yoho', currency='HKD')

@pytest.mark.parametrize('amount', [1, 499, 500, 999, 1000, 1199, 1199.99, '1199.999999999999999'])
def test_low_valid_amount_is_a_filter(amount, monkeypatch, capsys):
    data={'list':[item(amount)]}
    monkeypatch.setattr(f, '_api_search', lambda model: (data,True))
    monkeypatch.setattr(f, '_FILTERED_MODELS',set())
    monkeypatch.setattr(f, '_ACQUISITIONS',{})
    assert f._search_tri_state(MODEL)==(MODEL,None,True)
    assert f._lifecycle_results([], [MODEL])==[]
    assert 'below-minimum' in capsys.readouterr().out
    assert p.num_price(amount) is None

@pytest.mark.parametrize('amount', [None, False, 0, -1, 'NaN', 'Infinity','abc',1000000])
def test_malformed_still_invalid(amount):
    assert f._invalid_offer(item(amount))

@pytest.mark.parametrize('extra',['遙控器','安裝架','電源線','顯示板','導風板','窗框','樣板','示範品','95新','用了一年','二手','pre-loved'])
def test_high_price_cannot_qualify_parts(extra):
    assert not f._extract_price({'list':[item(1730,extra)]},MODEL)

def test_mixed_quotes_and_legacy():
    data={'list':[item(1199.99),item('1200'),item(1479),item(1699,'包安裝')]}
    result=f._extract_price(data,MODEL)
    assert result['price']=='$1,200-1,479'
    assert result['merchants']==2
    result['quotes'].append(dict(amount=999,matchedTitle=item(999)['title'],nindex='hk_ec_yoho'))
    assert p.verified_amounts(result,MODEL)==[1200,1479,1699]
    assert g.best_price(MODEL,{MODEL:result},{},{})=='$1,200-1,479'
    for value in ['$999','$1,199起','$999-2,500']:
        assert not p.verified_price(dict(price=value,matchedTitle=item(999)['title']),MODEL)
    assert p.snapshot_amount('$1,200起')==1200
    assert p.num_price(1200.51)==1201
