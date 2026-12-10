"""Find review candidates directly on HK supplier sites, without changing verified data."""
import argparse
import csv
import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from collections import defaultdict, deque
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import http.client

GILMAN = 'www.gilman-group.com/sitemap.xml'
SOURCES = {
    '格力': GILMAN, '三菱重工': GILMAN,
    '樂信牌': 'www.rasonicshop.hk/sitemap.xml',
    '海信': 'www.hisense.com.hk/wp-sitemap.xml',
    'Panasonic': 'www.panasonic.hk/zh-cht/',
    '開利': 'www.century-carrier.com/',
    "Comfee'": 'www.feelcomfee.com/hk/products/air-conditioner',
    '白朗': 'www.brandt.com.hk/',
}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.links.append(dict(attrs).get('href') or '')


def matching_units(model, url):
    path = unquote(urlsplit(url).path).upper()
    hits = []
    for unit in model.upper().split('/'):
        unit = unit.strip()
        if unit and re.search(r'(?<![A-Z0-9])' + re.escape(unit) + r'(?![A-Z0-9])', path):
            hits.append(unit)
    return hits


def discover(seed, models):
    pending = deque(['https://' + seed])
    seen = set()
    host = seed.split('/')[0]
    while pending and len(seen) < 40:
        url = pending.popleft()
        if url in seen:
            continue
        seen.add(url)
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.netloc != host:
            yield dict(url=url, error='outside supplier host')
            continue
        try:
            with closing(http.client.HTTPSConnection(host, timeout=12)) as connection:
                path = parsed.path + ('?' + parsed.query if parsed.query else '')
                connection.request('GET', path)
                response = connection.getresponse()
                if response.status in (301, 302, 303, 307, 308) and response.getheader('Location'):
                    pending.append(urljoin(url, response.getheader('Location')))
                    continue
                if response.status != 200:
                    raise OSError(f'HTTP {response.status}')
                content = response.read(8000001)
                if len(content) > 8000000:
                    raise OSError('catalogue size limit exceeded')
        except (OSError, http.client.HTTPException) as exc:
            yield dict(url=url, error=str(exc))
            continue
        body = content.decode('utf-8', errors='replace')
        parser = Links()
        parser.feed(body)
        links = re.findall(r'<loc>([^<]+)</loc>', body) + parser.links
        hits = defaultdict(list)
        for link in sorted(set(links)):
            target = urljoin(url, link.replace('&amp;', '&'))
            parts = urlsplit(target)
            if parts.scheme != 'https' or parts.netloc != host:
                continue
            if parts.path.endswith('.xml') or (len(seen) == 1 and re.search(
                    r'air-condition|air_condition|冷氣|空調', unquote(target), re.I)):
                pending.append(target)
            for model in models:
                units = matching_units(model, target)
                if units:
                    hits[model].append(dict(url=target, units=units))
        yield dict(url=url, observed=datetime.now(timezone.utc).isoformat(),
                   sha256=hashlib.sha256(content).hexdigest(),
                   links=len(links), candidates=hits)
    if pending:
        yield dict(error='crawl limit reached', remaining=len(pending))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--progress-db', type=Path)
    args = parser.parse_args()
    root = args.directory
    targets = json.loads((root / 'official_batch_receipt.json').read_text())['missingModels']
    discover_models(root, targets, args.progress_db)


def discover_models(root, targets, database):
    def key(value):
        return re.sub('[^A-Z0-9]', '', value.upper())
    brands = defaultdict(set)
    with (root / 'emsd_空調能源標籤.csv').open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            brands[key(row['型號'])].add(row['品牌'])
    groups = defaultdict(list)
    for model in targets:
        choices = brands[key(model)]
        if len(choices) != 1 or next(iter(choices)) not in SOURCES:
            print(json.dumps(dict(model=model, error='unknown or ambiguous brand')))
            continue
        groups[SOURCES[next(iter(choices))]].append(model)
    with closing(sqlite3.connect(database or ':memory:')) as db:
        scan_due(db, groups)


def scan_due(db, groups):
    db.execute('''CREATE TABLE IF NOT EXISTS discovery(
        seed TEXT, model TEXT, observed INTEGER, retry_after INTEGER,
        reason TEXT, evidence TEXT)''')
    now = int(time.time())
    for seed, models in groups.items():
        due = []
        for model in models:
            row = db.execute('SELECT MAX(retry_after) FROM discovery WHERE seed=? AND model=?',
                             (seed, model)).fetchone()
            if not row[0] or row[0] <= now:
                due.append(model)
        if not due:
            continue
        pages = list(discover(seed, due))
        for result in pages:
            print(json.dumps(dict(seed=seed, models=due, **result), ensure_ascii=False), flush=True)
        incomplete = not pages or any(page.get('error') or not page.get('links') for page in pages)
        with db:
            for model in due:
                hits = [hit for page in pages for hit in page.get('candidates', {}).get(model, [])]
                reason = 'review-links' if hits else 'no-link-match'
                if incomplete:
                    reason = 'incomplete-scan'
                days = 1 if incomplete else 7
                evidence = json.dumps(dict(links=hits, pages=pages), ensure_ascii=False)
                db.execute('INSERT INTO discovery VALUES (?, ?, ?, ?, ?, ?)',
                           (seed, model, now, now + days * 86400, reason, evidence))


if __name__ == '__main__':
    main()
