---
name: kelmarsh-knowledge
description: >-
  Сборка базы знаний. Используйте при работе с knowledge/ в Kelmarsh ES.
---

# Сборка базы знаний

Начните с цели. Проверьте ссылки на классы, сигналы, слоты, правила и вердикты. Вычисления остаются в Python. После валидации запустите make test.

Проверка из корня проекта — `.venv/bin/python -m knowledge`.

## Куда перейти

- [events](events/SKILL.md) — Расшифровка журнала.
- [frames](frames/SKILL.md) — Описание объектов.
- [goals](goals/SKILL.md) — Маршрут вопроса.
- [hypotheses](hypotheses/SKILL.md) — Версии объяснения.
- [relations](relations/SKILL.md) — Связи объектов.
- [rules](rules/SKILL.md) — Проверка правил.
- [signals](signals/SKILL.md) — Каналы измерений.

## Файлы

- [README.md](README.md) — порядок загрузки и проверки знаний.

В скобках указаны входы без неявного экземпляра класса, после стрелки — тип результата. У процедуры None означает отсутствие возвращаемого значения. У теста успешный исход означает, что все проверки прошли.

## [`__init__.py`](__init__.py)

Контракты авторов знаний и загрузчика версионированного каталога.

## [`__main__.py`](__main__.py)

Локальная проверка деклараций без подключения к PostgreSQL.

- `main() → None` — Проверить комплект файлов и вывести состав принятой версии.

## [definitions.py](definitions.py)

Декларации знаний, независимые от способа хранения и выполнения.

- **Signal** — Связь понятия с физическим каналом и видом статистики.
- **Condition** — Узел логического дерева или ссылка на типизированный операнд.
- **Action** — Проверенное действие конкретной ветви.
- **Program** — Статическая часть декларативной продукции v1.
- **Production** — Правило со ссылкой на типизированную операцию и разрешёнными выходами.
- **Alternative** — Ссылка на гипотезу с приоритетом внутри родительской цели.
- **EvidenceCriterion** — Первое подходящее условие определяет оценку одной метки.
- **Hypothesis** — Переиспользуемая версия объяснения без состояния конкретного запуска.
- **Goal** — Сценарий, допустимые классы объектов и способ запуска.
- **Part** — Развёрнутая позиция компонента относительно корня модели.
- **Model** — Шаблон узлов и локальных связей для одной модели устройства.
- **Attribute** — Адрес паспортного поля и ограничения при чтении экземпляра.
- **Calculation** — Контракт расчётных фактов без выполнения формулы.
- **Schema** — Неизменяемые настройки разрешения паспортов и каналов.
- **Execution** — Способ разрешения области, вычисления и проверки результата одной цели.
- **Bundle** — Полная версия знаний для проверки и публикации в каталоге.
- **KnowledgeLoader** — Граница между файлами знаний и приложением.
- `KnowledgeLoader.load(source: Source) → Bundle` — Прочитать версию, проверить ссылки и типы или вызвать ContractError.

## [loader.py](loader.py)

Сборка проверенной версии БЗ из локального каталога.

- **YamlKnowledgeLoader** — Реализация KnowledgeLoader для каталога с manifest.yaml.
- `_templates(records: dict) → tuple[tuple[str, str], ...]` — Разрешить только простые поля, без доступа к атрибутам и форматирования.
- `_verdict_templates(root: Path) → tuple[tuple[str, str], ...]` — Проверить тексты итогов и допустимые поля без вложенных выражений.
- `_execution(root: Path, plans: dict, goals: set[str], classes: set[str], channels: set[str], calculations: dict[str, Calculation], productions: tuple[Production, ...]) → tuple[Execution, ...]` — Проверить полноту планов и связать входы правил с картами измерений.
- `_build(root: Path, manifest: dict, source: Source) → Bundle` — Согласовать физическую модель, граф целей и правила одной версии.
- `YamlKnowledgeLoader.load(source: Source) → Bundle` — Проверить имя, версию и содержимое указанного каталога знаний.
- `load_bundle(root: Path = ROOT, source: Source | None = None) → Bundle` — Загрузить локальную поставку или вернуть ContractError с причиной.

## [productions.py](productions.py)

Проверка деклараций v1 без выполнения выражений из YAML.

- **FactSpec** — Тип и область, где правило может получить значение факта.
- `single_operator(row: dict) → tuple[str, object]` — Прочитать ровно один оператор.
- `parse_source(row: dict) → Source` — Проверить происхождение правила или порога.
- `scalar_type(value: object) → str` — Определить тип значения без смешивания bool с числами.
- `parse_condition(row: dict, operand_types: dict, depth: int = 0) → Condition` — Скомпилировать сравнения и логические связки, сверив типы и единицы.
- `parse_actions(row: dict, goals: dict[str, Goal]) → tuple[Action, ...]` — Проверить четыре ветви и разрешённые побочные результаты.
- `compile_production(row: dict, actions: tuple[Action, ...], registry: dict[str, FactSpec], ancestors: tuple[str, ...]) → Production` — Связать локальные имена с контрактами фактов и параметров.
- `load_rules(root: Path = ROOT) → tuple[Production, ...]` — Вернуть правила полной поставки после проверки всех её разделов.
- `compile_rules(root: Path, search: SearchCatalog, ancestors_by_class: dict[str, tuple[str, ...]], registry: dict[str, FactSpec]) → tuple[Production, ...]` — Зарегистрировать выходы, проверить входы и упорядочить зависимости.

## [schema.py](schema.py)

Проверка классов, физических шаблонов и привязок каналов.

- `class_ancestors(classes: dict) → dict[str, tuple[str, ...]]` — Построить цепочки наследования от класса до корня включительно.
- `header_unit(header: str) → str | None` — Выделить единицу из последних круглых скобок заголовка CSV.
- `load_signals(root: Path, slot_spec: dict) → tuple[Signal, ...]` — Связать физические каналы с картами CSV без дублирования заголовков.
- `bind_slots(slot_spec: dict, classes: dict, channels: tuple[Signal, ...], ancestors_by_class: dict) → tuple[tuple[Frame, ...], tuple[Attribute, ...], dict, dict[str, tuple[str, ...]]]` — Проверить паспортные и динамические слоты, выделить привязки позиций.
- `load_calculations(slot_spec: dict, ancestors_by_class: dict, goals: set[str], channels: set[str]) → tuple[Calculation, ...]` — Сверить уникальность вычисляемых фактов, периоды и происхождение.
- `build_models(classes: dict, relations: dict, ancestors_by_class: dict, positions: dict, source: Source) → tuple[Model, ...]` — Развернуть состав моделей и проверить концы локальных связей.
- `build_models.expand_parts(owner: str, path: str) → None` — Создать позиции относительно устройства без чтения паспортов.

## [search.py](search.py)

Загрузка описаний целей и гипотез без запуска проверок.

- **SearchCatalog** — Проверенный граф определений без пользовательских данных.
- `read_catalog(path: Path) → list[dict]` — Загрузить список записей с уникальными идентификаторами.
- `SearchCatalog.branches(goal_id: str) → tuple[Hypothesis, ...]` — Вернуть общие определения в порядке проверки для выбранной цели.
- `parse_goal(record: dict, classes: set[str]) → Goal` — Разобрать обязательные зависимости и упорядочить альтернативы.
- `load_search(root: Path = ROOT, *, classes: set[str] | None = None) → SearchCatalog` — Загрузить раздел БЗ и отклонить неизвестные зависимости или циклы.

## [validation.py](validation.py)

Общие проверки YAML для всех разделов БЗ.

- **UniqueKeyLoader** — Чтение без молчаливой замены повторяющихся полей.
- `nonempty_text(value: object) → str` — Проверить обязательную строку определения.
- `yaml_list(value: object) → list` — Проверить тип последовательности YAML.
- `unique_names(value: object) → tuple[str, ...]` — Проверить непустой перечень уникальных ключей.
- `positive_integer(value: object) → int` — Проверить номер версии или приоритет.
- `UniqueKeyLoader.construct_mapping(node: yaml.MappingNode, deep: bool = False) → dict` — Отклонить неоднозначные ключи в одной записи.
- `check_fields(row: dict, names: str) → None` — Проверить точный набор полей записи.
- `read_mapping(path: Path) → dict` — Прочитать одну карту с проверкой повторяющихся полей.
- `require(valid: bool, message: str) → None` — Отвергнуть несогласованную декларацию до публикации.
