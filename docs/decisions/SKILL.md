---
name: kelmarsh-docs-decisions
description: >-
  Работа с ADR. Используйте при работе с docs/decisions/ в Kelmarsh ES.
---

# Работа с ADR

Проверьте свободный номер в main и открытых PR. Опишите альтернативы, критерии, эксперимент и последствия. При замене оставьте ссылку на преемника.

Проверка из корня проекта — `git diff --check`.

## Файлы

- [README.md](README.md) — индекс решений и статусов.
- [template.md](template.md) — карточка нового решения.
- [001-database-access.md](001-database-access.md) — ADR-001. Чтение PostgreSQL.
- [002-knowledge.md](002-knowledge.md) — ADR-002. Гибридная модель базы знаний.
- [003-inference.md](003-inference.md) — ADR-003. Поиск по целям и вывод по фактам.
- [004-frames.md](004-frames.md) — ADR-004. Фреймы объектов и слоты.
- [005-semantic-network.md](005-semantic-network.md) — ADR-005. Семантическая сеть оборудования.
- [006-productions.md](006-productions.md) — ADR-006. Продукции, факты и свидетельства.
- [007-knowledge-formation.md](007-knowledge-formation.md) — ADR-007. Как формируем и принимаем знания.
- [008-working-memory.md](008-working-memory.md) — ADR-008. Рабочая память и получение фактов.
- [009-conflicts.md](009-conflicts.md) — ADR-009. Противоречия, повторы и остановка.
- [010-explanation.md](010-explanation.md) — ADR-010. Объяснение и повторное открытие анализа.
- [011-backend.md](011-backend.md) — ADR-011. Фоновая экспертиза и границы backend.
- [012-inference.md](012-inference.md) — ADR-012. Исполнение F02 и F14.
- [013-declarative-search.md](013-declarative-search.md) — ADR-013. Декларативное исполнение целей.
- [014-answer-coverage.md](014-answer-coverage.md) — ADR-014. Полнота ответа и объяснение причины.
- [015-report-context.md](015-report-context.md) — ADR-015. Контекст показателей заключения.
- [016-loss-shares.md](016-loss-shares.md) — ADR-016. Распределение недовыработки по признакам.
- [017-thresholds.md](017-thresholds.md) — ADR-017. Пороги заметного отклонения.
- [018-verification.md](018-verification.md) — ADR-018. Проверка версий на метках отклонений.
- [019-scenario-verdicts.md](019-scenario-verdicts.md) — ADR-019. Вердикты по всем вопросам.
- [020-loss-evidence.md](020-loss-evidence.md) — ADR-020. Разбивка недовыработки и основания гипотез.
- [021-answer-presentation.md](021-answer-presentation.md) — ADR-021. Представление результатов экспертизы.
- [022-fleet.md](022-fleet.md) — ADR-022. Паспорта и сводка мощности.
- [023-diagnostic-workflow.md](023-diagnostic-workflow.md) — ADR-023. Направления экспертизы и критерии оценки версий.
- [024-workspaces.md](024-workspaces.md) — ADR-024. Вопросы рабочих пространств.
- [025-period.md](025-period.md) — ADR-025. Обзор периода.
