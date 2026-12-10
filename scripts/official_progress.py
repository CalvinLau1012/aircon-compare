"""Retain per-model observations separately from the complete publication snapshot."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from crawl_utils import norm_model


def retain(database, root, receipt):
    if receipt.get('failures') or not receipt.get('safeToContinue'):
        raise ValueError('cannot retain a failed observation')
    targets = {norm_model(model): model for model in receipt['targetModels']}
    rows = []
    for script in receipt['scripts']:
        if not script['markerValid'] or script['returncode']:
            raise ValueError('invalid script receipt')
        if not script['receipt']['covers']:
            continue
        raw = (Path(root) / script['output']).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != script['stagedOutputHash'].removeprefix('sha256:'):
            raise ValueError('staged output changed')
        entries = json.loads(raw)
        covered = {norm_model(m) for m in script['receipt']['covers']}
        items = entries.items() if isinstance(entries, dict) else (
            (entry.get('model', ''), entry) for entry in entries)
        for name, entry in items:
            key = norm_model(name)
            if key not in targets or key not in covered:
                continue
            evidence = entry.get('sourceEvidence') or {}
            fields = evidence.get('fields')
            url = urlsplit(evidence.get('url', ''))
            if (not isinstance(fields, dict) or not fields
                    or norm_model(evidence.get('model', '')) != key
                    or url.scheme != 'https' or not url.hostname
                    or url.hostname != evidence.get('host')
                    or not re.fullmatch('[a-f0-9]{64}', evidence.get('rawSha256', ''))
                    or not evidence.get('fetchedAt')
                    or any(entry.get(k) != v for k, v in fields.items())):
                continue
            stamp = datetime.fromisoformat(evidence['fetchedAt'].replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                continue
            rows.append((targets[key], digest, json.dumps(evidence, sort_keys=True)))
    with closing(sqlite3.connect(database)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS observations(
            model TEXT, output_hash TEXT, evidence TEXT,
            PRIMARY KEY(model, output_hash, evidence))''')
        db.executemany('INSERT OR IGNORE INTO observations VALUES (?, ?, ?)', rows)
    return len(rows)
