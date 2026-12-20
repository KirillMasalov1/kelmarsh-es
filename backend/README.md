# Backend Kelmarsh ES

Запуск из корня проекта после `make test`

```sh
.venv/bin/uvicorn backend.main:create_app --factory --workers 1
```

Откройте [Swagger UI](http://127.0.0.1:8000/docs). Отправьте Request через
POST /v1/analyses с уникальным UUID, объектом «1», окном UTC на границах
10 минут, режимом targeted и целью F02. Проверьте статус через GET
/v1/analyses/{run_id}. Сейчас ожидается failed с кодом not_implemented.
Первый незавершённый этап — worker_database. Данные БД при этом не меняются.

## Карта модулей

| Модуль | Вход → выход и ответственность | Готовность |
|---|---|---|
| [main](main.py) | create_app → FastAPI. lifespan проверяет Bundle и управляет очередью | Работает |
| [api](api.py) | submit и retrieve возвращают TaskStatus или Problem | Работает для задач |
| [tasks](tasks.py) | AnalysisQueue хранит статусы, process_request передаёт Request в run_analysis | Пул и таймер работают, подключение ресурсов предстоит |
| [domain](domain.py) | Неизменяемые сообщения между модулями | Типы определены |
| [postgres_facts](postgres_facts.py) | Engine → снимок. Паспорта → Frame, пакет Metric → Fact | Готовы read_snapshot и turbine_query для F02 |
| [catalog](catalog.py) | build_catalog объединяет Bundle и паспорта. Catalog разрешает связи, цели и продукции | Каркас |
| [engine](engine.py) | run_analysis связывает план, чтение, вывод и объяснение | Этапы описаны, обход предстоит |
| [losses](losses.py), [features](features.py) | Измерения → расчётные значения | Есть отдельные проверенные функции |
| [evaluator](evaluator.py) | Правило, проверка и факты → Evaluation | Исполнение одной продукции работает |
| [explanation](explanation.py) | explain сокращает Analysis до Report | Каркас |

[Контракты](../docs/contracts.md) · [решение и ограничения](../docs/decisions/011-backend.md) · [API](../frontend/README.md)
