"""Offline preparation of private coordinator storage and isolated public usage records."""
import argparse
import hashlib
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

MIGRATION_PATH = 'coordinator/private-migration-baseline.json'

SCHEMA = """
CREATE TABLE attempts(owner TEXT NOT NULL, kind TEXT NOT NULL, attempt TEXT PRIMARY KEY,
                      window_id TEXT NOT NULL, batch TEXT,
                      recorded_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE batch_reports(batch TEXT, status TEXT, tokens INTEGER, searches INTEGER,
                           PRIMARY KEY(batch, status, tokens, searches));
CREATE TABLE objects(path TEXT PRIMARY KEY, body BLOB NOT NULL, revision INTEGER NOT NULL);
CREATE TABLE history(path TEXT, revision INTEGER, message TEXT, digest TEXT,
                     PRIMARY KEY(path, revision));
CREATE TABLE usage_batches(owner TEXT NOT NULL, batch TEXT NOT NULL, window_id TEXT NOT NULL, reserved INTEGER NOT NULL,
                            used INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, PRIMARY KEY(owner, batch));
"""


def prepare(destination, objects):
    """Install an already verified private export without replacing an existing store."""
    destination = Path(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        path = Path(directory) / 'store'
        path.touch(mode=0o600)
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(SCHEMA)
            for key, body in objects.items():
                db.execute('INSERT INTO objects VALUES (?, ?, 1)', (key, body))
                db.execute('INSERT INTO history VALUES (?, 1, ?, ?)',
                           (key, 'private export', hashlib.sha256(body).hexdigest()))
        os.link(path, destination)


def report_usage(db, batch, used, status, *, owner):
    """Accept cumulative counts for an existing reservation. Retries are idempotent."""
    if owner not in ('private', 'public'):
        raise ValueError('invalid owner')
    if type(used) is not int or used < 0 or status not in ('running', 'completed', 'failed', 'limited'):
        raise ValueError('invalid usage report')
    with db:
        result = db.execute(
            """UPDATE usage_batches SET used=?, status=?
               WHERE owner=? AND batch=? AND used<=? AND reserved>=?
               AND (status='running' OR (status=? AND used=?))""",
            (used, status, owner, batch, used, used, status, used))
        if result.rowcount != 1:
            raise ValueError('unknown batch, inconsistent count or closed reservation')


def reserve_usage(db, batch, requested, allowance, *, window_id, owner):
    """Reserve against the shared allocation for one accounting window.

    The caller supplies the trusted window and allocation locally. Unsettled
    reservations count in full, including after a lost response or process exit.
    """
    if owner not in ('private', 'public'):
        raise ValueError('invalid owner')
    if not isinstance(window_id, str) or not window_id:
        raise ValueError('missing window')
    if not isinstance(batch, str) or not batch or len(batch) > 128:
        raise ValueError('invalid batch')
    if type(requested) is not int or requested < 1 or type(allowance) is not int or allowance < 0:
        raise ValueError('invalid allocation')
    with db:
        db.execute('BEGIN IMMEDIATE')
        previous = db.execute('SELECT reserved, status, window_id FROM usage_batches WHERE owner=? AND batch=?',
                              (owner, batch)).fetchone()
        if previous:
            if previous[0] != requested or previous[2] != window_id:
                raise ValueError('reservation mismatch')
            return previous[1]
        charged = charged_total(db, window_id)
        if charged + requested > allowance:
            raise ValueError('shared allocation exhausted')
        db.execute("INSERT INTO usage_batches VALUES (?, ?, ?, ?, 0, 'running')", (owner, batch, window_id, requested))
        return 'running'


def migration_hold(db, now=None):
    import json
    from price_cycle import cycle_month

    row = db.execute('SELECT body FROM objects WHERE path=?', (MIGRATION_PATH,)).fetchone()
    return bool(row and cycle_month(now) < json.loads(row[0])['firstMonth'])


def public_route(db, now=None):
    """Prefer a current private cycle and enforce the archived month's boundary."""
    import json
    import price_cycle

    row = db.execute('SELECT body FROM objects WHERE path=?', (MIGRATION_PATH,)).fetchone()
    if not row:
        return 'baseline-unavailable'
    baseline = json.loads(row[0])
    now = price_cycle.hkt_now(now)
    month = price_cycle.cycle_month(now)
    if month < baseline['firstMonth']:
        return 'migration-hold'
    row = db.execute('SELECT body FROM objects WHERE path=?', (price_cycle.ANCHOR_PATH,)).fetchone()
    if row:
        anchor = json.loads(row[0])
        if price_cycle.validate_anchor(anchor):
            raise ValueError('private anchor invalid')
        if anchor['month'] >= month:
            return 'private-cycle'
    # The private writer has priority until 01:00 HKT on the second.
    if now.day == 1 or (now.day == 2 and now.hour == 0):
        return 'private-priority-window'
    return 'direct'


def recovery_export(recovery_path, *, today=None):
    """Serve the validated observation-recovery overlay, or {'status': 'none'}."""
    import json
    import sys

    repo_root = str(Path(__file__).resolve().parent.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    import price_utils

    path = Path(recovery_path)
    if not path.exists():
        return {'status': 'none'}
    doc = json.loads(path.read_text(encoding='utf-8'))
    validated = price_utils.validate_price_recovery(
        doc, today=today, allow_retired=True, allow_expired=True)
    if not validated:
        return {'status': 'none'}
    return {'status': 'ok', 'recovery': validated}


def usage_app(database, secret, allocation, *, export_config=None):
    """WSGI endpoint behind TLS. Only local policy supplies the window and allowance."""
    import hmac
    import json

    if not secret or len(secret) < 32:
        raise ValueError('missing or short usage credential')
    uri = Path(database).as_uri() + '?mode=rw'

    def handle(env, respond):
        def reply(status, value):
            respond(status, [('Content-Type', 'application/json'), ('Cache-Control', 'no-store')])
            return [json.dumps(value).encode()]

        supplied = env.get('HTTP_AUTHORIZATION', '').encode()
        if not hmac.compare_digest(supplied, ('Bearer ' + secret).encode()):
            return reply('401 Unauthorized', {})
        if env.get('REQUEST_METHOD') != 'POST':
            return reply('405 Method Not Allowed', {})
        try:
            length = int(env.get('CONTENT_LENGTH') or 0)
            if not 0 < length <= 1024:
                raise ValueError('invalid length')
            data = json.loads(env['wsgi.input'].read(length))
            if not isinstance(data, dict):
                raise ValueError('invalid request')
            path = env.get('PATH_INFO')
            if path in ('/completed', '/chain') and not data and export_config is not None:
                if Path(export_config.local_db) != Path(database):
                    raise ValueError('export database mismatch')
                export = chain_export if path == '/chain' else completed_export
                return reply('200 OK', export(export_config))
            if path == '/recovery' and not data:
                return reply('200 OK', recovery_export(Path(database).parent / 'price_recovery.json'))
            with closing(sqlite3.connect(uri, uri=True)) as db:
                if path == '/public-route' and not data:
                    return reply('200 OK', {'route': public_route(db)})
                if path == '/attempt' and set(data) == {'kind', 'attempt', 'batch'}:
                    charge_attempt(db, 'public', data['kind'], data['attempt'], allocation=allocation, batch=data['batch'])
                    return reply('200 OK', {'status': 'charged', 'attempt': data['attempt']})
                if path == '/batch-status' and set(data) == {'batch', 'status', 'token', 'search'}:
                    status = append_batch_report(db, **data)
                    return reply('200 OK', {'status': status})
                if path == '/reserve' and set(data) == {'batch', 'requested'}:
                    window, allowance = allocation()
                    status = reserve_usage(db, **data, window_id=window, allowance=allowance, owner='public')
                elif path == '/report' and set(data) == {'batch', 'used', 'status'}:
                    report_usage(db, **data, owner='public')
                    status = data['status']
                else:
                    return reply('400 Bad Request', {})
        except (ValueError, TypeError, sqlite3.ProgrammingError):
            return reply('409 Conflict', {})
        except sqlite3.Error:
            return reply('503 Service Unavailable', {})
        return reply('200 OK', {'status': status})

    return handle


def charge_attempt(db, owner, kind, attempt, window=None, allowance=None, *, batch=None, allocation=None):
    """Charge before dispatch. A lost acknowledgement cannot permit a second call."""
    import uuid

    if owner not in ('private', 'public') or kind not in ('token', 'search'):
        raise ValueError('invalid attempt')
    if not isinstance(attempt, str) or uuid.UUID(attempt).hex != attempt:
        raise ValueError('invalid attempt id')
    if owner == 'public' and not valid_public_batch(batch):
        raise ValueError('invalid public batch')
    from price_cycle import hkt_now

    with db:
        db.execute('BEGIN IMMEDIATE')
        # Read the clock once after acquiring the lock, even across midnight.
        now = hkt_now()
        if allocation is not None:
            if window is not None or allowance is not None:
                raise ValueError('ambiguous accounting policy')
            window, allowance = local_policy(now) if allocation is local_policy else allocation()
        if not window or (allowance is not None and (type(allowance) is not int or allowance < 0)):
            raise ValueError('invalid accounting policy')
        if owner == 'public':
            if public_route(db, now) != 'direct':
                raise ValueError('public provider phase not eligible')
        elif migration_hold(db, now):
            raise ValueError('migration month is archived')
        if allowance is not None and charged_total(db, window) >= allowance:
            raise ValueError('allocation exhausted')
        db.execute('INSERT INTO attempts(owner, kind, attempt, window_id, batch) VALUES (?, ?, ?, ?, ?)',
                   (owner, kind, attempt, window, batch))


def valid_public_batch(batch):
    return isinstance(batch, str) and re.fullmatch(r'[1-9][0-9]{0,19}:[1-9][0-9]{0,9}', batch)


def public_batch():
    batch = os.environ['GITHUB_RUN_ID'] + ':' + os.environ['GITHUB_RUN_ATTEMPT']
    if not valid_public_batch(batch):
        raise ValueError('invalid public run identity')
    return batch


def append_batch_report(db, batch, status, token, search):
    if (not valid_public_batch(batch) or status not in ('completed', 'limited', 'other')
            or any(type(n) is not int or n < 0 for n in (token, search))):
        raise ValueError('invalid batch report')
    with db:
        db.execute('BEGIN IMMEDIATE')
        counts = dict(db.execute(
            "SELECT kind, COUNT(*) FROM attempts WHERE owner='public' AND batch=? GROUP BY kind",
            (batch,)))
        if token > counts.get('token', 0) or search > counts.get('search', 0):
            raise ValueError('report exceeds recorded attempts')
        # Legacy databases may contain multiple outcomes. Never guess a winner.
        previous = db.execute(
            'SELECT status, tokens, searches FROM batch_reports WHERE batch=?', (batch,)
        ).fetchall()
        if not previous:
            db.execute('INSERT INTO batch_reports VALUES (?, ?, ?, ?)', (batch, status, token, search))
        elif previous != [(status, token, search)]:
            db.execute('''CREATE TABLE IF NOT EXISTS batch_report_conflicts(
                batch TEXT NOT NULL, status TEXT NOT NULL, tokens INTEGER NOT NULL,
                searches INTEGER NOT NULL, recorded_at TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(batch, status, tokens, searches))''')
            db.execute('''INSERT INTO batch_report_conflicts(batch, status, tokens, searches)
                          VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING''', (batch, status, token, search))
            return 'needs-review'
        return 'recorded'


def charged_total(db, window):
    reserved = db.execute("""SELECT COALESCE(SUM(
        CASE WHEN status='running' THEN reserved ELSE used END), 0)
        FROM usage_batches WHERE window_id=? OR status='running'""", (window,)).fetchone()[0]
    attempts = db.execute('SELECT COUNT(*) FROM attempts WHERE window_id=?', (window,)).fetchone()[0]
    return reserved + attempts


def local_policy(now=None):
    from price_cycle import cycle_month

    limit = os.environ.get('AIRCON_ACCOUNT_REQUEST_CAP')
    window = os.environ.get('AIRCON_ACCOUNT_WINDOW')
    if limit is not None and not window:
        raise ValueError('configured cap requires an explicit accounting window')
    return window or cycle_month(now), int(limit) if limit else None


class PrivateServiceUnavailable(OSError):
    pass


def request_private(path, payload):
    import http.client
    import json
    from urllib.parse import urlsplit

    endpoint = urlsplit(os.environ['AIRCON_PRIVATE_USAGE_URL'])
    secret = os.environ['AIRCON_PRIVATE_USAGE_SECRET']
    if (endpoint.scheme != 'https' or not endpoint.hostname or endpoint.username
            or endpoint.query or endpoint.fragment or len(secret) < 32):
        raise ValueError('invalid private endpoint')
    with closing(http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=12)) as conn:
        conn.request('POST', endpoint.path.rstrip('/') + path, json.dumps(payload),
                     {'Authorization': 'Bearer ' + secret, 'Content-Type': 'application/json',
                      'User-Agent': 'Aircon-Price-Accounting/1.0 (+https://github.com/CalvinLau1012/aircon-compare)'})
        response = conn.getresponse()
        if response.status in (409, 502, 503, 504):
            raise PrivateServiceUnavailable(f'private endpoint returned HTTP {response.status}')
        if response.status != 200:
            raise ValueError(f'private endpoint returned HTTP {response.status}')
        max_size = 64 * 1024 * 1024
        body = response.read(max_size + 1)
        if len(body) > max_size:
            raise ValueError('private response is too large')
        return json.loads(body)


def account_before_dispatch(kind):
    import uuid

    database = os.environ.get('AIRCON_BIGGO_LOCAL_DB')
    remote = os.environ.get('AIRCON_PRIVATE_USAGE_URL')
    attempt = uuid.uuid4().hex
    if database and remote:
        raise ValueError('ambiguous accounting role')
    if database:
        with closing(sqlite3.connect(Path(database).as_uri() + '?mode=rw', uri=True)) as db:
            charge_attempt(db, 'private', kind, attempt, allocation=local_policy)
    elif remote:
        result = request_private('/attempt', {'kind': kind, 'attempt': attempt, 'batch': public_batch()})
        if result != {'status': 'charged', 'attempt': attempt}:
            raise ValueError('missing accounting acknowledgement')
    else:
        raise ValueError('missing accounting endpoint')


def pending_packet(month):
    return {'status': 'awaiting-first-completion', 'month': month}


def _opening_pending(store, state):
    """Only a verified rollover with no completed new stage may report pending."""
    import json
    import price_cycle as pc

    raw, _ = store.get_file(MIGRATION_PATH)
    if not raw:
        return None
    archive = json.loads(raw)
    month = pc.cycle_month()
    initial = archive.get('firstMonth')
    if not pc.valid_month(initial) or month < initial:
        return None
    anchor, _, transition = pc._read_store(pc.CoordinatorAnchorStore(store))
    old = archive.get('anchor')
    receipt = archive.get('receipt')
    hashes = archive.get('postHashes')
    if not isinstance(receipt, dict) or not isinstance(hashes, dict):
        return None
    prices = hashes.get('biggo_prices.json')
    post = receipt.get('verifiedPost')
    if (not prices or not isinstance(post, dict) or set(hashes) != {
            'biggo_prices.json', 'model_status.json', 'model_blacklist.json'}
            or any(post.get(key) != value for key, value in hashes.items())):
        return None
    if (pc.validate_anchor(old) or old['status'] != 'completed'
            or archive.get('baselineMonth') != old['month'] or not old.get('lastBundleHash')
            or pc.validate_transition(transition, initial_base=prices)
            or receipt.get('ok') is not True or receipt.get('postStateVerified') is not True
            or receipt.get('stage') != old['stage'] or receipt.get('cycleId') != old['cycle']
            or any(post.get(k) != receipt[k] for k in ('cycleId', 'stage', 'bundleHash') if k in receipt)
            or receipt.get('bundleHash') != old.get('lastBundleHash')
            or receipt.get('newSnapshotHash') != prices):
        return None
    year, number = map(int, old['month'].split('-'))
    if initial != f'{year + (number == 12):04d}-{number % 12 + 1:02d}':
        return None
    body = {k: v for k, v in receipt.items() if k != 'receiptId'}
    digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if receipt.get('receiptId') != 'sha256:' + digest:
        return None
    if anchor is not None and (pc.validate_anchor(anchor) or anchor['stage'] != 0
                               or anchor['status'] != 'active' or anchor['month'] != month
                               or anchor.get('cycleBaseHash') != prices):
        return None
    if state is not None and (not anchor or state.get('status') != 'active'
                              or state.get('cycleId') != anchor['cycle'] or state.get('stage') != 1):
        return None
    return pending_packet(month)


def completed_export(config):
    """Serve only the four verified bundle objects and their binding identifiers."""
    import base64
    import biggo_coordinator as coord

    if not config.local_db:
        raise ValueError('local database required')
    store = coord.open_contents(config)
    state, revision = store.read_state()
    if not state or state['status'] != 'completed':
        pending = _opening_pending(store, state)
        if pending and store.read_state()[1] == revision:
            return pending
        raise ValueError('no completed batch')
    client = coord.CoordinatorClient(store, 'export')
    client.state = state
    bundle = client.import_bundle(state['cycleId'], state['stage'])
    if state.get('bundleHash') != bundle['bundleHash']:
        raise ValueError('invalid completed bundle binding')
    paths, _ = client._import_paths(state['cycleId'], state['stage'])
    files = {}
    for path in paths.values():
        body, _ = store.read_snapshot(path)
        files[path] = base64.b64encode(body).decode('ascii')
    if store.read_state()[1] != revision:
        raise ValueError('batch changed during export')
    keys = ('status', 'cycleId', 'stage', 'snapshotHash', 'snapshotPath',
            'stageResultHash', 'stageResultPath', 'bundleHash')
    return {'state': {key: state[key] for key in keys}, 'files': files}


class ReceivedBundle:
    """Read-only adapter for the existing ordered, hash-verified receiver."""

    def __init__(self, config, packet):
        import base64
        import biggo_coordinator as coord

        self.config = config
        self.state = packet['state']
        self.anchor = packet.get('anchor')
        stages = self.state['stage'] if self.anchor else 1
        if type(stages) is not int or not 1 <= stages <= 7:
            raise ValueError('invalid stage count')
        if self.state['status'] != 'completed' or len(packet['files']) != 4 * stages:
            raise ValueError('invalid export')
        self.files = {key: base64.b64decode(value, validate=True)
                      for key, value in packet['files'].items()}
        client = coord.CoordinatorClient(self, 'receive')
        client.state = self.state
        bundle = client.import_bundle(self.state['cycleId'], self.state['stage'])
        if bundle['bundleHash'] != self.state['bundleHash']:
            raise ValueError('bundle digest mismatch')

    def read_state(self):
        return self.state, self.state['bundleHash']

    def get_file(self, path):
        import json
        import price_cycle

        if path == price_cycle.ANCHOR_PATH and self.anchor:
            return json.dumps(self.anchor).encode(), self.state['bundleHash']
        if path == price_cycle.TRANSITION_PATH:
            return None, None
        raise ValueError('unsupported private export object')

    def read_snapshot(self, path):
        return self.files.get(path), None


def chain_export(config):
    """Export one complete month-to-date chain, without private transition credentials."""
    import base64
    import biggo_coordinator as coord
    import price_cycle

    packet = completed_export(config)
    if packet == pending_packet(price_cycle.cycle_month()):
        return packet
    state = packet['state']
    store = coord.open_contents(config)
    anchors = price_cycle.CoordinatorAnchorStore(store)
    anchor, revision, transition = price_cycle._read_store(anchors)
    if (price_cycle.validate_anchor(anchor) or anchor['cycle'] != state['cycleId']
            or anchor['stage'] != state['stage']):
        raise ValueError('monthly anchor is not at the completed stage')
    client = coord.CoordinatorClient(store, 'export')
    price_cycle._stage_chain(client, anchor['startedAt'], anchor['stage'], transition, anchor, state)
    for stage in range(1, anchor['stage']):
        cycle = price_cycle._anchor_cycle(anchor['startedAt'], stage)
        for path in client._bundle_paths(cycle).values():
            body, _ = store.read_snapshot(path)
            packet['files'][path] = base64.b64encode(body).decode('ascii')
    if anchors.read_raw()[1] != revision:
        raise ValueError('anchor changed during export')
    packet['anchor'] = anchor
    return packet


def archived_baseline(contents, root):
    """Recheck the archived receipt against the private material on disk."""
    import json
    from seed_private_price_store import verified_baseline

    raw, _ = contents.get_file(MIGRATION_PATH)
    if not raw:
        return None
    archive = json.loads(raw)
    anchor, receipt, hashes = verified_baseline(Path(root))
    if anchor['cycle'] != archive['anchor']['cycle'] or hashes != archive['postHashes']:
        raise ValueError('archived baseline diverged')
    if receipt['bundleHash'] != archive['receipt']['bundleHash']:
        raise ValueError('archived bundle identity diverged')
    return archive['receipt']


def application_from_env():
    """Construct the private WSGI application using the local database only."""
    import biggo_coordinator as coord

    config = coord.CoordinatorConfig.from_env()
    if not config or not config.local_db or os.environ.get('AIRCON_PRIVATE_USAGE_URL'):
        raise ValueError('private local coordinator required')
    return usage_app(config.local_db, os.environ['AIRCON_PRIVATE_USAGE_SECRET'],
                     local_policy, export_config=config)


def report_status(doc):
    # Acknowledgement category only. Never change provider cooldown or alert state.
    if doc.get('status') in ('completed', 'completed-recovered', 'completed-idempotent-applied'):
        return 'completed'
    smoke = doc.get('smoke') or {}
    if (doc.get('cooldownUntil') or doc.get('status') == 'skip-cooldown'
            or doc.get('smokeReason') == 'rate-limit'
            or (isinstance(smoke, dict) and smoke.get('reason') == 'rate-limit')):
        return 'limited'
    return 'other'


def main():
    """Run the authenticated service on loopback behind the private TLS proxy."""
    from wsgiref.simple_server import make_server

    parser = argparse.ArgumentParser(description=main.__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--port', type=int)
    group.add_argument('--report-status', type=Path)
    group.add_argument('--public-route', action='store_true')
    options = parser.parse_args()
    if options.public_route:
        if not os.environ.get('AIRCON_PRIVATE_USAGE_URL'):
            print('legacy')
        else:
            try:
                result = request_private('/public-route', {})
            except (OSError, ValueError):
                result = {}
            print('direct' if result.get('route') == 'direct' else 'receive-only')
        return
    if options.report_status:
        import json

        doc = json.loads(options.report_status.read_text())
        requests = doc.get('requests') or {}
        status = report_status(doc)
        result = request_private('/batch-status', dict(
            batch=public_batch(), status=status, token=requests.get('token', 0),
            search=requests.get('search', 0)))
        if result == {'status': 'needs-review'}:
            print('::warning::Conflicting BigGo batch report saved for review')
        elif result != {'status': 'recorded'}:
            raise ValueError('missing batch report acknowledgement')
        return
    with make_server('127.0.0.1', options.port, application_from_env()) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
