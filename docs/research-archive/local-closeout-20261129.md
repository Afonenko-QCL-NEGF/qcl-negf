# Fath на общей проекции и повтор Bosco

Локальные расчёты продолжают {need}`QX_FATH_K31_RANK`: общая Q28 позволяет сравнить транспортные подпространства W7, W8 и W9 без одновременного изменения размерности координатной проекции. Описание условий, протоколы, первичные свидетельства и пределы сравнения приведены в {download}`отчёте исследования <../../studies/local-closeout-20261129/README.md>`.

```{qexperiment} Fath: W7, W8 и W9 на общей Q28
:id: QX_FATH_COMMON_Q28
:family: Fath
:at: QP_FATH_54_10_DARK
:varies: QPAM_RANK
:targets: QM_LO, QM_DYSON_NORMALIZATION
:observes: QO_JZ, QO_CHARGE, QO_RESIDUAL, QO_STATIONARITY
:baseline: QR_FATH_COMMON_Q28_W7
:variants: QR_FATH_COMMON_Q28_W7, QR_FATH_COMMON_Q28_W8, QR_FATH_COMMON_Q28_W9
:same_input: QE_FATH_MAP48
:source: QE_FATH_K31_RANK_TRAJECTORY
:evidence: QE_FATH_COMMON_Q28_TRAJECTORY, QE_FATH_COMMON_Q28_REVIEW
:status: completed
:stationarity: failed
:stage: matched_fresh_trajectory
:lo_mode: enabled
:criteria: Сопоставимые свежие невязки; три строгие последовательные карты для стационарности
:verdict: На карте 32 D78 = 9,216 и D89 = 9,659 А/см²

Для одной восстановленной истории F13 проведено по 32 свежие карты на каждой руке. Проверки первых карт при фиксированном W дали разности формы от расширения Q до 5,54×10⁻¹¹ А/см²; продолжения этих отдельных контролей не выполнены.
```

```{qrun} Fath W7, общая Q28
:id: QR_FATH_COMMON_Q28_W7
:at: QP_FATH_54_10_DARK
:same_input: QE_FATH_MAP48
:status: completed
:stationarity: failed
:evidence: QE_FATH_COMMON_Q28_TRAJECTORY

Карта 32: rK = 0,009719, rΣ = 0,008613, средний ток 245,785 и максимальное отклонение 18,323 А/см².
```

```{qrun} Fath W8, общая Q28
:id: QR_FATH_COMMON_Q28_W8
:at: QP_FATH_54_10_DARK
:same_input: QE_FATH_MAP48
:status: completed
:stationarity: failed
:evidence: QE_FATH_COMMON_Q28_TRAJECTORY

Карта 32: rK = 0,009905, rΣ = 0,008600, средний ток 246,262 и максимальное отклонение 15,228 А/см².
```

```{qrun} Fath W9, общая Q28
:id: QR_FATH_COMMON_Q28_W9
:at: QP_FATH_54_10_DARK
:same_input: QE_FATH_MAP48
:status: completed
:stationarity: failed
:evidence: QE_FATH_COMMON_Q28_TRAJECTORY

Карта 32: rK = 0,010083, rΣ = 0,008636, средний ток 247,560 и максимальное отклонение 10,383 А/см².
```

```{qevidence} Свежие профили и баланс общей Q28
:id: QE_FATH_COMMON_Q28_TRAJECTORY
:source: QE_FATH_MAP48, QE_FATH_K31_RANK_TRAJECTORY
:availability: published
:role: fresh_trajectory
:locator: studies/local-closeout-20261129/README.md — Fath W7/W8/W9, evidence/fath-measurements.json и evidence/map-history.csv

На карте 32 максимальные разности центрированных профилей D78 = 9,216 и D89 = 9,659 А/см². На интервале 33,8473–39,6410 нм свежий перепад равен +33,331, +25,969 и +14,713 А/см² соответственно. Пространственная неоднородность всех рук превышает соответствующие допуски около 2,46–2,48 А/см².
```

```{qevidence} Независимая проверка основной лестницы Fath
:id: QE_FATH_COMMON_Q28_REVIEW
:source: QE_FATH_COMMON_Q28_TRAJECTORY
:availability: published
:role: independent
:locator: studies/local-closeout-20261129/README.md — независимая проверка Fath и ссылки на свидетельства

Независимое чтение первичных профилей даёт те же центральные D78 и D89. Различия квадратур существенно меньше контраста, но неопределённость истории и конечные невязки ограничивают трактовку.
```

```{qclaim} Уменьшение соседнего рангового контраста не установлено
:id: QC_FATH_COMMON_Q28_SHAPE
:status: open
:stationarity: failed
:evidence: QE_FATH_COMMON_Q28_TRAJECTORY, QE_FATH_COMMON_Q28_REVIEW
:limits: QC_FATH_K31_RANK_STATIONARY

На картах 24 и 32 центральное D89 больше D78. Зарегистрированное интервальное различение остаётся открытым с учётом неопределённости, а строгая стационарность не установлена. Две поправки не определяют предел по бесконечному базису.
```

## Bosco: повтор диагностического плато

```{qpoint} Bosco, 56 мВ на период, 200 К
:id: QP_BOSCO_LOCAL_56_200
:family: Bosco
:structure: QS_BOSCO_2019
:bias_kind: per_period
:bias_value: 56
:bias_unit: mV
:temperature: 200 K
:optical: dark
:sign: Положительное напряжение на период в конфигурации опыта
:lo_mode: enabled
:source: QL_BOSCO_2019
```

```{qexperiment} Повтор локальной точки Bosco
:id: QX_BOSCO_LOCAL_REPEAT
:family: Bosco
:at: QP_BOSCO_LOCAL_56_200
:observes: QO_JZ, QO_CHARGE, QO_RESIDUAL, QO_STATIONARITY
:baseline: QR_BOSCO_LOCAL_FIRST
:variants: QR_BOSCO_LOCAL_FIRST, QR_BOSCO_LOCAL_REPEAT
:source: QL_BOSCO_2019
:evidence: QE_BOSCO_LOCAL_REPEAT, QE_BOSCO_LOCAL_BALANCE
:status: completed
:stationarity: failed
:stage: diagnostic_plateau
:lo_mode: enabled
:criteria: Сравнить профиль, невязки и заряд; плато не заменяет строгую приёмку
:verdict: Совпадение профиля и невязок на карте 120; строгих подтверждений ноль

Повтор с той же конструкцией начального состояния и физической мерой завершён на диагностическом плато. Проверка знакового баланса выполнена на сохранённых полях повтора.
```

```{qrun} Bosco, первый локальный запуск
:id: QR_BOSCO_LOCAL_FIRST
:at: QP_BOSCO_LOCAL_56_200
:status: completed
:stationarity: failed
:evidence: QE_BOSCO_LOCAL_REPEAT
```

```{qrun} Bosco, локальный повтор
:id: QR_BOSCO_LOCAL_REPEAT
:at: QP_BOSCO_LOCAL_56_200
:status: completed
:stationarity: failed
:evidence: QE_BOSCO_LOCAL_REPEAT, QE_BOSCO_LOCAL_BALANCE
```

```{qevidence} Профиль, невязки и плотность повторной точки Bosco
:id: QE_BOSCO_LOCAL_REPEAT
:source: QL_BOSCO_2019
:availability: published
:role: controlled_comparison
:locator: studies/local-closeout-20261129/README.md — Bosco, evidence/bosco-current-profile.csv и SHA-256 плотности в evidence/source-manifest.json

На карте 120 rK = 8,208×10⁻⁵, rΣ = 1,004×10⁻⁴, среднее GL20 = 2517,760 А/см² и максимальное отклонение 121,22 А/см² при допуске 25,18. Отпечаток начального источника, независимый профиль, невязки и файл плотности воспроизведены. Сравнение с авторским ориентиром 3603,55 А/см² даёт −1085,79 А/см²; оптический режим авторской кривой не установлен.
```

```{qevidence} Знаковый пространственный баланс Bosco
:id: QE_BOSCO_LOCAL_BALANCE
:source: QE_BOSCO_LOCAL_REPEAT
:availability: published
:role: independent
:locator: studies/local-closeout-20261129/README.md — повтор Bosco и ссылки на численные свидетельства

В повторе максимальная ошибка замыкания по физическим сечениям равна 6,61×10⁻¹² А/см². Замыкание тождества не означает плоскостности профиля или сходимости SCBA.
```

```{qclaim} Повтор Bosco воспроизводит диагностическое плато
:id: QC_BOSCO_LOCAL_PLATEAU
:status: supported
:stationarity: failed
:evidence: QE_BOSCO_LOCAL_REPEAT, QE_BOSCO_LOCAL_BALANCE
:limits: QC_BENCH_BOSCO_LIMIT

Сохранённые наблюдаемые воспроизводятся, а знаковый баланс замыкается. Пространственное отклонение и свежие невязки не удовлетворяют строгим условиям; стационарный ток и прямое принятие сравнения с авторской кривой остаются открытыми.
```
