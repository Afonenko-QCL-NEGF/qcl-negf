# Функции Грина в QCL NEGF. От одного уровня до тока в поле

Как из спектра электронных состояний получить ток через период лазера?
Запаздывающая функция Грина показывает, где у системы есть спектральный вес.
Чтобы узнать, какие состояния заняты, нужны ещё скорости заполнения и опустошения.
В лазере они зависят от рассеяния самих носителей, а заряд меняет
потенциал. Так из одного обращения матрицы получается связанная задача
переноса, рассеяния и электростатики.

Ниже разобрана [версия Solver `4828ea4`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/tree/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src), закреплённая в
[Runner](../runner/Project.toml). В разделах 1–3 последовательно снимаются
физические допущения. Разделы 4–5 показывают, какие ветви программы реализуют
эти уравнения. В конце разобраны два прибора и границы выводов по архиву.

## 1. Один уровень и матрица уровней

Начнём с заданной энергии $E_0$ и постоянной собственной энергии
$\Sigma^R=-i\Gamma/2$. Тогда

$$
G^R(E)=\frac{1}{E-E_0+i\Gamma/2},\qquad
A(E)=-2\,\mathrm{Im}\,G^R(E)=\frac{\Gamma}{(E-E_0)^2+(\Gamma/2)^2}.
$$

В [первом примере](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/examples/03_scalar_green.jl) $E_0=0{,}15$ и
$\Gamma=0{,}05$ в безразмерных переменных. Поэтому в центре линии
$A=4/\Gamma=80$. [Тест Дайсона](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/test/physics/scalar_dyson_and_spectral_identity.jl)
проверяет знак и спектральное тождество. Даже точное знание этой линии
оставляет открытым вопрос о числе электронов на уровне.

В гетероструктуре вместо одной энергии возникает матрица $h(k,U)$.
Масса и край зоны меняются от слоя к слою. Оператор БенДэниела—Дьюка
(БДД) задаёт движение поперёк слоёв, $k$ описывает движение в их плоскости,
$U$ — вклад электростатики в энергию. Сначала полезно проверить
[геометрию V843](../examples/v843-spectrum/devices.yaml) и
[статический спектр B7](../examples/v843-spectrum/b7.yaml). Эта карточка
заканчивается до вычисления рассеяния и тока.

Для каждой пары $(E,k)$ в ортонормированном базисе

$$
G^R=\big[(E+i0^+)\mathbf 1-h(k,U)-\Sigma^R\big]^{-1},\qquad
G^A=(G^R)^\dagger,\qquad A=i(G^R-G^A).
$$

В $\Sigma^R$ здесь входят и связи с исключёнными частями цепи. В базисном
варианте массив хранится в порядке `(E, k, a, b)`. Внедиагональные элементы
описывают связи между состояниями. Для восстановления координатного профиля
нужны сами базисные функции и их нормировка.

Связь с кодом удобно проследить от [масштабов](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/theory/04_scaling.md)
и [базиса](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/theory/05_basis.md) к [гамильтониану](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/reference/hamiltonian.jl)
и функциям `retarded_green`, `spectral_function` в [greens.jl](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/reference/greens.jl).
[Прямой тест БДД](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/test/physics/bendaniel_duke_direct_matrix.jl) проверяет
пространственный оператор отдельно от итераций.

## 2. Где заканчивается период

Соседние периоды меняют уже саму $G^R$. Это видно на бесконечной однородной
цепочке с переходом $t$ и $z=E+i\eta$. На краю полуцепи остаётся один сосед,
у узла в объёме их два. Поэтому поверхностная функция $g$ и объёмная $G$
решают разные уравнения

$$
g=\frac{1}{z-t^2g},\qquad G=\frac{1}{z-2t^2g}
 =\frac{1}{\sqrt{z-2t}\sqrt{z+2t}}.
$$

Если подставить в оба контакта объёмную функцию, можно точно решить
$G_{\rm fb}=1/(z-2t^2G_{\rm fb})$ и получить другую плотность состояний.
В [тесте цепочки](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/test/numerics/next_reference.jl#L141-L158) при $t=0{,}7$
и $E=0$ ошибка превышает 20 % при каждом из трёх значений $\eta$.
Поэтому в описании каждого результата нужен способ замыкания границ.

| `embedding` в базисном маршруте | Что рассчитывается | Как проверить |
|---|---|---|
| `full_cell_resolvent` | Исторический вариант с обратной связью через полную соседнюю ячейку | Сопоставить со скалярной цепочкой выше |
| `finite_chain` | Исключение соседних блоков конечной цепи с локальной собственной энергией | [Сравнить все компоненты с прямым обращением](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/test/numerics/cavity_reference_all_keldysh_components.jl), затем отодвинуть торцы |
| `periodic_surface` | Поверхность бесконечной периодической цепи при нулевом поле, реализация `production` | [Проверить периодическую задачу](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/test/numerics/periodic_surface.jl) |

[Область применимости](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/application/model_capabilities.jl) указывает,
какие ограничения сохраняются при каждом из этих выборов. Для открытой
цепи `LinkedTransport` границы задаёт её собственная постановка.

## 3. От спектра к заполнению, рассеянию и потенциалу

Когда учтены все источники, включая контакты, стационарные уравнения
Келдыша в принятой здесь записи имеют вид

$$
n=-i\Sigma^{<},\qquad p=i\Sigma^{>},\qquad
L=-iG^{<}=G^R n G^A,\qquad P=iG^{>}=G^R p G^A.
$$

Матрицы $n,p$ описывают инжекции. Их сумма даёт ширину $\Gamma$.
В формулах для всей ячейки они включают контакты. В коде рассеяния
те же обозначения могут относиться к вкладу только одного канала.
Матрицы $L,P$ описывают занятую и свободную части спектра.
При согласованных источниках и уширении $A=L+P$. Если вычислить $P$ вычитанием
из $A$, это равенство выполнится по построению. Независимую проверку даёт
второе произведение Келдыша с собственной инжекцией. В [эталонном шаге](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/reference/scba.jl)
сравните `_current_green` с функцией `greater_green` из [greens.jl](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/reference/greens.jl).

В тепловом равновесии с общими температурой и химпотенциалом проверяют
$L=fA$, $P=(1-f)A$ и аналогичные соотношения для инжекций (условие KMS).
При приложенном поле заполнения получают из кинетики. Подстановка
равновесной функции Ферми вместо этой кинетики заранее задала бы часть ответа.

В базисном решателе `number_functional` интегрирует след $L$.
С учётом спинового множителя $g_s$ и весов сетки получается

$$
N=\frac{g_s}{2\pi}\sum_{e,m} w^E_e w^k_m\,\mathrm{Tr}\,L_{em}.
$$

Веса $w^k$ уже включают радиальную меру. Число $N$ даёт одну сумму.
[Пуассону](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/theory/10_poisson.md) нужен профиль заряда по координате,
а [току](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/theory/11_observables.md) — перенос через границу.
Два решения с одинаковым $N$ могут различаться по обеим величинам.

Для правой границы обозначим через $n_+,p_+$ вклад только правого
контакта в инжекции. В физических единицах исходящий поток электронов равен

$$
\Phi_+=\frac{g_s}{2\pi\hbar}\sum_{e,m} w^E_e w^k_m\,
\mathrm{Re}\,\mathrm{Tr}\big[p_+ L-n_+ P\big]_{em}.
$$

Первое слагаемое даёт выход, второе — обратную инжекцию. При общем
тепловом заполнении оба слагаемых совпадают, даже если на границе велик
спектральный вес. В базисном решателе [`boundary_flux`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/physics/observables.jl#L191-L232)
возвращает поток частиц на единицу площади за секунду. При $e>0$
величина $J_{\rm ef,+}=e\Phi_+$ положительна для движения электронов
вдоль $+z$, а плотность тока заряда равна $-e\Phi_+$. В открытой цепи
сверяйте также [токи на внутренних гранях](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/field_observables.jl#L111-L155).

В [самосогласованном борновском приближении (SCBA)](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/theory/09_scba.md)
[ядра рассеяния](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/theory/08_kernels.md) пересобирают инжекции по
полученным $L,P$. Упругие каналы связывают состояния при одной энергии,
фононные переходы с обменом энергией связывают разные энергии. Меняются
ширина и дисперсионная часть $\Sigma^R$, а через плотность меняется $U$.
Поэтому после каждого упрощения ядра полезны два сравнения. Подстановка на
одном входе выделяет изменение оператора. Повторное самосогласование показывает,
сохранился ли эффект после перестройки заполнений и потенциала.

## 4. Как найти выбранную модель в Solver

### Базисный решатель

Для обычной стационарной задачи [Runner](../runner/src/composition/configured_run.jl)
читает `solver_backend`. Вариант `educational` позволяет пройти по формулам
в [`build_problem` и `solve`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/reference/solver.jl). При заданном
потенциале работает `solve_scba`. Вариант `production` использует
[`build_problem_production`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/optimized/kernels.jl),
[вызов `solve_production` из Runner](../runner/src/composition/production_solver_adapter.jl)
и [`solve_scba_production`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/optimized/production_solver.jl).

Это выбор реализации. Для физического сравнения нужно выписать также
[параметры модели](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/domain/algorithm_options.jl) и проверить их
[действие на матрицы](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/optimized/production_operators.jl#L1219-L1256).

| Что меняем | Что остаётся после упрощения | Какую информацию возвращает более полная постановка |
|---|---|---|
| `self_energy_structure` | `diagonal` обнуляет внедиагональные элементы компонент собственной энергии рассеяния. Гамильтониан всё ещё может смешивать состояния | `full` сохраняет внедиагональные элементы собственной энергии |
| `transverse_momentum` | `averaged` заменяет собственную энергию её средним с весами по $k$. Дисперсия электрона в $h(k,U)$ сохраняется | `resolved` оставляет отличия собственной энергии на разных кольцах |
| `retarded_real_part` | `drop` опускает дисперсионный вклад | `kramers_kronig` связывает его с уширением. Нужен контроль окна и квадратуры |

Эффект переключения проверяют [тесты режимов](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/test/physics/physics_changing_modes_satisfy_their_declared_contracts.jl).
Отдельно фиксируйте нормировку. Например, `_current_green` после двух
умножений Келдыша вызывает `_normalize_keldysh_pair!`. Проверку прямого
числа нужно проводить **до** такой коррекции. [Короткий пример Runner](../runner/examples/config/stationary-smoke.yaml)
ограничен двумя итерациями и предназначен для проверки пути от входа до отчёта.

### Связанные периоды и открытая цепь БДД

Для исследования V843 и Bosco нужен ещё один вход в Solver,
[`QCLNEGF.LinkedTransport`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/api/linked.md). Здесь в
[`LinkedProblem`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/problem.jl) заданы геометрия, связи
и операторы столкновений. Ветвь узнаётся по карточке и команде Runner.
Перечисленные ниже вызовы относятся к разным способам подготовки и проверки
состояния. Они не образуют одну обязательную последовательность.

| Физическая задача | Вход в приложение | Операция Solver |
|---|---|---|
| Тепловой нуль на вещественной оси | [`equilibrium`](../runner/src/composition/equilibrium.jl), [пример при 140 К](../examples/v843-spectrum/thermal.toml) с фиксированным нулевым Хартри | [`linked_equilibrium` и `linked_free_step`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/equilibrium.jl). После поиска химпотенциала проверяют шаг при фиксированном $\mu$ |
| Изменение заполнений в поле | [Продолжение равновесия](../runner/src/composition/equilibrium_field.jl) | `linked_field_from_equilibrium` готовит переход, [`linked_field_step`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/field_step.jl) пересчитывает две инжекции |
| Отображение с проекцией заполнения | [`run-linked`](../runner/src/composition/linked_execution.jl) | [`linked_fresh_map`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/map.jl) с [проекцией](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/projection.jl). Её эффект учитывают отдельно при сравнении со свободным шагом |
| Тепловая опора открытой цепи БДД | [`equilibrium` на частотах Мацубары](../runner/src/composition/equilibrium_matsubara.jl), [пример при 50 К](../examples/v843-spectrum/matsubara-50K.toml) | [`linked_matsubara_equilibrium`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/matsubara_equilibrium.jl). На мнимых частотах ищут равновесие, на смещённых контурах можно проверить плотность |
| Переход от этой опоры к полю | [Продолжение БДД](../runner/src/composition/equilibrium_bdd_field.jl), `equilibrium-pair` для сопоставления с повтором | [`linked_matsubara_field`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/field_handoff.jl) передаёт состояние в [полевую итерацию](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/field_iteration.jl) |
| Причинная подстановка на общей мере | [`equilibrium-causal-zero` и `equilibrium-causal`](bdd-causal.md) | [`linked_bdd_causal_step`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/bdd_causal_step.jl) и [`linked_bdd_causal_mass`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/src/numerics/linked/bdd_causal_mass.jl). Режим `neutral` ищет $\mu,U$ при заданной ширине, `free` проверяет нуль без коррекции, `driven` включает поле |

Чтобы увидеть один шаг целиком, откройте [пример связанной цепи](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/examples/11_linked_field.jl).
В синтетическом периоде длиной 10 нм при 140 К заданы две независимые
инжекции, оптические фононы LO и неупругие акустические фононы LA.
За один вызов можно проследить, как новые источники зависят от прежних.
Сходимость при многократном повторении в этом примере остаётся открытой.

## 5. Как перейти от простой модели к прибору

В [разделе 3 обзора восьми направлений](../research/program/iv26-theory-results.md#3-иерархия-моделей-и-предел-перехода)
рассмотрена другая последовательность упрощений. Сначала сохраняют все
узлы электронного спектра, но заменяют **ядро переходов** между радиусами
средним $X^0$. Затем разделяют радиусы на группы и возвращают зависимость
ядра от каждой пары. Операция `transverse_momentum=averaged` из раздела 4
усредняет уже **собственную энергию**. Эти два приближения требуют отдельных
проверок. Даже убывание ошибки проекции ядра при вложенных разбиениях
не обеспечивает монотонного изменения тока.

**V843.** Для разбора общего входа при 50 К сопоставьте
[карточку](../examples/v843-spectrum/iv50-default.toml) и
[варианты серии](../lab/next/series.iv50.toml). При шаге энергии
$h=\hbar\omega_{\rm LO}/64$ варианты задают сдвиг на 27 и 35 шагов за период.
Сначала нужно получить устойчивый нуль. Затем на той же мере можно
проверять перенос в поле, сравнивать ток на гранях и контролировать мощность.

Почему одного числа недостаточно, показывает [отдельный опыт 8504](../research/program/iv26-physical.md)
при **300 К и +4,375 мВ**. До первого свободного шага относительная ошибка
прямого числа была $-4{,}04\cdot10^{-14}$. При уточнении интеграла на тех
же функциях она стала $+2{,}1161\cdot10^{-9}$ при допуске $10^{-10}$.
Чтобы локализовать причину, сравнивают два профиля плотности

$$
H-I=(T-FA)+(D+FA-I).
$$

Здесь $I$ — прямой интеграл $L$, $H=T+D$ складывается из контурной части
и поправки заполнения, $FA$ — интеграл спектра с тем же весом Ферми.
Буква $I$ здесь обозначает профиль, ток будем писать $J$. В этом опыте
вторая скобка после свёртки была меньше $6\cdot10^{-16}N_0$ по норме
$L^1$. Основное расхождение пришлось на первую. На новом разрешении
нужно заново проверить инжекции и отклик Пуассона.

**Bosco.** В [исследовании при 200 К](../research/program/night22-bosco.md)
использован другой шаг $h=\hbar\omega_{\rm LO}/19$. Для входа 8303 raw1 при
$+29h$ узкая выборка из 35 направлений давала надежду, что для причинного
продолжения собственной энергии хватит одного сдвига LO.
[Расширенная проверка 8749](../research/program/iv26-physical.md) охватила
1588 пар энергий на каждом из семи колец. После продления на 19 позиций
минимум двухточечной формы Пика оставался отрицательным. Правильного
знака уширения на каждой энергии по отдельности недостаточно для проверки
причинности сразу на двух энергиях.

**Итог среза 26 декабря 2026 года, 19:31 по Минску.** На общем входе
строго принятых точек было **0 из 4 для V843 и 0 из 2 для Bosco**.
Первым у V843 нарушался `direct_number` при нулевом поле уже на шаге 0.
[Критерии приёмки](../research/program/convergence.md#совместные-критерии)
требуют проверки нуля и пяти шагов, затем восьми последовательных свободных
шагов в поле. Независимое чтение реализовано в [Analysis](../analysis/src/qcl_negf_results/equilibrium_bdd_assess.py).
[Оптический отклик без вершинных поправок](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/theory/18_optical_response.md)
даёт дополнительную наблюдаемую со своими ограничениями.

## 6. Что понадобится на другом компьютере

Для чтения достаточно двух репозиториев рядом. В пустом каталоге выполните

```bash
git clone https://github.com/Afonenko-QCL-NEGF/qcl-negf.git
git clone https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl.git
cd qcl-negf
```

Ссылки на Solver в этом тексте привязаны к конкретному коммиту.
Чтобы сверить локальный код с версией своего Runner, в **новом** клоне
выберите ревизию из [Project.toml](../runner/Project.toml) и проверьте дерево
из [Manifest.toml](../runner/Manifest.toml). Для проверки достаточно Python 3.14 и Git.

```bash
rev=$(python3 -c 'import tomllib; print(tomllib.load(open("runner/Project.toml","rb"))["sources"]["QCLNEGF"]["rev"])')
git -C ../QCLNEGF.jl switch --detach "$rev"
python3 -B research/qcl.py gates --core ../QCLNEGF.jl --json
```

Поле `tree_verified: true` относится к исходникам. Сообщения о пропущенных
локальных материалах ожидаемы в чистой копии. Для запуска скалярного
примера понадобится Julia 1.13.x и доступ к зависимостям при первой установке.

```bash
julia --startup-file=no --project=runner -e 'using Pkg; Pkg.instantiate()'
julia --startup-file=no --project=runner ../QCLNEGF.jl/examples/03_scalar_green.jl
```

Для дальнейшей работы над текстом полезны четыре источника.

* [Теория Solver](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/tree/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/theory), [визуальный атлас](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/tutorials/physical-atlas.md)
  и [соответствие формул и функций](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/developer/traceability.md)
  связывают определения с реализацией. [Библиография ядра](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/4828ea49b11baa4c5f16b8bc859ef2478abd2800/docs/src/references.md)
  даёт отправные ссылки на первоисточники. Для старых опытов сверяйте версии по паспортам.
* [Объединённая программа](../research/program/iv26-unified.md) определяет невязки
  и меру. [Обзор](../research/program/iv26-theory-results.md) сопоставляет
  приближения и данные публикаций. [Поздняя проверка](../research/program/iv26-physical.md)
  уточняет границы этих выводов.
* [Текущее состояние](../research/CURRENT.md) указывает актуальный вопрос.
  [Журнал 26 декабря](../research/archive/iv26/README.md) позволяет восстановить
  цепочку из 84 записей по 20 вопросам без локальной базы.
* [Опись 567 источников](../research/archive/iv26/sources.sha256) содержит пути
  и контрольные суммы. Файлы из `.build/`, массивы, состояния для рестарта
  и локальная библиотека статей в клон не входят. Для Bosco доступны отчёты,
  но в этом срезе нет готовой карточки для повтора 8303 и 8749.

При описании результата укажите, какие переменные определялись из уравнений,
какие были заданы, как обрабатывались границы и с какой мерой вычислялся заряд.
Завершайте разбор наблюдаемой величиной и проверкой, которая ограничивает
точность вывода. Тогда читатель сможет отличить тождество, контрольный пример,
результат конкретной дискретизации и проверенное свойство прибора.
