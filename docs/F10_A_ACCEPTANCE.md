# F10-A — Administration Core Acceptance

Date: 2026-12-18
Target release: v1.3.0
Status: ACCEPTED — local acceptance

## Environment

- Python 3.14.4
- Docker Desktop
- SQLite
- ChromaDB
- FastAPI / Uvicorn

## Automated regression

- RAG Assistant: 134/134 PASS
- AI IT Service Desk: 302/302 PASS
- Total: 436/436 PASS
- New F10-A tests: 17 PASS

## Component acceptance

- Authentication and CSRF: PASS
- Profile persistence: PASS
- Real ChromaDB indexing: PASS
- Repeated synchronization: PASS
- Concurrent operation protection: PASS
- Selective document deletion: PASS
- Snapshot replay: PASS
- Persistence: PASS
- Offline backup and restore: PASS

## System acceptance

- HTTP startup and public API: PASS
- Public query/retrieve synchronization gate: PASS
- Generation independence: PASS
- Concurrent synchronization rejection: PASS
- Abrupt process exit and startup recovery: PASS
- Restart persistence: PASS

## Known limitations

- External providers simulated during acceptance.
- Container recreation not covered.
- Legacy CLI writer exclusion requires verification.
- ChromaDB emits a Python deprecation warning.

## Deferred to F10-B

- Administration web interface.
- Browser acceptance.

## Deferred to F10-C

- Security hardening and final security audit.
- Container recreation and volume persistence.
- Legacy writer exclusion verification.
- Production migration and release acceptance.

## Production

No production deployment performed.
Existing running containers and production data unchanged.

## Conclusion

F10-A administration core accepted locally.
Ready for F10-B implementation.
