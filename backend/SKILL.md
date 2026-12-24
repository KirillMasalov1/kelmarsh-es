---
name: kelmarsh-backend
description: >-
  От запроса до отчёта. Используйте при работе с backend/ в Kelmarsh ES.
---

# От запроса до отчёта

Начните с api.py, проследите Request через очередь, каталог и engine до explanation. При неполном результате проверьте качество входных фактов и границы Scope. После изменений api.py или domain.py выполните make contracts и make check-contracts.

Проверка из корня проекта — `make test`.

## Файлы

- [README.md](README.md) — карта компонентов, запросов и результатов.

В скобках указаны входы без неявного экземпляра класса, после стрелки — тип результата. У процедуры None означает отсутствие возвращаемого значения. У теста успешный исход означает, что все проверки прошли.

## [`__init__.py`](__init__.py)

Публичные контракты экспертной системы Kelmarsh.

## [answer_data.py](answer_data.py)

Подготовка данных для строк ответа из фактов завершённой экспертизы.

- **DisplayValue** — Значение с указанием способа отображения, без округления или локализации.
- **AnswerRow** — Параметры шаблона, подготовленные из снимка, и группа в отчёте.
- **AnswerIndex** — Общие для всех вопросов одного запуска факты, маршруты и примеры правил.
- **OutcomeFacts** — Факты одного вопроса. Чужие машины того же запуска в ответ не попадают.
- `format_as(style: str, *arguments: AnswerValue) → DisplayValue` — Указать представление числового значения, даты или списка.
- `row(key: str, *, section: str | None = None, **values: AnswerValue) → AnswerRow` — Передать параметры текста БЗ без подстановки.
- `AnswerIndex.__init__(memory: Memory) → None` — Индексировать сохранённые факты и решения в порядке выдачи.
- `OutcomeFacts.__init__(self, outcome: Outcome, memory: Memory, index: AnswerIndex | None = None) → None` — Определить исполнителей вопроса по записи маршрута в памяти.
- `OutcomeFacts.rows(slot: str, device: str | None = None) → list[Fact]` — Найти известные значения показателя. Ключ с точкой относится к другой цели.
- `OutcomeFacts.period_fact(slot: str, device: str | None = None) → Fact | None` — Найти итог за весь период запроса, исключая эпизоды и группы.
- `OutcomeFacts.value(slot: str, device: str | None = None) → Scalar | None` — Получить значение за период, сохраняя пропуски.
- `OutcomeFacts.by_device(slot: str) → list[tuple[str, float]]` — Упорядочить машины по убыванию показателя за период.
- `OutcomeFacts.matched() → list[Fact]` — Вернуть входы сработавших правил этой цели. Память хранит один пример на машину, правило и контекст. Поэтому метод годится для показателей с контекстом, а эпизоды считает сама операция.
- `OutcomeFacts.owner(fact: Fact) → str` — Идентификатор машины для подписи в отчёте парка.
- `_monthly_energy(data: OutcomeFacts) → list[AnswerRow]` — F01. Сумма, лучший и худший месяц, неполные месяцы.
- `_monthly_energy.month(period: Period) → DisplayValue` — Данные для подписи календарного месяца и его наблюдаемой энергии.
- `_zero_answer(data: OutcomeFacts, metric: Fact | None) → list[AnswerRow]` — Выбрать текст БЗ по итогу движка и покрытию нулевого показателя.
- `_losses(data: OutcomeFacts) → list[AnswerRow]` — F02. Сколько потеряно, на что пришлось, какая машина теряет больше.
- `_priorities(data: OutcomeFacts) → list[AnswerRow]` — F03. С какой машины начать и почему.
- `_timeline(data: OutcomeFacts) → list[AnswerRow]` — F04. Состав журнала и самые долгие события по порядку времени.
- `_stops(data: OutcomeFacts) → list[AnswerRow]` — F05. Время простоя и на что оно ушло.
- `_communication(data: OutcomeFacts) → list[AnswerRow]` — F06. Когда связь терялась сразу у нескольких машин.
- `_low_power(data: OutcomeFacts) → list[AnswerRow]` — F07. Насколько и когда мощность отставала от модели.
- `_frequency(data: OutcomeFacts) → list[AnswerRow]` — Сравнить число остановок с предшествующим периодом той же длины.
- `_repeats(data: OutcomeFacts) → list[AnswerRow]` — F08. Какие остановки повторялись, по исходам правила отбора.
- `_heating(data: OutcomeFacts) → list[AnswerRow]` — F09. Серии нагрева, принятые правилом.
- `_pressure(data: OutcomeFacts) → list[AnswerRow]` — F10. Что происходило с давлением и частицами во время нагрева.
- `_wind_comparison(data: OutcomeFacts) → list[AnswerRow]` — Показать срабатывания только среди пригодных групп направления или скорости.
- `_balance(data: OutcomeFacts) → list[AnswerRow]` — F13. Сходится ли отдача турбин с показаниями счётчика.
- `_quality(data: OutcomeFacts) → list[AnswerRow]` — F14. Какие каналы неполны и где самый длинный разрыв.
- `prepare_answer(outcome: Outcome, memory: Memory, operation: str, index: AnswerIndex | None = None) → tuple[AnswerRow, ...]` — Подготовить строки известной операции, сохраняя исходные значения.
- `_verification_order(item: Verification) → tuple[int, int]` — Сначала существенный статус, затем самая большая группа этого статуса.
- `prepare_verdict(outcome: Outcome, *, association_summary: bool = False) → tuple[AnswerRow, ...]` — Подготовить итог и сгруппировать свидетельства внутри каждой версии. Счётчики по разным версиям и единицам не складываются. Подтверждение состояния ротора на метке сохраняется отдельно от причины за период.

## [answers.py](answers.py)

Форматирование готовых строк ответа по сохранённым шаблонам БЗ.

- `number(value: float, digits: int = 0) → str` — Записать число по-русски: запятая, неразрывные разряды, настоящий минус.
- `plural(count: int, one: str, few: str, many: str) → str` — Согласовать существительное с целым числом.
- `energy(kwh: float) → str` — Показать энергию из кВт·ч, начиная с тысячи — в МВт·ч.
- `duration(seconds: float) → str` — Показать длительность двумя старшими единицами.
- `moment(value: datetime | str) → str` — Записать дату и время UTC, например «4 января 2022, 22:51».
- `percent(share: float, digits: int = 0) → str` — Записать долю в процентах, не превращая неполные данные в 100 %.
- `turbine(device: str) → str` — Назвать машину по идентификатору каталога.
- `title(text: str) → str` — Начать строку с заглавной буквы, не меняя остальные.
- `_compared(delta: float) → str` — Назвать разницу мощностей словом вместо знака.
- `_owner(device: str, *, lower: bool = False) → str` — Подписать строку именем машины для отчёта по парку.
- `_format_value(value: AnswerValue, goal: str, templates: Mapping[str, str]) → Scalar` — Подставить значение, вложенный фрагмент или локализованную величину.
- `_render_row(row: AnswerRow, goal: str, templates: Mapping[str, str]) → str` — Подставить подготовленные значения в одну строку версии БЗ.
- `compose_answer(outcome: Outcome, rows: tuple[AnswerRow, ...], templates: Mapping[str, str]) → tuple[str, ...]` — Собрать строки по порядку БЗ и сократить повторяющиеся группы.
- `compose_verdict(rows: tuple[AnswerRow, ...], templates: Mapping[str, str]) → tuple[str, ...]` — Подставить готовые основания и счётчики в общие шаблоны вердикта.

## [api.py](api.py)

HTTP v1. Проверка входа, списки выбора и доступ к временным задачам.

- `problem_response(problem: Problem) → JSONResponse` — Вернуть единый формат ошибок, возникших до запуска экспертизы.
- `valid_period(period: Period) → bool` — Проверить границы UTC на десятиминутной сетке и положительную длительность.
- `async request_catalog(http: HttpRequest) → Catalog | JSONResponse` — Получить каталог процесса или ответ unavailable без внутренних подробностей.
- `async objects(http: HttpRequest) → tuple[Asset, ...] | JSONResponse` — Перечислить парк, устройства и узлы, доступные для выбора.
- `async goals(object_id: str, start: datetime, end: datetime, http: HttpRequest) → tuple[Option, ...] | JSONResponse` — Перечислить цели целевого режима, применимые к объекту выбранного периода.
- `async journal(object_id: str, start: datetime, end: datetime, http: HttpRequest, search: str = Query('', max_length=120), page: int = Query(0, ge=0, le=1_000_000)) → JournalPage | JSONResponse` — Выдать страницу журнала выбранной турбины или всех турбин парка.
- `async channels(object_id: str, http: HttpRequest) → tuple[Option, ...] | JSONResponse` — Перечислить каналы измерений объекта. У парка список пуст.
- `async fleet_power(http: HttpRequest, start: datetime, end: datetime) → tuple[FleetPower, ...] | JSONResponse` — Получить среднюю мощность и покрытие каждой машины за общий период UTC.
- `async series(object_id: str, start: datetime, end: datetime, http: HttpRequest, channel: list[str] = Query()) → tuple[Series, ...] | JSONResponse` — Отдать ряды до шести каналов объекта за период для графиков.
- `async submit(request: Request, http: HttpRequest) → TaskStatus | JSONResponse` — Проверить UUID, режим и границы десятиминутных окон до постановки.
- `async retrieve(run_id: UUID, http: HttpRequest) → TaskStatus | JSONResponse` — Получить текущее состояние без повторной постановки задачи.

## [calculations.py](calculations.py)

Явный реестр предметных операций и общий доступ к рядам одного снимка.

- **Channel** — Значения по сетке UTC. Для вывода сохраняем источники по годам и спорные строки.
- **LossAttribution** — Основания F02 для повторного расчёта на подвыборке той же машины.
- **Snapshot** — Переиспользовать измерения, паспорта и журнал только внутри одной экспертизы.
- **Calculation** — Контекст операции. Хранит область, правила и версии входов для её результатов.
- **Operation** — Контракт функции, включая допустимые показатели, параметры и способ отбора.
- `Channel.__init__(count: int) → None` — Зарезервировать по позиции на каждую метку, сохраняя незагруженные окна.
- `Channel.coverage() → Coverage` — Сосчитать пригодные и спорные интервалы без подстановки нулей.
- `Channel.qualities() → Iterator[Quality]` — Пройти состояния канала в порядке меток без копии массива.
- `Snapshot.__init__(catalog: Catalog, read: FactReader, events: EventReader | None, chunk_steps: int) → None` — Подготовить кэш каналов и журналов одного запроса без обращения к БД.
- `Snapshot.journal(scope: Scope) → tuple[tuple[Event, Source], ...]` — Один запрос событий для всех проверок машины и периода.
- `Snapshot.has_selection(scope: Scope, selection: str) → bool` — Проверить, есть ли выборка для дополнительной проверки из БЗ.
- `Snapshot.load(scope: Scope, keys: tuple[str, ...]) → dict[str, Channel]` — Читать отсутствующие каналы порциями, сохраняя компактные значения по меткам.
- `Calculation.__init__(task: Task, plan: Execution, data: Snapshot, memory: WorkingMemory) → None` — Связать проверку с планом БЗ, версиями расчётов и памятью запуска.
- `Calculation.execute() → None` — Выполнить выбранный расчёт и зафиксировать безусловное ограничение цели.
- `Calculation.read(device: str, keys: tuple[str, ...]) → dict[str, Channel]` — Получить ряды за период проверки и запомнить фактические источники.
- `Calculation.metric(key: str, value: Scalar | None, unit: str, *, scope: Scope | None = None, context: str = '', coverage: Coverage | None = None, quality: Quality | None = None, keep: bool = True, wind: WindGroup | None = None) → Fact` — Привязать расчёт к области, единице, источникам и контексту сравнения.
- `Calculation.apply(*facts: Fact, context: str = '', window: str | None = None) → set[str]` — Проверить один период, эпизод или интервал применимыми правилами. window отбирает правила одного окна, когда у цели есть правила разных окон.
- `Calculation.limit(reason: str) → None` — Указать, почему ответ неполон, сохранив независимые результаты.
- `Calculation.windows() → Iterator[tuple[Scope, list[Fact], dict[str, float]]]` — Восстановить факты конкретного окна только на время применения правил.
- `coverage_check(job: Calculation) → None` — Оценить каждый канал отдельно. Отсутствующий архив не означает пустой датчик.
- `stop_alignment(job: Calculation, *, energy: bool) → set[int]` — Сверить отклонения с закрытыми Stop по обеим трактовкам метки SCADA. Для метки t требуется покрытие [t − 10 минут, t + 10 минут). Засчитываем каждую метку один раз, даже если события перекрываются. В F02 дополнительно требуем точного согласования разбивки Total.
- `_attributed_losses(job: Calculation, device: str, attribution: LossAttribution, indices: Iterable[int] | None = None) → dict[str, float]` — Суммировать положительный Total по первому признаку в порядке из БЗ. Без списка меток используется весь период. Переданные индексы указывают на ту же сетку UTC и позволяют пересчитать суммы на общей выборке.
- `loss_attribution(job: Calculation, stopped: set[int], positive_kwh: float, coverage: Coverage, quality: Quality) → None` — Сохранить разбивку F02 и применить правила о долях недовыработки.
- `losses(job: Calculation) → None` — Применять правила по окнам, суммируя только исходный Total независимо от разбивки.
- `_lag_episodes(job: Calculation, times: list[datetime]) → None` — Сохранить непрерывные провалы мощности с наибольшей потерей энергии. Остановка в журнале важнее уставки: при остановке уставка тоже падает. Без остановки контекст называет признак большинства интервалов. Совпадение по времени не доказывает причину провала.
- `low_power(job: Calculation) → None` — Сопоставить мощность, потенциал и уставку на идентичных метках.
- `monthly_energy(job: Calculation) → None` — Разбить период по месяцу UTC. КИУМ допустим только за полный календарный месяц.
- `_events(job: Calculation, device: str) → list[Event]` — Сохранить версии файлов и пример исходной строки каждого журнала.
- `_event_type(job: Calculation, code: str | None, message: str | None) → str` — Назвать тип события: перевод из БЗ, затем код и исходное сообщение.
- `_longest(job: Calculation, events: list[Event], slot: str) → None` — Сохранить самые долгие закрытые события в границах запроса. Событие обрезается по периоду. Открытые записи не продлеваются.
- `timeline(job: Calculation) → None` — Дать хронологическую сводку, не продолжая открытые события.
- `stops(job: Calculation) → None` — Объединить закрытые Stop в пределах одной турбины и периода запроса.
- `communication_groups(job: Calculation) → None` — Сравнить восстановления разных машин при точном совпадении начала связи.
- `_previous_stops(job: Calculation) → dict[tuple[str, str, str], int] | None` — Сосчитать остановки за предшествующий период такой же длины. Пустой журнал не отличить от незагруженного, поэтому загрузку проверяем по каналу мощности. Если период загружен не весь, вернуть None.
- `repeats(job: Calculation) → None` — Разделять одинаковые коды с разными сообщениями и считать повторные типы.
- `_device_ranks(totals: dict[str, float]) → dict[str, int]` — Упорядочить машины по убыванию; одинаковым значениям дать одинаковое место.
- `priorities(job: Calculation) → None` — Сопоставить недовыработку на общих метках и отдельно оценить повторы Stop.
- `_samples(job: Calculation, device: str) → Iterator[Sample]` — Построить ряд в порядке полей Sample, сохраняя пропуски на общей сетке.
- `temperature(job: Calculation) → None` — Найти непрерывные серии нагрева относительно медианы рабочих аналогов.
- `pressure(job: Calculation) → None` — Для серий родительской проверки сопоставить давление с предшествующим часом.
- `_minimum_sample(job: Calculation) → int` — Прочитать проверенный при загрузке порог правила сравнения мощности.
- `wind_bins(job: Calculation) → None` — Сравнить машины одинаковой высоты по общему диапазону скорости второго датчика.
- `sectors(job: Calculation) → None` — Сравнить сектор на соседа с поперечным контролем в той же паре и группе ветра.
- `balance(job: Calculation) → None` — Сопоставить парк и сетевой счётчик только на общих заполненных окнах.
- `sum_metrics(memory: WorkingMemory, parent: Check, children: tuple[Check, ...], slots: tuple[str, ...]) → None` — Суммировать выбранные показатели одного периода и объединить покрытие.
- `validate_operations(bundle: Bundle) → None` — Проверить исполнимость поставки до приёма запросов и открытия снимка.

## [catalog.py](catalog.py)

Каталог знаний и доступ к применимым правилам.

- **Catalog** — Согласованная версия модели объектов и знаний на время запуска. bundle задаёт классы, сигналы, цели и правила. assets содержит экземпляры устройств с паспортами и узлы их моделей, links — прямые связи этих экземпляров. Индексы строятся при создании и отклоняют повтор ID и связи с неизвестными концами. Каталог неизменяем и не обращается к БД.
- `Catalog.__post_init__() → None` — Проверить уникальность фреймов и правил, построить индексы связей.
- `Catalog.version() → Source` — Вернуть идентификатор и версию загруженного набора знаний.
- `Catalog.frame(object_id: str) → Frame` — Получить фрейм по ID или вызвать ContractError для неизвестного ID.
- `Catalog.relations(object_id: str, predicate: str) → tuple[Relation, ...]` — Вернуть исходящие связи заданного типа без транзитивного замыкания.
- `Catalog.incoming(object_id: str, predicate: str) → tuple[Relation, ...]` — Вернуть прямые связи с указанной целью без изменения их направления.
- `Catalog.classes(object_id: str) → tuple[str, ...]` — Вернуть класс экземпляра и его предков от конкретного к общему.
- `Catalog.checks(self, scope: Scope, mode: Mode, workspace: str | None = None) → tuple[Check, ...]` — Выбрать корни по классу объекта и режиму в порядке каталога. Без рабочего пространства обзор объединяет оба набора. Для прямого запроса доступны все публичные цели независимо от окна интерфейса.
- `Catalog.goal(goal_id: str) → Goal` — Получить описание цели из общего индекса планировщика и отбора правил.
- `Catalog.objects() → tuple[Asset, ...]` — Перечислить парк, устройства и их узлы для выбора пользователем. Парк идёт первым, затем устройства в порядке паспортов, за каждым — его узлы. Родитель всегда стоит раньше своих частей.
- `Catalog.goals(scope: Scope) → tuple[Option, ...]` — Перечислить цели, доступные пользователю для объекта в целевом режиме.
- `Catalog.measured(object_id: str) → tuple[str, tuple[Option, ...]]` — Найти устройство с измерениями и каналы объекта для графиков. Узел читает измерения устройства, в состав которого входит. У парка своих измерений нет, поэтому для него каналов нет.
- `Catalog.production(rule: Rule) → Production` — Найти операцию и разрешённые выходы по ID и версии правила.
- `Catalog.rules(check: Check) → tuple[Rule, ...]` — Вернуть применимые правила в порядке зависимостей без циклов. Порядок поставки Bundle уже учитывает зависимости между правилами, поэтому он сохраняется. Правила других классов объекта пропускаются.
- `_title(frame: Frame, key: str) → str` — Взять отображаемое название из паспорта или вернуть ID фрейма.
- `_check_properties(device: Frame, chain: tuple[str, ...], schema: Schema, slots: dict[tuple[str, str], Slot]) → None` — Сверить паспорт устройства с объявленными статическими слотами.
- `_is_iso_date(value: str) → bool` — Принять только календарную дату в точном формате YYYY-MM-DD.
- `_device_class(device: Frame, schema: Schema) → tuple[str, Model | None, Property]` — Выбрать класс по виду устройства, а при известной модели по изготовителю и модели.
- `build_catalog(bundle: Bundle, assets: tuple[Frame, ...], scada_years: tuple[int, ...] = ()) → Catalog` — Связать паспорта с классами и проверить уникальность ID и привязки слотов. Для каждого устройства добавляются INSTANCE_OF, PART_OF к парку и CHARACTERIZED_BY к его каналам. Для известной модели разворачиваются узлы с ID вида «устройство/путь» и связи шаблона. Неизвестная модель остаётся базовым классом без узлов. Паспортные свойства сверяются со слотами.
- `build_catalog.ancestors(class_id: str) → tuple[str, ...]` — Развернуть проверенную иерархию от класса до корня для привязки слотов.
- `build_catalog.characterize(owner_id: str, class_id: str, bound: tuple[Slot, ...]) → list[Relation]` — Связать владельца с каналами слотов его классов и привязок позиции.

## [domain.py](domain.py)

Неизменяемые сообщения между компонентами одного анализа.

- **Mode** — Способ выбора начальных проверок.
- **Period** — Полуоткрытый период UTC с обязательным часовым поясом.
- **Scope** — Объект из каталога и период, для которых справедливо утверждение.
- **Request** — Запрос с уникальным ID запуска и целями для целевого режима.
- **Check** — Уникальная в запуске задача проверки одного объекта и периода.
- **Source** — Версия источника и локатор записи, диапазона или определения.
- **Property** — Именованное значение с единицей и происхождением.
- **Slot** — Определение свойства фрейма и ключ динамического канала, если есть.
- **Frame** — Класс или экземпляр с собственными слотами и известными значениями.
- **Relation** — Направленное отношение двух фреймов с указанием основания.
- **Rule** — Версия правила, его зависимости и параметры с основаниями.
- **Metric** — Запрос показателя для области с заданной детализацией в секундах.
- **Coverage** — Число ожидаемых, заполненных и пригодных наблюдений.
- **Quality** — Пригодность конкретного результата для дальнейшего вывода.
- **WindGroup** — Пара машин, нижняя граница диапазона шириной 1 м/с и объёмы выборок.
- **Fact** — Наблюдение, расчёт или выведенный факт с цепочкой оснований.
- **Decision** — След применения или пропуска правила и дальнейшие проверки.
- **Finding** — Заключение с явным статусом и ссылками на решения.
- **HypothesisEvidence** — Свидетельство в пользу или против версии, связанное с решением.
- **Evaluation** — Новые сведения от одного применения правила.
- **Verification** — Итог одного критерия на группе меток, с первым примером и основанием.
- **Outcome** — Итог одного запрошенного вопроса. resolved — ответ получен, partial — часть ответа ограничена, insufficient — не хватает данных, conflict — основания противоречат друг другу, exhausted — проверки пройдены, но причина не доказана. Ограничения возможны при любом итоге. answer — готовый ответ: первая строка отвечает на вопрос, остальные уточняют. Пустой answer означает, что для цели ответ словами не составляется.
- **Memory** — Снимок фактов и истории вывода в пределах одного запуска.
- **Analysis** — Завершённый запуск с версиями данных, расчётов и каталога.
- **Report** — Представление заключений и их оснований для пользователя.
- **ContractError** — Некорректный запрос, определение или межмодульная ссылка.
- **StorageError** — Технический сбой при обращении к хранилищу.
- **Option** — Стабильный идентификатор и отображаемое название.
- **Point** — Среднее и границы канала в одном отрезке времени, начинающемся в start. count — сколько десятиминутных значений вошло в отрезок. Без значений value, minimum и maximum равны None, а quality объясняет причину.
- **SeriesSummary** — Сводка PostgreSQL по исходным значениям за выбранный период.
- **Series** — Ряд одного канала за период с равным шагом, для графиков.
- **TurbinePassport** — Паспорт турбины из БД. Неизвестные свойства сохраняются как None.
- **FleetPower** — Средняя мощность в кВт и число измерений на десятиминутной сетке.
- **Asset** — Объект для выбора пользователем и его место в составе парка. parent равен None только у парка. class_id — ближайший класс из базы знаний.
- **Problem** — Публичная ошибка без внутренних запросов и секретов.
- **TaskStatus** — Снимок задачи. Завершение даёт отчёт, ошибка даёт причину.
- **JournalEntry** — Исходные границы и содержание одной записи журнала устройства.
- **JournalPage** — Страница упорядоченных событий и признак наличия следующей страницы.

## [engine.py](engine.py)

Очередь обязательных зависимостей и альтернатив из проверенной поставки знаний.

- **_Search** — Граф одного запроса. При завершении узла пробуждаются только его родители.
- `plan_checks(request: Request, catalog: Catalog) → tuple[Check, ...]` — Выбрать корневые цели в порядке запроса или обзорного каталога.
- `_resolve_objects(catalog: Catalog, object_id: str, owner: str) → tuple[str, ...]` — Искать свой класс, ближайшего владельца или подходящие части исходного объекта.
- `_Search.__init__(catalog: Catalog, data: Snapshot, limit: int) → None` — Подготовить очередь одного запроса и граф ожидания подцелей.
- `_Search.route(check: Check, channels: tuple[str, ...] | None = None) → tuple[Task, ...]` — Сохранить область вопроса и определить исполнителей по отношению PART_OF.
- `_Search.enqueue(task: Task, priority: int) → None` — Отдать предпочтение меньшему приоритету, затем ID и области.
- `_Search.wait_for(parent: Task, targets: tuple[Check, ...], priority: int) → bool` — Присоединить подцели без обратных рёбер и повторного исполнения.
- `_Search.receive(parent: Task, child: Task) → None` — Передать результат и ограничения завершённой ветви её потребителю.
- `_Search.advance(task: Task) → Status | None` — Пройти AND, вычисление и OR до ближайшего ожидания или завершения.
- `_Search.run(roots: tuple[Check, ...]) → Memory` — Запустить независимые корни и дождаться возврата всех зависимостей.
- `_Search.refine_supplemented_versions() → None` — Оценить версии по связанным проверкам с сохранением области источника.
- `_Search.outcome(root: Check, tasks: tuple[Task, ...]) → Outcome` — Свести состояния исполнителей вопроса. Без маршрута данных недостаточно.
- `infer(checks: tuple[Check, ...], catalog: Catalog, read: FactReader, *, events: EventReader | None = None, chunk_steps: int = 144, max_checks: int = 1024) → Memory` — Выполнить проверки с изолированной памятью одного запроса.
- `run_analysis(request: Request, catalog: Catalog, database: Engine, *, chunk_steps: int = 144) → Report` — Выполнить экспертизу и вернуть отчёт с проверяемыми основаниями. Проверка целей предшествует чтению БД. Измерения и журнал читаются из одного снимка. Соединение освобождается до формирования отчёта.

## [evaluator.py](evaluator.py)

Интерпретация одной декларации v1 на готовых фактах без запросов к БД.

- **RuleEvaluator** — Исполнитель одного запуска с локальной нумерацией решений.
- `_resolve(rows: list[Fact], quality_only: bool) → tuple[str, Scalar | None]` — Различить пропуск, несовместимые свидетельства и известное значение.
- `_test(node: Condition, inputs: dict[str, list[Fact]], params: dict[str, Scalar]) → tuple[str, set[str]]` — Вернуть исход и только те входы, которые обосновывают решение.
- `evaluate_production(production: Production, check: Check, facts: Iterable[Fact], *, object_class: str, ancestors: tuple[str, ...] = (), decision_id: str | None = None) → Evaluation` — Оценить правило в одном окне и привязать его выходы к решению. Учитываются факты только запрошенного объекта и периода. Внутри экспертизы идентификатор задаёт исполнитель. При отдельном вызове для аудита создаётся UUID.
- `RuleEvaluator.__init__() → None` — Начать независимую последовательность ссылок для новой экспертизы.
- `RuleEvaluator.evaluate(self, check: Check, rule: Rule, memory: Memory, catalog: Catalog) → Evaluation` — Получить класс объекта и его предков из каталога, затем применить продукцию.

## [explanation.py](explanation.py)

Представление сохранённых оснований без обращения к текущей БЗ или БД.

- `_format_measurement(fact: Fact) → str` — Отличить пропуск от нулевого показателя и сохранить единицу.
- `explain(analysis: Analysis) → Report` — Восстановить основания заключений по сохранённой памяти запуска. Для каждого Finding сохранить порядок решений и показать идентификатор правила, версию, причину и использованные значения. Округление влияет только на текст. В Report остаются исходные числовые значения.

## [features.py](features.py)

Расчёты для наблюдений этапа 8 без доступа к БД.

- **Event** — Запись журнала в исходных границах.
- **Sample** — Синхронные измерения одной машины.
- `merge_stops(events: Iterable[Event], period: Period) → list[Period]` — Объединить закрытые Stop одной машины после обрезки по запросу.
- `recovery_times(events: Iterable[Event]) → dict[datetime, dict[str, datetime]]` — Сгруппировать закрытые Communication по точному началу и машине. В хронологическом порядке вернуть для каждой машины позднейшее восстановление. Открытые и неположительные интервалы исключаются.
- `communication(events: Iterable[Event]) → list[tuple[datetime, int, float]]` — Вернуть начало, число машин и разброс восстановлений в секундах для аудита.
- `stop_counts(events: Iterable[Event], days: int) → dict[tuple[str, str, str], tuple[int, int]]` — Сосчитать уникальные начала и максимум отдельных Stop за скользящее окно. Ключ группы включает машину, код и сообщение. Пересекающиеся и смежные остановки объединяются перед поиском максимума в окне [начало, конец).
- `repeated_stops(events: Iterable[Event], days: int = 7) → list[int]` — Вернуть максимумы по типам остановок в порядке первого появления для аудита.
- `oil_delta(row: Sample, fleet: Sequence[Sample], band: float, *, minimum_peers: int, ambient_band_c: float) → float | None` — Отклонение температуры от медианы сопоставимых работающих машин.
- `oil_delta.usable(sample: Sample) → bool` — Проверить необходимые измерения рабочего режима.
- `series(times: Sequence[datetime]) → list[list[datetime]]` — Разбить отсортированные уникальные превышения на непрерывные серии.
- `pressure_delta(samples: dict[datetime, Sample], run: list[datetime], *, prior_steps: int, rotor_band_rpm: float) → float | None` — Сравнить давление с предыдущими интервалами при близких оборотах ротора.
- `bearing(origin: tuple[float, float], target: tuple[float, float]) → float` — Азимут от исследуемой машины к соседу на локальной плоскости.
- `angle_gap(direction: float, axis: float) → float` — Минимальное угловое расстояние с учётом перехода через север.

## [losses.py](losses.py)

Сверка оценок выработки F02 для одного десятиминутного интервала.

- **LossInputs** — Исходные значения одной турбины с общей меткой UTC.
- **LossFacts** — Расчёты и остатки в единицах, указанных в именах полей.
- `_residual(source: float | None, estimate: float | None) → float | None` — Вычесть расчёт из исходной оценки при наличии обоих значений.
- `calculate_losses(row: LossInputs) → LossFacts` — Сопоставить исходные оценки с гипотезой F02, сохраняя знак и пропуски.

## [main.py](main.py)

Сборка веб-приложения и управление временем жизни очереди.

- `async lifespan(app: FastAPI) → AsyncIterator[None]` — Проверить БЗ до приёма запросов и закрыть пул при остановке.
- `async invalid_request(request: Request, error: RequestValidationError) → JSONResponse` — Скрыть детали внутреннего представления ошибок валидации.
- `read_catalog(app: FastAPI) → Catalog` — Собрать каталог из паспортов через пул HTTP-процесса.
- `read_measurements(app: FastAPI, scope: Scope, keys: tuple[str, ...]) → tuple[Series, ...]` — Прочитать ряды графиков в отдельном снимке HTTP-процесса.
- `fleet_power(app: FastAPI, period: Period) → tuple[FleetPower, ...]` — Получить сводку парка в отдельной транзакции чтения.
- `create_app(queue: AnalysisQueue | None = None, catalog: CatalogCache | None = None, series: Callable[[Scope, tuple[str, ...]], tuple[Series, ...]] | None = None) → FastAPI` — Собрать приложение с изолированной очередью и каталогом для сервера или теста.

## [memory.py](memory.py)

Состояния проверок и компактные основания в пределах одного запуска.

- **Status** — Состояние одного вопроса, отличное от исхода отдельного правила.
- **Task** — Ключ повторного использования, включая проекцию исходных каналов.
- **Result** — Накопленные результаты и запросы уточнений одной проверки.
- **WorkingMemory** — Хранить основания одного запуска до формирования отчёта. Для каждого сочетания объекта, правила, исхода и контекста сохраняются счётчик повторов и первый значимый пример. Контекст различает каналы одного устройства. Исходные ряды остаются в кэше до завершения запроса.
- `WorkingMemory.__init__(catalog: Catalog) → None` — Создать пустые индексы для одной экспертизы.
- `WorkingMemory.retain(*facts: Fact) → None` — Добавить выходы операции. Пропуск нельзя засчитать как доступный результат.
- `WorkingMemory.record(check: Check, reason: str, facts: tuple[Fact, ...] = (), children: tuple[Check, ...] = (), *, limitation: bool = False, rule: Rule | None = None, outcome: str | None = None) → None` — Записать переход между целями или причину остановки ветви. children связывает родительский вопрос с подцелями. При limitation причина также попадает в список ограничений итогового отчёта.
- `WorkingMemory.evaluate(check: Check, rules: tuple[Rule, ...], facts: tuple[Fact, ...], context: str = '') → set[str]` — Применить правила к фактам одной области в порядке зависимостей. Каждое следующее правило получает факты, выведенные предыдущими. Противоположные свидетельства сохраняются для объяснения конфликта.
- `WorkingMemory.finish(completed: tuple[Check, ...]) → Memory` — Собрать неизменяемую рабочую память с завершёнными проверками. Для повторяющихся исходов дополнить причину числом окон. Время примера относится к первому сохранённому интервалу.

## [postgres_facts.py](postgres_facts.py)

Подключение рабочего процесса, паспорта устройств и пакетное чтение измерений и событий.

- `read_snapshot(engine: Engine) → Iterator[Connection]` — Открыть единый снимок PostgreSQL для всех порций анализа.
- `turbine_query(metrics: Sequence[Metric]) → Select` — Собрать запрос одной порции без заполнения отсутствующих окон.
- `read_assets(connection: Connection) → tuple[Frame, ...]` — Прочитать паспорта устройств с единицами и источниками без рядов SCADA. Возвращает по фрейму-экземпляру на устройство. Свойства без значения в БД не создаются. Дата ввода записывается текстом YYYY-MM-DD, парк берётся из БЗ. Источник турбины — загруженный Kelmarsh_WT_static.csv с контрольной суммой, остальных устройств — применённая миграция справочника.
- `_channels() → dict[str, tuple[str, str | None]]` — Связать каналы турбин, счётчика и PMU с картами импорта и единицами CSV.
- `_measurement_table(table_name: str) → TableClause` — Разрешить только столбцы из проверенных карт импорта измерений.
- `_scada_archives(connection: Connection) → dict[str, tuple[int, str]]` — Прочитать загруженные годовые архивы SCADA: файл → (год, контрольная сумма).
- `imported_years(connection: Connection) → tuple[int, ...]` — Вернуть годы загруженных архивов SCADA в хронологическом порядке.
- `_finished_imports(connection: Connection) → dict[str, set[str]]` — Прочитать архивы с отметкой об окончании импорта для групп полей.
- `_archive_sources(archives: Mapping[str, tuple[int, str]], finished: Mapping[str, set[str]], keys: Sequence[str], object_id: str) → dict[str, dict[int, Source]]` — Привязать к каждому каналу источники его загруженных годовых архивов. Поля оборудования и оценок поставщика считаются загруженными только при отметке об окончании их импорта для того же архива.
- `read_events(connection: Connection, scope: Scope) → tuple[tuple[Event, Source], ...]` — Выбрать пересечения закрытых событий и начала открытых с исходной строкой.
- `_instrument_period(connection: Connection, scope: Scope, key: str) → Period | None` — Ограничить источник прибора фактическими метками в текущем снимке.
- `window_facts(scope: Scope, keys: Sequence[str], rows: Sequence[Sequence], sources: Mapping[str, Mapping[int, Source]], loaded: Period | None = None) → tuple[Fact, ...]` — Построить по факту на канал и десятиминутное окно периода [start, end).
- `read_facts(connection: Connection, metrics: tuple[Metric, ...]) → tuple[Fact, ...]` — Прочитать совместимые метрики одной порции, различая пропуск и незагруженное окно. У всех метрик общая таблица, объект и период. Контракт пакета проверяет turbine_query до обращения к БД. Повтор одного ключа не удваивает факты. Для каждого канала возвращается факт на каждое десятиминутное окно.
- `series_step(period: Period, limit: int = 360) → timedelta` — Подобрать шаг графика: кратный десяти минутам и не более limit отрезков.
- `series_points(period: Period, step: timedelta, rows: Mapping[datetime, tuple], years: Sequence[int], loaded: Period | None = None) → tuple[Point, ...]` — Разложить агрегаты по сетке периода, не заполняя пропуски значениями.
- `read_fleet_power(connection: Connection, period: Period) → tuple[FleetPower, ...]` — Получить средние по турбинам за [start, end) UTC, включая машины без измерений.
- `read_series(connection: Connection, scope: Scope, keys: Sequence[str]) → tuple[Series, ...]` — Прочитать средние, минимумы и максимумы каналов одного устройства по отрезкам.
- `_connect() → psycopg.Connection` — Подключиться по настройкам .env, не раскрывая их в тексте ошибки.
- `worker_database() → Engine` — Создать локальный SQLAlchemy Engine с psycopg для рабочего процесса. Подключение открывается при первом запросе. Недоступная БД даёт StorageError в read_snapshot, а проверка перед выдачей заменяет оборванные соединения.
- `read_journal(engine: Engine, devices: tuple[str, ...], period: Period, search: str, page: int) → JournalPage` — Прочитать до 30 записей по времени начала с устойчивым порядком при совпадениях. Учитываем пересечения с периодом UTC. Для событий без окончания проверяем лишь начало. Поиск буквальный, по всем страницам журнала.

## [scenario_checks.py](scenario_checks.py)

Дополнительные проверки по рассчитанным фактам и исходным рядам одного вопроса.

- **Observation** — Результат одной проверки. Без сравнения признак остаётся неизвестным.
- `output(job: Calculation) → Iterator[Observation]` — Сравнить половины периода на парных метках. Лишнюю центральную метку исключить.
- `output.indicator(indices: tuple[int, ...]) → float` — Вычисляет среднее OUTPUT_WIND либо число неположительных показаний для индексов группы.
- `sustained_output(power: list[float | None], wind: list[float | None]) → Observation` — Сравнить две половины по парам работающих интервалов в одной полосе ветра. Каждую половину делим на три последовательные части. Нужны хотя бы две сопоставимые пары в каждой части. Возвращаем доли снижения мощности.
- `priorities(job: Calculation) → Iterator[Observation]` — Проверить два независимых основания рейтинга парка.
- `timeline(job: Calculation) → Iterator[Observation]` — Искать одинаковые соседние пары перед Stop без произвольного порядка равных меток.
- `stops(job: Calculation) → Iterator[Observation]` — Сопоставить типы закрытых остановок и генерацию внутри объединённых интервалов.
- `communication(job: Calculation) → Iterator[Observation]` — Сравнить только группы, отобранные LINK.01.
- `repeats(job: Calculation) → Iterator[Observation]` — Различать серию внутри периода и увеличение частоты между периодами.
- `temperature(job: Calculation) → Iterator[Observation]` — Сравнить нагрузку и температуру на входе с полным часом перед каждой серией.
- `balance(job: Calculation) → Iterator[Observation]` — Проверить сдвиг на ±1 метку на одном и том же наборе троек, не менять баланс.
- `wind_pair(first: list[float | None], second: list[float | None], power: list[float | None]) → Iterator[Observation]` — Сопоставить два датчика при генерации, прерывая серии при пропусках.
- `coverage(job: Calculation) → Iterator[Observation]` — Разделить отсутствие источника, изолированные и общие пропуски на одном устройстве.
- `review_scenario(job: Calculation, hypotheses: tuple[Hypothesis, ...]) → tuple[Verification, ...]` — Связать результаты проверки с определениями БЗ и сохранёнными основаниями.

## [tasks.py](tasks.py)

Ограниченная очередь и каталог HTTP-процесса, отдельный процесс экспертизы.

- **CatalogCache** — Каталог HTTP-процесса. Читается из БД при первом обращении, сбой не запоминается. Список объектов и целей не должен ждать рабочий процесс, поэтому процесс HTTP держит собственный каталог. Чтение выполняется в потоке под блокировкой, чтобы одновременные запросы не читали паспорта повторно. Каталог неизменен до перезапуска сервера, как и знания.
- **CatalogBuildError** — Каталог не собран из знаний и паспортов. Запрос пользователя здесь ни при чём.
- **AnalysisQueue** — Очередь и временные статусы принадлежат одному циклу событий FastAPI.
- `load_catalog(bundle: Bundle, database: Engine) → Catalog` — Прочитать паспорта в едином снимке и собрать каталог для процесса.
- `worker_resources() → tuple[Catalog, Engine]` — Подготовить локальные ресурсы при первой задаче дочернего процесса.
- `CatalogCache.__init__(load: Callable[[], Catalog]) → None` — Сохраняет загрузчик и готовит состояние кеша каталога.
- `async CatalogCache.get() → Catalog` — Вернуть каталог или пробросить StorageError и ContractError чтения.
- `process_request(request: Request, resources: Callable[[], tuple[Catalog, Engine]] = worker_resources) → Report` — Передавать через границу процессов только запрос и компактный результат. ContractError при подготовке ресурсов не вина запроса, поэтому он заменяется на CatalogBuildError. Причина остаётся в цепочке исключений для журнала сервера. ContractError из самого анализа по-прежнему означает несовместимый запрос.
- `AnalysisQueue.__init__(handler: Callable[[Request], Report] = process_request, capacity: int = 32, ttl_seconds: float = 300) → None` — Создать ограниченную очередь и задать срок хранения статусов в секундах.
- `AnalysisQueue.submit(request: Request) → TaskStatus | Problem` — Зарезервировать UUID и место до удаления результата по таймеру.
- `async AnalysisQueue.consume() → None` — Передавать по одной задаче процессу, отсчитывать TTL с завершения.

## [verification.py](verification.py)

Проверка версий F02 и F07 на совпадающих метках одного снимка SCADA.

- **OperatingPoint** — Измерения одной машины на метке отклонения, мощность в кВт, вращение в об/мин.
- `judge(hypothesis: Hypothesis, signs: dict[str, bool]) → tuple[str, str]` — Применить первый критерий БЗ, которому соответствуют признаки метки.
- `stop_signs(point: OperatingPoint) → dict[str, bool]` — Подготовить признаки покрытия журналом, генерации и вращения.
- `limit_signs(point: OperatingPoint, tolerance: float) → dict[str, bool]` — Сопоставить измеренную мощность с полосой допустимых значений уставки.
- `comparison_inputs(point: OperatingPoint) → dict[str, bool]` — Подготовить признаки применимости сравнения для критериев БЗ.
- `needs_comparison(hypothesis: Hypothesis, signs: dict[str, bool]) → bool` — Определить, нужны ли данные аналогов для первого подходящего критерия.
- `compare_power(power_kw: float | None, sensors: tuple[float | None, float | None], peers: dict[str, dict[str, Channel]], index: int, speed_range: tuple[float, float]) → tuple[dict[str, bool], str]` — Сравнить мощность с медианой аналогов для каждого канала скорости ветра.
- `verify(job: Calculation, hypotheses: tuple[Hypothesis, ...]) → tuple[Verification, ...]` — Сверить каждое отклонение с версиями, сохранить счётчики и первый пример. Внутри версии группы непересекающиеся. Между версиями одна метка может иметь несколько признаков. Входы читаются порциями из общего Snapshot.
- `describe(point: OperatingPoint, tolerance: float, verification: str) → str` — Показать относящиеся к версии измерения одного интервала, включая пропуски.
- `describe.reading(value: float | None, unit: str) → str` — Форматирует число с единицей, при пропуске пишет «нет данных».
- `review_rules(job: Calculation, hypotheses: tuple[Hypothesis, ...], previous: int) → tuple[Verification, ...]` — Использовать решение пилотного правила и число его повторений без нового расчёта.

## [finance.py](https://github.com/wewewdym/kelmarsh-es/blob/fd0c0cd2870e345d919c403c99192ea5f9dc1a8f/backend/finance.py)

Отдельная поставка [PR №31](https://github.com/KirillMasalov1/kelmarsh-es/pull/31). Проверьте наличие модуля в текущей ветке.

Расчёты BI v1 по проверенным входам одного сценария без обращения к БД.

- **Export** — Объём сетевого экспорта и согласованная цена на метке UTC.
- **CashFlow** — Полные затраты за вычетом ликвидационной стоимости и отпуск за год.
- **Failure** — Один отказ из истории №11, независимо от количества нарядов.
- `_utc(stamp: datetime) → None` — Отклоняет время без UTC или с ненулевым смещением.
- `_grid(stamp: datetime) → None` — Проверяет принадлежность метки сетке 600 секунд UTC.
- `_validate_period(period: Period) → None` — Проверяет границы UTC и положительную длительность окна.
- `_finite(value: Decimal) → Decimal` — Отклоняет NaN и бесконечности.
- `revenue_gbp(period: Period, exports: Iterable[Export]) → Decimal | None` — Посчитать продажи одного сетевого счётчика на полной сетке UTC.
- `opex_gbp(positions: Iterable[tuple[str, Decimal | None]], *, complete: bool) → Decimal | None` — Сложить признанные в окне позиции OPEX в GBP по уникальным cost_id.
- `ebitda_gbp(revenue: Decimal | None, opex: Decimal | None) → Decimal | None` — Вычесть полную смету из продаж того же окна и сценария.
- `lcoe_gbp_mwh(flows: Sequence[CashFlow], rate: Decimal, horizon: int) → Decimal | None` — Привести годовые суммы и МВт·ч к году 0 в постоянных ценах. Нужны все годы от 0 до horizon по порядку. Пропуск года или отсутствие отпуска исключают результат. Ставка задана в долях, строго выше −1.
- `_usable(fact: Fact) → bool` — Проверяет качество, наличие значения и полноту доступного покрытия.
- `lost_revenue_gbp(loss: Fact, price_gbp_mwh: Decimal | None, *, coverage_verified: bool) → Decimal | None` — Оценить один итог F02 за окно постоянной цены после проверки F14.
- `capacity_percent(factor: Fact) → Decimal | None` — Перевести готовую месячную долю F01 в проценты без ограничения сверху.
- `reliability_hours(period: Period, failures: Iterable[Failure], operating_hours: Decimal | None, *, history_complete: bool) → tuple[Decimal | None, Decimal | None]` — Рассчитать MTBF и MTTR по одной группе узлов и версии истории.
