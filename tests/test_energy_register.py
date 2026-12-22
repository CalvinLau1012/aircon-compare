from generate_html import apply_registered_energy


def test_registration_overrides_static_energy(tmp_path):
    f = tmp_path / 'energy.csv'
    line = 'Carrier,CHK18EAVX,U2-C220139,,1,546,5.30,4.7731\n'
    f.write_text(line, encoding='utf8')
    m = dict(brand='Carrier 開利', model='CHK18EAVX', kw='5.28', cspf='4.7763')
    apply_registered_energy([m], f)
    assert (m['kw'], m['cspf']) == ('5.30', '4.7731')
    f.write_text(line + line.replace('5.30', '6.00'), encoding='utf8')
    apply_registered_energy([m], f)
    assert m['energy_pending'] and m['kw'] == '5.30'
