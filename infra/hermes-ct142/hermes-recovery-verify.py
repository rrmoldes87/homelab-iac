"""Authorized local default-profile backup and isolated restore verification.
Run with sudo. No gateways, cron workers, or provider calls are started.
"""
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone

os.umask(0o077)
assert os.geteuid() == 0
source = Path('/home/<TU_USUARIO>/.hermes')
base = Path('/var/lib/hermes-recovery')
base.mkdir(mode=0o700, exist_ok=True)
os.chmod(base, 0o700)
key = base / 'backup.key'
if not key.exists():
    key.write_text(secrets.token_urlsafe(64))
os.chmod(key, 0o600)
stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
archive = base / f'default-{stamp}.tar.gz.gpg'
selected = ['config.yaml', '.env', 'auth.json', 'memories', 'skills', 'plugins', 'sessions', 'cron', 'state.db', 'SOUL.md', 'AGENTS.md']
skip = {'.venv', 'venv', '__pycache__', 'node_modules', '.git', '.cache', 'browser-profiles', 'browser-profile'}
with tempfile.TemporaryDirectory(prefix='recovery-', dir=base) as temporary:
    temp = Path(temporary)
    stage = temp / 'snapshot'
    stage.mkdir()
    omitted = []
    for name in selected:
        origin = source / name
        if not origin.exists():
            continue
        paths = list(origin.rglob('*')) if origin.is_dir() else [origin]
        for p in paths:
            rel = p.relative_to(source)
            if p.is_symlink() or any(part in skip for part in rel.parts) or p.name.endswith(('.pyc', '.db-wal', '.db-shm', '.db-journal')):
                if p.is_symlink(): omitted.append(str(rel))
                continue
            if not p.is_file(): continue
            target = stage / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if p.suffix == '.db':
                original = sqlite3.connect(p.as_uri() + '?mode=ro', uri=True, timeout=15)
                copy = sqlite3.connect(target)
                try:
                    original.backup(copy)
                    copy.execute('PRAGMA journal_mode=DELETE')
                    assert copy.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
                finally:
                    copy.close()
                    original.close()
            else:
                shutil.copyfile(p, target)
            target.chmod(0o600)
    hashes = {str(p.relative_to(stage)): hashlib.sha256(p.read_bytes()).hexdigest() for p in stage.rglob('*') if p.is_file() and not p.name.endswith(('.db-wal', '.db-shm', '.db-journal'))}
    manifest = {'profile':'default', 'created_utc':stamp, 'files':hashes, 'omitted_symlinks':omitted,
                'excluded':['other profiles', 'code/runtime binaries', 'external credentials', 'ObsidianVault', 'checkpoints', 'browser cookies'],
                'consistency':'SQLite online backups; other files copied live, not a single global transaction'}
    (stage / 'recovery-manifest.json').write_text(json.dumps(manifest, indent=2))
    plain = temp / 'snapshot.tar.gz'
    with tarfile.open(plain, 'w:gz') as tar:
        tar.add(stage, arcname='default')
    subprocess.run(['gpg','--batch','--yes','--pinentry-mode','loopback','--passphrase-file',str(key),'--symmetric','--cipher-algo','AES256','--output',str(archive),str(plain)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    decrypted = temp / 'decrypted.tar.gz'
    subprocess.run(['gpg','--batch','--yes','--pinentry-mode','loopback','--passphrase-file',str(key),'--output',str(decrypted),'--decrypt',str(archive)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    restored = temp / 'restored'
    with tarfile.open(decrypted) as tar:
        for member in tar.getmembers():
            assert not member.issym() and not member.islnk()
            assert not Path(member.name).is_absolute() and '..' not in Path(member.name).parts
            assert member.isfile() or member.isdir()
        tar.extractall(restored)
    home = restored / 'default'
    for rel, digest in hashes.items():
        assert hashlib.sha256((home / rel).read_bytes()).hexdigest() == digest
    database_count = 0
    for p in home.rglob('*.db'):
        with sqlite3.connect(p) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        database_count += 1
    result = {'archive':str(archive),'verified_files':len(hashes),'verified_databases':database_count,'encrypted':True,'restore_hashes_match':True,'gateway_started':False,'cron_started':False,'scope':'default profile data; not a machine recovery'}
    report = base / f'default-{stamp}.report.json'
    report.write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
