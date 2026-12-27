"""OpenAI transport; preserve F10 request parameters and SDK error semantics."""
from . import Completion, Embedding, ProviderUnavailable, ProviderStatus
from functools import wraps

def normalize_errors(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        from openai import APITimeoutError, APIConnectionError, APIStatusError
        try:
            return fn(*args, **kwargs)
        except APITimeoutError:
            raise TimeoutError("Provider timeout") from None
        except APIConnectionError:
            raise ProviderUnavailable("Provider unavailable") from None
        except APIStatusError as exc:
            raise ProviderStatus(exc.status_code) from None
    return wrapped



@normalize_errors
def create_client(*, timeout):
    from openai import OpenAI
    import os
    if not os.getenv("OPENAI_API_KEY"):
        raise ProviderUnavailable("Missing OpenAI credentials")
    return OpenAI(timeout=timeout, max_retries=0)


def _shared_client():
    from .transport import pool
    return pool.get('openai', lambda: create_client(timeout=15))


class OpenAIGeneration:
    def __init__(self, client=None):
        self.client = client

    @normalize_errors
    def complete(self, *, model, messages, temperature, max_tokens, timeout, schema=None, schema_name=None):
        from .registry import LazyClient
        if isinstance(self.client, LazyClient):
            with self.client.operation() as client:
                return OpenAIGeneration(client).complete(model=model, messages=messages, temperature=temperature, max_tokens=max_tokens, timeout=timeout, schema=schema, schema_name=schema_name)
        client = self.client if self.client is not None else _shared_client()
        args = dict(model=model, messages=messages, temperature=temperature, timeout=timeout)
        if schema is None:
            args['max_tokens'] = max_tokens
        else:
            args['max_completion_tokens'] = max_tokens
            args['response_format'] = {'type': 'json_schema', 'json_schema': {'name': schema_name, 'strict': True, 'schema': schema}}
        response = client.chat.completions.create(**args)
        choice = response.choices[0]
        usage = getattr(response, 'usage', None)
        return Completion(choice.message.content, getattr(response, 'model', model),
                          getattr(usage, 'prompt_tokens', None), getattr(usage, 'completion_tokens', None),
                          getattr(choice, 'finish_reason', None), getattr(choice.message, 'refusal', None))


class OpenAIEmbedding:
    def __init__(self, client=None):
        self.client = client

    @normalize_errors
    def embed(self, *, text, model, timeout):
        from .registry import LazyClient
        if isinstance(self.client, LazyClient):
            with self.client.operation() as client:
                return OpenAIEmbedding(client).embed(text=text, model=model, timeout=timeout)
        client = self.client if self.client is not None else _shared_client()
        response = client.embeddings.create(input=text, model=model, timeout=timeout)
        return Embedding(response.data[0].embedding, getattr(getattr(response, 'usage', None), 'total_tokens', None))


# Compatibility export for existing integrations.
from .registry import registry
