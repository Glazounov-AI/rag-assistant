"""GigaChat REST transport; no synthetic vectors or insecure TLS."""
import os
import time
import uuid
import json
import math
import httpx
from . import Completion, Embedding, ProviderUnavailable, ProviderStatus
from threading import Lock
import hashlib
from urllib.parse import urlsplit

def api_base():
    value = os.getenv("GIGACHAT_API_BASE", "https://api.giga.chat/v1").rstrip("/")
    u = urlsplit(value)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ValueError("Invalid GigaChat HTTPS API base")
    return value


_token_lock = Lock()
_token_cache = {}

class GigaChat:
    def __init__(self, client=None):
        self.client = client
        self._tokens = {}

    def _post(self, path, payload, timeout, *, method="POST"):
        key = os.getenv('GIGACHAT_AUTH_KEY')
        if not key:
            raise ProviderUnavailable('Missing GigaChat credentials')
        end = time.monotonic() + timeout
        def budget():
            left = end - time.monotonic()
            if left <= 0: raise TimeoutError('Provider deadline')
            return left
        def send(client, url, **kwargs):
            response = (client.get if kwargs.pop("get", False) else client.post)(url, timeout=budget(), **kwargs)
            if response.status_code >= 300: raise ProviderStatus(response.status_code)
            return response.json()
        def execute(client):
            scope = os.getenv('GIGACHAT_SCOPE','GIGACHAT_API_PERS')
            cache_key = (hashlib.sha256(key.encode()).digest(), scope, os.getenv('GIGACHAT_CA_FILE'), api_base())
            # Injected clients are isolated from the process-wide credential cache.
            cache = _token_cache if self.client is None else self._tokens
            if not _token_lock.acquire(timeout=budget()):
                raise TimeoutError('Provider token deadline')
            try:
                token, expiry = cache.get(cache_key, (None, 0))
                if expiry <= time.monotonic():
                    auth = send(client, 'https://ngw.devices.sberbank.ru:9443/api/v2/oauth', headers={'Authorization': 'Basic '+key, 'RqUID': str(uuid.uuid4()), 'Accept':'application/json'}, data={'scope':scope})
                    token = auth['access_token']
                    if not isinstance(token, str) or not token:
                        raise ProviderUnavailable('Invalid access token')
                    ttl = float(auth.get('expires_at', 0))/1000 - time.time() - 60
                    cache.clear()
                    if ttl > 0:
                        cache[cache_key] = (token, time.monotonic()+min(ttl, 1800))
            finally:
                _token_lock.release()
            try:
                return send(client, api_base()+'/'+path, headers={'Authorization':'Bearer '+token}, **({'get': True} if method == 'GET' else {'json': payload}))
            except ProviderStatus as exc:
                if exc.status_code == 401:
                    if _token_lock.acquire(timeout=max(0, end-time.monotonic())):
                        try:
                            if cache.get(cache_key, (None, 0))[0] == token:
                                cache.pop(cache_key, None)
                        finally:
                            _token_lock.release()
                raise

        try:
            if self.client is not None: return execute(self.client)
            import ssl
            from .transport import pool
            def factory():
                context = ssl.create_default_context(cafile=os.getenv('GIGACHAT_CA_FILE') or None)
                return httpx.Client(verify=context, follow_redirects=False, trust_env=False)
            return execute(pool.get('gigachat', factory))
        except httpx.TimeoutException:
            raise TimeoutError('Provider timeout') from None
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
            raise ProviderUnavailable('GigaChat transport or response error: '+type(exc).__name__) from None

    def models(self, timeout=10):
        return self._post("models", None, timeout, method="GET")["data"]

    def complete(self, *, model, messages, temperature, max_tokens, timeout, schema=None, schema_name=None):
        if schema is not None:
            messages = [dict(m) for m in messages]
            messages[0]['content'] += '\nReturn exactly one JSON object, without Markdown or commentary. Match this JSON schema: '+json.dumps(schema, ensure_ascii=False)
            messages[-1]['content'] += '\nOutput only the JSON object.'
        data = self._post('chat/completions', dict(model=model,messages=messages,temperature=temperature,max_tokens=max_tokens),timeout)
        choice = data['choices'][0]; usage = data.get('usage') or {}
        return Completion(choice['message']['content'],data.get('model',model),usage.get('prompt_tokens'),usage.get('completion_tokens'),choice.get('finish_reason'),choice['message'].get('refusal'))

    def embed(self, *, text, model, timeout):
        data = self._post('embeddings',dict(model=model,input=[text]),timeout)
        item = data['data'][0]; vector = item['embedding']
        if not isinstance(vector,list) or not vector or any(type(v) not in (int,float) or not math.isfinite(v) for v in vector):
            raise ProviderUnavailable('Invalid embedding')
        return Embedding(vector,(item.get('usage') or data.get('usage') or {}).get('total_tokens', (item.get('usage') or {}).get('prompt_tokens')))
