"""Command line access to immutable scientific result snapshots."""
from __future__ import annotations

from .arguments import AuditParser
import json
from pathlib import Path

from qcl_negf_contracts.messages import ContractError
from .export import export_snapshot, preview


def main() -> None:
    parser = AuditParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("preview", "export"):
        command = commands.add_parser(name)
        command.add_argument("results", type=Path)
        if name == "export":
            command.add_argument("destination", type=Path)
        command.add_argument("--profile", choices=("science", "full-state"), default="science")
        command.add_argument("--status", choices=("running", "completed", "completed_with_warnings",
                            "failed", "cancelled", "paused"), default="running")
    render = commands.add_parser("render", help="render an immutable point artifact generation")
    render.add_argument("artifacts", type=Path, help="artifact directory containing current.json")
    render.add_argument("destination", type=Path)
    profile = commands.add_parser("current-profile", help="reconstruct the signed current from a committed full state")
    profile.add_argument("artifacts", type=Path)
    verify = commands.add_parser("verify-series", help="check terminal Runner results against their plan and native states")
    verify.add_argument("results", type=Path, nargs="+")
    verify.add_argument("--figures", type=Path, help="render the verified current series with explicit gaps")
    equilibrium = commands.add_parser("verify-equilibrium", help="verify a Runner equilibrium report and saved matrix step")
    equilibrium.add_argument("card", type=Path)
    equilibrium.add_argument("results", type=Path)
    equilibrium.add_argument("--restart", type=Path, metavar="ORIGINAL",
                             help="compare a BDD field restart with its original checkpoint directory")
    equilibrium.add_argument("--free", type=Path, help="каталог промежуточных матриц свободных шагов БДД")
    modular = commands.add_parser("verify-modular", help="сверить модульную точку по карточке и матрицам")
    modular.add_argument("card", type=Path, metavar="CARD")
    modular.add_argument("result", type=Path, metavar="RESULT")
    modular.add_argument("--restart", type=Path, metavar="PREVIOUS", help="каталог предыдущей модульной точки")
    modular.add_argument("--green", action="store_true", help="обратить выборочные срезы G, L, P и швов БДД")
    modular.add_argument("--offset", action="store_true", help="сверить обе сдвинутые сетки диагональной БДД")
    plan = commands.add_parser("verify-bdd-plan", help="сверить сетки и правила БДД до запуска")
    plan.add_argument("card", type=Path)
    plan.add_argument("check", type=Path)
    measurement = commands.add_parser("verify-bdd-measurement", help="проверить повторное измерение БДД")
    for arg in ("card", "source", "measurement"):
        measurement.add_argument(arg, type=Path, metavar=arg.upper())
    measurement.add_argument("--cell-restart", type=Path, help="родитель шага с постоянной Γ на ячейках")
    causal = commands.add_parser("verify-bdd-causal", help="проверить шаг БДД в нуле или поле либо план TOML")
    for arg in ("card", "source", "step"):
        causal.add_argument(arg, type=Path, metavar=arg.upper())
    causal.add_argument("--restart", type=Path, metavar="PREVIOUS", help="каталог предыдущего шага БДД")
    observable = commands.add_parser("verify-bdd-observable", help="сверить заряд и массу БДД на трёх сетках в нуле")
    for arg in ("card", "source", "step", "observable"):
        observable.add_argument(arg, type=Path, metavar=arg.upper())
    observable.add_argument("--restart", type=Path, metavar="PREVIOUS", required=True)
    probe = commands.add_parser("verify-bdd-field-probe", help="разделить отклики пары и потенциала на двух шагах БДД")
    for arg, label in (("card", "CARD"), ("source", "SOURCE"), ("zero", "Z"), ("first", "A"),
                       ("repeat", "R"), ("pair", "B"), ("second", "C"), ("potential", "D")):
        probe.add_argument(arg, type=Path, metavar=label)
    probe.add_argument("--restart", type=Path, metavar="PREVIOUS", required=True, help="родитель нулевого шага Z")
    probe.add_argument("--baseline", type=Path, metavar="ZERO_NEXT", help="свободный нулевой шаг из выхода Z")
    zero = commands.add_parser("verify-bdd-causal-zero", help="проверить нуль БДД от нижней линии до повтора")
    zero.add_argument("card", type=Path, metavar="CARD")
    zero.add_argument("results", type=Path, metavar="OUTPUT")
    comparison = commands.add_parser("compare-field-trajectories",
                                     help="compare two verified field trajectories against a direct reference")
    for arg in ("direct_card", "direct_result", "trial_card", "trial_result"):
        comparison.add_argument(arg, type=Path, metavar=arg.upper())
    sensitivity = commands.add_parser("compare-bdd", help="check BDD controls against one verify-equilibrium JSON report")
    sensitivity.add_argument("reference", type=Path)
    sensitivity.add_argument("trial", type=Path, nargs="+")
    assessment = commands.add_parser("assess-bdd", help="verify a primary BDD result, its restart and controls")
    assessment.add_argument("card", type=Path, metavar="CARD.toml")
    assessment.add_argument("original", type=Path, metavar="ORIGINAL")
    assessment.add_argument("--restart", type=Path, metavar="OUT",
                            help="result of restarting ORIGINAL (the replay directory)")
    assessment.add_argument("--free", type=Path, help="каталог промежуточных матриц исходной точки")
    assessment.add_argument("--restart-free", type=Path, help="каталог промежуточных матриц повтора")
    assessment.add_argument("--control", type=Path, action="append", nargs=2, default=[],
                            metavar=("OTHER.toml", "OTHER_OUT"), help="additional control, may be repeated")
    assessment.add_argument("--control-free", type=Path, action="append", nargs=3, dest="control",
                            metavar=("OTHER.toml", "OTHER_OUT", "FREE"),
                            help="контроль с матрицами каждого свободного шага, можно повторять")
    review = commands.add_parser("review-bdd", help="сводка диагностики БДД по архиву и карточкам",
                                 description="Возможны отказ или неопределённость. Текущий формат БДД "
                                             "не подтверждает физический допуск точки.")
    review.add_argument("reports", type=Path, nargs="+", metavar="REPORT",
                        help="отчёт JSON, пакет матриц, дополнительные измерения или связанная summary.toml")
    charge = commands.add_parser("audit-bdd-charge", help="сверить заряд и передачу профиля в Пуассон в нуле БДД")
    charge.add_argument("results", type=Path, metavar="RESULT", help="каталог пары или одиночный результат bdd-charge-v1")
    charge.add_argument("report", type=Path, metavar="REPORT", help="каталог с report.toml и массивами шагов")
    charge.add_argument("--restart", type=Path, help="каталог измерения для replay")
    charge.add_argument("--anchor", type=Path, help="архив freecell19b, расширенные диагонали опоры")
    charge.add_argument("--restart-anchor", type=Path, help="архив freecell19b, диагонали опоры повтора")
    integrals = commands.add_parser("compare-integrals", help="compare two quadratures on one fixed state")
    integrals.add_argument("first", type=Path)
    integrals.add_argument("second", type=Path)
    tail = commands.add_parser("audit-free-tail", help="check the planned free field steps for violations and drift")
    tail.add_argument("trajectory", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "verify-equilibrium":
            from .equilibrium import verify_equilibrium
            value = verify_equilibrium(args.card, args.results, restart=args.restart, free=args.free)
        elif args.command == "verify-modular":
            from .modular import verify_modular
            value = verify_modular(args.card, args.result, restart=args.restart, green=args.green,
                                   offset=args.offset)
        elif args.command == "verify-bdd-plan":
            from .equilibrium_bdd_layout import verify_bdd_plan
            value = verify_bdd_plan(args.card, args.check)
        elif args.command == "verify-bdd-measurement":
            from .equilibrium_bdd_measurement import verify_measurement
            value = verify_measurement(args.card, args.source, args.measurement, cell_restart=args.cell_restart)
        elif args.command == "verify-bdd-causal":
            from .equilibrium_bdd_causal import verify_causal_step
            value = verify_causal_step(args.card, args.source, args.step, restart=args.restart)
        elif args.command == "verify-bdd-observable":
            from .equilibrium_bdd_observable import verify_observable
            value = verify_observable(args.card, args.source, args.step, args.observable, restart=args.restart)
        elif args.command == "verify-bdd-field-probe":
            from .equilibrium_bdd_field_probe import verify_field_probe
            value = verify_field_probe(args.card, args.source, args.zero, args.first, args.repeat, args.pair,
                                       args.second, args.potential, restart=args.restart, baseline=args.baseline)
        elif args.command == "verify-bdd-causal-zero":
            from .equilibrium_bdd_causal_zero import verify_causal_zero
            value = verify_causal_zero(args.card, args.results)
        elif args.command == "compare-field-trajectories":
            from .field_comparison import compare_field_trajectories
            value = compare_field_trajectories(args.direct_card, args.direct_result, args.trial_card, args.trial_result)
        elif args.command == "compare-bdd":
            from .equilibrium_bdd_sensitivity import compare_reports
            value = compare_reports(args.reference, *args.trial)
        elif args.command == "assess-bdd":
            from .equilibrium_bdd_assess import assess_bdd
            value = assess_bdd(args.card, args.original, restart=args.restart, controls=args.control,
                               free=args.free, restart_free=args.restart_free)
        elif args.command == "review-bdd":
            from .equilibrium_bdd_batch import review_bdd
            value = review_bdd(args.reports)
        elif args.command == "audit-bdd-charge":
            from .equilibrium_bdd_charge import audit_bdd_charge
            value = audit_bdd_charge(args.results, args.report, restart=args.restart,
                                     anchor=args.anchor, restart_anchor=args.restart_anchor)
        elif args.command == "compare-integrals":
            from .resolution import compare_integrals, read_integrals
            value = compare_integrals(read_integrals(args.first), read_integrals(args.second))
        elif args.command == "audit-free-tail":
            from .free_tail import audit_free_tail
            from .resolution import read_observations
            record = read_observations(args.trajectory)
            if record.keys() != {"first_step", "expected_steps", "rows"}:
                raise ValueError("expected first_step, expected_steps and rows")
            value = audit_free_tail(**record)
        elif args.command == "verify-series":
            from .verify import verify_series
            value = verify_series(args.results, figures=args.figures)
        elif args.command == "render":
            from .presentation import committed_generation
            from .render import materialize
            generation, commit, digest = committed_generation(args.artifacts)
            value = materialize(generation, commit, digest, args.destination)
        elif args.command == "current-profile":
            from .current import committed_current_profile, linked_current_profile
            reader = linked_current_profile if args.artifacts.is_file() else committed_current_profile
            value = reader(args.artifacts)
        elif args.command == "export":
            value = export_snapshot(args.results, args.destination, profile=args.profile,
                                    job_status=args.status)
        else:
            value = preview(args.results, profile=args.profile, job_status=args.status)
    except (ContractError, ValueError, OSError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2))
    if args.command == "verify-modular" and args.offset and value["offset_replay"]["status"] != "checked":
        parser.exit(1)
