"""Explicit, non-generating provider catalogue requests."""
import os
import re
from . import ProviderStatus, ProviderUnavailable
from .giga_adapter import GigaChat
from .openai_adapter import _shared_client, normalize_errors

@normalize_errors
def list_models(provider):
    if provider == 'gigachat':
        if not os.getenv('GIGACHAT_AUTH_KEY'): raise MissingKey()
        ids = [row['id'] for row in GigaChat().models()]
        ids = [x for x in ids if x.startswith('GigaChat')]
    elif provider == 'openai':
        if not os.getenv('OPENAI_API_KEY'): raise MissingKey()
        ids = [row.id for row in _shared_client().models.list(timeout=10).data]
        ids = [x for x in ids if x.startswith(('gpt-', 'o1', 'o3', 'o4', 'chatgpt-')) and not any(t in x for t in ('audio','realtime','transcribe','tts','image','embedding'))]
    else: raise ValueError('Unknown provider')
    return sorted(set(x for x in ids if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}',x)))

class MissingKey(Exception): pass

def safe_error(exc):
    if isinstance(exc, MissingKey): return 'Нет ключа API'
    if isinstance(exc, ProviderStatus): return 'Провайдер: HTTP '+str(exc.status_code)
    if isinstance(exc, TimeoutError): return 'Таймаут провайдера'
    if isinstance(exc, ProviderUnavailable): return 'Провайдер недоступен: сеть, TLS или ответ API'
    return 'Не удалось проверить провайдера'
