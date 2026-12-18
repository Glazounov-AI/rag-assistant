import hashlib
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
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, mode TEXT, status TEXT, phase TEXT, updated REAL, result INTEGER, error TEXT);
            CREATE TABLE IF NOT EXISTS audit(at REAL, action TEXT, target TEXT);''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def login(self, password, expected):
        now = time.time()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM attempts WHERE at < ?', (now-900,))
            if db.execute('SELECT count(*) FROM attempts').fetchone()[0] >= 5:
                return None, 429
            if not secrets.compare_digest(password_hash(password, expected.split(':')[0]), expected):
                db.execute('INSERT INTO attempts VALUES (?)', (now,))
                return None, 401
            token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            db.execute('DELETE FROM sessions WHERE expires < ?', (now,))
            db.execute('INSERT INTO sessions VALUES (?,?,?)', (digest(token), digest(csrf), now+28800))
            db.execute('INSERT INTO audit VALUES (?,?,?)', (now,'login','admin'))
            return (token, csrf), 200

    def session(self, token):
        with self.db() as db:
            return db.execute('SELECT * FROM sessions WHERE token=? AND expires>?', (digest(token),time.time())).fetchone()

    def rows(self, sql, args=()):
        with self.db() as db:
            return [dict(row) for row in db.execute(sql,args)]

    def update(self, job, status, phase, result=None, error=None):
        with self.db() as db:
            db.execute('UPDATE jobs SET status=?,phase=?,updated=?,result=?,error=? WHERE id=?',(status,phase,time.time(),result,error,job))
            db.execute('INSERT INTO audit VALUES (?,?,?)',(time.time(),status,job))
