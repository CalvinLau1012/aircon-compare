import sqlite3
from contextlib import closing

from crawl_utils import reviewed_gree_specs
from scripts import discover_official_links as discovery


def test_reviewed_catalogue_requires_brand_model_and_registration():
    spec = reviewed_gree_specs('格力', 'GWA2107BR', 'U2-C200116')
    assert spec['size'] == '350×450×580'
    assert spec['weight'] == '29.5kg'
    assert 'energy' not in spec and 'warranty' not in spec
    assert not reviewed_gree_specs('格力', 'GWA2107BM', 'U2-C200116')
    assert not reviewed_gree_specs('格力', 'GWA2107BR', 'U2-C200117')
    assert not reviewed_gree_specs('其他', 'GWA2107BR', 'U2-C200116')


def test_retry_does_not_block_new_models(monkeypatch):
    calls = []

    def scan(seed, models):
        calls.append(models)
        yield {'links': 1, 'candidates': {}}

    monkeypatch.setattr(discovery, 'discover', scan)
    with closing(sqlite3.connect(':memory:')) as db:
        discovery.scan_due(db, {'brand': ['A']})
        discovery.scan_due(db, {'brand': ['A', 'B']})
    assert calls == [['A'], ['B']]
