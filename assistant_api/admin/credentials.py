"""Independent credential database; never restore it from application snapshots."""
import argparse
import getpass
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from admin.state import password_hash


def minimum():
    n = int(os.getenv('RAG_ADMIN_PASSWORD_MIN_LENGTH', '8'))
    if not 8 <= n <= 1024:
        raise ValueError('Invalid password policy')
    return n


def validate(password):
    if not minimum() <= len(password) <= 1024:
        raise ValueError('Password length outside policy')


class Credentials:
    def __init__(self, path):
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise ValueError('Credential store missing; initialize explicitly')
        self.current()

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=15)
        try:
            with db:
                yield db
        finally:
            db.close()

    @classmethod
    def initialize(cls, path, password):
        validate(password)
        path = Path(path).resolve()
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            from contextlib import closing
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE credential (id INTEGER PRIMARY KEY CHECK(id=1), hash TEXT NOT NULL, failures INTEGER NOT NULL, blocked_until REAL NOT NULL)')
                db.execute('INSERT INTO credential VALUES (1,?,0,0)', (password_hash(password),))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return cls(path)

    def current(self):
        with self.db() as db:
            row = db.execute('SELECT hash FROM credential WHERE id=1').fetchone()
            if row is None:
                raise ValueError('Credential store invalid')
            salt, hashed = row[0].split(':')
            if len(bytes.fromhex(salt)) != 16 or len(bytes.fromhex(hashed)) != 32:
                raise ValueError('Credential store invalid')
            return row[0]

    def change(self, current, new):
        validate(new)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            expected, failures, until = db.execute('SELECT hash,failures,blocked_until FROM credential WHERE id=1').fetchone()
            now = time.time()
            if until > now:
                return 429
            if until:
                failures = 0
            if not secrets.compare_digest(password_hash(current, expected.split(':')[0]), expected):
                failures += 1
                db.execute('UPDATE credential SET failures=?,blocked_until=? WHERE id=1', (failures, now+900 if failures>=5 else 0))
                return 401
            db.execute('UPDATE credential SET hash=?,failures=0,blocked_until=0 WHERE id=1', (password_hash(new),))
            return 200

    def reset(self, new):
        validate(new)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('UPDATE credential SET hash=?,failures=0,blocked_until=0 WHERE id=1', (password_hash(new),))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['init','reset'])
    args = parser.parse_args()
    path = os.environ['RAG_ADMIN_CREDENTIAL_DB']
    password = getpass.getpass('New password: ')
    if password != getpass.getpass('Confirm password: '):
        raise SystemExit('Passwords differ')
    if args.operation == 'init':
        Credentials.initialize(path, password)
    else:
        Credentials(path).reset(password)
    print('CREDENTIAL UPDATE PASS')


if __name__ == '__main__':
    main()
