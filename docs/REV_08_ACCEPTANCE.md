# REV-08 — итоговая приёмка, 27.12.2026

- REV-08-A: локальная и интеграционная приёмка PASS.
- REV-08-B: VPS backup, off-host, OLD/NEW/ROLLBACK restore PASS.
- REV-08-C1: релизы и GitHub Actions PASS.
- REV-08-C2: опубликованные образы, миграция и переключение PASS.
- Ручная production-приёмка: RAG 6/6, Service Desk 7/7 PASS (сообщение пользователя).
- Post backup off-host и изолированное восстановление данных и credentials PASS.
- Авторизация после восстановления, защищённый GET и logout PASS.
- VPS audit: активные образы, volumes, backup timer PASS.

## Релизы

- rag-assistant: v1.4.0, `e0ce2114faa4cb257625ce78fa72ad185b54dd3e`, `ghcr.io/glazounov-ai/rag-assistant@sha256:a97199d45d2a26336fcab76d51b6888943fa2a2ee5a4558c1ece89611286a4b4`.

- ai-it-service-desk: v1.3.0, `9e799ac9ca36f234c530e04aa3163d8cc75e4b46`, `ghcr.io/glazounov-ai/ai-it-service-desk@sha256:8f5856f7b0f127a5d443d94163224c806d7848d90707457aa3c50257f64e8f01`.

## Контрольная копия

`ai-vps-20261227T093458Z.tar.gz`; SHA256 `55ab0fe64cb7c6fcf9f2e953945b62a8ae356f3ed0efb28a32b9a7c047fcc047`.

Коллекции: {'api_rag_collection': 15, 'it_service_desk_kb': 33, 'portfolio_kb': 136}.

Заявки: 9.

## Ограничения

Проверены целостность SQLite, выбранные счётчики и поиск по сохранённому вектору, не полное сравнение строк. Существующие нарушения FK ChromaDB не исправлялись. Реальный LLM проверен в production, не на изолированном стенде. Проверена конфигурация таймера, не ожидание следующего планового запуска. Старые контейнеры, образы и volumes сохранены. Автоматический откат после публичных записей запрещён. GigaChat embeddings HTTP 402 остаётся ограничением тарифа. Сетевой доступ с российского хостинга остаётся отдельной задачей.
