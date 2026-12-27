"""Настройки RAG-ассистента (OpenAI API)."""

import os

from paths import PROJECT_DIR, DEFAULT_CACHE_DB_PATH, DEFAULT_LOGS_DB_PATH, DEFAULT_CHROMADB_PATH

DATA_EXTENSIONS = {".txt", ".md", ".markdown"}

# Глобальное включение/отключение ограничения частоты запросов
RATE_LIMIT_ENABLED = (
    os.getenv("RAG_RATE_LIMIT_ENABLED", "true").lower()
    in {"true", "1", "yes", "on"}
)

# Авторизация HTTP API
API_AUTH_ENABLED = (
    os.getenv("RAG_API_AUTH_ENABLED", "false").lower()
    in {"true", "1", "yes", "on"}
)

API_ACCESS_KEY = os.getenv("RAG_API_ACCESS_KEY", "")

CHROMADB_PATH = DEFAULT_CHROMADB_PATH

# Кэш
CACHE_DB_PATH = DEFAULT_CACHE_DB_PATH

# Логи запросов
LOGS_DB_PATH = DEFAULT_LOGS_DB_PATH

# LLM
MODEL = "gpt-4o-mini"
EMBEDDING_MODEL = "text-embedding-3-small"
TEMPERATURE = 0.3
MAX_TOKENS = 500

# Поиск
TOP_K = 3

# Разбиение текста на чанки
CHUNK_SIZE = 500        # целевой размер чанка (символы)
CHUNK_OVERLAP = 100     # перекрытие между соседними чанками (символы)
MIN_CHUNK_SIZE = 50     # минимальный размер чанка (символы)

# Persistent catalogue is read-only at import. Bootstrap is an explicit offline operation.
from universal import ROOT, PROMPT, load, generation_entries
from pathlib import Path

CATALOG = load()
ADMIN_ROOT = str(ROOT)
DEFAULT_MODE = CATALOG["default_mode"]
KNOWLEDGE_BASES = CATALOG["retrieval"]
ADMIN_MODES = frozenset(CATALOG["managed"])
COLLECTION_NAME = KNOWLEDGE_BASES[DEFAULT_MODE]["collection"]
DATA_DIR = Path(KNOWLEDGE_BASES[DEFAULT_MODE]["data_dir"])
SYSTEM_PROMPT = PROMPT
GENERATION_PROFILES = generation_entries(CATALOG)
GENERATION_ACCESS_KEY = os.getenv("RAG_GENERATION_ACCESS_KEY", "")
