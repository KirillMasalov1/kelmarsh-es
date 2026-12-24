---
name: kelmarsh-tests
description: >-
  Регрессионные проверки. Используйте при работе с tests/ в Kelmarsh ES.
---

# Регрессионные проверки

Выберите модуль по сценарию. Сначала воспроизведите дефект, затем проверьте границу, пропуск и штатный исход. Тесты PostgreSQL запускайте отдельно через make test-db.

Проверка из корня проекта — `make test`.

## Куда перейти

- [e2e](e2e/SKILL.md) — Сквозная проверка.

## Файлы

- [README.md](README.md) — команды для тестовых наборов.

В скобках указаны входы без неявного экземпляра класса, после стрелки — тип результата. У процедуры None означает отсутствие возвращаемого значения. У теста успешный исход означает, что все проверки прошли.

## [postgres_check.py](postgres_check.py)

Integration check in a temporary schema, rolled back even on success.

- `run(db) → None` — Проверяет миграции, импорт и чтение в изолированной схеме PostgreSQL.
- `check_core() → None` — Проверить границы, NULL и режим чтения на временной таблице.
- `check_facts() → None` — Проверить паспорта и факты на временных таблицах с различием нуля, пропуска и источника.
- `check_facts.read(start: datetime, minutes: int, *names: str) → tuple[Fact, ...]` — Читает или подставляет факты для заданных каналов и окна теста.
- `check_facts.count_queries(connection: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) → None` — Считать SELECT служебных таблиц независимо от размера порции.

## [test_answers.py](test_answers.py)

Ответы словами: числа совпадают с фактами, пропуск не выдаётся за ноль.

- `read(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Отдать постоянные значения по всем каналам порции.
- `event(start: int, end: int | None, status: str = 'Stop', code: str = '1', message: str = 'Icing') → tuple[Event, Source]` — Описать запись журнала номерами десятиминутных меток.
- `saved_memory(facts: tuple[Fact, ...]) → Memory` — Собрать снимок с теми же шаблонами, что сохраняет рабочая память.
- `render_answer(outcome: Outcome, memory: Memory) → tuple[str, ...]` — Запустить подготовку значений и их отображение отдельно от объяснений.
- `FormatTests.test_values() → None` — Единицы меняются на пороге, знак и неполнота не теряются.
- `AnswerTests.answer(goal: str, journal: tuple = (), scope: Scope = TURBINE) → str` — Выполнить вопрос и вернуть ответ одной строкой.
- `AnswerTests.test_zero_deviation_coverage() → None` — Только полное покрытие допускает вывод за весь период.
- `AnswerTests.test_zero_deviation_coverage.observations(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Оставить заданное число меток с равными мощностями и нулевым Total.
- `AnswerTests.test_every_goal() → None` — Каждый вопрос получает ответ и с журналом, и без него.
- `AnswerTests.test_stops() → None` — Пересечения не удваивают время, типы и самая долгая остановка названы.
- `AnswerTests.test_open_records() → None` — Обычная отметка без окончания не ограничивает ответ, незакрытая остановка — да.
- `AnswerTests.test_repeats() → None` — Повторы отбирает правило: один случай повтором не считается.
- `AnswerTests.test_previous_period() → None` — Частота сравнивается только с загруженным периодом той же длины.
- `AnswerTests.test_previous_period.loaded(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Возвращает загруженные факты для запрошенных метрик.
- `AnswerTests.test_previous_period.journal(scope: Scope) → tuple[tuple[Event, Source], ...]` — Подставляет журнал событий для указанной области сценария.
- `AnswerTests.test_translation() → None` — Перевод из БЗ стоит рядом с кодом и исходным сообщением.
- `AnswerTests.test_lag_episodes() → None` — Мелкое расхождение не считается провалом, остановка внутри провала названа.
- `AnswerTests.test_lag_episodes.lagging(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Создаёт данные для проверки отставания выработки.
- `AnswerTests.test_every_episode_listed() → None` — Память сжимает повторы правил, но в ответе есть каждый групповой обрыв связи.
- `AnswerTests.test_every_episode_listed.journal(scope: Scope) → tuple[tuple[Event, Source], ...]` — Подставляет журнал событий для указанной области сценария.
- `AnswerTests.test_foreign_devices() → None` — Факты других машин того же запуска не меняют ответ по выбранной.
- `AnswerTests.test_foreign_devices.stop(device: str, seconds: float) → tuple[Fact, ...]` — Моделирует остановку заданной машины на указанное число секунд.
- `AnswerTests.test_balance_sign() → None` — Положительная разность значит, что счётчик показал меньше турбин.
- `AnswerTests.test_balance_sign.facts(farm: float, meter: float) → tuple[Fact, ...]` — Строит факты по значениям парка и счётчика.
- `AnswerTests.test_output_gap() → None` — Неполный месяц назван неполным, отсутствие данных не равно нулю.
- `AnswerTests.test_partial_month_ranking() → None` — Один полный месяц и один неполный не образуют рейтинг.
- `AnswerTests.test_wind_sample_boundary() → None` — Проверить порог обеих выборок и отсутствие контрольного направления.
- `AnswerTests.test_wind_sample_boundary.wind_readings(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Смоделировать северный ветер с отставанием и поперечный контроль.
- `AnswerTests.test_unknown_goal() → None` — Новая цель из YAML работает без составителя ответа.
- `AnswerTests.test_knowledge_controls_answer_order() → None` — Поменять порядок ответа в снимке БЗ без изменений расчётов и оснований.
- `AnswerTests.test_answer_inputs_preserve_raw_energy() → None` — Сумма вычисляется без шаблонов, округление выполняет только форматтер.
- `AnswerTests.test_longest_stop_is_separate_from_lost_energy() → None` — Короткий Stop с недовыработкой и самый длинный Stop — разные записи.
- `AnswerTests.test_longest_stop_is_separate_from_lost_energy.readings(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Потеря приходится на метку внутри короткого Stop.

## [test_audit_rules.py](test_audit_rules.py)

Проверка показателей аудита F02 без PostgreSQL.

- `AuditTests.test_overlap() → None` — При пересечении компонент учесть Total один раз.
- `AuditTests.test_missing() → None` — Сохранить Total без мощности и не подменять пропуск нулём.
- `AuditTests.test_runs() → None` — Считать энергию всей серии при достижении границы.

## [test_backend.py](test_backend.py)

Проверки HTTP и изолированного процесса без доступа к PostgreSQL.

- `synthetic_report(request: Request) → Report` — Вернуть PID для проверки фактической границы процессов.
- `device(device_id: str, kind: str | None = 'turbine') → Frame` — Создать паспорт устройства. Без вида паспорт считается повреждённым.
- `synthetic_catalog() → Catalog` — Собрать каталог из двух турбин и счётчика без обращения к БД.
- `synthetic_resources() → tuple[Catalog, None]` — Подставить готовые ресурсы процесса вместо чтения из БД.
- `corrupted_resources() → tuple[Catalog, None]` — Собрать каталог из паспорта без вида устройства, как при повреждённых данных.
- `corrupted_passport(request: Request) → Report` — Выполнить подготовку ресурсов процесса с повреждённым паспортом.
- `unknown_object(request: Request) → Report` — Спросить у настоящего каталога объект, которого в нём нет.
- `slow_report(request: Request) → Report` — Занять рабочий процесс, чтобы проверить доступность API во время расчёта.
- `unavailable_database(request: Request) → Report` — Имитировать недоступную БД в рабочем процессе.
- `async BackendTests.asyncSetUp() → None` — Подготавливает окружение асинхронных HTTP-тестов.
- `async BackendTests.client(queue: AnalysisQueue) → AsyncClient` — Запустить реальный lifespan на время одного теста.
- `async BackendTests.test_process() → None` — Проверить UUID, лимит, завершение в другом процессе и удаление.
- `async BackendTests.test_storage_failure() → None` — Недоступная БД даёт публичную ошибку unavailable без внутренних подробностей.
- `async BackendTests.test_catalog_error_is_server_error() → None` — Повреждённый паспорт не выдаётся за ошибку запроса, причина остаётся в журнале.
- `async BackendTests.test_unknown_object_is_invalid_request() → None` — Неверный объект запроса остаётся ошибкой запроса.
- `BackendTests.test_process_request_boundary() → None` — Только подготовка ресурсов заменяет ContractError, остальные ошибки проходят.
- `BackendTests.test_process_request_boundary.storage_down() → tuple[Catalog, None]` — Воспроизводит недоступность хранилища при построении каталога.
- `async BackendTests.test_validation() → None` — Некорректный запрос не занимает место в очереди.
- `async OptionsApiTests.client(cache: CatalogCache, queue: AnalysisQueue | None = None) → AsyncClient` — Запустить приложение с подставленным каталогом на время одного теста.
- `OptionsApiTests.params(**changes: str) → dict[str, str]` — Допустимые параметры запроса целей с точечными изменениями.
- `async OptionsApiTests.test_objects() → None` — Парк идёт первым, затем устройства с названиями из паспорта.
- `async OptionsApiTests.test_goals() → None` — Цели зависят от класса объекта, внутренние и чужие цели не предлагаются.
- `async OptionsApiTests.test_goal_errors() → None` — Неизвестный объект даёт not_found, плохой период и параметры — invalid.
- `async OptionsApiTests.test_storage_failure_is_not_cached() → None` — Недоступная БД даёт unavailable, после восстановления каталог читается заново.
- `OptionsApiTests.test_storage_failure_is_not_cached.load() → Catalog` — Первый вызов имитирует сбой БД, следующий возвращает тестовый каталог.
- `async OptionsApiTests.test_available_during_analysis() → None` — Списки отвечают, пока рабочий процесс занят расчётом.
- `async FrontendTests.test_static() → None` — Страница и модули открываются, /v1 и /docs отвечают как раньше.

## [test_catalog.py](test_catalog.py)

Сборка каталога из БЗ и паспортов без подключения к БД.

- `bundle() → Bundle` — Загрузить настоящую поставку один раз для всех проверок.
- `device(device_id: str, kind: str | None = 'turbine', **extra: object) → Frame` — Создать паспорт с названием и видом. Значение None удаляет свойство.
- `turbine(device_id: str, **extra: object) → Frame` — Создать паспорт турбины Senvion MM92.
- `catalog() → Catalog` — Собрать каталог из двух турбин, счётчика и PMU.
- `channels(cat: Catalog, object_id: str) → set[str]` — Собрать каналы устройства и всех его узлов.
- `CatalogTests.test_workspace_questions() → None` — Проверить обе роли и состав связанных вопросов на четырёх типах объектов.
- `CatalogTests.test_device_links() → None` — Турбина связана с классом модели, предками и парком.
- `CatalogTests.test_class_chain_errors() → None` — Цепочка классов отвергает цикл, двух родителей и два класса экземпляра.
- `CatalogTests.test_nodes() → None` — Каждая машина получает собственное дерево узлов и позиции.
- `CatalogTests.test_channels() → None` — Каналы устройства различны, лопасть получает только свой угол.
- `CatalogTests.test_unknown_model() → None` — Неизвестная модель остаётся базовым классом без узлов.
- `CatalogTests.test_unknown_ids() → None` — Неизвестный объект отвергается во всех запросах.
- `CatalogTests.test_invalid_assets() → None` — Повторы, неверные виды и несовместимые паспорта отвергаются.
- `CatalogTests.test_checks() → None` — Режим выбирает цели по классу объекта и способу входа.
- `CatalogTests.test_checks.goals(mode: Mode) → list[str]` — Выбирает вопросы тестового каталога.
- `CatalogTests.test_options() → None` — Список объектов начинается с парка, цели соответствуют классу объекта.
- `CatalogTests.test_rules() → None` — Правила фильтруются по цели и классу и сохраняют порядок поставки.
- `CatalogTests.test_evaluator_resolves_class() → None` — Исполнитель находит класс турбины через связи каталога.
- `CatalogTests.test_evaluator_resolves_class.fact(key: str, value: float) → Fact` — Строит факт с заданными параметрами.

## [test_contracts.py](test_contracts.py)

Проверка связности публичных типов без запуска компонентов.

- `ContractTests.test_contracts() → None` — Проверить неизменяемость записей и разрешимость аннотаций.

## [test_engine.py](test_engine.py)

Сквозные проверки маршрутов и объяснений на контролируемых порциях.

- `EngineTests.setUp() → None` — Подготавливает исходные объекты теста.
- `EngineTests.read(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Передать превышение, пересечение компонент и пропуск мощности.
- `EngineTests.test_portions() → None` — Суммы, основания и решения одинаковы при разбиении периода.
- `EngineTests.test_farm() → None` — Явная F14 дополняет узкую проекцию без повторного чтения каналов.
- `EngineTests.test_node() → None` — У редуктора только его собственный канал на машине-владельце.
- `EngineTests.test_stop() → None` — Пересекающиеся Stop объединяются, открытая запись не продлевается.
- `EngineTests.test_interval_verification() → None` — На одной машине остановка, конфликт и пропуск остаются разными исходами.
- `EngineTests.test_interval_verification.readings(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Подставляет показания для запрошенных метрик теста.
- `EngineTests.test_loss_shares() → None` — Группы складываются в недовыработку, пилотный вывод требует большинства.
- `EngineTests.test_rotor_confirmation_is_limited_to_interval() → None` — Подтверждённый останов ротора не доказывает причину недовыработки.
- `EngineTests.test_rotor_confirmation_is_limited_to_interval.readings(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Подставляет показания для запрошенных метрик теста.
- `EngineTests.test_attribution_with_overlapping_components() → None` — Противоречивая разбивка не соответствует строгому признаку Stop.
- `EngineTests.test_attribution_with_overlapping_components.readings(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Подставляет показания для запрошенных метрик теста.
- `EngineTests.test_attribution_with_overlapping_components.journal(scope: Scope) → tuple[tuple[Event, Source], ...]` — Закрытый Stop с требуемым запасом по обеим сторонам метки.
- `EngineTests.test_attribution_with_overlapping_components.without_curtailment(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Готовит выборку без данных ограничения.
- `EngineTests.test_journal_only_quality() → None` — Проверка одного журнала не требует каналов, которые для неё не запрашивали.
- `EngineTests.test_journal_only_quality.absent(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Моделирует отсутствие требуемых данных.
- `EngineTests.test_journal_only_quality.single(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Формирует одиночный случай для проверки вывода.
- `EngineTests.test_cycle_and_missing_route() → None` — Остановить повторную зависимость и продолжить независимую ветвь.
- `EngineTests.test_outcomes() → None` — Итог есть на каждый вопрос в порядке запроса, нехватка данных видна без текста.
- `EngineTests.test_outcomes.absent(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Моделирует отсутствие требуемых данных.
- `EngineTests.test_journal_answers() → None` — Отличить пустой журнал от отсутствия Stop среди записей.
- `EngineTests.test_zero_deficit() → None` — Пропуск мешает исключить отклонения за весь период.
- `EngineTests.test_zero_deficit.equal_power(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Задаёт совпадающие значения мощности.
- `EngineTests.test_temperature_report() → None` — Отличать принятую серию от короткого нагрева и отсутствия аналогов.
- `EngineTests.test_temperature_report.samples(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Формирует последовательность показаний.
- `EngineTests.test_alignment() → None` — Запас в одну метку обязателен, пересечения не удваивают счётчик.
- `EngineTests.test_alignment.stopped(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Задаёт данные остановленной машины.
- `EngineTests.test_limit() → None` — Повтор не исчерпывает лимит, новая проверка сверх лимита отклоняется.
- `EngineTests.test_conflicting_inputs() → None` — Сохранить обе мощности при конфликте и не потерять независимый Total.
- `EngineTests.test_conflicting_inputs.conflicting(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Возвращает противоречивые свидетельства.
- `EngineTests.test_unloaded() → None` — Отсутствие исходника не даёт нулевой баланс.
- `EngineTests.test_unloaded.absent(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Моделирует отсутствие требуемых данных.
- `EngineTests.test_all_goals() → None` — Каждая цель принимает допустимый объект и возвращает связный отчёт.
- `EngineTests.test_reuse_operation() → None` — Загрузить новый вопрос из YAML и воспроизвести ответ после удаления файлов.
- `EngineTests.test_reuse_operation.incomplete_export(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Пропуск последнего окна должен активировать правило новой цели.
- `EngineTests.test_invalid_operation_contracts() → None` — Ошибки регистрации, ключей и физических параметров выявляются до запроса.
- `EngineTests.test_group_recovery() → None` — Одинаковое начало у двух турбин даёт один эпизод с разными окончаниями.
- `EngineTests.test_group_recovery.journal(scope: Scope) → tuple[tuple[Event, Source], ...]` — Подставляет журнал событий для указанной области сценария.
- `EngineTests.test_configurable_limit() → None` — Удаление ограничения из поставки меняет объяснение, сохраняя измерения.
- `EngineTests.test_stop_on_explicit_confirmation() → None` — Только искусственный критерий теста разрешает остановку после истинного факта.
- `EngineTests.test_stop_on_explicit_confirmation.complete(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Подставляет полный набор данных для сравнения.
- `EngineTests.test_saved_facts_have_producers() → None` — Повторный вывод одного правила может попасть в первый пример другого.
- `EngineTests.test_saved_facts_have_producers.above_model(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Сохранить превышение и в окне с первым зарегистрированным простоем.

## [test_import.py](test_import.py)

Проверка состава профиля, кеша и разбора входных строк.

- `TestImport.test_profiles() → None` — Проверяет состав base и full по числу файлов.
- `TestImport.test_cache() → None` — Проверяет использование кеша и отказ при повреждении без сетевого вызова.
- `TestImport.test_events() → None` — Проверяет открытое событие, запятую в сообщении и уникальность строки источника.
- `TestImport.test_meter() → None` — Проверяет различие NaN и нуля при чтении показаний счётчика.
- `TestImport.test_turbine_channels() → None` — Проверить независимость карт и чтение нуля и пропуска по заголовкам.
- `TestImport.test_sql_has_every_target() → None` — Проверяет наличие целевых колонок импорта в SQL.

## [test_knowledge_loader.py](test_knowledge_loader.py)

Приёмка полной поставки знаний без БД и рабочих экземпляров.

- `LoaderTests.test_version() → None` — Протокол загрузки проверяет источник до выдачи поставки.
- `LoaderTests.test_graph() → None` — Все статические концы связей разрешены, паспортов турбин ещё нет.
- `LoaderTests.test_templates() → None` — Позиции, родительские пути и источники сохраняются после чтения.
- `LoaderTests.test_rule_input_scope() → None` — Оба входа загрузчика отклоняют чужой канал и чужой шаг расчёта.
- `LoaderTests.test_channel_ownership() → None` — Допускать свой канал счётчика, наследование и узлы своей турбины.
- `LoaderTests.test_invalid() → None` — Любая несогласованная часть отклоняет всю версию.
- `AdviceTests.test_every_goal_has_recommendation() → None` — У каждой цели есть правило с проверяемым следующим шагом.
- `AdviceTests.test_quoted_questions_exist() → None` — Вопрос в кавычках должен существовать: клиент делает из него кнопку.

## [test_losses.py](test_losses.py)

Проверки расчёта F02 без PostgreSQL.

- `LossTests.test_negative() → None` — Превышение модели сохраняет отрицательный знак.
- `LossTests.test_missing() → None` — Пропуск мощности не влияет на проверку теоретической энергии.
- `LossTests.test_zero() → None` — Нулевая оценка имеет приоритет, отрицательная мощность ограничена.
- `LossTests.test_no_substitution() → None` — Кандидат не подменяет отсутствующую потенциальную мощность.
- `LossTests.test_slot_contract() → None` — Проверить согласованность модели БЗ с функцией backend.

## [test_postgres_facts.py](test_postgres_facts.py)

Контракт запроса и фактов F02 без подключения к серверу.

- `QueryTests.test_batch() → None` — Объединить повторные поля и передать ID параметром.
- `QueryTests.test_invalid() → None` — Отклонить неизвестные поля и несовместимые окна до чтения.
- `refused_connection() → psycopg.Connection` — Подключиться к порту, где нет сервера, и получить отказ.
- `FactTests.facts(self, rows: Sequence[Sequence], minutes: int = 50, years: Sequence[int] = (2022,), start: datetime = START) → tuple[Fact, ...]` — Собрать факты по мощности и потерям для окна заданной длины.
- `FactTests.test_quality() → None` — Ноль измерен, NULL и отсутствующая строка пропущены, две строки сомнительны.
- `FactTests.test_windows() → None` — Окна идут подряд по сетке, ID уникальны, ссылок на производителя нет.
- `FactTests.test_not_loaded() → None` — Год без архива даёт not_loaded без источника, соседний загруженный год остаётся.
- `FactTests.test_instrument_range() → None` — Окно за пределами данных прибора не наследует источник целого года.
- `FactTests.test_units() → None` — Единицы и карты импорта берутся из исходных заголовков.
- `FactTests.test_contract_before_query() → None` — Нарушение контракта пакета обнаруживается до обращения к БД.
- `StorageTests.test_unreachable() → None` — Отказ соединения не раскрывает драйвер и настройки.
- `StorageTests.test_missing_settings() → None` — Нет файла .env или его параметров.

## [test_productions.py](test_productions.py)

Контроль деклараций и решений F02 на изолированных фактах.

- `fact(key: str, value: float | None, unit: str = 'kWh') → Fact` — Создать одно измерение с известной областью.
- `ProductionTests.setUp() → None` — Подготовить независимую поставку для изменения условий.
- `ProductionTests.reload() → dict` — Прочитать изменённую декларацию тем же загрузчиком.
- `ProductionTests.test_outcomes() → None` — Проверить точную границу, пропуск и противоречивые данные.
- `ProductionTests.test_evidence() → None` — Применить обработчик по контракту к экземпляру подкласса.
- `ProductionTests.test_curtailment() → None` — Различать учтённое ограничение, ноль и пропуск при простое.
- `ProductionTests.test_quality_and_alternatives() → None` — Явный пропуск отличим от отсутствия входа, NOT сохраняет неизвестность.
- `ProductionTests.test_above_model() → None` — Проверить сравнение мощностей независимо от Total.
- `ProductionTests.test_ready_calculation() → None` — Проверить чтение готового расчёта в изолированной декларации.
- `ProductionTests.test_cycle() → None` — Вход из собственного результата создаёт цикл зависимостей.
- `ProductionTests.test_reject_invalid() → None` — Не допускать арифметику, произвольный код и несовместимые типы.
- `ProductionTests.test_invalid_actions() → None` — Нехватка данных не позволяет создать положительный факт.
- `ProductionTests.test_scope() → None` — Исключить чужую машину, неверный тип и неверную длительность.

## [test_scenario_checks.py](test_scenario_checks.py)

Сквозные проверки версий на дополнительных каналах и границах периода.

- `ScenarioTests.test_halves() → None` — Снижение отдачи и ветра определяется на тех же парах меток.
- `ScenarioTests.test_halves.declining(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Задаёт убывающий ряд для проверки динамики.
- `ScenarioTests.test_priorities_attribute_leader_on_common_windows() → None` — Stop вне общей выборки остаётся в F02, но не становится объяснением F03.
- `ScenarioTests.test_priorities_attribute_leader_on_common_windows.measurements(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Возвращает измерения, заданные сценарием проверки.
- `ScenarioTests.test_priorities_attribute_leader_on_common_windows.journal(scope: Scope) → tuple[tuple[Event, Source], ...]` — Подставляет журнал событий для указанной области сценария.
- `ScenarioTests.test_priorities_do_not_choose_a_leader_in_a_tie() → None` — При равных потерях обе машины занимают первое место.
- `ScenarioTests.test_low_setpoint_is_a_reason_to_check() → None` — Далеко ниже уставки срабатывает правило сверки, а версия не получает поддержки.
- `ScenarioTests.test_low_setpoint_is_a_reason_to_check.measurements(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Возвращает измерения, заданные сценарием проверки.
- `ScenarioTests.test_stops() → None` — Различить краткую запись, открытую запись и конфликт с генерацией.
- `ScenarioTests.test_stops.journal(scope: Scope) → tuple[tuple[Event, Source], ...]` — Подставляет журнал событий для указанной области сценария.
- `ScenarioTests.test_sequence() → None` — Повтор пары перед остановкой требует строгого порядка событий.
- `ScenarioTests.test_meter_shift() → None` — Подстановка соседней метки не меняет исходный баланс.
- `ScenarioTests.test_meter_shift.shifted(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Сдвигает показания для проверки сопоставимости меток.
- `ScenarioTests.test_quality() → None` — Пропуск одного датчика отличим от общего пропуска и от незагруженного канала.
- `ScenarioTests.test_quality.gaps(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Создаёт разрывы наблюдений.
- `ScenarioTests.test_sustained_output() → None` — Разовый спад и пропуск не доказывают устойчивое снижение.
- `ScenarioTests.test_wind_pair() → None` — При простое или разрыве заново отсчитывать неизменные показания.
- `ScenarioTests.test_recovery() → None` — При одинаковом ветре сравнить мощность до и после завершённой остановки.
- `ScenarioTests.test_recovery.measurements(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Возвращает измерения, заданные сценарием проверки.
- `ScenarioTests.test_precursor() → None` — Сравнить повторяющееся сообщение с переходами без остановки.

## [test_search.py](test_search.py)

Проверка каталога задач без подключения к PostgreSQL.

- `SearchTests.test_shared() → None` — Приоритет принадлежит ребру, определение гипотезы общее.
- `SearchTests.test_invalid_graph() → None` — Обнаружить циклы через гипотезу, дубли, неверные типы и ссылки.

## [test_series.py](test_series.py)

Ряды для графиков и группировка вопросов по ролям без PostgreSQL.

- `catalog_with_nodes() → Catalog` — Каталог с турбиной MM92, у которой есть узлы.
- `SeriesTests.test_step() → None` — Сутки идут по десять минут, год укладывается в 360 отрезков.
- `SeriesTests.test_gaps() → None` — Ноль остаётся значением, пропуск и незагруженный год различаются.
- `SeriesTests.test_instrument_range() → None` — Пустые окна внутри и за границей импорта имеют разное качество.
- `SeriesTests.test_audience() → None` — Каждый вопрос отнесён хотя бы к одной роли.
- `async SeriesApiTests.asyncSetUp() → None` — Подставить чтение рядов вместо БД.
- `SeriesApiTests.asyncSetUp.series(scope: Scope, keys: tuple[str, ...]) → tuple[Series, ...]` — Подставляет ряды для проверки графиков.
- `async SeriesApiTests.ask(object_id: str, *channels: str) → HTTP-ответ` — Запросить ряды за час.
- `async SeriesApiTests.test_channels() → None` — У турбины есть каналы, у парка нет.
- `async SeriesApiTests.test_series() → None` — Узел читает измерения своей турбины, чужой канал и объект отклоняются.

## [test_slots.py](test_slots.py)

Согласованность проекта БЗ, карт импорта и расчётов.

- `SlotTests.test_sources() → None` — Каждый канал должен быть привязан ровно один раз в своей таблице.
- `SlotTests.test_frame_structure() → None` — Проверить иерархию, позиции и владельцев для модели MM92.
- `SlotTests.test_frame_structure.expand(owner: str, prefix: str, path: tuple[str, ...]) → None` — Рекурсивно раскрывает слоты с учётом владельца и пути.

## [test_stage8.py](test_stage8.py)

Приёмка правил этапа 8 и расчётов, не зависящих от PostgreSQL.

- `StageEightTests.test_rules() → None` — Проверить четыре исхода, происхождение и полноту покрытия целей.
- `StageEightTests.test_stops() → None` — Обрезать Stop, не суммировать пересечения, исключить правую границу.
- `StageEightTests.test_link() → None` — Две записи одной машины не создают групповой эпизод.
- `StageEightTests.test_oil() → None` — Учитывать только сопоставимые машины и непрерывную историю.
- `StageEightTests.test_sector_audit_matches_rule() → None` — Не включать малые выборки и не считать пороговое равенство успехом.
- `StageEightTests.test_angles() → None` — Проверить север, восток и переход через нулевой азимут.

## [test_verification.py](test_verification.py)

Проверки версий по меткам, границам и независимым группам измерений.

- `VerificationTests.test_limit() → None` — Проверяет основания версии ограничения мощности.
- `VerificationTests.test_stop() → None` — Проверяет версию остановки на сопоставимых метках.
- `VerificationTests.test_pressure() → None` — Порог снижения строгий, пропуск при нагреве не равен стабильности.
- `VerificationTests.test_pressure.read(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Читает или подставляет факты для заданных каналов и окна теста.
- `VerificationTests.test_sector() → None` — При равной мощности решающее условие правила не читает размер выборки.
- `VerificationTests.test_sector.read(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Читает или подставляет факты для заданных каналов и окна теста.
- `VerificationTests.test_wind() → None` — Смена датчика меняет набор аналогов, пропуск не создаёт поддержки.
- `VerificationTests.test_wind.read(metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Читает или подставляет факты для заданных каналов и окна теста.

## [test_finance_scenario.py](https://github.com/wewewdym/kelmarsh-es/blob/01059ea2e7aa757082017471979a7cd8517765ce/tests/test_finance_scenario.py)

Отдельная поставка [PR №30](https://github.com/KirillMasalov1/kelmarsh-es/pull/30). Проверьте наличие модуля в текущей ветке.

Повторяемость и привязка синтетических сумм к меткам SCADA.

- `ScenarioTests.setUp() → None` — Подготавливает исходные объекты теста.
- `ScenarioTests.test_reference() → None` — Сверяет контрольные суммы начислений и привязку к меткам.
- `ScenarioTests.test_seed_and_source() → None` — Проверяет влияние версии и seed на воспроизводимость.
- `ScenarioTests.test_utc_boundary() → None` — Проверяет перевод часового пояса на границе года.
- `ScenarioTests.test_invalid_input() → None` — Проверяет пустой ввод, дубликаты и нарушения месячной сетки.

## [test_finance.py](https://github.com/wewewdym/kelmarsh-es/blob/fd0c0cd2870e345d919c403c99192ea5f9dc1a8f/tests/test_finance.py)

Отдельная поставка [PR №31](https://github.com/KirillMasalov1/kelmarsh-es/pull/31). Проверьте наличие модуля в текущей ветке.

Контрольные расчёты экономики и границы доступности показателей.

- `FinanceTests.setUp() → None` — Подготавливает исходные объекты теста.
- `FinanceTests.test_income_statement() → None` — Сверяет выручку, затраты и EBITDA полного месяца.
- `FinanceTests.test_missing_and_zero() → None` — Различает отсутствие цены, неполную смету и подтверждённый ноль.
- `FinanceTests.test_invalid_inputs() → None` — Проверяет повтор ключа, границы окна и недопустимые суммы.
- `FinanceTests.test_lifecycle() → None` — Проверяет дисконтирование, пропуск года и нулевой отпуск.
- `FinanceTests.test_loss() → None` — Проверяет разные цены, единицы и достаточность покрытия потерь.
- `FinanceTests.test_capacity() → None` — Проверяет перевод доли в проценты и сомнительное качество.
- `FinanceTests.test_reliability() → None` — Сверяет интервалы отказов и восстановления при неполной истории.
- `FinanceTests.test_recovery_boundary() → None` — Проверяет граничные даты и обратный порядок событий.
