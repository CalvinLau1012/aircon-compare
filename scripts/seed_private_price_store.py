"""Prepare an offline coordinator from a verified private terminal snapshot."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import price_cycle
from biggo_canonical import canonical_json_bytes, sha256_json
from private_price_store import MIGRATION_PATH, prepare


def snapshot_hashes(root):
    snapshots = {}
    for name in ('biggo_prices.json', 'model_status.json', 'model_blacklist.json'):
        data = json.loads((root / name).read_bytes())
        snapshots[name] = sha256_json(data['models'] if name == 'model_blacklist.json' else data)
    return snapshots


def verified_baseline(root):
    anchor_doc = json.loads((root / 'price_anchor.json').read_bytes())
    anchor = anchor_doc['anchor']
    receipt = json.loads((root / 'biggo_completed_sync.json').read_bytes())
    meta = json.loads((root / 'prices_meta.json').read_bytes())
    post = receipt.get('verifiedPost') or {}
    matches = snapshot_hashes(root)
    if (price_cycle.validate_anchor(anchor) or price_cycle.validate_meta(meta)
            or anchor['status'] != 'completed' or anchor['stage'] != price_cycle.PRICE_BATCH_DAYS
            or receipt.get('ok') is not True or receipt.get('postStateVerified') is not True
            or receipt.get('cycleId') != anchor['cycle']
            or receipt.get('stage') != anchor['stage']
            or receipt.get('bundleHash') != anchor['lastBundleHash']
            or post.get('cycleId') != anchor['cycle'] or post.get('stage') != anchor['stage']
            or post.get('bundleHash') != anchor['lastBundleHash']
            or matches['biggo_prices.json'] != receipt.get('newSnapshotHash')
            or meta.get('price_batch_start') or meta.get('price_batch_idx') != anchor['stage']
            or meta.get('last_price_month') != anchor['month']
            or meta.get('appliedBundleHash') != anchor['lastBundleHash']
            or meta.get('appliedSnapshotHash') != matches['biggo_prices.json']
            or any(post.get(k) != v for k, v in matches.items())):
        raise ValueError('private baseline and terminal receipt do not match')
    return anchor, receipt, matches


def seed(root, database, public_revision, private_revision):
    if not Path(database).is_absolute():
        raise ValueError('database must use an absolute path')
    anchor, receipt, hashes = verified_baseline(root)
    year, month = map(int, anchor['month'].split('-'))
    next_month = f'{year + (month == 12):04d}-{month % 12 + 1:02d}'
    price_hash = hashes['biggo_prices.json']
    transition = price_cycle.transition_ack_bytes(
        public_revision, private_revision, price_hash, price_hash, at=next_month + '-01')
    archive = {MIGRATION_PATH: canonical_json_bytes({
        'baselineMonth': anchor['month'], 'firstMonth': next_month,
        'anchor': anchor, 'receipt': receipt, 'postHashes': hashes,
    }), price_cycle.TRANSITION_PATH: transition}
    prepare(database, archive)
    return dict(firstMonth=next_month, anchor=anchor['cycle'], priceHash=price_hash)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--public-revision', required=True)
    parser.add_argument('--private-revision', required=True)
    args = parser.parse_args()
    print(json.dumps(seed(args.snapshot, args.db, args.public_revision, args.private_revision)))


if __name__ == '__main__':
    main()
