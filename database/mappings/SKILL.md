---
name: kelmarsh-database-mappings
description: >-
  Привязка каналов. Используйте при работе с database/mappings/ в Kelmarsh ES.
---

# Привязка каналов

По исходному заголовку найдите поле назначения. Сверьте владельца, единицу и тип в миграции и каталоге сигналов. Проверьте строку с пропуском и строку с нулём.

Проверка из корня проекта — `make test-db`.

## Файлы

- [events.yaml](events.yaml) — поля журнала событий.
- [meter.yaml](meter.yaml) — экспорт и баланс сетевого счётчика.
- [pmu.yaml](pmu.yaml) — каналы PMU.
- [turbine.yaml](turbine.yaml) — базовые каналы турбин.
- [turbine_equipment.yaml](turbine_equipment.yaml) — показания отдельных узлов.
- [turbine_potential.yaml](turbine_potential.yaml) — оценки мощности и потерь поставщика.
