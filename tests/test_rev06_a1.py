import sqlite3
from admin.state import State, password_hash
from admin.backup import transfer


def test_credential_rotation(tmp_path):
    state = State(tmp_path / 'admin.db')
    old = password_hash('old-password')
    new = password_hash('new-password')
    pair, code = state.login('old-password', old)
    assert code == 200
    assert state.session(pair[0], old)
    assert not state.session(pair[0], new)
    assert State(state.path).session(pair[0], old)


def test_legacy_sessions_revoked(tmp_path):
    path = tmp_path / 'admin.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE sessions(token TEXT PRIMARY KEY, csrf TEXT, expires REAL)')
        db.execute("INSERT INTO sessions VALUES ('old','csrf',9999999999)")
    state = State(path)
    assert state.rows('SELECT * FROM sessions') == []


def test_offline_restore_revokes_sessions(tmp_path):
    source = tmp_path / 'source'
    (source / 'rag').mkdir(parents=True)
    state = State(source / 'db/admin/admin.db')
    expected = password_hash('old-password')
    pair, _ = state.login('old-password', expected)
    backup = tmp_path / 'backup'
    restored = tmp_path / 'restored'
    transfer(source, backup)
    transfer(backup, restored, restore=True)
    assert state.session(pair[0], expected)
    assert not State(restored / 'db/admin/admin.db').session(pair[0], expected)
