---
name: kelmarsh-github-workflows
description: >-
  Диагностика CI. Используйте при работе с .github/workflows/ в Kelmarsh ES.
---

# Диагностика CI

По SHA найдите первый сбой. Повторите команду из корня с теми же версиями. Для проверки БД нужен Docker.

Проверка из корня проекта — `git diff --check`.

## Файлы

- [check.yml](check.yml) — запуск тестов приложения и интеграции с PostgreSQL на GitHub.
