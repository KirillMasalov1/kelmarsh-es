# Этап 4. Фреймы и отношения

Статус — спецификация этапа 4. [Классы и позиции](../knowledge/frames/classes.yaml) · [Предикаты](../knowledge/relations/types.yaml) · [Слоты](../knowledge/frames/slots.yaml). Опирается на [Frame, Slot, Property, Relation](../backend/domain.py) и [Signal](../knowledge/definitions.py). Загрузчик и конкретные правила сюда не входят.

## 1. Идентичность и состав

Классы описываются один раз. Экземпляры устройств получают строковый ID из devices. Парк получает ID farm/kelmarsh. У каждого экземпляра MM92 собственное дерево узлов. ID узла строится из ID устройства и пути до узла. Вложенность ниже означает физический состав. Узел обозначает место в конструкции. После замены детали история позиции продолжится, история конкретной детали требует журнала замен.

```text
farm/kelmarsh
├── Grid_Meter
├── PMU
└── <device_id>                         MM92
    ├── rotor                           Rotor
    │   ├── hub                         Hub
    │   └── blade/{A,B,C}               Blade
    ├── pitch                           PitchSystem
    ├── axis/{1,2,3}                    MotorAxis
    ├── drivetrain                      Drivetrain
    │   ├── shaft                       Shaft
    │   └── gearbox                     Gearbox
    │       └── lubrication             Lubrication
    ├── generator                       Generator
    ├── nacelle                         Nacelle
    ├── yaw                             YawSystem
    ├── converter                       Converter
    ├── transformer                     Transformer
    ├── control                         ControlSystem
    └── tower                           Tower
```

Дерево — аналитическая модель, не монтажная схема. MotorAxis с позициями 1–3 пока связывается непосредственно с турбиной. Для привязки оси к лопасти требуется подтверждение. Идентификатор позиции — axis/{1,2,3}. Окружающие условия и электрические показатели доступны на уровне установки.

## 2. Связи и наследование

| Предикат | Направление и ограничения |
|---|---|
| IS_A | Класс → родитель. MM92 → Turbine → Device. GridMeter и PMUDevice → Device. Классы узлов → Component. Максимум один прямой родитель, циклы запрещены |
| INSTANCE_OF | Экземпляр → один наиболее конкретный класс. Устройство 3 → MM92, узел 3/drivetrain/gearbox → Gearbox |
| PART_OF | Экземпляр → один непосредственный владелец в дереве. Парк — корень. Слоты владельца не наследуются |
| CHARACTERIZED_BY | Владелец динамического слота → фрейм сигнала с ID Signal.key. Формировать из Slot.signal без повторного ручного описания |
| ACTS_ON | PitchSystem → каждая Blade той же установки. Привязку оси к лопасти не предполагаем |

Каждое ребро Relation содержит subject, predicate, target и Source с именем, версией и локатором. Catalog.relations ищет по subject, Catalog.incoming по target. Возвращаются прямые рёбра в исходном направлении. Хранить обратные копии не требуется. Физические объекты — экземпляры Farm, Device и Component и их подклассов. PART_OF ведёт от устройства к парку, от узла к устройству или узлу. У корня нет владельца. Фреймы каналов с ID Signal.key — экземпляры Signal, общие для всех машин. CHARACTERIZED_BY строится по разрешённым входам экземпляра. Расчёты имеют отдельное происхождение через lineage.

Класс передаёт определения слотов. Переопределение типа или единицы запрещено. Фактические значения берутся из Property экземпляра с источником. Отсутствующий паспортный параметр остаётся неизвестным. У повторяемых узлов Blade и MotorAxis общий слот, привязка к конкретному каналу задаётся на экземпляре по позиции. При разрешении слота приоритет у привязки экземпляра, затем у ближайшего класса. При конфликте двух привязок одного уровня отклонить поставку.

## 3. Паспортные слоты

| Владелец | Слоты | Тип и источник |
|---|---|---|
| Farm | name | text, turbines.farm |
| Device | title, kind | text, devices. Идентификатор хранится в Frame.id |
| Turbine | alias, serial_number, manufacturer, model, country | text, turbines |
| Turbine | rated_kw | number, кВт |
| Turbine | height_m, diameter_m, elevation_m | number, м. Высота ступицы, диаметр ротора и высота площадки различны |
| Turbine | latitude, longitude | number, градусы |
| Turbine | commissioned | text, дата ISO YYYY-MM-DD без вымышленного времени суток |
| Blade, MotorAxis | position | text, метка позиции из схемы каналов |

## 4. Динамические слоты

Каждое имя в таблице — столбец источника. Для турбин ключ сигнала имеет вид turbine_measurements.имя. У счётчика и PMU префиксы meter_measurements и pmu_measurements. Все значения имеют тип number. Единицы и исходные заголовки берутся из [карт импорта](../database/mappings/). Для ускорений сохраняется mm/ss. Неизвестная единица остаётся пустой. Для Power использовать кВт из CSV.

| Владелец | Столбцы |
|---|---|
| Turbine | wind_speed_ms wind_direction_deg wind_sensor_1_ms wind_sensor_2_ms vane_deg ambient_c |
| Turbine | power_kw export_kwh import_kwh reactive_export_kvarh reactive_import_kvarh reactive_power_kvar apparent_power_kva power_factor |
| Turbine | lost_kwh downtime_kwh performance_kwh curtailment_kwh |
| Turbine | grid_frequency_hz grid_voltage_v grid_current_a voltage_l1_v voltage_l2_v voltage_l3_v current_l1_a current_l2_a current_l3_a |
| Turbine | theoretical_kwh potential_kw learned_pc_kw reference_kw primary_reference_kw secondary_reference_kw performance_potential_kw |
| Rotor | rotor_rpm rotor_bearing_c |
| Hub | hub_c |
| Blade | pitch_a_deg pitch_b_deg pitch_c_deg |
| MotorAxis | motor_axis_1_c motor_axis_2_c motor_axis_3_c motor_axis_1_a motor_axis_2_a motor_axis_3_a |
| Drivetrain | drivetrain_acceleration |
| Shaft | front_bearing_c rear_bearing_c |
| Gearbox | gearbox_rpm |
| Lubrication | oil_c oil_inlet_c oil_pressure_bar oil_pump_bar metal_particles |
| Generator | generator_rpm stator_1_c generator_front_bearing_c generator_rear_bearing_c |
| Nacelle | nacelle_c nacelle_deg |
| YawSystem | yaw_bearing_deg cable_windings |
| Converter | converter_inlet_c |
| Transformer | transformer_c transformer_cell_c |
| ControlSystem | setpoint_kw cpu_c top_box_c |
| Tower | tower_acceleration_x tower_acceleration_y |
| GridMeter | export_kwh net_kwh availability |
| PMUDevice | current_a voltage_v frequency_hz export_kwh import_kwh |

[Привязки слотов](../knowledge/frames/slots.yaml) задают владельца, тип значения и источник. Для каждого канала используется ключ таблица.столбец. Для извлечения единиц и заголовков применяются карты database/mappings. Слоты F02 описаны в [проекте анализа потерь](potential.md). Это отдельные вычисляемые факты и в число 71 не входят.

Для Blade слот pitch_deg выбирает один столбец по position. Для MotorAxis аналогично temperature_c и current_a. PitchSystem связывается с лопастями через предлагаемый предикат ACTS_ON от системы к каждой лопасти той же машины. Дублировать показания в системе регулирования не нужно.

При чтении пройти от позиции узла вверх до устройства. Использовать его device_id для SQL, а в Scope факта сохранить ID исходного узла. Запрос редуктора включает систему смазки через обратный PART_OF. Ветер и нагрузка доступны через владельца-турбину. Назначение канала узлу не доказывает причину отклонения.

## 5. Временные понятия и проверка проекта

Event, OperatingMode, Situation и Hypothesis — классы понятий. Общая область задаётся объектом и временем. У события есть источник, время начала, необязательный конец, статус, код, сообщение и категории. Для сообщения без конца хранить время начала и окно запроса раздельно. Для режима нужны вид и основания, для ситуации — наблюдаемые признаки, для гипотезы — основания за и против и способ проверки. Конкретные появления относятся к запуску анализа. Не записывать их как постоянные свойства оборудования.

Сумма экспорта и КИУМ из turbine_monthly_facts также относятся к периоду. Для них сохранять формулу, версию и знаменатель. Ключи входов и выходов согласовать на этапе 5.

Критерии приёмки будущей реализации

- Для каждого устройства турбины разрешаются ровно 71 различный канал, для Grid_Meter три, для PMU пять. Каждая лопасть получает только свой угол.
- Через два разных редуктора находятся разные экземпляры смазки с общей схемой слотов. Показания принадлежат устройству соответствующего узла.
- Различать три источника export_kwh, передний подшипник вала и передний подшипник генератора. Не подставлять типовую высоту вместо отсутствующего паспорта.
- Отвергать циклы, отсутствующие концы связей, конфликтующие единицы и неоднозначную привязку позиции.

## 6. Контракт сборки K01 и K02

Frame содержит id, kind, собственные slots и properties. Slot описывает key, value_type, unit и необязательную ссылку signal. Property хранит значение и Source. Дополнительные фасеты остаются в декларации slots.yaml версии 2. Сборщик должен сохранять их при разрешении привязок.

| Фасет | Смысл |
|---|---|
| static | Паспорт или позиция. required по умолчанию false. При отсутствии обязательного значения сборка завершается ошибкой, необязательное Property пропускается |
| sources | Таблица, колонка, единица из карты, шаг 600 секунд. При неизвестной единице unit = None. Позиционная карта разрешается по строке position |
| provider_estimates | Подмножество исходных полей, рассчитанных поставщиком. Их значения запрещено заменять нашими вычислениями |
| calculations, lineage | Выход, единица, версия, входные источники, ключ и период. Идентификатор Python разрешается только через реестр операций, без исполнения содержимого YAML |

При сборке сначала проверить классы и типы, затем связать устройства по kind и модели по паре manufacturer и model. При неизвестной модели оставить базовый Turbine без специфичных узлов MM92. Развернуть parts для каждой подходящей машины с positions. Только затем разрешать связи и слоты. Повторяющиеся ключи YAML отклонять до построения словарей.

F02 получает семь значений одной строки turbine_measurements и вычисляет восемь фактов через backend.losses.calculate_losses. ID турбины и время сохраняет вызывающий компонент. Для F01 используются календарные месяцы UTC из turbine_monthly_facts, без подстановки постоянного числа секунд. Неизвестное значение не получает числового значения по умолчанию. Пороги и условия применимости относятся к следующему этапу.
