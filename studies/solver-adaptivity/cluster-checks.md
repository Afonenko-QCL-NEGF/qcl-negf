# Утренний порядок проверок

Это исходный план от 29 ноября. Измеренные результаты, технические отказы и состояние зависимых опытов приведены в [датированной сводке кластера](../weekend-20261128-29/README.md).

Окно начинается 29 ноября 2026 года в 10:00 по Минску. Работать из корня
проверенного клона приложения. Перед запуском записать фактические SHA обоих
репозиториев, версии Julia и пакетов, убедиться, что Runner загружает именно
закреплённый Core. Сохранить `runner/Project.toml`, `runner/Manifest.toml`,
планы, вывод и первичные результаты. Все каталоги ниже должны быть новыми;
команды не проверялись на кластере в рамках подготовки этой памятки.
Первым физическим опытом выполнить сравнение на общем состоянии V843 из
раздела 5. Остальные разделы содержат самостоятельные контроли и следующие
контрасты. Раздел 9 использует исходное состояние из раздела 7.

```sh
export OPENBLAS_NUM_THREADS=1 JULIA_NUM_THREADS=1
mkdir -p "$QCL_RESULTS"
julia --startup-file=no --project=runner -e 'using Pkg; Pkg.instantiate(); Pkg.status()'
```

`QCL_RESULTS` заранее указывает на отдельный каталог с достаточным местом.
Выполнять шаги последовательно и сохранять стандартные потоки и статус процесса.
Проверять содержимое разрешённого плана до запуска: физику, температуру,
поле, доноров, сетки и число фактических точек. Успешное разрешение плана
само по себе не является физическим допуском.

## 1. Воспроизводимый статический контроль V843

```sh
julia --startup-file=no runner/bin/qcl-negf plan studies/v843-spectrum/b7.yaml --max-runs 1 > "$QCL_RESULTS/b7.json"
julia --startup-file=no runner/bin/qcl-negf run-plan "$QCL_RESULTS/b7.json" "$QCL_RESULTS/b7"
julia --startup-file=no --project=runner studies/v843-spectrum/check-plan.jl
```

В первичном результате проверить спектр и операторные заключения. Известный
исторический дефект трансляции B7 около 0,162285 при пределе 0,1 означает
физический отказ базиса, даже если процесс завершился успешно. Это не
свидетельство стационарного транспорта. Источник и независимый reader:
[контроль B7](../v843-spectrum/README.md).

## 2. Пятнадцать вариантов окна и ранга

```sh
julia --startup-file=no --project=runner studies/v843-spectrum/prepare-campaign.jl "$QCL_RESULTS/v843-matrix.json"
julia --startup-file=no runner/bin/qcl-negf run-plan "$QCL_RESULTS/v843-matrix.json" "$QCL_RESULTS/v843-matrix"
uv run --project analysis python studies/v843-spectrum/campaign.py "$QCL_RESULTS/v843-matrix.json" "$QCL_RESULTS/v843-matrix" > "$QCL_RESULTS/v843-selection.json"
```

До исполнения проверить 15 вариантов окон 7, 9, 11 и рангов 6, 7, 8, 9,
11 и зафиксированные [пороги](../v843-spectrum/admission.toml). Сохранить
результаты каждого варианта и основания SELECT. Технический сбой, физический
отказ и неопределённый результат учитывать отдельно.

## 3. Новые постановки Fath и Bosco из текста

```sh
julia --startup-file=no --project=runner studies/solver-adaptivity/text-device-study.jl fath > "$QCL_RESULTS/fath-static.json"
julia --startup-file=no runner/bin/qcl-negf run-plan "$QCL_RESULTS/fath-static.json" "$QCL_RESULTS/fath-static"
julia --startup-file=no --project=runner studies/solver-adaptivity/text-device-study.jl bosco > "$QCL_RESULTS/bosco-static.json"
julia --startup-file=no runner/bin/qcl-negf run-plan "$QCL_RESULTS/bosco-static.json" "$QCL_RESULTS/bosco-static"
julia --startup-file=no --project=runner studies/solver-adaptivity/text-device-study.jl fath cold > "$QCL_RESULTS/fath-cold.json"
julia --startup-file=no runner/bin/qcl-negf run-plan "$QCL_RESULTS/fath-cold.json" "$QCL_RESULTS/fath-cold"
julia --startup-file=no --project=runner studies/solver-adaptivity/text-device-study.jl bosco cold > "$QCL_RESULTS/bosco-cold.json"
julia --startup-file=no runner/bin/qcl-negf run-plan "$QCL_RESULTS/bosco-cold.json" "$QCL_RESULTS/bosco-cold"
```

Проверить Fath: 10 K, 54 мВ, период 43,91 нм, собственный допированный
слой 33,41–38,41 нм и 3×10¹⁰ см⁻². Проверить Bosco: 200 K, 56 мВ,
период 29,61 нм, собственный допированный слой 21,55–24,45 нм и
4,5×10¹⁰ см⁻². Зафиксировать хеш локального `fath-device.toml` вместе с
планом: он читается Julia-описанием, а не указан отдельным источником плана.
Это новые статические и отдельные холодные транспортные опыты. Статические
спектры не проверяют рассеяние или транспорт. Холодные планы ограничены двумя
SCBA-итерациями и одной итерацией Пуассона; исход и фактически выполненные
шаги следует читать из результатов, стационарность не предполагается. Ни один
из них не воспроизводит историческое состояние. Подробности и границы входов —
[контроли исходного состояния](../initial-state-reproduction/README.md).

## 4. Новый холодный транспорт V843

```sh
julia --startup-file=no runner/bin/qcl-negf plan studies/solver-adaptivity/v843-cold.yaml --max-runs 1 > "$QCL_RESULTS/v843-cold.json"
julia --startup-file=no runner/bin/qcl-negf run-plan "$QCL_RESULTS/v843-cold.json" "$QCL_RESULTS/v843-cold"
```

План — новый холодный диагностический опыт с двумя SCBA-итерациями, а не
повтор DAG 525. Сверить настоящий допинг, включённые каналы, физические
параметры, начальное состояние и расположение полной контрольной точки.
Две итерации не устанавливают стационарность. Этот production опыт и связанная
холодная постановка ниже имеют разные способы сборки исходного состояния;
production checkpoint не требуется для связанной постановки.

## 5. Три режима на общем новом холодном состоянии V843

```sh
julia --startup-file=no runner/bin/qcl-negf linked-study studies/solver-adaptivity/v843-linked-cold.toml "$QCL_RESULTS/v843-linked-cold" --check true > "$QCL_RESULTS/v843-linked-cold-preflight.json"
julia --startup-file=no runner/bin/qcl-negf linked-study studies/solver-adaptivity/v843-linked-cold.toml "$QCL_RESULTS/v843-linked-cold"
```

Проверка `--check true` строит исходную связанную задачу и может требовать
существенных ресурсов, но не продвигает решатель. До исполнения сверить её
вывод, размеры, физические параметры, меру и рецепты всех случаев. План строит
единый холодный источник по `v843-cold.yaml` и применяет к нему случаи
`direct`, `uniform`, `local`. В карточке отдельно задан **нулевой причинный
якорь** (`causal_anchor = "zero"`): это физический выбор нового опыта, а не
восстановленный якорь DAG 525. Подтвердить его применимость отдельно. План
сам по себе не устанавливает точность эталона или стационарность. Сохранять
первичные данные каждого случая, настройки и фактический статус; оценить
неопределённость и допуски до физического заключения.

Независимое чтение новой холодной серии:

```sh
uv run --project analysis python studies/solver-adaptivity/read_q28.py linked-results \
  "$QCL_RESULTS/v843-linked-cold" --reference reference --case reference_check \
  --case direct --case uniform --case local \
  > "$QCL_RESULTS/v843-linked-cold/independent.json"
```

Для парных проверок сетки штатная команда `linked-freeze CARD OUTPUT`
сохраняет созданный из текста вход вместе с мерами, ковариациями и SHA‑256.
Два таких каталога на одном физическом паспорте и вложенных кольцах дают
базу и цель для `run-linked --resume CHECKPOINT --radial-target TARGET --checkpoint NEXT`.
Для z действуют отдельные условия вложения граней, сохранения интерфейсов
и потери подпространства.

## 6. Точный архивный опыт DAG 525 — условно

При наличии исходного `checkpoint.h5` и паспорта геометрии, сверенного с
фактическим пакетом попытки, выполнить шаги из [карточки Q28](README.md):
независимо проверить вход, затем `linked-study --check true`, исполнить план и
прочитать результаты независимым reader. Указанные там переменные
`Q28_CHECKPOINT`, `Q28_RECIPE` и `Q28_RESULTS` должны ссылаться на реальные
пути. Квитанция сама по себе не задаёт все координаты, масштабы и базис.
Если входа нет, отметить точный повтор не выполненным и продолжить остальные
опыты; новый холодный запуск не отождествлять с `/next` DAG 525.

## 7. Переносы k и z из вновь построенных входов

```sh
qcl() { julia --startup-file=no runner/bin/qcl-negf "$@"; }
for mesh in base k z; do
  qcl linked-freeze "studies/solver-adaptivity/v843-mesh-$mesh.toml" "$QCL_RESULTS/input-$mesh"
done
mkdir -p "$QCL_RESULTS/mesh"
qcl run-linked "$QCL_RESULTS/input-base" "$QCL_RESULTS/mesh/base.json" \
  --mixing 0.35 --checkpoint "$QCL_RESULTS/mesh/base.h5" --action "$QCL_RESULTS/mesh/base.lo.h5"
qcl run-linked "$QCL_RESULTS/input-base" "$QCL_RESULTS/mesh/k-control.json" \
  --resume "$QCL_RESULTS/mesh/base.h5" --checkpoint "$QCL_RESULTS/mesh/k-control.h5" \
  --action "$QCL_RESULTS/mesh/k-control.lo.h5"
qcl run-linked "$QCL_RESULTS/input-base" "$QCL_RESULTS/mesh/k.json" \
  --resume "$QCL_RESULTS/mesh/base.h5" --radial-target "$QCL_RESULTS/input-k" \
  --checkpoint "$QCL_RESULTS/mesh/k.h5" --action "$QCL_RESULTS/mesh/k.lo.h5"
qcl run-linked "$QCL_RESULTS/input-k" "$QCL_RESULTS/mesh/z-control.json" \
  --resume "$QCL_RESULTS/mesh/k.h5" --checkpoint "$QCL_RESULTS/mesh/z-control.h5" \
  --action "$QCL_RESULTS/mesh/z-control.lo.h5"
qcl run-linked "$QCL_RESULTS/input-k" "$QCL_RESULTS/mesh/z.json" \
  --resume "$QCL_RESULTS/mesh/k.h5" --spatial-target "$QCL_RESULTS/input-z" \
  --spatial-loss-tol 0.01 --checkpoint "$QCL_RESULTS/mesh/z.h5" --action "$QCL_RESULTS/mesh/z.lo.h5"
uv run --project analysis python studies/solver-adaptivity/read_q28.py mesh-results \
  "$QCL_RESULTS/mesh" --reference k-control --case k > "$QCL_RESULTS/mesh/independent-k.json"
uv run --project analysis python studies/solver-adaptivity/read_q28.py mesh-results \
  "$QCL_RESULTS/mesh" --reference z-control --case z > "$QCL_RESULTS/mesh/independent-z.json"
```

Эти команды проверяют наследование осей и физических операторов после
перестройки на 17→33 вложенных кольцах и на 144→288 вложенных ячейках.
Профиль сравнивается на общих физических гранях, включая два шва. Каждый контраст сопоставляет следующую карту с переносом и следующий шаг
без переноса из одного сохранённого источника. Порог потери
подпространства 1% задан заранее. Отказ по нему завершает переход z и
сохраняется в результате.

Из тех же сохранённых источников запустить отдельно селекторы. Следующие
пороги задают диагностическую пробу для выбора сетки. Точность принятой
сетки определять по независимому чтению и сравнению с равномерным сгущением.

```sh
qcl run-linked "$QCL_RESULTS/input-base" "$QCL_RESULTS/mesh/k-local.json" \
  --resume "$QCL_RESULTS/mesh/base.h5" --radial-target "$QCL_RESULTS/input-k" \
  --radial-shape-rtol 0.01 --radial-shape-atol 1e-10 --max-radial-nodes 25 \
  --checkpoint "$QCL_RESULTS/mesh/k-local.h5" --action "$QCL_RESULTS/mesh/k-local.lo.h5"
for mesh in z-left z-right; do
  qcl linked-freeze "studies/solver-adaptivity/v843-mesh-$mesh.toml" "$QCL_RESULTS/input-$mesh"
done
qcl run-linked "$QCL_RESULTS/input-k" "$QCL_RESULTS/mesh/z-local.json" \
  --resume "$QCL_RESULTS/mesh/k.h5" --spatial-target "$QCL_RESULTS/input-z-left" \
  --spatial-target "$QCL_RESULTS/input-z-right" --spatial-loss-tol 0.01 \
  --spatial-density-rtol 0.01 --spatial-density-atol 1e-10 \
  --spatial-current-rtol 0.01 --spatial-current-atol 1e-10 --max-spatial-cells 220 \
  --checkpoint "$QCL_RESULTS/mesh/z-local.h5" --action "$QCL_RESULTS/mesh/z-local.lo.h5"
```

Записать флаги и фактические выбранные кольца или грани. Для k отдельно
учесть нарушение допуска при исчерпании бюджета. Для z селектор выбирает
между сгущением первых и последних четырёх слоёв, при бюджете 220 ячеек.
Если флаги требуют сгущения в обеих областях, результат покажет оставшиеся
непокрытые ячейки. Для завершившихся карт повторить независимую проверку
с теми же `k-control` и `z-control`. Затем сравнить с равномерным
сгущением, задав в `mesh-results` пары `--reference k-local --case k`
и `--reference z-local --case z`.

## 8. Состав блоков H в B43

```sh
julia --startup-file=no --project=runner studies/solver-adaptivity/v843-b43-blocks.jl \
  > "$QCL_RESULTS/b43-blocks.toml"
```

Разбиение Z768 берётся из опубликованного плана DAG 494. Начальное
спектральное подпространство содержит 17 мод на период. Первые 14 и три
добавленные локализуются отдельно. На всех 17 кольцах для обоих соседних
периодов измеряются абсолютная разность в эВ, норма сравнения, относительная
разность с полом из плана и минимум перекрытия для каждого подпространства.
Ранее зарегистрированный порог HOP составляет 10⁻¹⁰.

Если старый блок проходит и нарушения сосредоточены в добавленном блоке
или связях, наблюдение поддержит объяснение через добавленные моды. Если
изменился и старый блок, нужно сверить выбор подпространства и калибровку
переноса. При недостаточном перекрытии результат разбиения остаётся
неопределённым. Этот контроль измеряет перенос H. Для допуска к транспорту
нужны отдельные измерения проекции и следующего профиля тока.

## 9. Квадратуры угла и qz на одном обновлённом источнике

Используется сохранённая `mesh/base.h5` из этапа 7. Каждый вариант
пересчитывает G из этого же источника и меняет только операторы столкновения.
Runner проверяет совпадение окна, источника при вычислении G, мер хранения,
базисов, H, швов, констант причинной части, сдвига LO и физических масштабов.

```sh
mkdir -p "$QCL_RESULTS/kernels"
qcl run-linked "$QCL_RESULTS/input-base" "$QCL_RESULTS/kernels/qz-control.json" \
  --resume "$QCL_RESULTS/mesh/base.h5" --checkpoint "$QCL_RESULTS/kernels/qz-control.h5" \
  --action "$QCL_RESULTS/kernels/qz-control.lo.h5"
for rule in uniform reference adaptive qz qz-uniform qz-reference; do
  qcl linked-freeze "studies/solver-adaptivity/v843-kernel-$rule.toml" "$QCL_RESULTS/kernel-$rule"
  qcl run-linked "$QCL_RESULTS/input-base" "$QCL_RESULTS/kernels/$rule.json" \
    --resume "$QCL_RESULTS/mesh/base.h5" --kernel-target "$QCL_RESULTS/kernel-$rule" \
    --checkpoint "$QCL_RESULTS/kernels/$rule.h5" --action "$QCL_RESULTS/kernels/$rule.lo.h5"
done
uv run --project analysis python studies/solver-adaptivity/read_q28.py kernel-results \
  "$QCL_RESULTS/kernels" --reference reference --case uniform --case adaptive \
  > "$QCL_RESULTS/kernels/independent-angular.json"
uv run --project analysis python studies/solver-adaptivity/read_q28.py kernel-results \
  "$QCL_RESULTS/kernels" --reference qz-reference --case qz-control --case qz-uniform --case qz \
  > "$QCL_RESULTS/kernels/independent-qz.json"
```

Фиксированные 256 и 512 углов задают оценку уточнения. Локальная
квадратура угла использует предел 0,001. Сравниваются абсолютная и
относительная ошибки обеих компонент действия LO и следующий J, как в
карточке энергии. Вывод неопределён, если отличие не превосходит изменения
прямой оценки на 256→512 или достигается предел глубины. Контроль qz
использует бюджет 513 узлов и порог 0,03 при неизменном отсечении.
Независимую оценку уточняют прямыми правилами 513→1025, а исходный
`qz-control` сохраняет 161 узел. Для тока и действия LO применяются
допуски из того же независимого reader. Если разница двух прямых правил
сопоставима с измеряемым эффектом, вывод остаётся неопределённым.
Вариант с изменённым отсечением является отдельным опытом. Этот набор
использует новые равномерные реальные углы, а исторический
секторный S32_N256 привязан к отдельной постановке.

Для полноразмерного уточнения углового эталона из того же checkpoint:

```sh
for rule in u2048 u4096; do
  qcl linked-freeze "studies/solver-adaptivity/v843-kernel-$rule.toml" "$QCL_RESULTS/kernel-$rule"
  qcl run-linked "$QCL_RESULTS/input-base" "$QCL_RESULTS/kernels/$rule.json" \
    --resume "$QCL_RESULTS/mesh/base.h5" --kernel-target "$QCL_RESULTS/kernel-$rule" \
    --checkpoint "$QCL_RESULTS/kernels/$rule.h5" --action "$QCL_RESULTS/kernels/$rule.lo.h5"
done
uv run --project analysis python studies/solver-adaptivity/read_q28.py kernel-results \
  "$QCL_RESULTS/kernels" --reference u4096 --case u2048 --case adaptive \
  > "$QCL_RESULTS/kernels/independent-angular-refined.json"
```

Архивный секторный контраст сверять отдельно с его
[исходной очередью и квитанциями](../v843-discretization/checks.md).

## 10. Стоимость режимов по отдельным процессам

```sh
julia --startup-file=no runner/bin/qcl-negf linked-freeze \
  studies/solver-adaptivity/v843-linked-cold.toml "$QCL_RESULTS/cost-input"
for mode in direct uniform reference_check reference local; do
  uv run --project analysis python studies/solver-adaptivity/case_cost.py run \
    "$mode" "$QCL_RESULTS/cost-input" "$QCL_RESULTS/cost" || break
done
uv run --project analysis python studies/solver-adaptivity/case_cost.py summary \
  "$QCL_RESULTS/cost" --case direct --case uniform --case local > "$QCL_RESULTS/cost-summary.json"
```

Все процессы читают один замороженный вход. Пик резидентной памяти относится
ко всему отдельному процессу и включает загрузку и компиляцию. Время в
квитанции включает загрузку входа и исключает запуск Julia. Сравнивать
стоимость только для режимов с достаточной точностью по одному эталону.
Сводка присваивает статус «неопределённо», если разность двух эталонных
расчётов превышает половину допуска или интервал ошибки пересекает допуск.
Счётчик включает фактические узловые решения Дайсона, в том числе пробы
квадратуры, прямые аргументы LO и пробы адаптации. Построение входа,
поиск полюсов и отдельные диагностические обращения малых матриц
в это число не входят.

## 11. Траектория связанной модели при фиксированном Хартри

После допуска одного шага по LO и току продолжить `local.h5` из
раздела 10 с тем же входом и рецептом. Бюджет ниже ограничивает
использование кластера и сам по себе ничего не говорит о сходимости.

```sh
qcl() { julia --startup-file=no runner/bin/qcl-negf "$@"; }
trajectory="$QCL_RESULTS/cost"
parent=local
cases=(local)
for index in 01 02 03 04 05 06 07 08 09 10 11 12; do
  next="step-$index"
  cases+=("$next")
  qcl run-linked "$QCL_RESULTS/cost-input" "$trajectory/$next.json" \
    --resume "$trajectory/$parent.h5" --checkpoint "$trajectory/$next.h5" \
    --action "$trajectory/$next.lo.h5" || break
  parent="$next"
done
uv run --project analysis python studies/solver-adaptivity/check-linked-trajectory.py \
  "$trajectory" "${cases[@]}" --rk 1e-4 --sigma 1e-4 --charge 1e-4 \
  > "$trajectory/independent-trajectory.json"
```

Кандидат на сходимость карты требует трёх последовательных подтверждений
на неизменной сетке. Сохранить невязки, изменение профиля между картами
и абсолютный разброс тока на всех сечениях. Для этой диагностической
карточки заданы относительные пороги 10⁻⁴ для невязок и отклонения заряда
и абсолютный предел 1 А/см² для тока. Результат относится к связанной
модели с фиксированным потенциалом Хартри.

## 12. Отдельная траектория V843 с самосогласованным Хартри

```sh
julia --startup-file=no --project=runner studies/solver-adaptivity/v843-stationary.jl \
  > "$QCL_RESULTS/v843-stationary-plan.json"
julia --startup-file=no runner/bin/qcl-negf run-plan \
  "$QCL_RESULTS/v843-stationary-plan.json" "$QCL_RESULTS/v843-stationary"
uv run --project analysis python studies/solver-adaptivity/check-v843-stationary.py \
  "$QCL_RESULTS/v843-stationary" > "$QCL_RESULTS/v843-stationary-current.json"
```

Это отдельный холодный опыт с периодическим встраиванием и самосогласованным
потенциалом Хартри. В нём действуют бюджеты 2000 итераций SCBA на внешний
шаг и 100 внешних шагов. Требуются три последовательных подтверждения SCBA
и два подтверждения внешней сходимости. Сохраняются контрольные точки,
замороженный план, история и полный результат. Строгий режим завершает
попытку при недопустимом внутреннем решении. В отчёте отдельно указываются
исход при фиксированном Хартри, фактическая длина внешней траектории, итог
физических условий и статус дискретизации. Если полного результата ещё нет,
независимый профиль не измерен.

Независимый читатель проверяет привязку к опубликованной контрольной точке
и восстанавливает ток на внутренних сечениях и двух швах. Сравнить
размах профиля с 1 А/см² и сверить фактические остатки и подтверждения
по истории и допускам замороженного плана. Даже принятый кандидат
подлежит отдельному сравнению сеток.

## 13. Хвосты и отсечения по импульсу

[Отдельная карточка и команды](cutoff-handoff.md) сравнивают увеличенные
диапазоны k и qz при сопоставимом шаге. Для qz используется один сохранённый
источник, для k явно учитывается изменение нормированного холодного входа.

В отчёте отдельно записывать: инженерное завершение и проверку целостности;
ошибку дискретизации с неопределённостью и условиями допуска; сходимость
итераций; физическую стационарность. До получения новых первичных данных
все новые кластерные измерения в этой очереди имеют статус «не выполнено».
