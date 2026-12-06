# CreditShield

CreditShield — локальный сервис анализа финансовых признаков и подготовки объяснений. Backend: FastAPI, CatBoost, SQLAlchemy/Alembic; отдельные сценарии генерации используют Qwen3 через `llama-cpp-python`. Frontend — Node.js static server/reverse proxy и страницы кабинета.

## Запуск

Linux:

```bash
bash start.sh
# повторное управление
./local.sh start|status|restart|stop
```

Windows 10/11 x64: запустите `start.bat`.

Frontend по умолчанию открывается на `http://localhost:4173`, API — `http://127.0.0.1:8000`. Health endpoint: `/health`; OpenAPI: `/api/v1/openapi.json`.

Для локальной конфигурации создайте `.env` на основе `.env.example`. Не помещайте секреты и реальные клиентские данные в Git.

## Основные API-маршруты

- `POST /api/v1/explain` — анализ анкеты и первичное объяснение модельных факторов.
- `POST /api/v1/bank/explain` — объяснение с официальными reason codes, переданными банком; требует `X-Bank-API-Key`.
- `POST /api/v1/chat` — продолжение диалога по `dialog_id`.
- `GET /api/v1/openapi.json` — публичный контракт основного API.

Внутренний backend кабинета использует `/_site/*`, панель платформы — `/_admin/*`. Эти маршруты не являются банковским API-контрактом.

## Данные и модели

CatBoost bundle находится в `models/model_bundle.joblib`. Исходные обучающие датасеты намеренно не входят в пакет: поместите разрешённые к использованию данные в `datasets/` перед обучением. Qwen GGUF не хранится в Git; `download_qwen.py` скачивает модель с проверкой SHA-256. Убедитесь в наличии прав на распространение любых моделей и frontend assets перед публичной публикацией.

## Проверки

```bash
python -m pytest -q
python -m compileall -q .
cd site/client && npm run check
```

## Важное ограничение Qwen

Контрольный инференс 19 декабря 2026 года подтвердил выполнение генерации, но выявил неподтверждённые утверждения в ответе, которые текущий groundedness-аудит ошибочно принял. До усиления аудита `accepted=true` не гарантирует, что каждое утверждение ответа следует из переданного контекста. Не считать свободную генерацию Qwen полностью подтверждённой для клиентского production.
