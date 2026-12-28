# Указатель источников и выводов

[Как пользоваться библиотекой](README.md) · [BibTeX](catalog.bib) · [Данные](catalog.jsonl)

Статус «текст» означает доступ к тексту и проверку указанного места. Объём чтения и версия указаны в данных. Для поиска по каталогу используйте ID, фамилию или DOI. Даты относятся к указанным версиям источников.

## [Точность тока](current.md)

### endtmayer2018

[Multigoal-Oriented Error Estimates for Non-linear Problems](https://arxiv.org/abs/1804.01331v1) · [Текст](https://arxiv.org/pdf/1804.01331v1)

B. Endtmayer, U. Langer, T. Wick (2018) · текст · Теорема 3.1, (10)–(11), алгоритм 3

Разложить ошибку наблюдаемой на итерационную и сеточную. Нужен контроль остатка высшего порядка.

### granzow2023

[Linearization Errors in Discrete Goal-Oriented Error Estimation](https://arxiv.org/abs/2305.15285v2) · [Текст](https://arxiv.org/pdf/2305.15285v2)

B. N. Granzow, D. T. Seidl, S. D. Bond (2023) · текст · PDF с. 4, (9)–(12)

Взвешенная невязка требует проверки линеаризации как уравнения, так и цели.


## [Нелинейные методы](nonlinear.md)

### cances-etal2022

[Practical Error Bounds for Properties in Plane-Wave Electronic Structure Calculations](https://doi.org/10.1137/21M1456224) · [Текст](https://arxiv.org/pdf/2111.01470#page=15) · 10.1137/21M1456224

Éric Cancès, Geneviève Dusson, Gaspard Kemlin, Antoine Levitt (2022) · текст · (33), замечание 4, рис. 7–8

Погрешность свойства зависит от направления невязки и обратного отклика.

### chupin-etal2021

[Convergence analysis of adaptive DIIS algorithms with application to electronic ground state calculations](https://doi.org/10.1051/m2an/2021069) · [Текст](https://arxiv.org/pdf/2002.12850#page=9) · 10.1051/m2an/2021069

Maxime Chupin, Mi-Song Dupuy, Guillaume Legendre, Éric Séré (2021) · текст · Алгоритмы 3–4, теоремы 3.1–3.2

Связать перезапуск с независимостью истории, отдельно проверить гипотезы локальной сходимости.

### dembo-etal1982

[Inexact Newton Methods](https://doi.org/10.1137/0719025) · [Текст](https://wiki.math.ntnu.no/_media/tma4180/2018v/inexactnewton.pdf#page=2) · 10.1137/0719025

Ron S. Dembo, Stanley C. Eisenstat, Trond Steihaug (1982) · текст · (1.3), теоремы 2.3 и 3.3

Контролировать фактически достигнутый линейный дефект при регулярной производной.

### eisenstat-walker1996

[Choosing the Forcing Terms in an Inexact Newton Method](https://doi.org/10.1137/0917003) · [Текст](https://www.ii.uib.no/~lennart/drgrad/Eisenstat1996.pdf#page=4) · 10.1137/0917003

Stanley C. Eisenstat, Homer F. Walker (1996) · текст · (2.1), (2.2), (2.6), § 2.1

Учитывать ошибку прогноза по принятому шагу после отсечения.

### herbst-levitt2021

[Black-box inhomogeneous preconditioning for self-consistent field iterations in density functional theory](https://doi.org/10.1088/1361-648X/abcbdb) · [Текст](https://arxiv.org/pdf/2009.01665#page=10) · 10.1088/1361-648X/abcbdb

Michael F. Herbst, Antoine Levitt (2021) · текст · (50)–(51), алгоритм 1

Предобусловливание отклика заряда зависит от неоднородности и ограничения числа.

### potra-engler2013

[A characterization of the behavior of the Anderson acceleration on linear problems](https://doi.org/10.1016/j.laa.2012.09.008) · [Текст](https://arxiv.org/pdf/1102.0796#page=6) · 10.1016/j.laa.2012.09.008

Florian A. Potra, Hans Engler (2013) · текст · Теорема 4.4 и следствие 4.5

Стагнация Андерсона может остановить даже линейное решение до корня.

### walker-ni2011

[Anderson Acceleration for Fixed-Point Iterations](https://doi.org/10.1137/10078356X) · [Текст](https://users.wpi.edu/~walker/Papers/Walker-Ni,SINUM,V49,1715-1735.pdf#page=4) · 10.1137/10078356X

Homer F. Walker, Peng Ni (2011) · текст · PDF с. 4, 7, теорема 2.2, предложение 2.8, следствие 2.10

Связь Андерсона с GMRES для линейной задачи требует отсутствия стагнации и условий на историю.


## [Квадратуры и дисперсия](quadrature.md)

### baumgartner2007

[Adaptive Energy Integration of Non-Equilibrium Green’s Functions](https://www.iue.tuwien.ac.at/pdf/ib_2007/CP2007_Baumgartner_1.pdf)

O. Baumgartner, M. Karner, S. Holzer, M. Pourfath, T. Grasser, H. Kosina (2007) · текст · §§2–4, Figs. 1–4, 6–7

Сравнение локальной и глобальной адаптивной квадратуры энергии в NEGF для резонансной туннельной структуры и Schrödinger–Poisson. Глобальный критерий в их тесте эффективнее; это не готовая адаптация неупругого SCBA QCL со сдвигами энергии.

### frederiksen2007-inelastic

[Inelastic transport theory from first principles: Methodology and application to nanoscale devices](https://doi.org/10.1103/PhysRevB.75.205413) · [Текст](https://arxiv.org/pdf/cond-mat/0611562#page=20) · 10.1103/PhysRevB.75.205413

Thomas Frederiksen, Magnus Paulsson, Mads Brandbyge, Antti-Pekka Jauho (2007) · текст · Приложение A, (A1)–(A6), прим. 131

Согласовать дискретное главное значение с интерполяцией и учесть исправление знака.

### gautschi1993-rational

[Gauss-type Quadrature Rules for Rational Functions](https://doi.org/10.1007/978-3-0348-6338-4_9) · [Текст](https://arxiv.org/pdf/math/9307223#page=2) · 10.1007/978-3-0348-6338-4_9

Walter Gautschi (1993) · текст · Теорема 1.1, (1.1)–(1.9)

Посчитать кратности полюсов и остаток степени точности для моментов.

### gonnet2010-interpolants

[Increasing the Reliability of Adaptive Quadrature Using Explicit Interpolants](https://doi.org/10.1145/1824801.1824804) · [Текст](https://arxiv.org/pdf/1006.3962#page=7) · 10.1145/1824801.1824804

Pedro Gonnet (2010) · текст · § 3, (9)–(14)

Разность интерполянтов чувствительна к форме даже при совпадении интегралов.

### johansson2018-ball

[Numerical integration in arbitrary-precision ball arithmetic](https://doi.org/10.1007/978-3-319-96418-8_30) · [Текст](https://arxiv.org/pdf/1802.07942#page=2) · 10.1007/978-3-319-96418-8_30

Fredrik Johansson (2018) · текст · § 2, рис. 1

Гарантия требует контроля аналитичности и модуля на комплексной области.

### klein2021-hilbert

[Multi-domain spectral approach for the Hilbert transform on the real line](https://doi.org/10.1007/s42985-021-00094-8) · [Текст](https://arxiv.org/pdf/2101.02473#page=3) · 10.1007/s42985-021-00094-8

Christian Klein, Julien Riton, Nikola Stoilov (2021) · текст · §§ 2.1–2.2, (5)–(9), (12)

Разделить представление дальнего хвоста и сингулярность внутри окна.

### vanmunoz2025-optical

[High-order and adaptive optical conductivity calculations using Wannier interpolation](https://doi.org/10.1103/PhysRevB.111.195162) · [Текст](https://arxiv.org/pdf/2406.15466#page=8) · 10.1103/PhysRevB.111.195162

Lorenzo Van Muñoz, Jason Kaye, Alex Barnett, Sophie Beck (2025) · текст · Приложение A, PDF с. 8–9

Совместно отслеживать произведение спектров и следы на обоих концах перехода.


## [Уравнение Дайсона](dyson.md)

### ajanki2018

[Stability of the Matrix Dyson Equation and Random Matrices with Correlations](https://arxiv.org/abs/1604.08188v5) · [Текст](https://arxiv.org/pdf/1604.08188v5)

O. H. Ajanki, L. Erdős, T. Krüger (2018) · текст · PDF с. 5–7, теорема 2.6

Оценка устойчивости локальна. Для разобщённых групп проверить провал нижней границы A1.

### cornean2024

[On the self-consistent Landauer–Büttiker formalism](https://arxiv.org/abs/2309.01564v4) · [Текст](https://arxiv.org/pdf/2309.01564v4)

H. D. Cornean, G. Marcelli (2024) · текст · PDF с. 6–7, теорема 1.5

При слабом самодействии и дисперсионной оценке исчезает память о начальной плотности образца. Предел по физическому времени.

### dhar-sen2006

[Non-equilibrium Green’s function formalism and the problem of bound states](https://arxiv.org/abs/cond-mat/0510303v2) · [Текст](https://arxiv.org/pdf/cond-mat/0510303v2)

A. Dhar, D. Sen (2006) · текст · PDF с. 3, итог (3)

Для связанной моды в поле важна пропорция предельно слабых резервуаров. Не переносить на V843 без проверки изоляции.

### guo2012

[On a Nonlinear Matrix Equation Arising in Nano Research](https://doi.org/10.1137/100814706) · [Текст](https://uregina.ca/~chguo/simax81470.pdf#page=2) · 10.1137/100814706

C.-H. Guo, Y.-C. Kuo, W.-W. Lin (2012) · текст · PDF с. 2–3, (1.3)–(1.8)

Замедление поверхностной итерации у действительной оси. Зависимость от энергии видна даже на скалярной цепи.

### helton2007

[Operator-valued semicircular elements: Solving a quadratic matrix equation with positivity constraints](https://arxiv.org/abs/math/0703510v1) · [Текст](https://arxiv.org/pdf/math/0703510v1)

J. W. Helton, R. Rashidi Far, R. Speicher (2007) · текст · PDF с. 4, теорема 2.1

Строгая полуплоскость и аналитичность дают сходимость специальной карты. Сопряжение G и заполнение не покрыты.

### lee-sanvito2008

[Exploring the limits of the self consistent Born approximation for inelastic electronic transport](https://arxiv.org/abs/0804.3389v1) · [Текст](https://arxiv.org/pdf/0804.3389v1)

W. Lee, S. Sanvito (2008) · текст · PDF с. 7, рис. 6

Зависимость сильносвязанной атомной системы от старта с фононным Хартри. Не отождествлять его с Пуассоном.

### lu-wang2007

[Coupled electron and phonon transport in one-dimensional atomic junctions](https://arxiv.org/abs/0704.0723v1) · [Текст](https://arxiv.org/pdf/0704.0723v1)

J.-T. Lü, J.-S. Wang (2007) · текст · PDF с. 3, (17)–(18), приложение B

Сумма электронного и фононного потоков энергии требует согласованного обмена. При заданной ванне нужна отдельная мощность отвода.

### pokhilko2021

[Iterative subspace algorithms for finite-temperature solution of Dyson equation](https://arxiv.org/abs/2112.08890v1) · [Текст](https://arxiv.org/pdf/2112.08890v1)

P. Pokhilko, C.-N. Yeh, D. Zgid (2021) · текст · PDF с. 6, 15, (17)

При колебаниях числа авторы сравнивают разностную и коммутаторную невязку в равновесии. Последняя слепа к некоторым изменениям заполнения.

### tandetzky2012

[Multiplicity of solutions to GW-type approximations](https://arxiv.org/abs/1205.4274v1) · [Текст](https://arxiv.org/pdf/1205.4274v1)

F. Tandetzky, J. K. Dewhurst, S. Sharma, E. K. U. Gross (2012) · текст · PDF с. 3–4, теоремы 1–2

Установить регулярность нулевого предела до продолжения по взаимодействию. Локальная ветвь не исключает других корней.


## [Заполнения и релаксация](modes.md)

### burgarth-etal2013-mixing

[Ergodic and mixing quantum channels in finite dimensions](https://doi.org/10.1088/1367-2630/15/7/073045) · [Текст](https://arxiv.org/pdf/1210.5625#page=12) · 10.1088/1367-2630/15/7/073045

Daniel Burgarth, Giulio Chiribella, Vittorio Giovannetti, Paolo Perinotti, Kazuya Yuasa (2013) · текст · Следствия 4 и 6, (45)

Единственность стационарного состояния линейного канала и перемешивание требуют разных проверок.

### chatterjee2025-gap

[Spectral gap of nonreversible Markov chains](https://doi.org/10.1214/25-AAP2183) · [Текст](https://arxiv.org/pdf/2310.10876#page=1) · 10.1214/25-AAP2183

Sourav Chatterjee (2025) · текст · Определение 1.1, теорема 1.2

Сингулярное число генератора характеризует стационарную задачу, без гарантии быстрого смешивания.

### fuerst-etal2013-hubbard

[Matrix-valued Boltzmann equation for the nonintegrable Hubbard chain](https://doi.org/10.1103/PhysRevE.88.012108) · [Текст](https://arxiv.org/pdf/1302.2075#page=8) · 10.1103/PhysRevE.88.012108

Martin L. R. Fürst, Christian B. Mendl, Herbert Spohn (2013) · текст · PDF с. 8–9, (53), рис. 7–8

Медленная релаксация после снятия запрета в фермионной модели. Время эволюции не равно номеру итерации.

### jerrum-etal2004-decomposition

[Elementary bounds on Poincaré and log-Sobolev constants for decomposable Markov chains](https://doi.org/10.1214/105051604000000639) · [Текст](https://arxiv.org/pdf/math/0503537#page=3) · 10.1214/105051604000000639

Mark Jerrum, Jung-Bae Son, Prasad Tetali, Eric Vigoda (2004) · текст · Теорема 1

В обратимой цепи различить скорость обмена внутри групп и между группами.

### paulin2015-pseudo-gap

[Concentration inequalities for Markov chains by Marton couplings and spectral methods](https://doi.org/10.1214/EJP.v20-4039) · [Текст](https://arxiv.org/pdf/1212.2015#page=13) · 10.1214/EJP.v20-4039

Daniel Paulin (2015) · текст · (3.2)–(3.3), предложение 3.4

Проверить несколько шагов и сопряжённую меру для необратимой цепи.

### stefanucci-perfetto2024-sepe

[Semiconductor electron-phonon equations: A rung above Boltzmann in the many-body ladder](https://doi.org/10.21468/SciPostPhys.16.3.073) · [Текст](https://arxiv.org/pdf/2311.03980#page=11) · 10.21468/SciPostPhys.16.3.073

Gianluca Stefanucci, Enrico Perfetto (2024) · текст · PDF с. 11, (66)–(67)

Условия компенсации для разных каналов ограничивают допустимые химпотенциалы.


## [Практика разработчиков](developers.md)

### grange-nextnano2022

[Simulation Output and Frequently Asked Questions for nextnano.NEGF](https://nextnano-docu.northeurope.cloudapp.azure.com/dokuwiki/doku.php?id=qcl:simulation_output)

Thomas Grange (2022) · текст · Simulation output 20.09 и FAQ 12.10

Запись отказа на напряжении, нормировка, средний ток и предел относительного критерия около нуля.

### grange2014

[Electron transport in quantum wire superlattices](https://doi.org/10.1103/PhysRevB.89.165310) · [Текст](https://arxiv.org/pdf/1312.5218v2) · 10.1103/PhysRevB.89.165310

Thomas Grange (2014) · текст · §II B (10)–(14), C–E (17)–(49), H–J (60)–(64)

Reduced transverse nanowire modes; PzP with diagonal local-potential approximation; causal broadening, dispersive/anharmonic bath, nontrivial treatment of static disorder, shifted-period G and finite coherence. Verify printed sign discrepancy in (34)–(35) against (17), (18), (36).

### grange2015

[Contrasting influence of charged impurities on transport and gain in terahertz quantum cascade lasers](https://doi.org/10.1103/PhysRevB.92.241306) · [Текст](https://arxiv.org/pdf/1510.08747v1) · 10.1103/PhysRevB.92.241306

Thomas Grange (2015) · текст · (1)–(3), Figs. 1–4

Planar resonant-phonon THz QCL; 3D equivalent-density Debye Yukawa and momentum-dependent impurity SCBA; Poisson absorbs the average, gain and current differ in sensitivity. Core uses another screening ansatz.

### haldas2011-negf-stop

[Modeling of Mid-Infrared Quantum Cascade Laser by Means of Nonequilibrium Green’s Functions](https://doi.org/10.1109/JQE.2011.2130512) · [Текст](https://kpe.w.prz.edu.pl/fcp/HGBUKOQtTKlQhbx08SlkTUgZCUWRuHQwFDBoIVURNWH9UFVZpCFghUHcKVigEQUw/120/public/publikacje_naukowe/haldas_et_al_ieee_jqe_47_2011_878.pdf) · 10.1109/JQE.2011.2130512

Grzegorz Hałdaś, Andrzej Kolek, Igor Tralle (2011) · текст · §§ II–III, с. 879–881, рис. 1–3

Координатный NEGF–Poisson. Пороги DOS, заполнения и невязки потенциала, динамика суммарного заряда, изменение обратной связи для многопериодного mIR примера.

### ismeagol-scba-stop

[I-SMEAGOL: Inelastic SMEAGOL documentation](https://brandimarte.github.io/coding/main/InelasticSmeagol.html)

Pedro Brandimarte, A. R. Rocha (без даты) · текст · Inelastic I–V calculation, Input flags

SCBAconv, SCBAmix, MaxSCBAIterations. Норма матричной редукции не дана. Документировано использование последней самоэнергии на пределе итераций.

### luisier-klimeck2009-scba-stop

[Atomistic full-band simulations of silicon nanowire transistors: Effects of electron-phonon scattering](https://doi.org/10.1103/PhysRevB.80.155430) · [Текст](https://engineering.purdue.edu/gekcogrp/publications/pubs_src/J124_preprint.pdf) · 10.1103/PhysRevB.80.155430

Mathieu Luisier, Gerhard Klimeck (2009) · текст · § II.C, уравнение (16)

Изменения плотности и тока, баланс двух терминалов и независимая послойная проверка в электрон-фононной SCBA для Si-нанопровода.

### nextnano-negf

[The nextnano.NEGF solver](https://www.nextnano.com/docu/nextnano.NEGF/)

nextnano GmbH (без даты) · текст · landing page; tutorial access as described in local evidence

Public list of mechanisms and tutorial claims. Release-specific tested input, kernel/continuity details and SCBA acceptance unknown; this is not software equivalence evidence.

### onder2023-negf-stop

[Dynamical Analysis of Terahertz Quantum Cascade Lasers](https://lucris.lub.lu.se/ws/portalfiles/portal/144389488/Denizhan_Ekin_O_nder_WEBB.pdf#page=42)

Denizhan Ekin Önder (2023) · текст · § 2.2, с. 18 (PDF с. 42), начало гл. 3

Порог изменения самоэнергий 2·10⁻⁴ без определённой здесь нормы. Ограничения однородной модели.

### quatrex2025-gw

[Ab-initio Quantum Transport with the GW Approximation, 42,240 Atoms, and Sustained Exascale Performance](https://doi.org/10.1145/3712285.3771784) · [Текст](https://arxiv.org/html/2508.19138v1) · 10.1145/3712285.3771784

Nicolas Vetsch, Alexander Maeder, Vincent Maillou, Anders Winka, Jiang Cao, Grzegorz Kwasniewski, Leonard Deuschle, Torsten Hoefler, Alexandros Nikolaos Ziogas, Mathieu Luisier (2025) · текст · arXiv v1, §§ 3.1–4, 5.4, 6–7; Table 1

Авторы сообщают о QuaTrEx с пространственной декомпозицией для DFT+NEGF и самосогласованного GW: до 84 480 атомов; для 42 240 атомов — 1,15 Eflop/s FP64, 37 600 GPU и 82% слабого масштабирования. Это показатели авторов, не независимая проверка.


## [Открытый код](open-code.md)

### jiezi-scba-open

[Jiezi NEGF: SCBAopen.py](https://github.com/Jiezi-negf/Jiezi/blob/b954eb20190ec94e1aa6a334de714694772681cd/Jiezi/Physics/SCBAopen.py#L78-L102) · [Текст](https://github.com/Jiezi-negf/Jiezi/blob/98af8a9394f0892af6cb074a9b37db0b0b27a45a/Jiezi/Physics/SCBAopen.py#L78-L104)

Jiezi contributors (без даты) · текст · SCBAopen.py, 98af8a9, строки 78–104. Отдельно b954eb2, phonon.py, 59–82

На лимите существенна версия возвращаемой функции Грина. У более позднего снимка есть маркеры конфликта в phonon.py.

### libnegf-f90elph-deph

[libNEGF f90elph_deph](https://github.com/libnegf/libnegf/blob/2d42957ee902bb65c58b31272dd50e006a712a15/tests/f90elph_deph/hello.F90)

libNEGF contributors (без даты) · текст · Ревизия 2d42957, tests/f90elph_deph/hello.F90, строки 39–120

Авторские пределы баллистического и упруго дефазирующего тока на заданной цепочке и LFS-матрицах.

### vides-poisson-stop

[NanoTCAD ViDES — solve_self_consistent](https://github.com/aravindhk/Vides/blob/65d9ea9764ddf5f6ef40e869bd31387d0e3e378f/NanoTCAD_ViDES.py#L374-L439)

G. Fiori, G. Iannaccone (2020) · текст · Снимок 65d9ea9, NanoTCAD_ViDES.py, строки 374–439

Контролируется потенциал до смешивания. Выход по лимиту требует различимого статуса.


## [Проверка на приборе](devices.md)

### dupont2012

[A phonon scattering assisted injection and extraction based terahertz quantum cascade laser](https://doi.org/10.1063/1.3702571) · [Текст](https://lucris.lub.lu.se/ws/files/2263447/2968920.pdf) · 10.1063/1.3702571

E. Dupont, S. Fathololoumi, Z. R. Wasilewski, G. Aers, S. R. Laframboise, M. Lindskog, S. G. Razavipour, A. Wacker, D. Ban, H. C. Liu (2012) · текст · §§III–V, Figs. 2, 5, 9

V843, исходная измеренная импульсная ВАХ и расчёт NEGF. Фиксировать температуру теплоотвода и решётки раздельно, коррекцию контакта и область скачка напряжения.

### franckie2020

[Bayesian Optimization of Terahertz Quantum Cascade Lasers](https://doi.org/10.1103/PhysRevApplied.13.034025) · [Текст](https://www.research-collection.ethz.ch/server/api/core/bitstreams/43eba26e-80f0-4335-8cd9-ab9b498a50cd/content#page=12) · 10.1103/PhysRevApplied.13.034025

M. Franckié, J. Faist (2020) · текст · PDF с. 12, приложения D–E

При одном ранге требуемое число соседних периодов различалось. Оптимизатор и вычислитель NEGF имеют разную доступность.

### gloor2026

[Short-period InGaAs/AlInAs THz quantum cascade lasers in thin double metal cavities operating up to 188 K](https://doi.org/10.1063/5.0321779) · [Текст](https://arxiv.org/pdf/2602.14576#page=4) · 10.1063/5.0321779

S. Gloor, D. Stark, M. Franckié, U. Senica, M. Beck, G. Scalari, J. Faist (2026) · текст · Описание EV2795, PDF препринта с. 4

Поиск собственным NEGF и дальнейшая проверка nextnano. В статье e–e повышает ток и снижает усиление у другого материала.

### gower2021

[Comparison of THz-QCL Designs Supporting Clean N-Level Systems](https://doi.org/10.3390/photonics8070248) · [Текст](https://www.mdpi.com/2304-6732/8/7/248) · 10.3390/photonics8070248

N. Lander Gower, S. Piperno, A. Albo (2021) · текст · Рис. 4, заключение

Для трёх конструкций на расчётных ВАХ отсутствовало измеренное отрицательное дифференциальное сопротивление.

### lee-wacker2002

[Nonequilibrium Green's function theory for transport and gain properties of quantum cascade structures](https://doi.org/10.1103/PhysRevB.66.245314) · [Текст](https://arxiv.org/pdf/cond-mat/0212059v1) · 10.1103/PhysRevB.66.245314

S.-C. Lee, Andreas Wacker (2002) · текст · §II A–D, (1)–(16), (22)–(29), App. A–C

Planar QCL, Wannier basis from zero-field Bloch minibands, multiple periods and energy offsets, approximate diagonal scattering Σ with typical momentum, Hartree, current decomposition and δΣ optical response. Different momentum and matrix assumptions from Core.

### lee2020-loa

[Quantum Treatment of Inelastic Interactions for the Modeling of Nanowire Field-Effect Transistors](https://doi.org/10.3390/ma13010060) · [Текст](https://www.mdpi.com/1996-1944/13/1/60) · 10.3390/ma13010060

Y. Lee, D. Logoteta, N. Cavassilas, M. Lannoo, M. Luisier, M. Bescond (2020) · текст · § 3, табл. 1

Экстраполяция тока в транзисторе экономит шаги в приведённом случае. Для самосогласованной передачи обеих матриц этого недостаточно.

### razavipour2025

[Wavefunction engineering towards high-performance terahertz quantum cascade lasers](https://doi.org/10.1038/s41598-025-10080-4) · [Текст](https://pmc.ncbi.nlm.nih.gov/articles/PMC12340077/) · 10.1038/s41598-025-10080-4

Seyed Ghasem Razavipour (2025) · текст · Model and design comparison, Figs. 3–6

Compares in-house rate-equation/density-matrix calculation and nextnano.NEGF. Disclosed shared simulation parameters and result trends do not give equivalent closure. References Pan et al. DM.

### takagi2020

[Evaluation of Simulator Incorporating Non-equilibrium Green’s Function and Improvement of Quantum Cascade Lasers Output using the Simulator](https://doi.org/10.5220/0009101100580063) · [Текст](https://www.scitepress.org/Papers/2020/91011/91011.pdf#page=5) · 10.5220/0009101100580063

S. Takagi, H. Tanimura, T. Kakuno, R. Hashimoto, K. Kaneko, S. Saito (2020) · текст · PDF с. 5, § 3.2

Изменение барьеров получило экспериментальную проверку по электролюминесценции. Из этого не следует погрешность ВАХ.

### vukmirovic2008

[Quantum transport in semiconductor quantum dot superlattices: electron-phonon resonances and polaron effects](https://arxiv.org/abs/0708.1134v2) · [Текст](https://arxiv.org/pdf/0708.1134v2)

N. Vukmirović, Z. Ikonić, D. Indjin, P. Harrison (2008) · текст · PDF с. 6, схема итераций

Соседнее поле, среднее двух итераций и подстройка меньшей функции. Отличать фиксированную точку нормированной карты от исходной.

### wacker2007

[Coherence and spatial resolution of transport in quantum cascade lasers](https://doi.org/10.1002/pssc.200776508) · [Текст](https://arxiv.org/pdf/0706.4202v1) · 10.1002/pssc.200776508

Andreas Wacker (2008) · текст · Current density (1)–(7), Fig. 1b, Density-matrix equations (8)–(11)

Resolved coherent local current and average commutator current respond differently to reduced Wannier rank; discusses reduction to DM and hopping.

### winge2016-trends

[Simulating terahertz quantum cascade lasers: Trends from samples from different labs](https://doi.org/10.1063/1.4962646) · [Текст](https://lucris.lub.lu.se/ws/portalfiles/portal/21231993/winge_JAP2016.pdf) · 10.1063/1.4962646

David O. Winge, Martin Franckié, Andreas Wacker (2016) · текст · §§ II, IV–VI, Table I, Figs. 1, 3–6, Appendix A

Сравнение серий ККЛ разных лабораторий при 77 К с фиксированными параметрами рассеяния, с индивидуальными слоями и легированием. Тёмная плотность LiEL2014 при 50 мВ дана на рис. 3. Таблица I разделяет максимумы тёмной ВАХ, ВАХ при генерации и тёмной ВАХ с e–e. В § II описано приближение представительных переданных импульсов.


## [Разбор S27X](../../archive/s27x/sources.md)

### cox-higham1999

[Accuracy and Stability of the Null Space Method for Solving the Equality Constrained Least Squares Problem](https://nhigham.com/wp-content/uploads/2023/08/cohi99.pdf#page=3)

A. J. Cox, N. J. Higham (1999) · текст · С. 34–41, теоремы 2.1 и 3.1–3.4, S27X № 16

Проверить ранг ограничений и пересечение ядер. Устойчивость алгоритма не гарантирует малый дефект каждой правой части.

### eisenstat-walker1994

[Globally Convergent Inexact Newton Methods](https://users.wpi.edu/~walker/Papers/global_inexact_newton,SIOPT_4,1994,393-422.pdf#page=4)

S. C. Eisenstat, H. F. Walker (1994) · текст · С. 396, 400, GIN и теорема 3.4, S27X № 14

Снижение нелинейной нормы и относительный дефект линейной модели требуют согласованной метрики.

### haldas2017

[Numerical simulation of GaAs-based mid-infrared one-phonon resonance quantum cascade laser](https://doi.org/10.1007/s11082-016-0855-9) · [Текст](https://link.springer.com/article/10.1007/s11082-016-0855-9) · 10.1007/s11082-016-0855-9

G. Hałdaś, A. Kolek, D. Pierścińska, P. Gutowski, K. Pierściński, P. Karbownik, M. Bugajski (2017) · текст · § 2, рис. 3, S27X № 7

У контактов отдельное замыкание и упрощённая дефазировка. Разрешение E и k не делает границу периодической.

### jonasson2016-v843

[Partially coherent electron transport in terahertz quantum cascade lasers based on a Markovian master equation for the density matrix](https://arxiv.org/abs/1604.00718v1) · [Текст](https://arxiv.org/pdf/1604.00718v1)

O. Jonasson, F. Karimi, I. Knezevic (2016) · текст · §4, Figs. 2–4 and 8

Собственная ветвь DM50 сопоставляется с перенесёнными из Dupont кривыми эксперимента и NEGF. Населённости и подзонные температуры дают вторую наблюдаемую при согласованном усреднении.

### kubis-vogl2009-periodicity

[How periodic are terahertz quantum cascade lasers?](https://doi.org/10.1088/1742-6596/193/1/012063) · [Текст](https://mediatum.ub.tum.de/doc/1653500/document.pdf) · 10.1088/1742-6596/193/1/012063

Tillmann Kubis, Peter Vogl (2009) · текст · §§ 2–4; Figs. 1–3, pp. 1–4

Открытая стационарная NEGF-модель резонансно-фононного GaAs/AlGaAs THz-QCL: один или два активных периода между полу-бесконечными равновесными контактами из периодов без поля, без навязанного полево-периодического условия. При 40 K и 52 мВ/период авторы описывают неполную релаксацию носителей, различие распределений соседних периодов и падение усиления примерно на 65% во втором периоде; предполагают повторение через два периода, а при других напряжениях — возможную несоизмеримость. При этом совпадение одно- и двухпериодной ВАХ до порога не гарантирует совпадения распределений и усиления. Предложены дополнительные слои, обеспечивающие почти полную термализацию при пороговом напряжении около 72 мВ/период. Это результаты конкретной конечной открытой модели, а не доказательство существования или единственности решения бесконечной цепочки; статический GW0 в рассмотренном случае не восстановил достаточную термализацию.

### lee2006-local-current

[Quantum-mechanical wavepacket transport in quantum cascade laser structures](https://doi.org/10.1103/PhysRevB.73.245320) · [Текст](https://arxiv.org/pdf/cond-mat/0507410v3) · 10.1103/PhysRevB.73.245320

S.-C. Lee, F. Banit, M. Woerner, A. Wacker (2006) · текст · Eq. (3), note 27, Fig. 3

Авторы связывают остаточную пространственную неоднородность энергетически интегрированного тока с конечным базисом. Для восьми состояний Ванье на период сообщают вариацию менее 10% в своей структуре.

### lemus2020

[Mode-space-compatible inelastic scattering in atomistic nonequilibrium Green’s function implementations](https://doi.org/10.1007/s10825-020-01549-8) · [Текст](https://arxiv.org/pdf/2003.09536v2) · 10.1007/s10825-020-01549-8

Daniel A. Lemus, James Charles, Tillmann Kubis (2020) · текст · §§2.1–2.6, (8)–(11), §3.5

Atomistic silicon nanowire density and optical/acoustic deformation potential mode form factors, optional omissions and numerical KK. Real-valued modes in tensor formulas. Check finite-window extension and complex gauge in Core independently.

### mohamed2024

[Orthonormal and periodic levels for Quantum Cascade Laser simulation](https://doi.org/10.1063/5.0228751) · [Текст](https://arxiv.org/html/2407.09358v2) · 10.1063/5.0228751

Zakaria Mohamed, D. Ekin Önder, Andreas Wacker (2024) · текст · arXiv v2 §§II.2–II.3, III.1–III.3, IV

Построение ортонормированных периодических Wannier, Wannier–Stark и EZ состояний, ресурс resource_QCL. Ортонормированность и периодичность не доказывают сходимость наблюдаемых при усечении базиса.

### paulsson2005

[Modeling inelastic phonon scattering in atomic- and molecular-wire junctions](https://arxiv.org/abs/cond-mat/0505473v3) · [Текст](https://arxiv.org/pdf/cond-mat/0505473v3)

M. Paulsson, T. Frederiksen, M. Brandbyge (2005) · текст · PDF с. 1, (1)–(2), S27X № 10–11

При проверке знака главного значения нужна последующая поправка авторов. Использовать вместе с Frederiksen, примечание 131.

### soleimanikahnoj2020

[Numerically efficient density-matrix technique for modeling electronic transport in midinfrared quantum cascade lasers](https://arxiv.org/abs/1710.08870v2) · [Текст](https://arxiv.org/pdf/1710.08870v2)

S. Soleimanikahnoj, O. Jonasson, F. Karimi, I. Knezevic (2020) · текст · § III A и приложение E.1, S27X № 9

Упрощение энергии LA связывает масштаб обмена с выбором шага. Критерии матрицы плотности нельзя переносить на SCBA.

### winge2016

[Simple electron-electron scattering in non-equilibrium Green's function simulations](https://doi.org/10.1088/1742-6596/696/1/012013) · [Текст](https://shura.shu.ac.uk/12549/1/Pereira%20simple%20electron-electron%20scattering.pdf) · 10.1088/1742-6596/696/1/012013

David O. Winge, Martin Franckié, Claudio Verdozzi, Andreas Wacker, Mauro F. Pereira (2016) · текст · §2.1–2.4, (1)–(20)

GW-like SPPA for a QCL with a single effective screening band, Bose factors, typical momentum transfer and static exchange. The implementation omits the PV part of (16). Test the Core dynamic KK case separately; neither source establishes fully conserving GW.

### zeng2013

[Low Rank Approximation Method for Efficient Green's Function Calculation of Dissipative Quantum Transport](https://doi.org/10.1063/1.4809638) · [Текст](https://arxiv.org/pdf/1304.0316) · 10.1063/1.4809638

L. Zeng, Y. He, M. Povolotskyi, X. Y. Liu, G. Klimeck, T. Kubis (2013) · метаданные · Core optimization bibliography; identifiers, Lemus cited LRA

Device-state-space reduction, distinct from SVD of an already projected scattering contraction. Obtain passage on spatially reconstructed currents before direct comparison.


## Другие материалы прежнего каталога

### baym-kadanoff1961

[Conservation Laws and Correlation Functions](https://doi.org/10.1103/PhysRev.124.287) · 10.1103/PhysRev.124.287

Gordon Baym, Leo P. Kadanoff (1961) · аннотация · Аннотация издателя, симметрия функционала G₂ и законы сохранения

Формулирует условия сохраняющего приближения. В QCL-тестах отдельно проверяются конечные сетки, проекторы и остатки.

### baym1962

[Self-Consistent Approximations in Many-Body Systems](https://doi.org/10.1103/PhysRev.127.1391) · 10.1103/PhysRev.127.1391

Gordon Baym (1962) · аннотация · abstract

Консервативность требует совместимого происхождения и самосогласования self-energy. Абстракт не сертификат сохранения при проекции, сдвиге, нормировке или на сетке; сверить функциональное доказательство.

### bdd1966

[Space-Charge Effects on Electron Tunneling](https://doi.org/10.1103/PhysRev.152.683) · 10.1103/PhysRev.152.683

David J. BenDaniel, Charles B. Duke (1966) · аннотация · abstract

Исторический effective-mass источник для слоёв. Для условий сопряжения в QCL пользоваться проверенными (A3)–(A4) Lee–Wacker; исходное interface matching в BDD ещё сверить.

### berrada2020-ness

[Nano-electronic Simulation Software (NESS): a flexible nano-device simulation platform](https://doi.org/10.1007/s10825-020-01519-0) · [Текст](https://link.springer.com/article/10.1007/s10825-020-01519-0) · 10.1007/s10825-020-01519-0

Salim Berrada, Hamilton Carrillo-Nunez, Jaehyun Lee, Cristina Medina-Bailon, Tapas Dutta, Oves Badami, Fikru Adamu-Lema, Vasanthan Thirunavukkarasu, Vihar Georgiev, Asen Asenov (2020) · текст · §§ 5.2.3–5.2.5, Eqs. (25), (34)–(40), Fig. 6

Транзисторный NEGF с открытыми контактами, связанными поперечными модами и акустическими и оптическими фононами. Сравнение баллистического и диссипативного транспорта позволяет отделить работу операторов. Потенциал взаимодействия зависит от материала.

### bosco2019

[Thermoelectrically cooled THz quantum cascade laser operating up to 210 K](https://doi.org/10.1063/1.5110305) · [Текст](https://arxiv.org/pdf/1911.06582v1) · 10.1063/1.5110305

Lorenzo Bosco, Martin Franckié, Giacomo Scalari, Mattias Beck, Andreas Wacker, Jérôme Faist (2019) · текст · Fig. 3a–b and text around peak bias

Geometry and doping are published. Digitized solid NEGF J-V is calculated; dashed measurement is device-terminal. For use and recalibration see reference-2019/source.yaml and audit-preparation/candidate-contradictions.md.

### dhar2014-v843-domains

[Direct Nanoscale Imaging of Evolving Electric Field Domains in Quantum Structures](https://doi.org/10.1038/srep07183) · [Текст](https://www.nature.com/articles/srep07183) · 10.1038/srep07183

Rudra Sankar Dhar, Seyed Ghasem Razavipour, Emmanuel Dupont, Chao Xu, Sylvain Laframboise, Zbig Wasilewski, Qing Hu, Dayan Ban (2014) · текст · Рис. 1d, 2–4 и Methods

Сканирующая вольтметрия V843 под током при 77 K. Авторы восстанавливают число электронов в переходном модуле из скачка поля и номинальной дозы.

### fathololoumi2012

[Terahertz quantum cascade lasers operating up to ∼200 K with optimized oscillator strength and improved injection tunneling](https://doi.org/10.1364/OE.20.003866) · [Текст](https://thz.mit.edu/documents/www.opticsinfobase.org_view_article.pdf) · 10.1364/OE.20.003866

S. Fathololoumi, E. Dupont, C. W. I. Chan, Z. R. Wasilewski, S. R. Laframboise, D. Ban, A. Mátyás, C. Jirauschek, Q. Hu, H. C. Liu (2012) · текст · Fig. 1–2, design near 12.2 kV/cm, text on isolated wells

Переход и связи изолированных ям привязывают геометрию и параметризацию. Гибридизованная сила осциллятора имеет другое определение. Эти величины сами по себе не устанавливают тёмный стационарный ток при 54 мВ.

### grange-ifr2020

[Atomic-Scale Insights into Semiconductor Heterostructures: From Experimental Three-Dimensional Analysis of the Interface to a Generalized Theory of Interfacial Roughness Scattering](https://doi.org/10.1103/PhysRevApplied.13.044062) · 10.1103/PhysRevApplied.13.044062

T. Grange, S. Mukherjee, G. Capellini, M. Montanari, L. Persichetti, L. Di Gaspare, S. Birner, A. Attiaoui, O. Moutanabbir, M. Virgilio, M. De Seta (2020) · аннотация · APS abstract with references and supplemental access restrictions

Distinguishes axial correlation within diffuse interfaces from the covariance of independent sharp interfaces. Next step: full correlator and interface model; experiment Ge/SiGe does not fix GaAs IFR parameters.

### greck2015

[Efficient method for the calculation of dissipative quantum transport in quantum cascade lasers](https://doi.org/10.1364/OE.23.006587) · 10.1364/OE.23.006587

Peter Greck, Stefan Birner, Bernhard Huber, Peter Vogl (2015) · аннотация · author abstract, PubMed 25836876

Multi-scattering Büttiker probes replace lesser self-energies by quasi-equilibrium expressions. Numerical conservation and full SCBA residuals pertain to different equations.

### haldas2019

[Implementation of non-uniform mesh in non-equilibrium Green’s function simulations of quantum cascade lasers](https://doi.org/10.1007/s10825-019-01386-4) · [Текст](https://link.springer.com/article/10.1007/s10825-019-01386-4) · 10.1007/s10825-019-01386-4

Grzegorz Hałdaś (2019) · текст · §§2–4, (3)–(9), Tables 1–2 and Figs. 3–4

Неравномерна пространственная сетка z; в §4 сетки E и кинетической энергии в плоскости равномерные с шагом 1 meV. Метрика координат влияет на ток и scattering weights. Данный пример не устанавливает сходимость для других сеток или QCL.

### iotti-rossi2013-hot-phonons

[Coupled carrier–phonon nonequilibrium dynamics in terahertz quantum cascade lasers: a Monte Carlo analysis](https://doi.org/10.1088/1367-2630/15/7/075027) · [Текст](https://iopscience.iop.org/article/10.1088/1367-2630/15/7/075027/pdf) · 10.1088/1367-2630/15/7/075027

Rita C. Iotti, Fausto Rossi (2013) · аннотация · Аннотация и раздел 2, постановка связанной кинетики электронов и фононов

Контроль физической предпосылки равновесной фононной ванны на примере ТГц ККЛ. Результат Monte Carlo не переносится численно на текущие карты NEGF.

### jirauschek-kubis2014

[Modeling techniques for quantum cascade lasers](https://doi.org/10.1063/1.4863665) · [Текст](https://arxiv.org/pdf/1412.3563v1) · 10.1063/1.4863665

Christian Jirauschek, Tillmann Kubis (2014) · текст · §III; §VI A–E, esp. (189)–(205)

Method review and explicit numerical examples. Notes on units, interaction models, electrostatics, and truncations; split background synthesis from cited original results.

### keldysh1965

[Diagram Technique for Nonequilibrium Processes](https://www.jetp.ras.ru/cgi-bin/e/index/e/20/4/p1018?a=list) · [Текст](https://jetp.ras.ru/cgi-bin/dn/e_020_04_1018.pdf)

L. V. Keldysh (1965) · метаданные · journal record

Контурная диаграмматика; использовать просмотренные Grange (17)–(19), (32)–(36) для стационарных конвенций. Сверить original contour definitions.

### kloss2021-tkwant

[Tkwant: a software package for time-dependent quantum transport](https://doi.org/10.1088/1367-2630/abddf7) · [Текст](https://pure.tudelft.nl/ws/portalfiles/portal/88579403/Kloss_2021_New_J._Phys._23_023025.pdf) · 10.1088/1367-2630/abddf7

Thomas Kloss, Joseph Weston, Benoit Gaury, Benoit Rossignol, Christoph Groth, Xavier Waintal (2021) · текст · adaptive integration discussion, Fig. 7 and data flow; numerical time integration

Временной когерентный транспорт и адаптивная квадратура по модам: новые точки нужно эволюционировать с начала времени. Явный State и наблюдаемая полезны архитектурно; метод не является SCBA QCL.

### kubis-vogl2011

[Assessment of approximations in nonequilibrium Green’s function theory](https://doi.org/10.1103/PhysRevB.83.195304) · [Текст](https://link.aps.org/accepted/10.1103/PhysRevB.83.195304) · 10.1103/PhysRevB.83.195304

Tillmann Kubis, Peter Vogl (2011) · текст · accepted manuscript §II A–B, (2), (5)–(6); §III B–C, (16)–(24)

Open device leads with scattering and Fermi distribution; local conservation and nonlocal interface caveat. Retarded inelastic dependence on lesser matters for Pauli blocking. CHORUS review copy explicitly prohibits redistribution.

### kubis2009

[Theory of nonequilibrium quantum transport and energy dissipation in terahertz quantum cascade lasers](https://doi.org/10.1103/PhysRevB.79.195323) · [Текст](https://www.researchgate.net/publication/232417189_Theory_of_nonequilibrium_quantum_transport_and_energy_dissipation_in_terahertz_quantum_cascade_lasers) · 10.1103/PhysRevB.79.195323

T. Kubis, C. Yeh, P. Vogl, A. Benz, G. Fasching, C. Deutsch (2009) · текст · §II.E, p. 195323-5: numerical details; §III.A, Fig. 3

Real-space basis Δz=0.9 nm с поправкой высот барьеров; трапециевидное интегрирование и две независимые самoadaptive сетки E и k. E-узлы перераспределяются по максимумам пространственно интегрированной плотности при фиксированном количестве (типично 130); k — по спектральной функции при E_max. Это не оценка погрешности произвольной наблюдаемой и не гарант сходимости для другой задачи.

### lake1997

[Single and multiband modeling of quantum electron transport through layered semiconductor devices](https://doi.org/10.1063/1.365394) · 10.1063/1.365394

Roger Lake, Gerhard Klimeck, R. Chris Bowen, Dejan Jovanovic (1997) · метаданные · Core optimization bibliography; publisher identifier

Послойный RGF в слоистых полупроводниках. Проверить длину области связности, требуемые блоки G и условия lead до переноса.

### lander-gower2026

[Spectral Overlap Limits Optical Gain in Quantum Heterostructure Photonic Devices](https://doi.org/10.1002/nap2.70230) · [Текст](https://onlinelibrary.wiley.com/doi/full/10.1002/nap2.70230) · 10.1002/nap2.70230

Nathalie Lander Gower, Muna Abedelrahman, Shiran Levy, Mohammed Salih, Maor Engel, Sumona Kumar, Sadhvikas J. Addamane, A. Giles Davies, Edmund H. Linfield, Asaf Albo (2026) · текст · Main text, ratio Gamma_avg / Delta, figures and Supporting Information S1 listing

Doping series with self-consistent NEGF and experimental device evidence. Spectral overlap analysis compares optical gain, not the native spectral norm closure; consult supplemental S1 for model details.

### levy2024

[Analyzing the effect of doping concentration in split-well resonant-phonon terahertz quantum cascade lasers](https://doi.org/10.1364/OE.515419) · [Текст](https://www.osti.gov/servlets/purl/2326298) · 10.1364/OE.515419

Shiran Levy, Nathalie Lander Gower, Silvia Piperno, Sadhvikas J. Addamane, John L. Reno, Asaf Albo (2024) · текст · SAND2024-03392, introduction and comparative scattering analysis

SWRP doping series separates simulated contributions and highlights broadening in the e–e channel. Different doping and laser design; full operator equivalence still requires actual implementation details.

### levy2025

[Self-consistent analysis of quantum transport in a split-well resonant-phonon terahertz quantum cascade laser](https://doi.org/10.1364/OE.559242) · 10.1364/OE.559242

Shiran Levy, Nathalie Lander Gower, Silvia Piperno, Asaf Albo (2025) · аннотация · author abstract and publisher issue index, supplement listed

Simulation application diagnoses backfilling and IFR in a split-well design. Need full methods and supplement for closure and input equivalence; no raw numerical validation claim.

### levy2026

[m-plane GaN split-well direct-phonon terahertz quantum cascade laser](https://doi.org/10.1038/s41598-026-56109-0) · [Текст](https://www.nature.com/articles/s41598-026-56109-0_reference.pdf) · 10.1038/s41598-026-56109-0

Shiran Levy, Nathalie Lander Gower, Maor Engel, Gad Bahir, Asaf Albo (2026) · текст · Accepted article, method paragraphs before Results; Figs. 1–4

GaN/AlGaN model lists collision channels and excited-state inclusion. Selected methodological statements are available without actual tensor, SCBA stop criteria and current trace. Device results do not transfer to GaAs Fath.

### li2014-hybrid

[Terahertz quantum cascade lasers with >1 W output powers](https://doi.org/10.1049/el.2013.4035) · [Текст](https://eprints.whiterose.ac.uk/77807/1/EL.2013.4035.pdf) · 10.1049/el.2013.4035

Lianhe Li, Li Chen, Jingxuan Zhu, J. Freeman, P. Dean, A. Valavanis, A. G. Davies, E. H. Linfield (2014) · текст · abstract; Experimental details; Results; Conclusion; Figs. 1–3

Эксперимент Leeds, структура bound-to-continuum с одноколодезным инжектором. Указаны слои и легирование активной области, импульсные оптические характеристики при 10 и 77 К. Идентификатор LiEL2014 в сравнении Winge относится к этому прибору.

### lloyd-hughes2009-density

[Spectroscopic determination of the doping and mobility of terahertz quantum cascade structures](https://doi.org/10.1063/1.3247973) · [Текст](https://warwick.ac.uk/fac/sci/physics/research/condensedmatt/ultrafastphotonics/publications/lloyd-hughes2009_1803.pdf) · 10.1063/1.3247973

J. Lloyd-Hughes, Y. L. Delley, G. Scalari, M. Fischer, V. Liverini, M. Beck, J. Faist (2009) · текст · С. 093104-3, рис. 3 и текст к нему

В отдельной GaAs-структуре сравниваются THz-TDS и C–V. Данные не являются измерением под током V843.

### lopez-sancho1985

[Highly convergent schemes for the calculation of bulk and surface Green functions](https://doi.org/10.1088/0305-4608/15/4/009) · [Текст](https://iopscience.iop.org/article/10.1088/0305-4608/15/4/009/pdf) · 10.1088/0305-4608/15/4/009

M. P. López Sancho, J. M. López Sancho, J. Rubio (1985) · текст · §2, с. 852–854, (3), (9)–(17), §3.1, с. 855, (18)–(21).

Рекурсия (11) удваивает шаг между оставленными слоями при постоянных исходных внутрислойном и межслойном блоках. Формулы (14)–(17) различают две поверхности и внутренний слой. Это независимый эталон для однородного полубесконечного контакта. При конечном поле и сдвиге аргументов самоэнергии между периодами постановку нужно проверять отдельно.

### marzari-vanderbilt1997

[Maximally localized generalized Wannier functions for composite energy bands](https://doi.org/10.1103/PhysRevB.56.12847) · [Текст](https://arxiv.org/pdf/cond-mat/9707145v1) · 10.1103/PhysRevB.56.12847

Nicola Marzari, David Vanderbilt (1997) · текст · §II A–C, (1)–(5), (10)–(12), (21)–(22)

Bloch functions of fixed bands → unitary gauge and localization spread. Проекция положения в 1D, gauge covariance до клиппинга; критерий rank в QCL требует независимого эталона.

### matyas2009-emc-negf

[Carrier transport in THz quantum cascade lasers: Are Green’s functions necessary?](https://doi.org/10.1088/1742-6596/193/1/012026) · [Текст](https://bia.unibz.it/view/pdfCoverPage?download=true&filePid=13235279410001241&instCode=39UBZ_INST) · 10.1088/1742-6596/193/1/012026

Alpár Mátyás, Tillmann Kubis, Paolo Lugli, Christian Jirauschek (2009) · текст · §§ 1–3; Figs. 1–4

Прямое сравнение стационарного транспорта и оптического усиления EMC и NEGF для конкретного THz QCL с резонансно-фононным опустошением. Авторы находят качественное и количественное согласие в некогерентном режиме около и выше порога; значительно ниже порога преобладает когерентное многобарьерное туннелирование, и EMC даёт очень малый ток. Обобщать согласие на все структуры и режимы нельзя. Упругие механизмы и взаимодействие в приближении Хартри учитывались обоими методами; неупругое электрон-электронное рассеяние дополнительно включено в EMC.

### milnikov2012

[Equivalent transport models in atomistic quantum wires](https://doi.org/10.1103/PhysRevB.85.035317) · [Текст](https://journals.aps.org/prb/pdf/10.1103/PhysRevB.85.035317) · 10.1103/PhysRevB.85.035317

Gennady Mil’nikov, Nobuya Mori, Yoshinari Kamakura (2012) · текст · С. 035317-2–5, §§II–III, ур. (3)–(10), (11)–(20), рис. 2–3; §IV A, рис. 5, 9–10; §IV B, рис. 13.

Даже точное воспроизведение отобранных состояний Блоха при ортонормированных столбцах проекции допускает лишние ветви между опорными точками. Авторы расширяют подпространство, минимизируя число лишних уровней в энергетическом окне, проверяют дисперсию и ток на лестнице размеров модели. Величины рангов и ошибки тока относятся к кремниевым нанопроволокам с контактами. Для V843 переносима проверка числа ветвей относительно исходного оператора на своей геометрии.

### nasa-glenn-vv

[Verification and Validation in Computational Fluid Dynamics](https://www.grc.nasa.gov/www/wind/valid/tutorial/spatconv.html)

NASA Glenn Research Center, NPARC Alliance (без даты) · текст · Iterative convergence, spatial convergence, validation assessment

Раздельная оценка итерационной и дискретизационной погрешностей, условие асимптотического сгущения сеток и валидация по внешней наблюдаемой.

### nasem2019-reproducibility

[Reproducibility and Replicability in Science](https://www.nationalacademies.org/read/25303) · 10.17226/25303

National Academies of Sciences, Engineering, and Medicine (2019) · текст · Главы 3–4

Различение вычислительной воспроизводимости при исходных артефактах и репликации на независимо полученных данных.

### pan2017

[Density matrix modeling of quantum cascade lasers without an artificially localized basis: A generalized scattering approach](https://doi.org/10.1103/PhysRevB.96.085308) · [Текст](https://arxiv.org/pdf/1705.03072v1) · 10.1103/PhysRevB.96.085308

Andrew Pan, Benjamin A. Burnett, Chi On Chui, Benjamin S. Williams (2017) · аннотация · APS/arXiv abstracts

Energy eigenbasis with generalized scattering and coherences; alternative DM, not a reference for identical SCBA residuals. Read full DM derivation, cutoff and energy-map assumptions for future benchmark.

### prisma-s2021

[PRISMA-S: an extension to the PRISMA Statement for Reporting Literature Searches in Systematic Reviews](https://link.springer.com/article/10.1186/s13643-020-01542-z) · 10.1186/s13643-020-01542-z

Melissa L. Rethlefsen, Shona Kirtley, Siw Waffenschmidt, et al. (2021) · текст · Checklist for reporting literature searches

Регистрация поисковых запросов, источников, даты, отбора и дедупликации.

### prisma2020

[The PRISMA 2020 statement: an updated guideline for reporting systematic reviews](https://www.bmj.com/content/372/bmj.n71) · 10.1136/bmj.n71

Matthew J. Page, Joanne E. McKenzie, Patrick M. Bossuyt, et al. (2021) · текст · Checklist 5–9, 13–14, 23–24

Правила прозрачного отбора, синтеза, пропусков и ограничений заимствуются для целевого обзора численных исследований.

### qtcad-fdsoi-negf

[NEGF–Poisson simulations of an FD-SOI field-effect transistor with a quantum dot](https://docs.nanoacademic.com/qtcad/tutorials/transport/fdsoi_negf/)

Nanoacademic Technologies (без даты) · текст · §§ 4.6–4.7, Fig. 4.7.3

В конкретном FET-примере интегрирование по энергии адаптивно при вычислении плотности и спектрального пика. Указаны условия выбора одного или четырёх процессов и отдельная сетка вывода спектра. Формализм тока Landauer–Büttiker с контактами.

### qtcad-negf-poisson-stop

[QTCAD 2.2.6: the nonequilibrium Green’s function formalism](https://docs.nanoacademic.com/qtcad/theory_spin_fem/negf/)

Nanoacademic Technologies (без даты) · текст · Уравнение (11.6) и qtcad.transport.negf_poisson.SolverParams

Infinity-норма абсолютного изменения потенциала в баллистическом NEGF–Poisson, отдельная точность адаптивного энергетического интегрирования.

### quatrex2024-gw

[Towards Exascale Simulations of Nanoelectronic Devices in the GW Approximation](https://doi.org/10.1109/SC41406.2024.00069) · 10.1109/SC41406.2024.00069

Leonard Deuschle, Alexander Maeder, Vincent Maillou, Nicolas Vetsch, Anders Winka, Jiang Cao, Alexandros Nikolaos Ziogas, Mathieu Luisier (2024) · аннотация · SC24 Technical Papers Archive, abstract

Авторы сообщают о DFT+NEGF с самосогласованным GW для кремниевых нанопроволочных транзисторов: до 10 560 атомов; 69,3 Pflop/s FP64 на 1800 узлах LUMI и эффективность слабого/сильного масштабирования 74%/60%.

### salari-knupp2000

[Code Verification by the Method of Manufactured Solutions](https://www.sandia.gov/research/publications/details/code-verification-by-the-method-of-manufactured-solutions-2000-06-01/) · [Текст](https://digital.library.unt.edu/ark:/67531/metadc702130/) · 10.2172/759450

Kambiz Salari, Patrick K. Knupp (2000) · аннотация · Аннотация, примеры контролируемых ошибок реализации

Мотивирует фикстуры с заранее известным результатом и контролируемые ошибки. Наш тест разбиения через Шур устроен как проверка простого точного решения.

### svizhenko2002

[Two-dimensional quantum mechanical modeling of nanotransistors](https://doi.org/10.1063/1.1432117) · [Текст](https://arxiv.org/pdf/cond-mat/0111290) · 10.1063/1.1432117

A. Svizhenko, M. P. Anantram, T. R. Govindan, B. Biegel, R. Venugopal (2002) · метаданные · Core optimization bibliography; identifiers

Recursive device NEGF–Poisson; открыть формулы границ и плотности прежде, чем сопоставлять периодическую задачу.

### wacker2013

[Nonequilibrium Green's Function Model for Simulation of Quantum Cascade Laser Devices Under Operating Conditions](https://doi.org/10.1109/JSTQE.2013.2239613) · [Текст](https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber=6415241) · 10.1109/JSTQE.2013.2239613

Andreas Wacker, Martin Lindskog, David O. Winge (2013) · текст · С. 2–4 PDF, §II, ур. (5)–(7), (15)–(20), §II C–D; §IV A–B, ур. (21)–(22), рис. 2–5; приложения A–B, ур. (23)–(31).

Матричный ток зависит от полноты базиса по координате. При трансляции обоих индексов самоэнергии на период в кулоновской калибровке её энергетический аргумент сдвигается на eFd. Авторы решают SCBA и периодический Пуассон, используют угловое усреднение и приближение типичных кинетических энергий для матричных элементов. DC-ток и материальное усиление извлекают из разных гармоник тока. Для переноса на QCL нужны паспорт прибора, оптические условия и отдельная проверка усечения.

### wang2022

[Nonrelevant quantum levels effecting on the current in 2-well terahertz quantum cascade lasers](https://doi.org/10.1038/s41598-022-22396-6) · [Текст](https://pmc.ncbi.nlm.nih.gov/articles/PMC9576769/) · 10.1038/s41598-022-22396-6

Li Wang, Tsung-Tse Lin, Ke Wang, Hideki Hirayama (2022) · текст · Method, Figs. 2–4 and Conclusion

Two 2-well THz designs; axial energy cutoff admits different higher lying states across periods. Cylindrical NEGF/SCBA and Hartree. Current/leakage sensitivity motivates rank ladder, but paper does not fix equivalent pole sum or Core clipping.

### wang2025-riken-convex

[Terahertz quantum cascade lasers employing convex phonon well](https://doi.org/10.1364/OE.553935) · [Текст](https://opg.optica.org/oe/fulltext.cfm?uri=oe-33-7-15292) · 10.1364/OE.553935

L. Wang, T. T. Lin, K. Wang, H. Hirayama (2025) · текст · Табл. 1, рис. 1 и 2a–c

Геометрии Design-C/R, расчётный спектральный ток и ВАХ. На рис. 2b/c представлены измерения Design-C.
