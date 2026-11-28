# Отдельный опыт отсечений k и qz

Новые холодные источники V843 строятся из текстовой постановки и не являются
архивом DAG 525. Нулевой причинный якорь и остальные физические параметры
остаются как в `v843-mesh-base.toml`. До запуска сверить разрешённые планы,
меры, базис и фактические лимиты. Первый расчёт при расширении диапазона
даёт чувствительность к отсечению, а не доказательство сходимости.

Прогноз: если хвосты за исходными границами несущественны, расширение k с
0,6 до 1,2 нм⁻¹ с 17→33 узлами даст малый вклад внешних колец и малое
изменение профиля тока; если хвост существенен, хотя бы одна из величин
заметно изменится. Для qz на одном сохранённом источнике расширение от 10
до 20 нм⁻¹ с 161→321 узлом сохранит угловую и радиальную сетки; значимое
изменение LO или следующего профиля поддержит чувствительность к отсечению.
Рабочие пороги — 1 А/см² для максимума изменения профиля, 1% для LO выше
пола 10⁻¹⁴ и 10⁻¹⁶ ниже него, как в независимом reader; вклад внешних 20%
колец сообщается в см⁻² без предварительного порога допуска. Когда эффект
сопоставим с ошибкой сетки или эталона, либо порог пересечён с учётом её
неопределённости, исход неопределённый. Для отделения шага квадратуры от
отсечения нужен дополнительный повтор на более плотных сетках; он не подменяется
этой парой. `k` сравнивает два независимо созданных холодных состояния:
различие может включать изменение химпотенциала и затравки, а не только хвост.

Из корня приложения с `$QCL_RESULTS` как новым каталогом опытов:

```sh
export OPENBLAS_NUM_THREADS=1 JULIA_NUM_THREADS=1
python studies/solver-adaptivity/cutoff_study.py prepare "$QCL_RESULTS/cutoff-cards"
qcl() { julia --startup-file=no runner/bin/qcl-negf "$@"; }
for point in k06-qz10 k12-qz10 k06-qz20; do
  qcl linked-freeze "$QCL_RESULTS/cutoff-cards/$point.toml" "$QCL_RESULTS/cutoff-input-$point"
done
mkdir -p "$QCL_RESULTS/cutoff"
qcl run-linked "$QCL_RESULTS/cutoff-input-k06-qz10" "$QCL_RESULTS/cutoff/k06.json" \
  --solve selected --workers 1 --mixing 0.35 --checkpoint "$QCL_RESULTS/cutoff/k06.h5" \
  --action "$QCL_RESULTS/cutoff/k06.lo.h5"
qcl run-linked "$QCL_RESULTS/cutoff-input-k12-qz10" "$QCL_RESULTS/cutoff/k12.json" \
  --solve selected --workers 1 --action "$QCL_RESULTS/cutoff/k12.lo.h5"
qcl run-linked "$QCL_RESULTS/cutoff-input-k06-qz10" "$QCL_RESULTS/cutoff/qz10.json" \
  --resume "$QCL_RESULTS/cutoff/k06.h5" --checkpoint "$QCL_RESULTS/cutoff/qz10.h5" \
  --action "$QCL_RESULTS/cutoff/qz10.lo.h5"
qcl run-linked "$QCL_RESULTS/cutoff-input-k06-qz10" "$QCL_RESULTS/cutoff/qz20.json" \
  --resume "$QCL_RESULTS/cutoff/k06.h5" --kernel-target "$QCL_RESULTS/cutoff-input-k06-qz20" \
  --checkpoint "$QCL_RESULTS/cutoff/qz20.h5" --action "$QCL_RESULTS/cutoff/qz20.lo.h5"
uv run --project analysis python studies/solver-adaptivity/cutoff_study.py summary "$QCL_RESULTS/cutoff" \
  > "$QCL_RESULTS/cutoff-summary.json"
```

Генератор записывает абсолютный путь к существующему каталогу приборов:
карточки следует генерировать на той машине, где их используют. Сохранить
сгенерированные YAML/TOML, содержимое каталога, версии, хеши, stdout и все
первичные результаты. `linked-freeze` создаёт отдельные запечатанные входы;
перехода k между диапазонами нет. Для qz оба продолжения используют один
checkpoint `k06.h5`; `--kernel-target` проверяет неизменность геометрии,
гамильтониана, состояния и мер. Независимый reader проверяет квитанции и
сравнивает все сечения, швы и LO. Значения per-ring — уже взвешенные вклады
сырого листового заряда после свежей карты; знаковые и суммы модулей внешних
колец приведены отдельно. Новых измерений пока нет.
