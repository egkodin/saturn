# Saturn

Saturn — спокойный командный инструмент для совместного создания текстов: лента, профили, комнаты с realtime-чатом, уведомления и редактор с AI-предложениями.

## Архитектура

- FastAPI + SQLAlchemy 2 + Alembic;
- PostgreSQL как источник истины;
- Redis для refresh-ротации, rate limits, AI-бюджетов, WebSocket leases и Pub/Sub;
- приватное S3-compatible хранилище; локально — MinIO;
- vanilla HTML/CSS/JS за Nginx, без frontend-фреймворка;
- несколько backend-инстансов с восстановлением пропущенной chat-истории из PostgreSQL.

Runtime и dev-зависимости разделены: `backend/requirements.txt` и `backend/requirements-dev.txt`. Логи приложения идут в stdout. Swagger/OpenAPI доступны только вне production.

## Быстрый запуск

Нужны Docker Compose и `rtk`.

```bash
rtk cp .env.example .env
rtk openssl rand -hex 32
```

Запишите результат второй команды в `SECRET_KEY` файла `.env`, затем:

```bash
rtk docker compose up --build --scale backend=2
```

Проверка:

```bash
rtk curl http://localhost/api/health/live
rtk curl http://localhost/api/health/ready
```

Интерфейс: [http://localhost](http://localhost). MinIO console доступна только локально на [http://127.0.0.1:9001](http://127.0.0.1:9001). База, Redis и MinIO API также публикуются исключительно на loopback; backend наружу не публикуется.

Остановить проект без удаления данных:

```bash
rtk docker compose down
```

## Конфигурация и секреты

Минимальные настройки находятся в `.env.example`.

- `SECRET_KEY`: случайное значение не короче 32 символов;
- `POSTGRES_PASSWORD`: отдельный пароль БД;
- `REDIS_URL`: общий Redis для всех backend-инстансов;
- `S3_*`: приватный S3 bucket и credentials;
- `FRONTEND_URL`, `TRUSTED_HOSTS`, `TRUSTED_PROXY_IPS`: точные production origins/hosts/proxy CIDR;
- `AI_API_KEY`, `AI_MODEL`, `AI_BASE_URL`: AI-provider; ключ не попадает клиенту или в логи;
- `AI_DAILY_REQUEST_LIMIT_*`, `AI_MAX_CONCURRENT_*`: расходы и конкуренция AI;
- `COOKIE_SECURE=true` и `APP_ENV=production`: обязательны в production.

Production-конфигурация отклоняет HTTP frontend/S3 URL, localhost origins, placeholder secrets и стандартные MinIO credentials. TLS должен завершаться на доверенном edge/proxy перед Nginx; public S3 access включать нельзя.

## Администраторы

Права больше не выдаются автоматически при startup. Команды идемпотентны и отказываются менять удалённый или неактивный аккаунт:

```bash
rtk docker compose exec backend python -m app.cli admin grant --username alice
rtk docker compose exec backend python -m app.cli admin revoke --username alice
```

## Миграция legacy media

Новые uploads сначала декодируются Pillow, ограничиваются 25 MP и 8000×8000, очищаются от metadata, перекодируются в JPEG/PNG/WebP и сохраняются приватно. GIF не принимается.

Legacy import не удаляет исходники. Dry-run проверяет путь, размер и декодирование:

```bash
rtk docker compose run --rm migrate alembic upgrade 20260816_0007
rtk docker compose run --rm migrate python -m app.cli media import --dry-run
rtk docker compose run --rm migrate python -m app.cli media import
rtk docker compose run --rm migrate python -m app.cli media import --dry-run
rtk docker compose run --rm migrate alembic upgrade head
```

Повторный dry-run после импорта должен показать `imported=0 failed=0`. Миграция удаления legacy URL-колонок сама остановится, если остались неперенесённые ссылки.

## Безопасный rollout

Даже для локальных данных сначала создайте backup:

```bash
rtk mkdir -p backups
rtk docker compose exec -T db pg_dump -U saturn -Fc -f /tmp/saturn-before-upgrade.dump saturn_db
rtk docker compose cp db:/tmp/saturn-before-upgrade.dump backups/saturn-before-upgrade.dump
rtk cp -a backend/media backups/legacy-media
rtk cp -a backend/private_media backups/legacy-private-media
```

Затем выполните media flow выше и запустите новые инстансы:

```bash
rtk docker compose up -d --build --scale backend=2
rtk curl http://localhost/api/health/ready
```

Исходные media-файлы сохраняйте до ручной проверки S3 и UI. Миграции `0006`/`0009` прекращают работу при обнаружении некорректных или дублирующихся данных вместо молчаливого исправления.

## Rollback

Остановите приложение, но оставьте БД доступной:

```bash
rtk docker compose stop nginx backend migrate
rtk docker compose cp backups/saturn-before-upgrade.dump db:/tmp/saturn-before-upgrade.dump
rtk docker compose exec -T db pg_restore -U saturn --clean --if-exists -d saturn_db /tmp/saturn-before-upgrade.dump
rtk cp -a backups/legacy-media/. backend/media/
rtk cp -a backups/legacy-private-media/. backend/private_media/
```

После restore запускайте прежний образ/commit. Не используйте `docker compose down -v`: эта команда удалит volumes PostgreSQL и MinIO.

## Локальная разработка без Docker

Для unit-тестов достаточно Python 3.12:

```bash
rtk python3.12 -m venv .venv
rtk .venv/bin/pip install -r backend/requirements-dev.txt
rtk env PYTHONPATH=backend APP_ENV=test SECRET_KEY=test-secret-key-should-be-long-and-random-12345 .venv/bin/pytest -q
```

Полный runtime требует PostgreSQL, Redis и S3. После их настройки:

```bash
rtk env PYTHONPATH=backend .venv/bin/alembic -c backend/alembic.ini upgrade head
rtk env PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

## Тесты и аудиты

```bash
rtk env PYTHONPATH=backend .venv/bin/pytest -q
rtk .venv/bin/bandit -r backend/app -ll
rtk .venv/bin/pip-audit -r backend/requirements.txt
rtk npm ci --prefix frontend
rtk npm run test:e2e --prefix frontend -- --list
```

Live Playwright + axe smoke требует запущенный Compose stack и Chromium:

```bash
rtk npm run test:e2e:install --prefix frontend
rtk npm run test:e2e --prefix frontend
```

CI дополнительно проверяет:

- чистый PostgreSQL → head, полный downgrade и повторный upgrade;
- upgrade существующей схемы `0005` → head;
- constraints, indexes, cascades и `pg_trgm`;
- Redis Pub/Sub между двумя broker-инстансами и общий WS connection limit;
- приватный MinIO round-trip;
- два backend-инстанса;
- auth/feed/chat/editor/admin browser smoke и WCAG 2.2 AA;
- Bandit Medium/High, Gitleaks и `pip-audit`.

## Эксплуатационные свойства

- `/api/health/live` не обращается к зависимостям;
- `/api/health/ready` проверяет PostgreSQL, Redis и S3;
- list API используют opaque keyset cursors, `limit=50`, максимум 100;
- API errors имеют вид `{"error":{"code","message","fields":[]},"request_id":"..."}`;
- media cleanup использует `FOR UPDATE SKIP LOCKED` и exponential backoff;
- WebSocket payload ограничен 64 KiB, send queue bounded, leases обновляются каждые 30 секунд;
- AI context ограничен текущим документом и историей той же сессии, а применение защищено optimistic revision.
