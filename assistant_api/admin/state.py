import hashlib
import os
import math
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()


class State:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, csrf TEXT, expires REAL);
            CREATE TABLE IF NOT EXISTS attempts(at REAL);
            CREATE TABLE IF NOT EXISTS login_attempts_v2(scope TEXT, at REAL); CREATE INDEX IF NOT EXISTS login_attempts_v2_idx ON login_attempts_v2(scope,at);
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, mode TEXT, status TEXT, phase TEXT, updated REAL, result INTEGER, error TEXT);
            CREATE TABLE IF NOT EXISTS audit(at REAL, action TEXT, target TEXT);''')

            db.execute('BEGIN IMMEDIATE')
            if 'credential' not in {row['name'] for row in db.execute('PRAGMA table_info(sessions)')}:
                db.execute('ALTER TABLE sessions ADD COLUMN credential TEXT')
                db.execute('DELETE FROM sessions')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def login_policy():
        attempts = int(os.getenv('RAG_ADMIN_LOGIN_ATTEMPTS','5'))
        window = int(os.getenv('RAG_ADMIN_LOGIN_WINDOW_SECONDS','900'))
        if not 1 <= attempts <= 100 or not 1 <= window <= 86400:
            raise ValueError('Invalid admin login policy')
        return attempts, window

    def retry_after(self, scope="local"):
        limit, window = self.login_policy()
        now = time.time()
        with self.db() as db:
            rows = db.execute('SELECT at FROM login_attempts_v2 WHERE scope=? AND at >= ? ORDER BY at DESC',(scope,now-window)).fetchall()
        return max(1, math.ceil(rows[limit-1]['at'] + window - now)) if len(rows) >= limit else 1

    def login(self, password, expected, scope="local"):
        limit, window = self.login_policy()
        now = time.time()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM login_attempts_v2 WHERE at < ?', (now-window,))
            if db.execute('SELECT count(*) FROM login_attempts_v2 WHERE scope=?', (scope,)).fetchone()[0] >= limit:
                return None, 429
            if not secrets.compare_digest(password_hash(password, expected.split(':')[0]), expected):
                db.execute('INSERT INTO login_attempts_v2 VALUES (?,?)', (scope,now))
                return None, 401
            token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            db.execute('DELETE FROM sessions WHERE expires < ?', (now,))
            db.execute('INSERT INTO sessions(token,csrf,expires,credential) VALUES (?,?,?,?)', (digest(token), digest(csrf), now+28800,digest(expected)))
            db.execute('INSERT INTO audit VALUES (?,?,?)', (now,'login','admin'))
            return (token, csrf), 200

    def session(self, token, expected=None):
        with self.db() as db:
            row = db.execute('SELECT * FROM sessions WHERE token=? AND expires>?', (digest(token),time.time())).fetchone()
            if row is None or not row['credential']:
                return None
            if expected is not None and not secrets.compare_digest(row['credential'], digest(expected)):
                return None
            return row

    def rows(self, sql, args=()):
        with self.db() as db:
            return [dict(row) for row in db.execute(sql,args)]

    def update(self, job, status, phase, result=None, error=None):
        with self.db() as db:
            db.execute('UPDATE jobs SET status=?,phase=?,updated=?,result=?,error=? WHERE id=?',(status,phase,time.time(),result,error,job))
            db.execute('INSERT INTO audit VALUES (?,?,?)',(time.time(),status,job))
