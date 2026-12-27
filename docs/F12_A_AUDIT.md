# F12-A — ревизия актуального BASE и реализация

BASE: RAG 12bf20fb15c558123e1409b9abb6ceb6cae4de8d; SD 831c1149fad5886cfc97a0af1d0253825b38c1c1.
HANDOFF SHA 10/10; BASE SHA 6/6. Исторические результаты REV-08 не считаются результатами F12.

| Путь | Риск BASE | Изменение F12-A |
|---|---|---|
| config.py | support/portfolio обязательны; seed при импорте | universal.py, версия каталога, read-only load |
| vector_store.py | catch Exception → create_collection | обычное открытие только get_collection; явный create |
| rag_pipeline.py | стартовый scan, delete, embeddings, replay | только открытие; незавершённые job блокируются |
| integration_packages.py | резервирование личных ID | default; пакеты opt-in; bootstrap валидирует итог |
| bootstrap.py | отсутствовало | чистая установка, explicit config, demo, upgrade |
| admin/embedding_migration.py | создание при открытии; remapping | явное создание нового индекса; default защищена |
| admin/router, ui, sync, restore | последний документ запрещён; неявная очистка при startup | явное зеркало, подтверждение удаления, пустой snapshot |
| admin/offline_sync.py | replay был стартовым | отдельная offline операция, backup, lock, проверка snapshot |
| api.py | readiness фактически зависел от startup индексации | разделение liveness/ready; auth без изменений |
| Docker/Compose | обязательные прикладные файлы и сеть | исключение data, самостоятельный compose, старый compose отдельно |
| SD rag_client.py | /query, /retrieve mode=it_service_desk, /generate classifier/semantic | HTTP и JSON формы, mode, ACL, ключи оставлены; код SD неизменён |
| fixtures/CI | старые тесты жёстко ожидают support, portfolio, implicit creation/startup sync | добавлен изолированный A01–A07; старые fixtures требуют адаптации в F12-C |

Проверка сайта: текущий контракт наследуется из прежнего profile=portfolio
и catalog query routing; сам сайт не входит в BASE и не тестировался.

Приёмка: A01–A06 автоматизированы; A07 — синтетическая legacy установка,
реальный SD integration package из предоставленного BASE, искусственный
провайдер и API-контракт. Не является тестом настоящей production копии.
Требуются локальные Python 3.14.4, pinned requirements и Docker Desktop.
Старый полный pytest, браузер, реальный LLM, реальная копия production,
проверка backup/restore на VPS, экспорт/импорт и массовый ZIP — не завершены
в этом пакете. Не публиковать main/tag до полного цикла F12.

Ограничение: bootstrap атомарно публикует конфигурационный файл только
после валидации и создания запланированных ресурсов, чистит ресурсы
созданной попытки при обычном исключении. При внезапном завершении процесса
или сбое Chroma до публикации каталога нужен явный контроль данных;
повторный startup не пытается автоматически воссоздать индекс.
