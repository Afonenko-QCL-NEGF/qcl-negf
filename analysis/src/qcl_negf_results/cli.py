"""Command line access to immutable scientific result snapshots."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from qcl_negf_contracts.messages import ContractError
from .export import export_snapshot, preview


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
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
    plan = commands.add_parser("verify-bdd-plan", help="сверить сетки и правила БДД до запуска")
    plan.add_argument("card", type=Path)
    plan.add_argument("check", type=Path)
    measurement = commands.add_parser("verify-bdd-measurement", help="проверить повторное измерение БДД")
    for arg in ("card", "source", "measurement"):
        measurement.add_argument(arg, type=Path, metavar=arg.upper())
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
    assessment.add_argument("--binding", nargs=2, metavar=("INDEX", "SHA256"),
                            help="опись источников и её SHA-256, режим первичных файлов")
    assessment.add_argument("--plan", type=Path, help="check пары либо frozen для адаптивного нуля")
    assessment.add_argument("--device", type=Path, help="исходный файл структуры")
    assessment.add_argument("--pair", type=Path, help="квитанция pair.toml для поля")
    assessment.add_argument("--snapshot", type=Path, help="снимок границы адаптивного нуля")
    review = commands.add_parser("review-bdd", help="сводка диагностики БДД по архиву и карточкам",
                                 description="Возможны отказ или неопределённость. Текущий формат БДД "
                                             "не подтверждает физический допуск точки.")
    review.add_argument("reports", type=Path, nargs="+", metavar="REPORT",
                        help="отчёт JSON, пакет матриц, дополнительные измерения или связанная summary.toml")
    zero = commands.add_parser("audit-bdd-zero", help="проверить сегменты адаптивного нуля и повтор")
    zero.add_argument("original", type=Path)
    zero.add_argument("--manifest", type=Path, required=True, help="опись SHA-256 сегментов и версий")
    zero.add_argument("--restart", action="append", type=Path, default=[], help="следующий сегмент в порядке записи")
    for option in ("whole", "card", "plan", "device", "snapshot"):
        zero.add_argument("--"+option, type=Path)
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
        elif args.command == "verify-bdd-plan":
            from .equilibrium_bdd_layout import verify_bdd_plan
            value = verify_bdd_plan(args.card, args.check)
        elif args.command == "verify-bdd-measurement":
            from .equilibrium_bdd_measurement import verify_measurement
            value = verify_measurement(args.card, args.source, args.measurement)
        elif args.command == "compare-field-trajectories":
            from .field_comparison import compare_field_trajectories
            value = compare_field_trajectories(args.direct_card, args.direct_result, args.trial_card, args.trial_result)
        elif args.command == "compare-bdd":
            from .equilibrium_bdd_sensitivity import compare_reports
            value = compare_reports(args.reference, *args.trial)
        elif args.command == "assess-bdd":
            from .equilibrium_bdd_assess import assess_bdd
            value = assess_bdd(args.card, args.original, restart=args.restart, controls=args.control,
                               free=args.free, restart_free=args.restart_free, binding=args.binding,
                               plan=args.plan, device=args.device, pair=args.pair, snapshot=args.snapshot)
        elif args.command == "review-bdd":
            from .equilibrium_bdd_batch import review_bdd
            value = review_bdd(args.reports)
        elif args.command == "audit-bdd-zero":
            from .equilibrium_bdd_adaptive import audit_bdd_zero
            value = audit_bdd_zero(args.original, args.manifest, restarts=args.restart, whole=args.whole,
                                   card=args.card, plan=args.plan, device=args.device, snapshot=args.snapshot)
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
