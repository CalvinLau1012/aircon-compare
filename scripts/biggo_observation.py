"""Private, append-only product responses. No credentials, headers or HTTP error bodies."""
import hashlib
import json
import os
from pathlib import Path
import re
import threading
from datetime import datetime, timezone

import fetch_biggo as fetch
from price_utils import rejection_evidence


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _write(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())


def _json(path, doc):
    _write(path, json.dumps(doc, ensure_ascii=False, sort_keys=True, allow_nan=False).encode())


def _safe(raw, data):
    # Never archive an authentication envelope or reflected credentials.
    text = json.dumps(data, ensure_ascii=False)
    if re.search(r'"(?:access[_-]?token|refresh[_-]?token|client[_-]?secret|authorization|password|cookie|api[_-]?key)"\s*:|\bBearer\s+\S+', text, re.I):
        return False
    secrets = (os.getenv('BIGGO_CLIENT_SECRET'), os.getenv('BIGGO_CLIENT_ID'), fetch._TOKEN.get('value'))
    return not any(s and (s.encode() in raw or s in text) for s in secrets)


def response_summary(data, rows):
    """Record provider hints privately. Counts and suggestions cannot validate an offer."""
    def count(key):
        value = data.get(key)
        return value if type(value) is int and value >= 0 else None

    suggested = data.get('is_suggest_query')
    return dict(returned=len(rows), reportedTotal=count('total'), reportedPages=count('total_page'),
                suggestedQuery=suggested if type(suggested) is bool else None)


def classify(model, data):
    rows = data.get('list') if isinstance(data, dict) else None
    decisions = fetch.offer_decisions(data, model) if isinstance(rows, list) else []
    for index, decision in enumerate(decisions):
        decision['row'] = index
        if 'reason' in decision:
            decision['evidence'] = rejection_evidence(rows[index], decision['reason'], model)
    valid = fetch._valid_search_payload(data)
    outcome = ('invalid-response' if not valid else 'empty' if not rows else
               'priced' if any('price' in d for d in decisions) else 'all-rejected')
    return dict(valid=valid, outcome=outcome, decisions=decisions,
                review=fetch.spread_reviews(decisions),
                response=response_summary(data, rows) if isinstance(rows, list) else None)


class Observation:
    def __init__(self, root, revision):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=False, exist_ok=False)
        self.revision = revision
        self.failed = False
        self.count = 0
        self.lock = threading.Lock()

    def record(self, model, attempt, status, raw, data):
        with self.lock:
            self.count += 1
            name = '%04d' % self.count
        try:
            meta = dict(model=model, attempt=attempt, status=status, revision=self.revision,
                        query=fetch.unit_search_query(model), at=datetime.now(timezone.utc).isoformat(),
                        sha256=_sha(raw) if raw is not None else None, archived=False)
            if isinstance(data, dict) and isinstance(data.get('list'), list):
                if not _safe(raw, data):
                    raise ValueError('unsafe response')
                _write(self.root / (name + '.raw'), raw)
                meta['archived'] = True
            result = classify(model, data)
            if raw is None:
                result['outcome'] = 'transport' if status is None else 'http-error'
            _json(self.root / (name + '.json'), dict(meta, **result))
        except Exception:
            self.failed = True
            raise RuntimeError('private observation write failed') from None

    def seal(self, expected):
        if self.failed or self.count != expected:
            raise ValueError('observation count mismatch')
        summary = verify(self.root, expected, self.revision, sealed=False)
        _json(self.root / 'manifest.json', summary)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return _sha((self.root / 'manifest.json').read_bytes())


def verify(root, expected, revision, *, sealed=True, replay=True):
    root = Path(root)
    files = {}
    for n in range(1, expected + 1):
        path = root / ('%04d.json' % n)
        payload = path.read_bytes()
        files[path.name] = _sha(payload)
        meta = json.loads(payload)
        if meta['revision'] != revision or meta['valid'] and not meta['archived']:
            raise ValueError('observation revision or payload mismatch')
        if meta['archived']:
            raw_path = path.with_suffix('.raw')
            raw = raw_path.read_bytes()
            files[raw_path.name] = _sha(raw)
            if files[raw_path.name] != meta['sha256']:
                raise ValueError('response hash mismatch')
            if replay:
                current = classify(meta['model'], json.loads(raw))
                if any(meta[k] != value for k, value in current.items()):
                    raise ValueError('observation replay mismatch')
    manifest = dict(schema=1, revision=revision, searches=expected, files=files)
    if sealed and json.loads((root / 'manifest.json').read_bytes()) != manifest:
        raise ValueError('observation manifest mismatch')
    if {p.name for p in root.iterdir()} != set(files) | ({'manifest.json'} if sealed else set()):
        raise ValueError('unexpected observation file')
    return manifest
