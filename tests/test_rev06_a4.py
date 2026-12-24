from admin.state import State, password_hash

def test_scoped_login(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_ADMIN_LOGIN_ATTEMPTS", "1")
    state = State(tmp_path / "admin.db")
    expected = password_hash("correct-password")
    assert state.login("wrong", expected, "a")[1] == 401
    assert state.login("correct-password", expected, "a")[1] == 429
    assert state.login("correct-password", expected, "b")[1] == 200
