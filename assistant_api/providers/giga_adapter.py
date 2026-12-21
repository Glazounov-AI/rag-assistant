"""GigaChat REST transport; no synthetic vectors or insecure TLS."""
import os
import time
import uuid
import json
import math
import httpx
from . import Completion, Embedding

class ProviderUnavailable(Exception): pass
class ProviderStatus(Exception):
    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__('Provider HTTP error')

class GigaChat:
    def __init__(self, client=None):
        self.client = client

    def _post(self, path, payload, timeout):
        key = os.getenv('GIGACHAT_AUTH_KEY')
        if not key:
            raise ProviderUnavailable('Missing GigaChat credentials')
        end = time.monotonic() + timeout
        def budget():
            left = end - time.monotonic()
            if left <= 0: raise TimeoutError('Provider deadline')
            return left
        def send(client, url, **kwargs):
            response = client.post(url, timeout=budget(), **kwargs)
            if response.status_code >= 300: raise ProviderStatus(response.status_code)
            return response.json()
        def execute(client):
            token = send(client, 'https://ngw.devices.sberbank.ru:9443/api/v2/oauth', headers={'Authorization': 'Basic '+key, 'RqUID': str(uuid.uuid4()), 'Accept':'application/json'}, data={'scope':os.getenv('GIGACHAT_SCOPE','GIGACHAT_API_PERS')})['access_token']
            return send(client, 'https://gigachat.devices.sberbank.ru/api/v1/'+path, headers={'Authorization':'Bearer '+token}, json=payload)
        try:
            if self.client is not None: return execute(self.client)
            import ssl
            context = ssl.create_default_context(cafile=os.getenv('GIGACHAT_CA_FILE') or None)
            with httpx.Client(verify=context, follow_redirects=False, trust_env=False) as client:
                return execute(client)
        except httpx.TimeoutException:
            raise TimeoutError('Provider timeout') from None
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            raise ProviderUnavailable('GigaChat transport or response error') from None

    def complete(self, *, model, messages, temperature, max_tokens, timeout, schema=None, schema_name=None):
        if schema is not None:
            messages = [dict(m) for m in messages]
            messages[0]['content'] += '\nReturn only JSON matching this schema: '+json.dumps(schema, ensure_ascii=False)
        data = self._post('chat/completions', dict(model=model,messages=messages,temperature=temperature,max_tokens=max_tokens),timeout)
        choice = data['choices'][0]; usage = data.get('usage') or {}
        return Completion(choice['message']['content'],data.get('model',model),usage.get('prompt_tokens'),usage.get('completion_tokens'),choice.get('finish_reason'),choice['message'].get('refusal'))

    def embed(self, *, text, model, timeout):
        data = self._post('embeddings',dict(model=model,input=[text]),timeout)
        item = data['data'][0]; vector = item['embedding']
        if not isinstance(vector,list) or not vector or any(type(v) not in (int,float) or not math.isfinite(v) for v in vector):
            raise ProviderUnavailable('Invalid embedding')
        return Embedding(vector,(item.get('usage') or data.get('usage') or {}).get('total_tokens', (item.get('usage') or {}).get('prompt_tokens')))
