# Backend Kelmarsh ES

Запуск из корня проекта после `make test`

```sh
.venv/bin/uvicorn backend.main:create_app --factory --workers 1
```

Откройте [Swagger UI](http://127.0.0.1:8000/docs). Отправьте Request через
POST /v1/analyses с уникальным UUID, объектом «1», окном UTC на границах
10 минут, режимом targeted и целью F02. Проверьте статус через GET
/v1/analyses/{run_id}. При работающей БД (make setup) ожидается failed с кодом
not_implemented. Первый незавершённый этап — plan_checks. Без БД или файла .env
код будет unavailable. Данные БД при этом не меняются.

## Карта модулей

| Модуль | Вход → выход и ответственность | Готовность |
|---|---|---|
| [main](main.py) | create_app → FastAPI. lifespan проверяет Bundle и управляет очередью | Работает |
| [api](api.py) | submit и retrieve возвращают TaskStatus или Problem | Работает для задач |
| [tasks](tasks.py) | AnalysisQueue хранит статусы, process_request передаёт Request в run_analysis. Недоступная БД даёт Problem unavailable | Пул, таймер и ресурсы процесса работают |
| [domain](domain.py) | Неизменяемые сообщения между модулями | Типы определены |
| [postgres_facts](postgres_facts.py) | Engine → снимок. Паспорта → Frame, пакет Metric → Fact по десятиминутным окнам | Готовы worker_database, read_snapshot, read_assets, read_facts для каналов F02 турбины. Остальные таблицы предстоят |
| [catalog](catalog.py) | build_catalog объединяет Bundle и паспорта. Catalog разрешает связи, классы, цели и продукции | Работает |
| [engine](engine.py) | run_analysis связывает план, чтение, вывод и объяснение | Этапы описаны, обход предстоит |
| [losses](losses.py), [features](features.py) | Измерения → расчётные значения | Есть отдельные проверенные функции |
| [evaluator](evaluator.py) | Правило, проверка и факты → Evaluation | Исполнение одной продукции работает |
| [explanation](explanation.py) | explain сокращает Analysis до Report | Каркас |

[Контракты](../docs/contracts.md) · [решение и ограничения](../docs/decisions/011-backend.md) · [API](../frontend/README.md)
