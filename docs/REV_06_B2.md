# REV-06-B2

Startup isolates collection initialization and recovery by mode. Failed modes remain blocked and retry every 30 seconds; initial startup is sequential. Global /health/ready is 503 if any mode failed; /health/ready?mode=portfolio checks one mode. Admin status includes sanitized per-mode errors. Generation provider connectivity is not implied by index readiness.

Offline migration retains the old collection and atomically switches the SQLite mapping only after source, chunk, vector and bounded retrieval smoke checks. No collection is deleted automatically. Failed candidates may remain for later cleanup. Rollback validates the retained collection against current sources; if sources changed it refuses rather than overwriting them. Back up to a new directory outside the data root. Stop all writers first; use the existing process lock. Example from assistant_api with the managed runtime environment:

    python -m admin.embedding_migration --mode portfolio --provider gigachat --model Embeddings --backup /backup/b2-before --offline-confirmed --paid-api-confirmed
    python -m admin.embedding_migration --mode portfolio --rollback --backup /backup/b2-rollback --offline-confirmed

Real provider calls and semantic relevance benchmarks are B3 tasks. Do not execute migration against production during B2 acceptance. Source rollback is separate from index mapping rollback.
