# F10 — Production acceptance v1.3.0

Date: 2026-12-20. Runtime source: 18ef4d4 (feature/f10-administration).

## Accepted scope
- F10-A/B/C administration, browser acceptance, crash recovery, backup/restore and database access protection: PASS (local acceptance).
- Regression: 140 RAG + 302 Service Desk tests passed at F10-C2; final regression also reported PASS.
- Production RAG container rag-assistant-f10, image rag-assistant:v1.3.0-rc.18ef4d4, Python 3.14.4, healthy.
- Production volume rag-assistant_app-data_v130; original container and volume retained. Staging volume retained. Backup directory /opt/ai-projects/backups/f10-v1.3.0 (9.2M at preflight).
- SQLite integrity and original collection counts 15/33/135 verified before production test document. No full row-hash comparison claimed.
- Admin HTTPS /admin/ on port 8443: login, document editing, preview, sync, history, snapshot PASS. Anonymous admin API 401.
- Dedicated portfolio client: anonymous query 401, support mode 403, portfolio 200 and control answer Аметист-4729. HTTPS /website/query 401/200 locally on VPS; public /query 404.
- Service Desk remains healthy; VPN diagnostic dialogue escalated to Network and prepared an unsent draft. PASS with observations below.

## Deferred items
- F10-WEB-01 BLOCKED: Majordomo outbound HTTPS to DHost. Port 443 TCP handshake observed, no TLS ClientHello at VPS; no packets from Majordomo on 8443 in capture. Exact cause unconfirmed. Support contacted. Website end-to-end acceptance pending. Keep control document f10-production-test.md until successful website test, then delete and sync. Remove temporary public PHP diagnostic file if still present.
- SD-ISSUE-01 OPEN: topic switching without explicit confirmation.
- SD-ISSUE-02 OPEN: repeated request for already supplied error code.
- SD-KB-01 BACKLOG: check VPN knowledge coverage for error 691 before attributing action choice to semantic engine.

## Release and rollback
No production restart for documentation/tag publication. CI builds and tests a new release image; its digest is not assumed identical to the deployed RC. Retain existing deployment and backups. Release publication is confirmed only after successful tag CI and GHCR verification. Full website acceptance remains pending.
