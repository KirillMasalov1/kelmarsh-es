---
name: kelmarsh-database-migrations
description: >-
  Изменение схемы. Используйте при работе с database/migrations/ в Kelmarsh ES.
---

# Изменение схемы

Сверьте номера и контрольные суммы с журналом migrations. Новое поле добавляйте отдельной миграцией. Проверьте дозагрузку существующей БД.

Проверка из корня проекта — `make test-db`.

## Файлы

- [001_devices.sql](001_devices.sql) — каталог устройств и журнал импорта.
- [002_timeseries.sql](002_timeseries.sql) — ряды по устройствам и меткам.
- [003_events.sql](003_events.sql) — события и их типы.
- [004_equipment.sql](004_equipment.sql) — каналы оборудования и учёт загрузки.
- [005_monthly_facts.sql](005_monthly_facts.sql) — месячная энергия, покрытие и КИУМ.
- [006_potential.sql](006_potential.sql) — оценки выработки поставщика и дозагрузка.
