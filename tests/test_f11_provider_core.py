import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assistant_api'))
from providers import ProviderRegistry
from providers.openai_adapter import registry

@pytest.mark.parametrize('structured', [False, True])
def test_generation_adapter(structured):
    client = Mock()
    client.chat.completions.create.return_value = NS(model='m', choices=[NS(message=NS(content='answer', refusal=None), finish_reason='stop')], usage=NS(prompt_tokens=3, completion_tokens=4))
    args = dict(model='m', messages=[], temperature=0, max_tokens=20, timeout=5)
    if structured:
        args.update(schema={'type':'object'}, schema_name='test')
    result = registry.generation('openai', client=client).complete(**args)
    assert (result.content, result.input_tokens, result.output_tokens) == ('answer', 3, 4)
    sent = client.chat.completions.create.call_args.kwargs
    assert sent['timeout'] == 5
    assert sent['max_completion_tokens' if structured else 'max_tokens'] == 20
    assert ('response_format' in sent) == structured
    if structured:
        assert sent['response_format']['json_schema']['strict'] is True

def test_embedding_adapter():
    client = Mock()
    client.embeddings.create.return_value = NS(data=[NS(embedding=[0.1, 0.2])], usage=NS(total_tokens=7))
    result = registry.embedding('openai', client=client).embed(text='a', model='e', timeout=2)
    assert result.vector == [0.1, 0.2] and result.tokens == 7
    client.embeddings.create.assert_called_once_with(input='a', model='e', timeout=2)

def test_registry_capabilities():
    r = ProviderRegistry()
    r.register('fake', generation=lambda: 'fake')
    assert r.generation('fake') == 'fake'
    with pytest.raises(KeyError):
        r.embedding('fake')
    with pytest.raises(ValueError):
        r.register('fake', embedding=lambda: None)
    with pytest.raises(KeyError):
        r.generation('missing')
