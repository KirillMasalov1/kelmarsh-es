# Backend Kelmarsh ES

Запуск из корня проекта после загрузки данных через `make setup`

```sh
make run
```

Откройте [Swagger UI](http://127.0.0.1:8000/docs). Отправьте Request через
POST /v1/analyses с уникальным UUID, объектом «1», окном UTC на границах
10 минут, режимом targeted и целью F02. Проверьте статус через GET
/v1/analyses/{run_id}. При работающей БД (make setup) ожидается completed с отчётом. Без БД или файла .env
код будет unavailable. Данные БД при этом не меняются.

Для обзора передайте comprehensive, пустой список goals и workspace со значением mechanic или analyst. Catalog.checks выбирает корневые цели из БЗ. В engine оценки получают отметки для сводки. В explanation готовый состав строк определяет выделение ответа. Отдельной выборки для рекомендаций нет. См. [контракт](../docs/contracts.md).

## Карта модулей

| Модуль | Вход → выход и ответственность | Готовность |
|---|---|---|
| [main](main.py) | create_app → FastAPI. lifespan проверяет Bundle и управляет очередью | Работает |
| [main](main.py) | Раздаёт интерфейс из frontend/ на «/», маршруты /v1 и /docs имеют приоритет | Работает |
| [api](api.py) | submit и retrieve возвращают TaskStatus или Problem, objects — Asset[], goals — Option[] | Работает |
| [tasks](tasks.py) | AnalysisQueue хранит статусы, process_request передаёт Request в run_analysis, CatalogCache даёт каталог процессу HTTP. Недоступная БД даёт Problem unavailable | Пул, таймер, ресурсы и каталог работают |
| [domain](domain.py) | Неизменяемые сообщения между модулями | Типы определены |
| [postgres_facts](postgres_facts.py) | Engine → снимок. Паспорта → Frame, пакет Metric → Fact по десятиминутным окнам | Каналы турбин, PMU и счётчика, журнал, метаданные на снимок |
| [postgres_facts](postgres_facts.py) | read_journal выбирает страницу событий по устройствам, периоду и строке поиска | GET /v1/journal |
| [catalog](catalog.py) | build_catalog объединяет Bundle и паспорта. Catalog разрешает связи, классы, цели и продукции | Работает |
| [engine](engine.py) | run_analysis связывает план, чтение, вывод и объяснение | Граф F01–F14 |
| [memory](memory.py) | CheckTask задаёт проверку и набор каналов, WorkingMemory.evaluate применяет продукции, finish собирает Memory | На один запрос |
| [calculations](calculations.py) | AnalysisSnapshot.load_channels и read_journal читают данные, GoalCalculation передаёт входы операциям и сохраняет Fact, validate_operations проверяет реестр | [Операции по целям](../knowledge/goals/execution.yaml) |
| [losses](losses.py), [features](features.py) | Измерения → расчётные значения | Расчёты используются движком и аудитом |
| [evaluator](evaluator.py) | Правило, проверка и факты → Evaluation | Исполнение одной продукции работает |
| [verification](verification.py) | verify_deviation_hypotheses сопоставляет измерения с критериями F02/F07, review_rule_decisions собирает оценки по решениям правил | Оценки, примеры и следующие действия |
| [scenario_checks](scenario_checks.py) | review_scenario оценивает наблюдения по критериям сценария | Результаты Verification для отчёта |
| [explanation](explanation.py) | explain проверяет ссылки и формирует Report | Работает |
| [answer_data](answer_data.py) | prepare_answer готовит исходные значения для строк отчёта. Считает сводные суммы, подбирает сравнения и связывает повторения с решениями из памяти. AnswerIndex строится один раз на отчёт | Факты и решения завершённой экспертизы |
| [answers](answers.py) | compose_answer форматирует готовые значения, подставляет их в шаблоны БЗ и собирает Outcome.answer в заданном порядке | Строки из answer_data и шаблоны снимка БЗ |

[Контракты](../docs/contracts.md) · [решение и ограничения](../docs/decisions/011-backend.md) · [API](../frontend/README.md)

## Границы экспертизы

- plan_checks проверяет выбранные цели. infer разрешает зависимости, приоритеты,
  переход к владельцу узла и разложение парка. Лимит по умолчанию 1024
  проверки целей за запуск. Неподдерживаемая цель даёт явное ограничение.
- run_analysis принимает chunk_steps (по умолчанию 144 окна). F02 использует
  каналы из описания формулы и условий продукций. Зависимая F14 проверяет
  нужные каналы, самостоятельная охватывает весь выбранный объект.
  Значения и качество остаются в памяти до конца экспертизы. Чем длиннее
  период и больше состав группы, тем выше потребление памяти.
- F02.positive_kwh, F02.negative_kwh, F02.balance_kwh относятся к Scope.
  Выбирайте нужную область, чтобы исключить сложение парка с его машинами.
  Для каждого исхода в отчёте остаются первый пример и число повторений.
- F04 считает открытые события, F05 объединяет пересекающиеся закрытые Stop.
  Это сверка в пределах периода, точное распределение энергии по событиям
  не выполняется. Отсутствие записей не подтверждает отсутствие остановок.
- Проверка через make test и make test-db. В 2022 году по парку ожидаются
  2991,08, −1129,05 и 1862,02 МВт·ч соответственно после округления.

### Граница между знаниями и кодом

CalculationSpec в calculations.py описывает допустимые выходы, параметры и
возможность суммирования. БЗ выбирает операцию, пороги, правило отбора,
показатели и [шаблоны ответа](../knowledge/goals/presentation.yaml).
GoalCalculation.make_metric присваивает показателю префикс текущей цели.
WorkingMemory.finish сохраняет подписи и шаблоны. explain строит сводку
без чтения БЗ. Идентификатор F02.audit.v1 в losses.py обозначает версию
проверяемой формулы, выбор маршрута от этой строки не зависит.


### Что переиспользуют расчёты и аудит

- В features.py recovery_times группирует восстановления по началу и устройству.
  stop_counts возвращает число уникальных начал и максимум остановок в окне
  по машине, коду и сообщению. communication и repeated_stops сохраняют формат
  результатов для tools/audit_stage8.py.
- Catalog.goal даёт планировщику и отбору правил один индекс целей.
  WorkingMemory.states хранит состояние задачи. Список completed в отчёте
  памяти сохраняет порядок завершения проверок.
- RuleEvaluator выдаёт идентификаторы в пределах запуска. Если новый пример
  использует повторно выведенный факт, память сохраняет и создавшее его решение.
  explain проверяет ссылки derived_by до формирования текста.

### Проверка версий

В calculations.stop_alignment отбираются метки отклонений и покрытие Stop
для F02 и F07. В verification.verify_deviation_hypotheses используются те же ряды AnalysisSnapshot,
журнал и аналоги. verification.review_rule_decisions читает сохранённые решения F10
и F12. Движок передаёт группы Verification в Outcome. answers.compose_answer
строит краткий вывод по ним. Проверки в tests/test_verification.py и
tests/test_engine.py. См. [ADR-018](../docs/decisions/018-verification.md).

Для F11 verification.review_rule_decisions читает WIND.01. Для остальных девяти
вопросов scenario_checks.review_scenario связывает результаты расчёта
GoalCalculation.outputs и показания того же снимка с гипотезами каталога.
Движок может дополнить F09 проверкой F10 и F11 проверкой F12.
answers.compose_verdict формирует вывод по запрошенному вопросу и указывает
следующий шаг. Примеры есть в tests/test_scenario_checks.py.
См. [ADR-019](../docs/decisions/019-scenario-verdicts.md).

### Ранжирование гипотез

В engine при сборке Outcome функция ranking.rank_hypotheses получает группы
Verification. Место и пояснение сохраняются вместе с каждой группой.
answer_data.prepare_verdict учитывает места при выборе следующего шага
в одной сопоставимой выборке. При противоречии сначала нужна сверка.
Для разных объектов или единиц общая рекомендация сохраняет выбор
по статусу. Проверки в tests/test_ranking.py, метод в
[ADR-026](../docs/decisions/026-hypothesis-ranking.md).
