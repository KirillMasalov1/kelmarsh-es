---
name: kelmarsh-tests-e2e
description: >-
  Сквозная проверка. Используйте при работе с tests/e2e/ в Kelmarsh ES.
---

# Сквозная проверка

Проверьте профиль и доступность Docker. Сопоставьте отчёт с запросом, периодом, фактами и ограничениями. Отдельно укажите пропущенные сценарии.

Проверка из корня проекта — `make test-e2e`.

В скобках указаны входы без неявного экземпляра класса, после стрелки — тип результата. У процедуры None означает отсутствие возвращаемого значения. У теста успешный исход означает, что все проверки прошли.

## [test_mvp.py](test_mvp.py)

Сквозная проверка: HTTP → очередь → вывод → PostgreSQL → отчёт.

Требует загруженной базы (make setup). Запуск: make test-e2e. Сервер поднимается
настоящим uvicorn на свободном порту, двойников нет.

- `free_port() → int` — Получить свободный локальный порт.
- `MvpTests.setUpClass() → None` — Подготавливает ресурсы сквозной проверки перед запуском класса.
- `MvpTests.stop() → None` — Остановить только тот сервер, который запустил тест.
- `MvpTests.analyse(self, object_id: str, start: str, end: str, goal: str | tuple[str, ...] | None = 'F02', workspace: str | None = None) → dict` — Поставить задачу и дождаться конечного статуса.
- `MvpTests.report(object_id: str, start: str, end: str) → dict` — Получить отчёт F02 и проверить ссылки на основания и версии.
- `MvpTests.values(report: dict, object_id: str) → dict` — Значения фактов выбранного объекта по ключам.
- `MvpTests.test_interface() → None` — Интерфейс и списки выбора отдаёт тот же сервер.
- `MvpTests.test_verification_reports() → None` — Проверить все цели на турбине и парке по одному реальному месяцу.
- `MvpTests.test_comprehensive_analysis() → None` — Комплексный режим выполняет направления БЗ и сохраняет проверки качества.
- `MvpTests.test_gearbox_refinement() → None` — Проверка давления уточняет результат F09 для реального эпизода нагрева.
- `MvpTests.test_fleet_power() → None` — Сопоставить групповую выборку с рядом турбины на тех же метках.
- `MvpTests.test_above_model() → None` — Турбина 1: превышение ориентира объясняется сравнением мощностей.
- `MvpTests.test_no_double_count() → None` — Турбина 6: пересекающиеся компоненты не удваивают энергию.
- `MvpTests.test_object_changes_result() → None` — Смена объекта меняет значения без изменения кода.
- `MvpTests.test_missing_data() → None` — Период без загруженных данных даёт insufficient, а не нули.
- `MvpTests.test_unknown_object() → None` — Неизвестный объект завершает задачу ошибкой invalid.
- `MvpTests.test_workspace() → None` — Проверить все карточки, их совместный запуск и области результатов.
- `MvpTests.test_period_workspaces() → None` — Сравнить наблюдения обзора с целевыми ответами на тех же данных.
- `MvpTests.test_tools() → None` — Проверить фильтр журнала, ошибку, применимость и пустой период.
