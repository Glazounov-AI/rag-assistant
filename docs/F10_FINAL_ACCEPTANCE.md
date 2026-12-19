# F10 final release candidate
Base b7e6cca; Python 3.14.4. Existing acceptance: 140 RAG + 302 Service Desk, browser PASS. Final gates: regression, browser, isolated persistence/crash replay/backup, real OpenAI smoke. No production changes by scripts.

## Migration and rollback
Stop all writers before copying data; do not share the volume with legacy binaries or GigaChat. Back up the entire existing data root (including db and rag if present), deployment configuration and image digest. For pre-admin data with no rag directory, use an offline volume-level backup; the admin backup tool requires both directories. Restore to a new volume, never overwrite the live volume. Test the restored copy with the old image before migration. Enable RAG_ADMIN_ENABLED=1 only with a strong password hash, HTTPS, persistent /data/db and /data/rag; never enable RAG_ADMIN_INSECURE_LOCAL in production. Preserve existing client credentials and packages. Start one worker, check /health/ready and existing query/retrieve/generate clients. Rollback: stop new image, select original image and original untouched volume/configuration. Do not reuse migrated volume with old code. No tag or push until acceptance.

## Limits
Real provider smoke covers current OpenAI only, not legacy GigaChat. Security checks are targeted, not a penetration test. Synthetic crash test uses a barrier before embedding, not every possible storage failure. Production migration requires separate approval and environment-specific commands.

## Final local acceptance — 2026-12-19

- Installation: PASS
- Full regression: PASS
- Automated browser acceptance: PASS
- Security acceptance: PASS
- Forced interruption and startup recovery: PASS
- Container recreation and persistence: PASS
- Offline backup and restore: PASS
- OpenAI connectivity: DEFERRED (local API key unavailable)
- Production deployment: NOT STARTED

Acceptance harness corrections:
- LF/CRLF normalization for base checksum verification.
- Docker volume initialization with explicit permissions.
- volume-nocopy for persistent test mounts.
- Immediate detection of stopped containers.
- Progress reporting and Docker command timeouts.

Known minor issue:
- Redundant container cleanup produces harmless
  "No such container" messages after successful acceptance.

Release candidate: v1.3.0
Production baseline remains v1.2.0.
