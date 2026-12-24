from pathlib import Path
from html.parser import HTMLParser


def test_security_layout():
    web = Path(__file__).resolve().parents[1] / 'assistant_api/admin/web'
    html = (web / 'index.html').read_text(encoding='utf-8')
    assert html.index('id="restore"') < html.index('id="security"')
    assert '<details id="security">' in html
    assert html.index('id="security"') < html.index('id="passwordMessage"') < html.index('id="passwordChange"')
    js = (web / 'app.js').read_text(encoding='utf-8')
    assert 'else passwordMsg(t,error)' in js
    assert "$('security').open=false" in js
