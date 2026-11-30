# Дискретизация, базис и сохранённые состояния

Ниже сопоставлены опубликованные свидетельства разных приборов и разных стадий. Численные пороги относятся к указанным опытам; они не являются универсальным допуском для другого прибора или наблюдаемой.

## V843: окно и ранг базиса

```{qobservable} Дефект переноса гамильтониана на один период
:id: QO_V843_HOP

HOP оценивает расхождение при переносе проецированного гамильтониана в соседний период. В отчёте сохранены результаты для обеих сторон и всех радиальных колец.
```

```{qobservable} Ошибка проекции координатного зонда
:id: QO_V843_PROBE_L1

Нормированная L1-разность сравнивает координатный зонд с его представлением в выбранном подпространстве в одном и том же энергетическом окне.
```

```{qexperiment} V843: прямой контроль окна и ранга
:id: QX_V843_DISCRETIZATION_494
:family: V843
:structure: QS_V843
:at: QP_V843_21
:varies: QPAM_RANK
:observes: QO_V843_HOP, QO_V843_PROBE_L1
:evidence: QE_V843_DISCRETIZATION_494
:source: QL_HALDAS_SPATIAL, QL_MOHAMED_PERIODIC
:status: completed
:stationarity: not_applicable
:stage: статический контроль базиса и координатного зонда
:criteria: HOP 10⁻¹⁰; проекционная L1 разность 1%; окно 0,25%; пространственная сетка 0,5%
:verdict: Ни одна исследованная точная геометрия не прошла все критерии одновременно

Для V843 при 21 кВ/см, 50 K, без освещения и при нулевом Хартри проверены физические грани, обе стороны переноса и K17. B43/Z768 при сохранённом R14 дал максимум HOP 1,925×10⁻¹¹, но проекционная L1 разность координата→R14 составила около 1,85%. Вложенный R17 на том же B43/Z768 снизил её до 1,14351%, но HOP вправо вырос до 8,213×10⁻⁷. Увеличение ранга улучшило этот зонд, одновременно ухудшив перенос H. Источники о пространственной дискретизации и периодических состояниях мотивируют отдельные проверки, но не являются результатами данного опыта.
```

```{qevidence} V843: первичный отчёт DAG 494
:id: QE_V843_DISCRETIZATION_494
:availability: published
:locator: studies/v843-discretization/evidence/run-494/report.md; rank17.toml, all_frames.nested_r17.k_results[0].hop."1"
:role: measured

[Отчёт с таблицами и условиями](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/748906cf626595e8fbb33bb365f632ae4fb142c0/studies/v843-discretization/evidence/run-494/report.md) фиксирует также независимую сверку LAPACK и пределы зонда. R17 проверен на Z768; HOP относится к проецированному H и конечным окнам, а зонд E1921 — к интервалу −60…120 мэВ. Полный транспорт и свежая карта остались `skip_gate_reject`. HOP, спектр и влияние на ток следует измерять отдельно; причинное влияние ухудшения HOP на ток не установлено. Структурированные свидетельства: [summary.json](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/748906cf626595e8fbb33bb365f632ae4fb142c0/studies/v843-discretization/evidence/run-494/summary.json), [oracle.json](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/748906cf626595e8fbb33bb365f632ae4fb142c0/studies/v843-discretization/evidence/run-494/oracle.json) и [frozen-plan.toml](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/748906cf626595e8fbb33bb365f632ae4fb142c0/studies/v843-discretization/evidence/run-494/frozen-plan.toml). Отчёт также указывает хеш и локатор первичного `rank17.toml`; сам файл по этому пути в опубликованном дереве недоступен.
```

## V843: второе обновление реконструкции Q28

```{qexperiment} V843: сохранённые состояния MAP2
:id: QX_V843_RECONSTRUCTION_525
:family: V843
:structure: QS_V843
:at: QP_V843_21
:targets: QM_LO, QM_DYSON_NORMALIZATION
:observes: QO_JZ, QO_CHARGE, QO_RESIDUAL
:evidence: QE_V843_RECONSTRUCTION_525
:source: QL_BAUMGARTNER_ENERGY, QL_KUBIS_QCL
:status: completed
:stationarity: failed
:stage: второе обновление реконструкции Q28
:verdict: Четыре случая с отдельными стадиями; независимый GL20 ещё не измерен

Реконструкция имеет четыре ветви U32/S32_N256 с долей свежего источника 0,20 или 0,35. Для каждой различаются вход, свежий образ и смешанное следующее состояние. Это второе обновление, а не стационарная точка. Источники дают контекст для энергетического представления и NEGF, но не подтверждают точность этой дискретизации.
```

```{qevidence} V843: квитанция DAG 525 и идентичность состояний
:id: QE_V843_RECONSTRUCTION_525
:availability: published
:locator: studies/v843-discretization/evidence/run-525/summary.json, cases[a2-s32_n256-a35].observation
:role: measured

[Первичная сводка JSON](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/748906cf626595e8fbb33bb365f632ae4fb142c0/studies/v843-discretization/evidence/run-525/summary.json) для `a2-s32_n256-a35` указывает `number=2`, rK≈1,00, rΣ≈2,89, ноль подтверждений и штатное максимальное отклонение тока от среднего 234,4 А/см². SHA-256 смешанного `/next` начинается с `84b14c9d`, а свежего образа — с `a3c266c9`: это разные поля. GL20 независимо не измерен, научный статус — `independent_observer_pending`; данные не подтверждают стационарность или точность профиля.
```

```{qexperiment} V843: различающий энергетический опыт на сохранённом поле
:id: QX_V843_ENERGY_PROPOSED_525
:family: V843
:structure: QS_V843
:at: QP_V843_21
:targets: QM_LO
:observes: QO_JZ, QO_CHARGE
:same_input: QE_V843_RECONSTRUCTION_525
:source: QL_BAUMGARTNER_ENERGY, QL_KUBIS_QCL, QL_KLOSS_TKWANT
:status: proposed
:stationarity: not_applicable
:stage: предложение до расчёта
:verdict: Прогноз до запуска. Измеренный исход задания 557.0 приведён ниже

[Очередь проверок](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/748906cf626595e8fbb33bb365f632ae4fb142c0/studies/v843-discretization/checks.md#L7-L18) предлагает взять именно смешанное `/next` ветви `a2-s32_n256-a35`, зафиксировать физику, k, Q и границы энергии и раздельно сравнить ошибку интегрирования и ошибку хранения E239/E477, включая LO-сдвиги. Предлагается сохранять сырой заряд, действие и полный профиль тока до и после одинаковой нормировки. Это прогнозируемый опыт, а не полученный результат.
```

## Выходные 28–29 ноября и возврат Q28 30 ноября

```{qexperiment} V843. Холодный источник и прямой энергетический эталон
:id: QX_V843_COLD_553
:family: V843
:structure: QS_V843
:at: QP_V843_21
:targets: QM_LO
:observes: QO_JZ, QO_RESIDUAL
:evidence: QE_V843_WEEKEND_553_557
:status: partial
:stationarity: not_measured
:criteria: Максимальная ошибка J 1 А/см² по 145 граням. Обе компоненты LO по матричной норме с порогами 1% и 10⁻¹⁶
:verdict: У прямого режима LO прошёл, а ошибка внутреннего тока составила 1,204233 А/см². У равномерного режима ошибка 92,671227 А/см²

Холодный E239/K17/Q56 использует четыре канала, нулевой причинный якорь и фиксированный Хартри. Вечером 29 ноября расхождение прямых эталонов по J составило 0,0001383 А/см². Локальный режим остановился 30 ноября на пределе глубины квадратуры до записи профиля.
```

```{qexperiment} V843. Энергетическое хранение на архивном Q28
:id: QX_V843_STORAGE_557
:family: V843
:structure: QS_V843
:at: QP_V843_21
:targets: QM_LO
:observes: QO_JZ
:same_input: QE_V843_RECONSTRUCTION_525
:depends: QX_V843_ENERGY_PROPOSED_525
:evidence: QE_V843_WEEKEND_553_557
:status: completed
:stationarity: not_measured
:verdict: На общем /next оба варианта уточнённого хранения превысили допуски LO и J. Рестарт подтверждён

В принятом возврате 557.0 разность профилей относительно прямого GL20×6 на E477 составила 24,0756 А/см² у равномерного E477 и 53,6251 А/см² у локального E476. Проверка прямого действия LO на старых узлах дала точное совпадение для E239 и E477, тогда как максимум разности их следующих токов составил 119,557 А/см². Это основание разделить построение свежей самоэнергии и вычисление тока на одном сохранённом поле.
```

```{qevidence} Кластерная приёмка V843 на двух входах
:id: QE_V843_WEEKEND_553_557
:availability: published
:locator: studies/weekend-20261128-29, задания 553.0 и 557.0
:role: measured

{download}`Планы, метрики и хеши источников <../../studies/weekend-20261128-29/evidence.json>` ·
{download}`Инженерная приёмка 28 ноября <../../studies/weekend-20261128-29/engineering.json>` ·
{download}`Понедельничное чтение первичных возвратов <../../studies/weekend-20261128-29/cluster-followup.json>`.
В исходном дереве обобщение и порядок следующих опытов находятся в `studies/weekend-20261128-29/README.md`.
```

## Fath K31: ранняя и поздняя пара рангов

Канонический опыт {need}`QX_FATH_K31_RANK` сравнивает вложенные 7/Q21 и 8/Q25 от входа карты 48 F13. На первой свежей паре разность центрированной формы тока составила 10,54 А/см²; на поздней паре карт 32 — 9,22 А/см² при свежих невязках порядка 10⁻². Траектория и независимый баланс сохранены в {need}`QE_FATH_K31_RANK_TRAJECTORY` и {need}`QE_FATH_K31_RANK_BALANCE`; контроль вращения и обновления — в {need}`QE_FATH_K31_RANK_CONTROL`. Вывод о форме и его ограничение стационарностью записаны в {need}`QC_FATH_K31_RANK_SHAPE` и {need}`QC_FATH_K31_RANK_STATIONARY`.

При смене ранга одновременно меняются W и Q. Поэтому этот контраст не устанавливает отдельную причину для каждого из них; строгая стационарность не подтверждена. [Отчёт, первая пара](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/d76b588c1af2ef5d3a4b09b67d0094a9a809db11/studies/fath54-k31-rank/README.md#L5-L22) · [Поздняя пара](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/d76b588c1af2ef5d3a4b09b67d0094a9a809db11/studies/fath54-k31-rank/README.md#L39-L61) · [Первичные сравнения](https://github.com/Afonenko-QCL-NEGF/qcl-negf/blob/d76b588c1af2ef5d3a4b09b67d0094a9a809db11/studies/fath54-k31-rank/evidence/comparisons.json).
