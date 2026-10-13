"""One-off, explicit user-authorized purge; dry run unless --apply is supplied."""
import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORAGE = (ROOT / 'data/storage').resolve()
ANCHOR = 'c5716c0f-7946-4bbb-9b0e-0f9d60f09df0'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    db = sqlite3.connect(ROOT / 'data/agent-pilot.db')
    db.row_factory = sqlite3.Row
    owner = db.execute('SELECT user_id FROM files WHERE id=?', (ANCHOR,)).fetchone()['user_id']
    jobs_db = sqlite3.connect(STORAGE / 'ecommerce-jobs/jobs.sqlite3')
    jobs = [json.loads(row[0]) for row in jobs_db.execute('SELECT body FROM jobs')]
    scoped = [j for j in jobs if j['owner'] == owner and j['request'].get('conversation_id')]
    assert not any(j['status'] in {'queued','planning','generating','reviewing','correcting'} for j in scoped), 'Active image job; stop purge'
    ids = {a['file_id'] for j in scoped for a in j.get('attempts', [])}
    ids.update(row[0] for row in db.execute('SELECT i.output_file_id FROM image_calls i JOIN tasks t ON t.id=i.task_id WHERE t.user_id=? AND t.conversation_id IS NOT NULL AND i.output_file_id IS NOT NULL', (owner,)))
    standalone_ids = {a['file_id'] for j in jobs if not j['request'].get('conversation_id') for a in j.get('attempts', [])}
    assert not ids.intersection(standalone_ids), 'Shared standalone result; needs separate decision'
    rows = [dict(db.execute('SELECT * FROM files WHERE id=? AND user_id=?', (ident, owner)).fetchone()) for ident in sorted(ids)]
    assert all(r['mime_type'].startswith('image/') for r in rows)
    hashes = {r['sha256'] for r in rows}
    paths = set()
    for row in rows:
        path = (STORAGE / row['stored_name']).resolve()
        assert path.is_relative_to(STORAGE / 'files'), 'Path escaped file storage'
        if path.exists():
            assert hashlib.sha256(path.read_bytes()).hexdigest() == row['sha256'], 'Changed file'
            paths.add(path)
    # Remove generated candidate copies reused for correction, never user originals.
    for job in scoped:
        folder = (STORAGE / 'ecommerce-jobs' / job['id']).resolve()
        assert folder.parent == STORAGE / 'ecommerce-jobs'
        for path in folder.rglob('*'):
            if path.is_file() and path.suffix.lower() in {'.png','.jpg','.jpeg','.webp'} and not path.name.startswith('original'):
                assert path.resolve().is_relative_to(folder)
                if hashlib.sha256(path.read_bytes()).hexdigest() in hashes:
                    paths.add(path.resolve())
    print(json.dumps({'file_records':len(rows), 'physical_files':len(paths), 'records':[{k:r[k] for k in ('id','status','original_name')} for r in rows], 'paths':[str(p) for p in sorted(paths)]}, ensure_ascii=True))
    if not args.apply:
        return
    with db:
        for path in sorted(paths):
            path.unlink()
        for row in rows:
            db.execute('UPDATE files SET status=? WHERE id=?', ('deleted',row['id']))
    assert all(not p.exists() for p in paths)
    print('PURGED', len(rows), 'records;',len(paths),'physical files; no image backup created')


if __name__ == '__main__':
    main()
