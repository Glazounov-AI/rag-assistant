from . import ProviderRegistry

def openai_generation(**kwargs):
    from .openai_adapter import OpenAIGeneration
    return OpenAIGeneration(**kwargs)

def openai_embedding(**kwargs):
    from .openai_adapter import OpenAIEmbedding
    return OpenAIEmbedding(**kwargs)

def gigachat(**kwargs):
    from .giga_adapter import GigaChat
    return GigaChat(**kwargs)

def create_client(*, timeout):
    from .openai_adapter import create_client as factory
    return factory(timeout=timeout)

registry = ProviderRegistry()
registry.register('openai', generation=openai_generation, embedding=openai_embedding)
registry.register('gigachat', generation=gigachat, embedding=gigachat)
