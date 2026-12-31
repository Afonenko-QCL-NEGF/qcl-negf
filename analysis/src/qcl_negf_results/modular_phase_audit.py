"""Независимая проверка одной фазовой карточки от входа до каждого свободного шага."""
from __future__ import annotations

from .arguments import AuditParser
import json
from pathlib import Path
import tomllib

from .modular_phase_contour import phase_contour
from .modular_phase_evidence import phase_step_evidence
from .modular_phase_evolution import phase_evolution
from .modular_phase_fermi import equilibrium_profile
from .modular_phase_refinement import phase_occupation_range, refine_phases
from .modular_phase_run import _arrays, _digest, _kernels, _rule, verify_modular_phases


def audit_modular_phases(card, directory, *, restart=None, digest=None, repeat=False, expected_packages=None,
                         convolve_la=False, blocked_pair=False, reuse_pairs=False, counts=(1, 2, -2), arcs=(12, 16), real=(4, 6)):
    """Пересчитать фазовые результаты с уточнением квадратуры при фиксированных источниках.

    Для повторов из used сверяются файлы и ссылки. При обмене на старте проверяется
    ненарушенность ширины. Ни один из этих вызовов не прибавляет свободных шагов.
    Отсутствие оценки хвостов или разрешения пиков оставляет открытый критерий.
    """
    card, root = Path(card), Path(directory)
    source = root/"summary.toml"
    signature = _digest(source)
    t = tomllib.loads(source.read_text())
    refs = None
    if repeat:
        if restart is None or digest is None:
            raise ValueError("repeat requires the original phase result and its digest")
        previous = Path(restart)/"summary.toml"
        if _digest(previous) != digest:
            raise ValueError("changed phase replay parent")
        refs = [(restart, digest, len(tomllib.loads(previous.read_text())["checks"]))]
    reading = verify_modular_phases(card, root, restart=restart, digest=digest, replay=refs,
                                    convolve_la=convolve_la, reuse_pairs=reuse_pairs, expected_packages=expected_packages)
    if signature != reading["summary_sha256"]:
        raise ValueError("changed phase audit source")
    report = dict(verification=reading, input_sha256=t["input_sha256"], base_sha256=t["base_sha256"],
                  versions=t["versions"], source_identity=t["source_identity"], measure=t["measure"],
                  units=t["units"], operator=t["operator"], mu=t["mu"], shift=t["shift"],
                  prepared=len(t.get("preparation", [])), free=[], diagnostic_only=True)
    if repeat or "exchange" in t:
        report["kind"] = "repeat" if repeat else "exchange"
        return report
    report["kind"] = "free"
    rule, terms = _rule(t), _kernels(root, t)
    a = t["axes"]
    shape = (a["nz"], a["ne"], a["nk"], len(rule[0]))
    changes = phase_evolution([(root, t)], reuse_pairs=reuse_pairs)
    for i, (row, verified, change) in enumerate(zip(t["checks"], reading["steps"], changes, strict=True), 1):
        values = _arrays(root/f"step_{i}", row, shape)
        refinement = dict(refine_phases(t, values, rule, terms, counts, blocked_pair=blocked_pair, reuse_pairs=reuse_pairs),
                          parent=signature, index=i)
        eq = None if t["shift"] else equilibrium_profile(t, values, rule)
        contour = None
        if t["operator"]["rule"].get("gamma_degree", 0):
            contour = dict(phase_contour(t, values, rule, arcs=arcs, real=real), parent=signature, index=i)
        point = phase_step_evidence(row, verified, change, refinement, source=signature,
                                    at_zero=not t["shift"], equilibrium=eq, contour=contour)
        if t["shift"] and any(trial["limited"] for trial in refinement["trials"]):
            point["occupation_range"] = phase_occupation_range(t, values, rule, blocked_pair=blocked_pair, reuse_pairs=reuse_pairs)
        point.update(metrics=row["metrics"], current=row["current"], profile=row["profile"],
                     energy=row["energy"]["balance"], refinement=refinement, equilibrium=eq, contour=contour)
        report["free"].append(point)
        del values
    if _digest(source) != signature or _digest(card) != t["input_sha256"]:
        raise ValueError("changed phase audit input")
    report["first_failure"] = next(([p["index"], p["failed"][0]] for p in report["free"] if p["failed"]), None)
    report["open_checks"] = [[p["index"], p["pending"]] for p in report["free"] if p["pending"]]
    return report


def main():
    parser = AuditParser(description=__doc__)
    parser.add_argument("card", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--restart", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--repeat", action="store_true")
    parser.add_argument("--convolve-la", action="store_true", help="свёртка LA на общей группе колец")
    parser.add_argument("--blocked-pair", action="store_true", help="интерполяция n,p блоками по 2048 сегментов")
    parser.add_argument("--reuse-pairs", action="store_true", help="одна дисперсия для тождественных n и p")
    args = parser.parse_args()
    if (args.restart is None) != (args.sha256 is None):
        parser.error("--restart and --sha256 must be supplied together")
    if args.repeat and args.restart is None:
        parser.error("--repeat requires --restart and --sha256")
    report = audit_modular_phases(args.card, args.directory, restart=args.restart,
                                  digest=args.sha256, repeat=args.repeat, convolve_la=args.convolve_la,
                                  blocked_pair=args.blocked_pair, reuse_pairs=args.reuse_pairs)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
