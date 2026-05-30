# Saturn

Социальная платформа для совместной работы людей и ИИ: лента постов, чат, AI-редактор, профили, поиск, уведомления и история версий документов.

## Что внутри

- `backend`: FastAPI + SQLAlchemy + PostgreSQL + Alembic
- `frontend`: Vanilla HTML/CSS/JS
- `nginx`: маршрутизация статики, API и WebSocket
- `docker-compose.yml`: локальный запуск всей системы

## Что было улучшено

- cookie-based auth вместо хранения JWT в `localStorage`
- профили пользователей и страница `/profile`
- поиск по пользователям и постам
- админ-панель `/admin` со статистикой, журналом модерации и удалением постов/комментариев с обязательной причиной
- уведомления о лайках, комментариях и сообщениях
- история версий документов и откат в редакторе
- валидация комнат чата и безопаснее WebSocket-auth
- логирование в консоль и файл
- подготовка миграций Alembic
- pytest + GitHub Actions CI
- мобильная адаптация ключевых страниц
- кастомный курсор только на странице ознакомления и только для desktop pointer

## Быстрый старт

### 1. Подготовь окружение

```bash
cp .env.example .env
```

Заполни минимум:

```env
POSTGRES_PASSWORD=your_password
SECRET_KEY=<результат команды openssl rand -hex 32>
AI_PROVIDER=zveno
AI_API_KEY=sk-...
AI_MODEL=vendor/model
AI_BASE_URL=https://api.zveno.ai/v1/chat/completions
```

Сгенерировать ключ можно так:

```bash
openssl rand -hex 32
```

### 2. Запусти проект

```bash
docker compose up --build
```

После запуска будут доступны:

- `http://localhost/` — landing
- `http://localhost/feed` — лента
- `http://localhost/chat` — чат
- `http://localhost/editor` — AI-редактор
- `http://localhost/profile?u=<username>` — профиль
- `http://localhost/admin` — админ-панель
- `http://localhost/api/docs` — Swagger

## Локальная разработка без Docker

### Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

Если база уже была создана до появления Alembic, `alembic upgrade head` теперь аккуратно создаст только отсутствующие таблицы и не попытается пересоздать существующие.

### Frontend

Для корректных маршрутов лучше использовать nginx из `docker compose`.
Для быстрой вёрсточной проверки можно поднять статический сервер:

```bash
cd frontend
python3 -m http.server 3000
```

## Миграции

Проект теперь подготовлен под Alembic:

```bash
cd backend
alembic upgrade head
```

Создать новую миграцию:

```bash
alembic revision -m "describe change"
```

## Тесты

```bash
pip install -r backend/requirements.txt
pytest
```

Покрыты базовые сценарии:

- регистрация и cookie-auth
- лайки и уведомления
- поиск
- валидация чатов
- версии документов и rollback

## Переменные окружения

Ключевые переменные:

- `APP_ENV=development|test|production`
- `SECRET_KEY`
- `ACCESS_COOKIE_NAME`
- `REFRESH_COOKIE_NAME`
- `COOKIE_SECURE`
- `COOKIE_SAMESITE`
- `AI_PROVIDER`
- `AI_API_KEY`
- `AI_MODEL`
- `AI_BASE_URL`
- `POSTGRES_*`
- `FRONTEND_URL`
- `FRONTEND_EXTRA_ORIGINS`
- `TRUSTED_HOSTS` — API hostnames через запятую для production/прокси
- `LOG_LEVEL`
- `ADMIN_USERNAMES` — список username через запятую; эти пользователи получают права администратора при старте backend

Смотри полный шаблон в `.env.example`.

## Архитектурные заметки

- Лайки защищены уникальным индексом на `(post_id, user_id)`.
- Документы редактора сохраняют версионную историю в `collab_document_versions`.
- Уведомления хранятся в отдельной таблице и доступны через `/api/notifications`.
- Поиск отдает объединённый ответ через `/api/search`.
- Docker-старт выполняет `alembic upgrade head` перед запуском backend, а само приложение при старте только проверяет доступность базы и больше не меняет схему через `create_all`/ручные DDL.

## CI

Workflow находится в `.github/workflows/ci.yml` и запускает `pytest` на `push` и `pull_request`.

## Ограничения и что можно развивать дальше

- Сейчас уведомления текстовые и без realtime push.
- Полнотекстовый поиск пока реализован через SQL `ILIKE`, без `tsvector`.
- Для production лучше добавить rate limiting, CSP/secure headers и нормальную revocation-стратегию для refresh token.
