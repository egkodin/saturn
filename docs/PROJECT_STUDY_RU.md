# Изучение проекта Saturn

## 1) Кратко о проекте

Saturn — это full-stack веб‑платформа для совместной работы пользователей и AI: публикация постов, лайки/комментарии, чат, AI‑редактор с историей версий, профили, поиск и уведомления.

Технологический стек:
- **Backend**: FastAPI + SQLAlchemy Async + PostgreSQL + Alembic
- **Frontend**: vanilla HTML/CSS/JS (мультистраничный интерфейс)
- **Infra**: Nginx + Docker Compose
- **QA**: pytest + GitHub Actions CI

## 2) Архитектура по слоям

### Backend

Структура backend построена по типичному service-oriented подходу:
- `app/core` — конфигурация, логирование, безопасность.
- `app/db` — инициализация БД, engine/session, транзакционный lifecycle.
- `app/models` — SQLAlchemy ORM-модели предметной области.
- `app/schemas` — Pydantic-схемы API.
- `app/routers` — REST endpoints по bounded-context.
- `app/services` — бизнес-логика (AI, уведомления, коллаборация).

Запуск приложения происходит через lifespan-хук, где выполняется подготовка таблиц и логирование старта.

### Frontend

Frontend организован как набор HTML-страниц (`feed`, `chat`, `editor`, `profile`, auth-страницы). Маршрутизация и раздача статики делегированы Nginx.

### Инфраструктура

`docker-compose.yml` поднимает сервисы в локальном окружении. Nginx выступает в роли reverse proxy для API и статических страниц.

## 3) Сильные стороны реализации

1. **Безопасность авторизации**
   - cookie-based auth вместо хранения JWT в `localStorage`.
   - refresh/access cookie-подход с конфигурацией `SameSite`, `Secure`, `Domain`.

2. **Конфигурируемость**
   - централизованный `Settings` через pydantic-settings.
   - поддержка `.env` и production-валидаций (например, длина `SECRET_KEY`).

3. **Надежность запуска**
   - ретраи подключения к БД при инициализации.
   - idempotent SQL-патчи для индексов и части колонок.

4. **Наблюдаемость**
   - request middleware с `X-Request-ID` и метрикой длительности каждого запроса.
   - логирование в консоль/файл.

5. **Покрытие тестами**
   - покрыты auth, лайки/уведомления, поиск, чат-валидации, версии документов, rollback, AI-stream сценарии.

## 4) Обнаруженные технические риски

1. **Смешение миграций и runtime DDL**
   - `create_tables()` выполняет SQL‑изменения схемы на старте приложения.
   - Риск дрейфа схем между окружениями и дублирования ответственности с Alembic.

2. **Нестабильность одного тестового сценария в изоляции окружения**
   - `test_collab_ai_prompt_streams_and_persists` может триггерить подключение к реальному PostgreSQL во время стриминга и падать при отсутствии БД.
   - Требуется стабилизировать dependency boundaries при save-пути внутри streaming endpoint.

3. **Безопасность production-периметра (roadmap)**
   - В README отмечено отсутствие rate limiting / CSP / headers hardening как обязательных production-доработок.

## 5) Рекомендации (приоритетный план)

### P0 (критично)
1. **Полностью разделить миграции и runtime-инициализацию**
   - В runtime оставить только health-check подключения и отказоустойчивое создание engine/session.
   - DDL/ALTER/INDEX — только через Alembic migration scripts.

2. **Исправить flaky/integration-path тест AI streaming**
   - Изолировать сохранение результата stream в тестовой in-memory/fixture-сессии.
   - Явно замокать/переопределить источник `save_db`, чтобы тест не уходил в внешний Postgres.

### P1 (важно)
3. **Усилить контракты API**
   - Добавить унифицированные error-codes и correlation-id в error payload.
   - Привести ошибки к предсказуемому формату для frontend.

4. **Наблюдаемость и эксплуатация**
   - Вынести structured logs (json) для production.
   - Добавить базовые технические метрики (latency, DB pool, AI upstream failures).

### P2 (полезно)
5. **Оптимизация поиска**
   - Переход с `ILIKE` на полнотекстовый поиск Postgres (`tsvector`, ranking, индексация).

6. **Расширение realtime-уведомлений**
   - Delivery уведомлений через websocket/sse, а не только pull API.

## 6) Что уже проверено в рамках изучения

- Структура репозитория и ключевые модули backend/frontend/infra.
- Конфигурационный слой и security-параметры.
- Основные тесты `pytest` (9 шт): 8 passed, 1 failed из-за недоступного PostgreSQL в одном сценарии AI stream persistence.

## 7) Итог

Проект в хорошем инженерном состоянии для MVP+/beta: есть четкая модульность, покрытие тестами, CI, конфигурируемость и понятный DX.

Для production-готовности основная зона роста — строгое управление миграциями, стабилизация AI-stream persistence path в тестах и усиление security/observability perimeters.
