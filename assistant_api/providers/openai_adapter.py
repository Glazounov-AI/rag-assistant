"""OpenAI transport; preserve F10 request parameters and SDK error semantics."""
from . import Completion, Embedding, ProviderRegistry


def create_client(*, timeout):
    from openai import OpenAI
    return OpenAI(timeout=timeout, max_retries=0)


class OpenAIGeneration:
    def __init__(self, client):
        self.client = client

    def complete(self, *, model, messages, temperature, max_tokens, timeout, schema=None, schema_name=None):
        args = dict(model=model, messages=messages, temperature=temperature, timeout=timeout)
        if schema is None:
            args['max_tokens'] = max_tokens
        else:
            args['max_completion_tokens'] = max_tokens
            args['response_format'] = {'type': 'json_schema', 'json_schema': {'name': schema_name, 'strict': True, 'schema': schema}}
        response = self.client.chat.completions.create(**args)
        choice = response.choices[0]
        usage = getattr(response, 'usage', None)
        return Completion(choice.message.content, getattr(response, 'model', model),
                          getattr(usage, 'prompt_tokens', None), getattr(usage, 'completion_tokens', None),
                          getattr(choice, 'finish_reason', None), getattr(choice.message, 'refusal', None))


class OpenAIEmbedding:
    def __init__(self, client):
        self.client = client

    def embed(self, *, text, model, timeout):
        response = self.client.embeddings.create(input=text, model=model, timeout=timeout)
        return Embedding(response.data[0].embedding, getattr(getattr(response, 'usage', None), 'total_tokens', None))


registry = ProviderRegistry()
registry.register('openai', generation=OpenAIGeneration, embedding=OpenAIEmbedding)
from .giga_adapter import GigaChat
registry.register('gigachat', generation=GigaChat, embedding=GigaChat)
