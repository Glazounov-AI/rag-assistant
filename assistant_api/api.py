import os
from access_control import load_credentials, authorize
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
"""
Минимальный HTTP API для RAG ассистента (FastAPI).

Дополнительная точка входа параллельно консольному app.py.
Запуск: uvicorn api:app --host 127.0.0.1 --port 8000
"""

import secrets
import json
from generation import generate, serialize_input
from generation_models import GenerationRequest, GenerationResponse
from generation_profiles import load_generation_profiles
from config import GENERATION_PROFILES, GENERATION_ACCESS_KEY
from integration_packages import generation
from providers import ProviderUnavailable, ProviderStatus
import asyncio
from observability import install, stage
import time
from contextlib import asynccontextmanager, nullcontext
from admin.router import router as admin_router, Admin
from admin.coordinator import Busy

from pydantic import BaseModel, Field, field_validator, model_validator
from fastapi import FastAPI, HTTPException, Request
from config import (
    KNOWLEDGE_BASES,
    DEFAULT_MODE,
    RATE_LIMIT_ENABLED,
    API_AUTH_ENABLED,
    API_ACCESS_KEY,
)
from rate_limiter import RateLimiter

from rag_pipeline import RAGPipeline, cache_scope
from db_logger import QueryLogger


class QueryRequest(BaseModel):
    """Тело запроса POST /query."""

    query: str = Field(..., min_length=1)
    mode: str = Field(default=DEFAULT_MODE)

    sources: list[str] | None = Field(default=None, min_length=1, max_length=20)
    exact_sources: bool = False

    @field_validator("sources")
    @classmethod
    def validate_sources(cls, value):
        if value is not None:
            if any(not x.strip() or x != x.strip() or len(x) > 255 or any(c in x for c in ("/", "\\", "\x00")) or x in (".", "..") for x in value):
                raise ValueError("Invalid source filename")
            if len(set(value)) != len(value):
                raise ValueError("Duplicate sources")
        return value

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        """Убирает пробелы по краям и отклоняет пустые строки."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("query не должна быть пустой")
        return stripped

    @model_validator(mode="after")
    def validate_request(self):
        mode_config = KNOWLEDGE_BASES.get(self.mode)

        if mode_config is None:
            raise ValueError("Неизвестный режим")

        max_length = mode_config["max_query_length"]

        if len(self.query) > max_length:
            raise ValueError(
                f"Максимальная длина запроса для режима "
                f"'{self.mode}' — {max_length} символов"
            )

        return self

class QueryResponse(BaseModel):
    """Ответ на успешный POST /query."""

    query: str
    answer: str
    from_cache: bool
    model: str
    retrieved_sources: list[dict] = Field(default_factory=list)
    usage: dict = Field(default_factory=dict)
    strategy: str = "semantic"
    total: int | None = None
    page: int | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Однократная инициализация RAG pipeline и логгера при старте."""
    print("🚀 Инициализация HTTP API...")

    from admin.process_lock import ProcessLock
    from paths import DB_DIR
    owner = ProcessLock(DB_DIR / "admin" / "owner.lock")
    owner.acquire()
    task = None
    app.state.admin = None
    try:
        # A concurrent offline bootstrap may have completed after module import.
        from universal import load
        from config import CATALOG
        if load() != CATALOG:
            raise RuntimeError("Configuration changed; restart API")
        credential_path = os.getenv("RAG_CLIENTS_FILE", "")
        if API_AUTH_ENABLED and not API_ACCESS_KEY and not credential_path:
            raise RuntimeError(
                "RAG_API_ACCESS_KEY must be configured when API authentication is enabled"
            )

        app.state.generation_profiles = GENERATION_PROFILES
        app.state.credentials = load_credentials(credential_path, rag=True, modes=KNOWLEDGE_BASES, profiles=app.state.generation_profiles)
        if app.state.generation_profiles and not GENERATION_ACCESS_KEY and not credential_path:
            raise RuntimeError("RAG_GENERATION_ACCESS_KEY must be configured")

        # Тяжёлая инициализация ( ChromaDB, кеш, индексация ) — один раз
        app.state.admin = Admin() if os.getenv("RAG_ADMIN_ENABLED") == "1" else None
        app.state.pipeline = None
        app.state.index_state = "initializing"
        app.state.index_error = None
        stopping = asyncio.Event()
        async def initialize():
            while not stopping.is_set():
                try:
                    pipeline = await asyncio.to_thread(RAGPipeline)
                    app.state.pipeline = pipeline
                    app.state.index_state = "degraded" if pipeline.profile_errors else "ready"
                    app.state.index_error = None
                    while pipeline.profile_errors and not stopping.is_set():
                        try:
                            await asyncio.wait_for(stopping.wait(), timeout=30)
                        except TimeoutError:
                            for mode in list(pipeline.profile_errors):
                                if stopping.is_set():
                                    break
                                await asyncio.to_thread(pipeline.initialize_profile, mode)
                            app.state.index_state = "degraded" if pipeline.profile_errors else "ready"
                    return
                except Exception as exc:
                    app.state.index_state = "unavailable"
                    from providers import ProviderStatus
                    app.state.index_error = type(exc).__name__ + (f" HTTP {exc.status_code}" if isinstance(exc, ProviderStatus) else "")
                    print("Index initialization failed:", app.state.index_error)
                    try:
                        await asyncio.wait_for(stopping.wait(), timeout=30)
                    except TimeoutError:
                        pass
        app.state.rate_limiter = RateLimiter() if RATE_LIMIT_ENABLED else None

        # Логгер создаётся один раз; ошибка не останавливает API
        try:
            app.state.logger = QueryLogger()
        except Exception as e:
            print(f"⚠️  Не удалось инициализировать логирование запросов: {e}")
            app.state.logger = None

        print("✅ HTTP API готово к работе")
        task = asyncio.create_task(initialize())
        yield
    finally:
        if task is not None:
            stopping.set()
            await task
        if app.state.admin is not None:
            await asyncio.to_thread(app.state.admin.executor.shutdown, wait=True)
        from providers.transport import pool
        pool.close()
        owner.close()


app = FastAPI(
    title="RAG Assistant API",
    version="1.5.0",
    lifespan=lifespan,
)


app.include_router(admin_router)
from admin.batch_api import router as batch_router
app.include_router(batch_router)
from admin.catalog_api import router as catalog_router
app.include_router(catalog_router)
from admin.ui import router as admin_ui_router
app.include_router(admin_ui_router)
install(app, accept_budget=True)

@app.exception_handler(RequestValidationError)
async def safe_validation(request, exc):
    errors = []
    for error in exc.errors():
        message = "Invalid request"
        if error.get("msg") == "Value error, Неизвестный режим":
            message = "Неизвестный режим"

        errors.append({
            "type": error.get("type", "validation_error"),
            "loc": [
                item if isinstance(item, int) else
                item if item in ("body", "query", "path", "mode", "profile")
                else "field"
                for item in error.get("loc", ())
            ],
            "msg": message,
        })

    return JSONResponse(status_code=422, content={"detail": errors})


@app.get("/health/ready")
def readiness(mode: str | None = None):
    pipeline = getattr(app.state, "pipeline", None)
    if mode is not None and mode not in KNOWLEDGE_BASES:
        raise HTTPException(404, "Unknown mode")
    if pipeline is None or (mode in getattr(pipeline, 'profile_errors', {}) if mode is not None else bool(getattr(pipeline, 'profile_errors', {}))):
        raise HTTPException(503, "Knowledge base not ready")
    from providers.readiness import provider_ready
    if hasattr(pipeline,"knowledge_bases"):
        modes=[mode] if mode is not None else list(pipeline.knowledge_bases)
        if any(m in pipeline.admin_gate.blocked or not provider_ready(pipeline.knowledge_bases[m]) for m in modes):
            raise HTTPException(503,"Provider or profile not ready")
    return {"status": "ready"}

@app.get("/health")
def health():
    """Проверка доступности сервиса. Без pipeline и без записи в logs.db."""
    return {"status": "ok", "service": "rag-assistant-api"}


@app.post("/query", response_model=QueryResponse)
def query(request: QueryRequest, http_request: Request):
    """Обработка вопроса через существующий RAGPipeline."""
    identity = authorize(http_request, "query", request.mode)
    if identity is None and API_AUTH_ENABLED:
        provided_key = http_request.headers.get("X-API-Key", "")

        if not secrets.compare_digest(provided_key.encode(), API_ACCESS_KEY.encode()):
            raise HTTPException(
                status_code=401,
                detail="Неверный или отсутствующий API-ключ",
            )

    pipeline: RAGPipeline = app.state.pipeline
    if pipeline is None or request.mode in getattr(pipeline, "profile_errors", {}):
        raise HTTPException(503, "Knowledge base not ready")
    logger: QueryLogger | None = app.state.logger

    limiter = app.state.rate_limiter

    if limiter is not None:
        client_key = identity or (
            http_request.client.host
            if http_request.client is not None
            else "unknown"
        )

        limit = KNOWLEDGE_BASES[request.mode]["rate_limit_per_minute"]

        if not limiter.check(client_key, request.mode, limit):
            raise HTTPException(
                status_code=429,
                detail="Превышен лимит запросов. Повторите попытку позже.",
            )

    if request.exact_sources and not request.sources:
        raise HTTPException(422, "Exact sources required")

    # Замер только выполнения pipeline.query()
    started_at = time.perf_counter()
    scope_token = cache_scope.set(identity)
    try:
        with (pipeline.admin_gate.read(request.mode) if hasattr(pipeline, "admin_gate") else nullcontext()), stage("query"):
            result = pipeline.query(request.query, mode=request.mode, **({"sources": request.sources} if request.sources is not None else {}), **({"exact_sources": True} if request.exact_sources else {}))
    except Busy:
        raise HTTPException(503, "Synchronization in progress") from None
    except TimeoutError:
        raise HTTPException(status_code=504, detail="Превышено время ожидания LLM") from None
    except ProviderUnavailable:
        raise HTTPException(503, "Provider unavailable") from None
    except ProviderStatus as exc:
        raise HTTPException(503 if exc.status_code == 429 or exc.status_code >= 500 else 502, "Provider error") from None
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Ошибка обработки запроса",
        ) from None

    finally:
        cache_scope.reset(scope_token)

    response_time_ms = (time.perf_counter() - started_at) * 1000

    # Логирование: ошибка логгера не влияет на HTTP-ответ
    if logger is not None:
        try:
            logger.log(
                query=result["query"] if KNOWLEDGE_BASES[request.mode].get("log_content", True) else "[redacted]",
                response=result["answer"] if KNOWLEDGE_BASES[request.mode].get("log_content", True) else "[redacted]",
                from_cache=result["from_cache"],
                response_time_ms=response_time_ms,
                source="api",
                user_id=None,
                username=None,
                mode=request.mode,
                model=result.get("model", pipeline.model),
                usage=result.get("usage"),
            )
        except Exception as e:
            print("Query logging failed")

    return QueryResponse(
        query=result["query"],
        answer=result["answer"],
        from_cache=result["from_cache"],
        model=result.get("model", pipeline.model),
        retrieved_sources=result.get("retrieved_sources", []),
        usage=result.get("usage", {}),
        strategy=result.get("strategy", "semantic"),
        total=result.get("total"),
        page=result.get("page"),
    )


@app.post("/generate", response_model=GenerationResponse, responses={code: {"description": description} for code, description in [(401,"Invalid API key"),(403,"Generation access denied"),(422,"Invalid input or profile"),(429,"Rate limit"),(502,"Invalid provider response"),(503,"Provider unavailable"),(504,"Provider timeout")]})
def generate_endpoint(request: GenerationRequest, http_request: Request):
    identity = authorize(http_request, "generate", request.profile)
    if identity is None and API_AUTH_ENABLED and not secrets.compare_digest(http_request.headers.get("X-API-Key", "").encode(), API_ACCESS_KEY.encode()):
        raise HTTPException(401, "Invalid API key")
    if identity is None and (not GENERATION_ACCESS_KEY or not secrets.compare_digest(http_request.headers.get("X-Generation-Key", "").encode(), GENERATION_ACCESS_KEY.encode())):
        raise HTTPException(403, "Generation access denied")
    entry = app.state.generation_profiles.get(request.profile)
    if entry is None:
        raise HTTPException(422, "Unknown generation profile")
    profile = entry[0]
    text = serialize_input(request.input)
    if len(text) > profile.max_input_length:
        raise HTTPException(422, "Generation input too long")
    limiter = app.state.rate_limiter
    if limiter is not None and not limiter.check(identity or (http_request.client.host if http_request.client else "unknown"), "generate:" + profile.profile, profile.rate_limit_per_minute):
        raise HTTPException(429, "Generation rate limit exceeded")
    with stage("generate"):
        result = generate(entry, text)
    logger = app.state.logger
    if logger is not None:
        try:
            logger.log(query=text if profile.log_content else "[redacted]", response=json.dumps(result["result"], ensure_ascii=False) if profile.log_content else "[redacted]", from_cache=False, response_time_ms=result["response_time_ms"], source="generate", mode=profile.profile, model=result["model"], usage=result["usage"])
        except Exception:
            print("Generation logging failed")
    return result


from retrieval import retrieve as retrieve_chunks


class RetrieveRequest(QueryRequest):
    model_config = {"extra": "forbid"}
    max_context_chars: int = Field(default=12000, ge=1, le=24000)


class RetrievedChunk(BaseModel):
    id: str | None = None
    source: str | None = None
    distance: float | None = None
    text: str


class RetrieveResponse(BaseModel):
    chunks: list[RetrievedChunk]
    matched_chunks: int
    context_chars: int
    truncated: bool
    strategy: str
    usage: dict[str, int | None]


@app.post('/retrieve', response_model=RetrieveResponse)
def retrieve_endpoint(request: RetrieveRequest, http_request: Request):
    identity = authorize(http_request, "retrieve", request.mode)
    if identity is None and API_AUTH_ENABLED and not secrets.compare_digest(
        http_request.headers.get('X-API-Key', '').encode(), API_ACCESS_KEY.encode()
    ):
        raise HTTPException(401, 'Invalid API key')
    # Raw KB text is more sensitive than generated answers. Require an
    # explicitly configured API key even when legacy /query auth is disabled.
    if identity is None and (not API_ACCESS_KEY or not secrets.compare_digest(
        http_request.headers.get('X-API-Key', '').encode(), API_ACCESS_KEY.encode()
    )):
        raise HTTPException(403, 'Retrieval access denied')
    pipeline = app.state.pipeline
    if pipeline is None or request.mode in getattr(pipeline, 'profile_errors', {}):
        raise HTTPException(503, 'Knowledge base not ready')
    limiter = app.state.rate_limiter
    if limiter is not None and not limiter.check(
        identity or (http_request.client.host if http_request.client else 'unknown'),
        request.mode, KNOWLEDGE_BASES[request.mode]['rate_limit_per_minute']
    ):
        raise HTTPException(429, 'Rate limit exceeded')
    started = time.perf_counter()
    try:
        with (pipeline.admin_gate.read(request.mode) if hasattr(pipeline, "admin_gate") else nullcontext()):
            result = retrieve_chunks(pipeline, request.query, request.mode,
                                     request.sources, request.max_context_chars)
    except Busy:
        raise HTTPException(503, "Synchronization in progress") from None
    except TimeoutError:
        raise HTTPException(504, 'Provider timeout') from None
    except ProviderUnavailable:
        raise HTTPException(503, 'Provider unavailable') from None
    except ProviderStatus as exc:
        raise HTTPException(503 if exc.status_code == 429 or exc.status_code >= 500 else 502, 'Provider error') from None
    except Exception:
        raise HTTPException(500, 'Retrieval failed') from None
    logger = app.state.logger
    if logger is not None:
        try:
            logger.log(query='[redacted]', response='[redacted]', from_cache=False,
                       response_time_ms=(time.perf_counter()-started)*1000,
                       source='retrieve', mode=request.mode, model='retrieval-only',
                       usage=result['usage'])
        except Exception:
            print('Retrieval logging failed')
    return result
