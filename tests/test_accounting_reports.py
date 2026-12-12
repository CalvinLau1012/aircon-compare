import datetime as dt
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import price_cycle
import private_price_store as store


@pytest.mark.parametrize('utc,month', [
    ('2026-12-31T15:59:59', '2026-12'), ('2026-12-31T16:00:00', '2027-01'),
    ('2026-12-31T16:30:00', '2027-01'), ('2026-12-31T23:59:59', '2027-01'),
    ('2027-01-01T00:00:00', '2027-01'), ('2027-01-31T16:00:00', '2027-02'),
])
def test_month(utc, month, monkeypatch):
    now = dt.datetime.fromisoformat(utc).replace(tzinfo=dt.timezone.utc)
    monkeypatch.delenv('AIRCON_ACCOUNT_REQUEST_CAP', raising=False)
    monkeypatch.delenv('AIRCON_ACCOUNT_WINDOW', raising=False)
    assert store.local_policy(now) == (month, None)
    monkeypatch.setenv('AIRCON_ACCOUNT_WINDOW', 'explicit')
    assert store.local_policy(now) == ('explicit', None)


def test_one_clock_after_write_lock(tmp_path, monkeypatch):
    path = tmp_path / 'legacy.db'
    store.prepare(path, {store.MIGRATION_PATH: b'{"firstMonth":"2027-01"}'})
    monkeypatch.delenv('AIRCON_ACCOUNT_REQUEST_CAP', raising=False)
    monkeypatch.delenv('AIRCON_ACCOUNT_WINDOW', raising=False)
    real = price_cycle.hkt_now
    clock = iter([dt.datetime(2027, 1, 1, tzinfo=price_cycle.HKT)])
    with closing(sqlite3.connect(path)) as db:
        def now(t=None):
            assert db.in_transaction
            return real(t if t is not None else next(clock))
        monkeypatch.setattr(price_cycle, 'hkt_now', now)
        store.charge_attempt(db, 'private', 'token', '1'*32, allocation=store.local_policy)
        assert db.execute('SELECT window_id FROM attempts').fetchone() == ('2027-01',)


def test_concurrent_reports(tmp_path):
    path = tmp_path / 'legacy.db'
    store.prepare(path, {})
    barrier = Barrier(2)

    def submit(status):
        with closing(sqlite3.connect(path)) as db:
            barrier.wait(timeout=10)
            return store.append_batch_report(db, '123:1', status, 0, 0)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit, ['completed', 'limited'])) == ['needs-review', 'recorded']
    with closing(sqlite3.connect(path)) as db:
        original, = db.execute('SELECT status FROM batch_reports').fetchone()
        conflict, = db.execute('SELECT status FROM batch_report_conflicts').fetchone()
        assert {original, conflict} == {'completed', 'limited'}
        assert store.append_batch_report(db, '123:1', original, 0, 0) == 'recorded'
        assert store.append_batch_report(db, '123:1', conflict, 0, 0) == 'needs-review'
        assert db.execute('SELECT count(*) FROM batch_report_conflicts').fetchone() == (1,)
        assert store.append_batch_report(db, '123:2', conflict, 0, 0) == 'recorded'


def test_counts_and_ambiguous_history(tmp_path):
    path = tmp_path / 'history.db'
    store.prepare(path, {})
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute("INSERT INTO attempts(owner,kind,attempt,window_id,batch) VALUES ('public','search','x','a','123:1')")
        assert store.append_batch_report(db, '123:1', 'other', 0, 1) == 'recorded'
        assert store.append_batch_report(db, '123:1', 'other', 0, 0) == 'needs-review'
        with pytest.raises(ValueError):
            store.append_batch_report(db, '123:1', 'other', 0, 2)
        with db:
            db.execute("INSERT INTO batch_reports VALUES ('123:1','completed',0,1)")
        before = db.execute('SELECT * FROM batch_reports ORDER BY rowid').fetchall()
        assert store.append_batch_report(db, '123:1', 'other', 0, 1) == 'needs-review'
        assert db.execute('SELECT * FROM batch_reports ORDER BY rowid').fetchall() == before
