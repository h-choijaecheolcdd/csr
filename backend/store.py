from contextlib import closing
import hashlib
import json
import os
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

DATABASE = Path(os.getenv('DATABASE_PATH', 'var/csr.sqlite3'))
BASE_URL = os.getenv('APP_BASE_URL', 'http://localhost:3001').rstrip('/')
ROLES = set('REQUESTER CS_AGENT PM BO TECH_LEAD DEVELOPER CTO CEO ADMIN'.split())
PASSWORDS = PasswordHasher()
DUMMY_HASH = PASSWORDS.hash(secrets.token_urlsafe(32))


def connect():
    db = sqlite3.connect(DATABASE, timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA busy_timeout=15000')
    return db


def migrate():
    DATABASE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(connect()) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('BEGIN IMMEDIATE')
        for path in sorted(Path(__file__).with_name('migrations').glob('*.sql')):
            version = int(path.stem)
            if db.execute('PRAGMA user_version').fetchone()[0] >= version:
                continue
            statement = ''
            for line in path.read_text().splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ''
            if statement.strip():
                raise RuntimeError(f'Incomplete migration {path.name}')
            db.execute(f'PRAGMA user_version={version}')


def new_id():
    return str(uuid.uuid4())


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def epoch():
    return int(time.time())


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def digest(value):
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


def password_hash(password):
    return PASSWORDS.hash(password)


def password_matches(password, stored):
    if not isinstance(password,str) or len(password)>256:
        return False
    if stored and not stored.startswith('$argon2'):
        try:
            raw_salt, raw_digest = stored.split(':')
            salt, old_hash = bytes.fromhex(raw_salt), bytes.fromhex(raw_digest)
        except ValueError:
            return False
        calculated = hashlib.scrypt(password.encode(),salt=salt,n=32768,r=8,p=1,maxmem=64*1024*1024)
        return secrets.compare_digest(calculated,old_hash)
    try:
        return PASSWORDS.verify(stored or DUMMY_HASH,password) and stored is not None
    except (InvalidHashError,VerificationError):
        return False


def issue_token(db, user_id, purpose):
    token = secrets.token_urlsafe(32)
    db.execute('DELETE FROM tokens WHERE user_id=? AND purpose=?', (user_id,purpose))
    db.execute('INSERT INTO tokens VALUES(?,?,?,?)', (digest(token),user_id,purpose,epoch()+(86400 if purpose=='activate' else 1800)))
    return f'{BASE_URL}/{purpose}#token={token}'
