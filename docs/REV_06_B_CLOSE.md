# REV-06-B acceptance

GigaChat API: https://api.giga.chat/v1; OAuth https://ngw.devices.sberbank.ru:9443/api/v2/oauth. Configure GIGACHAT_AUTH_KEY, GIGACHAT_SCOPE=GIGACHAT_API_PERS, GIGACHAT_CA_FILE (trusted PEM mounted read-only outside repository), GIGACHAT_API_BASE. Restart after changes. Never disable TLS.

For mixed profiles use generation_provider=gigachat, model=GigaChat-2, embedding_provider=openai, embedding_model=text-embedding-3-small. Existing OpenAI defaults unchanged. Audit external manifests and saved admin settings for obsolete GigaChat model; update explicitly, no automatic rewrite. Generation-only change does not require reindexing. UI suggestions are not an entitlement list.

Reported local acceptance: B1/B2/FIX-02 regression PASS; offline Chroma migration/rollback and HTTP 402 isolation PASS; OpenAI generation/structured/embeddings PASS; new GigaChat TLS/OAuth/models/structured PASS; mixed components PASS. GigaChat embeddings IMPLEMENTED / LIVE ACCEPTANCE BLOCKED (HTTP 402); no actual vectors verified. Model listing does not imply entitlement. No production changes. CLOSE regression, browser and HTTP degraded-path checks pending. Full successful live Service Desk HTTP workflow remains unverified.
