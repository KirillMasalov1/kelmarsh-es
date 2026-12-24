---
name: kelmarsh-database
description: >-
  Подготовка PostgreSQL. Используйте при работе с database/ в Kelmarsh ES.
---

# Подготовка PostgreSQL

Сверьте колонку CSV, карту импорта и поле таблицы. Проверьте первичный импорт и повторную загрузку без сброса тома. Пропуски не заполняйте нулями.

Проверка из корня проекта — `make test-db`.

## Куда перейти

- [importer](importer/SKILL.md) — Импорт измерений.
- [mappings](mappings/SKILL.md) — Привязка каналов.
- [migrations](migrations/SKILL.md) — Изменение схемы.
