---
name: kelmarsh-docs
description: >-
  Поиск проектного решения. Используйте при работе с docs/ в Kelmarsh ES.
---

# Поиск проектного решения

Сначала сверьте context, architecture и contracts. По backlog определите этап, затем найдите ADR и контрольный сценарий. Сопоставьте статус решения с фактическим кодом.

Проверка из корня проекта — `git diff --check`.

## Куда перейти

- [decisions](decisions/SKILL.md) — Работа с ADR.
- [research](research/SKILL.md) — Проверочный эксперимент.

## Файлы

- [architecture.md](architecture.md) — Архитектура и границы первой версии.
- [backend-review.md](backend-review.md) — План доработок после ревью main a89d88e.
- [backlog.md](backlog.md) — План разделения работы на Issues.
- [context.md](context.md) — Контекст и принятые решения.
- [contracts.md](contracts.md) — Контракты компонентов v1.
- [explanation.md](explanation.md) — 7. Механизм объяснения.
- [frames.md](frames.md) — Этап 4. Фреймы и отношения.
- [goals.md](goals.md) — Этапы 5.1–5.2. Цели, подцели и гипотезы.
- [inference-plan.md](inference-plan.md) — План реализации #2 в feature/2-inference.
- [issue-7-analysis-atlas.md](issue-7-analysis-atlas.md) — Как система отвечает на вопросы о ветропарке.
- [issue-7-coverage.md](issue-7-coverage.md) — Покрытие проверок F01–F14.
- [issue-7-expert-systems.md](issue-7-expert-systems.md) — Экспертные правила для оборудования и Kelmarsh ES.
- [issue-7-plan.md](issue-7-plan.md) — План реализации экспертного анализа · Issue #7.
- [issue-7-semantic-review.md](issue-7-semantic-review.md) — Ревью семантической сети и вопросов Kelmarsh ES.
- [issue-7-user-diagnosis.md](issue-7-user-diagnosis.md) — От графика к проверке причин.
- [knowledge-review.md](knowledge-review.md) — Ревью knowledge/ · редакция 1.
- [mvp-check.md](mvp-check.md) — Сквозная проверка MVP.
- [period-plan.md](period-plan.md) — Анализ периода · вариант А.
- [potential.md](potential.md) — F02 · Потенциальная мощность и знаковые потери.
- [rule-catalog.md](rule-catalog.md) — От вопроса пользователя к правилам БЗ.
- [rule-impact.md](rule-impact.md) — Этап 8. Проверка пользы правил.
- [rule-language.md](rule-language.md) — Этапы 5.3–5.4. Формат продукций v1.
- [rules.md](rules.md) — Этап 5. Структура продукционного правила.
- [stage8.md](stage8.md) — Этап 8. Экспертные знания Kelmarsh ES, редакция 1.
- [working-memory.md](working-memory.md) — 5.5. Конфликты и 6. Рабочая память.
- [workspace-check.md](workspace-check.md) — Проверка рабочих пространств.
- [workspace-plan.md](workspace-plan.md) — Рабочие пространства и диагностика по наблюдениям.

## Экономика парка

Отдельно в [PR №29](https://github.com/KirillMasalov1/kelmarsh-es/pull/29) находятся business-model.md (сценарий продаж), financial-data-model.md (ключи и владельцы данных), bi-metrics.md (формулы и контрольные примеры) и предложение по границам финансовой модели. При выборе ADR сверяйте название решения с индексом.
