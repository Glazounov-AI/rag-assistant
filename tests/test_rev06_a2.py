import pytest
from admin.credentials import Credentials
from admin.state import State


def test_rotation(tmp_path):
    c = Credentials.initialize(tmp_path/'credentials.db', 'old-password')
    s = State(tmp_path/'admin.db')
    pair, code = s.login('old-password', c.current())
    assert code == 200
    assert c.change('wrong', 'new-password') == 401
    assert c.change('old-password', 'new-password') == 200
    assert s.session(pair[0], c.current()) is None
    assert Credentials(c.path).current() == c.current()
    assert s.login('new-password', c.current())[1] == 200
    c.reset('reset-password')
    assert s.login('reset-password', c.current())[1] == 200


def test_no_fallback(tmp_path):
    with pytest.raises(ValueError):
        Credentials(tmp_path/'missing.db')
    c = Credentials.initialize(tmp_path/'credentials.db', 'old-password')
    with pytest.raises(FileExistsError):
        Credentials.initialize(c.path, 'new-password')
    with pytest.raises(ValueError):
        c.change('old-password', 'short')
