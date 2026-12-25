from pathlib import Path

def test_current_giga_model_suggestions():
    root = Path(__file__).resolve().parents[1]
    html = (root / "assistant_api/admin/web/index.html").read_text(encoding="utf-8")
    assert 'list="generationModels"' in html
    assert '<datalist id="generationModels"></datalist>' in html
    assert 'id="getModels"' in html
    assert 'id="checkProvider"' in html
    assert 'value="GigaChat"' not in html
    assert 'GIGACHAT_API_BASE=https://api.giga.chat/v1' in (root / ".env.example").read_text(encoding="utf-8")
