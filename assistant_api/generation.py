"""Structured generation without retrieval, embeddings or caching."""
import json
import time
import re
from observability import remaining, stage

from jsonschema import Draft202012Validator
from providers.registry import registry
from providers import ProviderUnavailable, ProviderStatus
from fastapi import HTTPException


def serialize_input(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(422, 'Invalid generation input') from None


def generate(entry, text, client=None):
    profile, prompt, schema = entry
    started = time.perf_counter()
    try:
        provider = getattr(profile, "provider", "openai")
        with stage("provider_generation"):
            response = registry.generation(provider, client=client).complete(
            model=profile.model,
            messages=[{'role': 'system', 'content': prompt}, {'role': 'user', 'content': text}],
            schema=schema, schema_name=profile.profile,
            temperature=profile.temperature,
            max_tokens=profile.max_tokens,
            timeout=remaining(profile.timeout_seconds, reserve=0.25),
        )
    except TimeoutError:
        raise HTTPException(504, 'Generation timed out') from None
    except ProviderUnavailable:
        raise HTTPException(503, 'Generation provider unavailable') from None
    except ProviderStatus as exc:
        raise HTTPException(503 if exc.status_code == 429 or exc.status_code >= 500 else 502, 'Generation provider error (HTTP %s)' % exc.status_code) from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, 'Generation unavailable') from None
    try:
        if response.finish_reason != 'stop' or response.refusal:
            raise ValueError('Incomplete or refused')
        content = response.content
        if provider == "gigachat":
            match = re.fullmatch(r"\s*```(?:json)?\s*([\s\S]*?)\s*```\s*", content, re.IGNORECASE)
            if match: content = match.group(1)
        result = json.loads(content, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Invalid constant')))
        Draft202012Validator(schema).validate(result)
        if not isinstance(result, dict):
            raise ValueError('Expected object')
        usage = {'input_tokens': response.input_tokens, 'output_tokens': response.output_tokens, 'embedding_tokens': 0}
    except Exception:
        raise HTTPException(502, 'Invalid structured generation result') from None
    return {'profile': profile.profile, 'result': result, 'model': response.model, 'usage': usage, 'response_time_ms': (time.perf_counter()-started)*1000}
