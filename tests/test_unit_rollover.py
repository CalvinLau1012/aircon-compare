"""A cold month is not an unavailable provider or an already-applied receipt."""
import hashlib
import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import price_cycle as pc
import private_price_store as store


@pytest.mark.parametrize('case', [
    'empty','opening','active','last-month','wrong-month','bad-digest','invalid-transition',
    'damaged-post','missing-archive','lost-stage','needs-review','wrong-cycle',
])
def test_verified_monthly_wait(monkeypatch, case):
    digest = 'sha256:'+'a'*64
    old = dict(formatVersion=pc.SCHEMA_VERSION,protocol=pc.PROTOCOL,cycle='2026-12-01:7/7',
               month='2026-12',startedAt='2026-12-01',stage=7,status='completed',
               cycleBaseHash=digest,initialBaseHash=digest,lastBundleHash=digest)
    hashes = {name:digest for name in ('biggo_prices.json','model_status.json','model_blacklist.json')}
    identity = dict(cycleId=old['cycle'],stage=7,bundleHash=digest)
    receipt = dict(identity, ok=True,postStateVerified=True,newSnapshotHash=digest,
                   verifiedPost=dict(hashes,**identity))
    receipt['receiptId']='sha256:'+hashlib.sha256(json.dumps(receipt,sort_keys=True).encode()).hexdigest()
    archive = dict(firstMonth='2027-01',baselineMonth='2026-12',anchor=old,postHashes=hashes,receipt=receipt)
    transition = json.loads(pc.transition_ack_bytes('a'*40,'b'*40,digest,digest))
    anchor = None
    state = None
    if case in ('opening','active','lost-stage','needs-review','wrong-cycle'):
        anchor = dict(old, month='2027-01',startedAt='2027-01-01',cycle='2027-01-01:1/7',
                      stage=1 if case=='lost-stage' else 0,status='active')
    if case in ('active','needs-review','wrong-cycle'):
        state = dict(status='needs_review' if case=='needs-review' else 'active',stage=1,
                     cycleId='wrong' if case=='wrong-cycle' else anchor['cycle'])
    if case == 'wrong-month':
        archive['firstMonth']='2026-12'
    if case == 'bad-digest':
        receipt['receiptId']=digest
    if case == 'invalid-transition':
        transition['oldEntryStopped']=False
    if case == 'damaged-post':
        hashes['model_status.json']='sha256:'+'b'*64
    class Contents:
        def get_file(self, path):
            assert path == store.MIGRATION_PATH
            return (None if case=='missing-archive' else json.dumps(archive).encode()), 'rev'
    monkeypatch.setattr(pc,'cycle_month',lambda:'2026-12' if case=='last-month' else '2027-01')
    monkeypatch.setattr(pc,'_read_store',lambda s:(anchor,'rev',transition))
    outcome=store._opening_pending(Contents(),state)
    assert outcome == (store.pending_packet('2027-01') if case in ('empty','opening','active') else None)


@pytest.mark.parametrize('case', ['empty','wrong-month','extra-key','offline','409'])
def test_pending_needs_explicit_current_reply(monkeypatch,tmp_path,case):
    import sync_biggo_completed as sync
    import receive_completed_chain as chain
    monkeypatch.setattr(chain, 'ROOT', tmp_path)
    monkeypatch.setattr(pc,'cycle_month',lambda:'2027-01')
    monkeypatch.setenv('AIRCON_PRIVATE_USAGE_URL','https://example.invalid')
    monkeypatch.setattr(sync.coord.CoordinatorConfig,'from_env', lambda:None)
    seen=[]
    def request(path, payload):
        seen.append(path)
        if path == '/recovery':
            return {'status': 'none'}
        if case=='offline':
            raise TimeoutError()
        if case=='409':
            raise store.PrivateServiceUnavailable('409')
        packet=store.pending_packet('2026-12' if case=='wrong-month' else '2027-01')
        if case=='extra-key':
            packet.update(files={})
        return packet
    monkeypatch.setattr(store,'request_private',request)
    if case=='empty':
        chain.main()
        assert seen==['/chain', '/recovery']
    report=tmp_path/'result.json'
    rc=sync.main(['--report',str(report),'--degraded-exit-zero'])
    data=json.loads(report.read_text())
    assert seen[-1]=='/completed' and data['ok'] is False and data['applied'] is False
    assert (rc,data['reason']) == ((0,'remote-not-completed') if case=='empty' else (2,'private-export-unavailable'))
