"""Автономное чтение пары H/C V843 и карта диагностических токов.

point читает двоичные результаты на сервере. map объединяет малые отчёты
после проверки квитанций возврата. Ни один режим не присваивает приёмку.
"""
import argparse
import hashlib
import html
import json
import math
from pathlib import Path
import re
import tomllib


UNIT_MV = 0.5734375
SCHEMA = "qcl-shift28-point/v1"
LIMITS = {"sheet": 1e-6, "current": .01, "power": .01}
POWER = ("field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")


def require(condition, label):
    if not condition:
        raise ValueError(label)


def digest(path):
    require(path.is_file() and not path.is_symlink(), str(path))
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def signatures(path):
    hashes = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](?:\./)?([\w-]+)/summary\.toml", line)
        require(match and match[2] not in hashes, "invalid or duplicate summary signature")
        hashes[match[2]] = match[1]
    return hashes


def stages(h):
    """Метки, родитель, способ передачи, число свободных шагов и повтор."""
    yield "Z", "", None, 5, False
    yield "Zr", "Z", "used", 1, True
    if h:
        prefix = ("m" if h < 0 else "p") + f"{abs(h):02}-"
        field = prefix+"F"
        yield field, "Z", "fresh", 1, False
        yield prefix+"Fr", field, "used", 1, True
        yield prefix+"D2", field, "fresh", 2, False
        yield prefix+"C0", field, "used", 1, False
        for start in ("H", "C"):
            key = prefix+start
            yield key, field if start == "H" else prefix+"C0", "used", 8, False
            yield key+"r", key, "used", 1, True


def measure(row, step):
    # Отдельно сохраняем независимые суммы и показания Solver.
    metrics, energy = row["metrics"], row["energy"]["balance"]
    def worst(balance, measured):
        return max(abs(measured), *(abs(balance[k]) for k in POWER))
    return dict(i=row["i"], J=step["current"], faces=row["current"], profile=row["profile"],
                N=step["number"], reported_N=metrics["I"], rP=step["rP"],
                B0=step["B0"], Bphi=step["Bphi"], B0_max=worst(metrics, step["B0"]),
                Bphi_max=worst(energy, step["Bphi"]), channels=step["channels"],
                balances=step["balances"], power_split=step["power_split"],
                continuity=metrics["continuity_L1"], phase_continuity=energy["continuity_L1"],
                failures=step["failures"], independent=step["direct_checks"],
                window=step["window"], residual=step["phase_audit"])


def screen(arms, h):
    """Единственный фильтр для обеих ветвей. Внешняя ошибка сетки неизвестна."""
    require(h and set(arms) == {"H", "C"}, "expected two starts in field")
    points = []
    for steps in arms.values():
        require([s["i"] for s in steps] == list(range(1, 9)), "expected eight free steps")
        points.extend(steps)
    currents, relative = [], []
    for row in points:
        require(len(row["faces"]) == 12, "expected V843 face currents")
        require(all(math.isfinite(x) for x in
                    (row["J"], row["N"], row["reported_N"], row["B0_max"],
                     row["Bphi_max"], *row["faces"])), "nonfinite diagnostic values")
        currents.extend([row["J"], *row["faces"]])
        jv = abs(row["faces"][0] * h * UNIT_MV * 1e-3)
        if jv:
            relative.append(max(row["B0_max"], row["Bphi_max"])/jv)
    scale = max(1., min(abs(s["J"]) for s in points))
    values = dict(sheet=max(abs(s[k]-1) for s in points for k in ("N", "reported_N")),
                  current=(max(currents)-min(currents))/scale,
                  power=max(relative) if len(relative) == len(points) else None)
    failures = [k for k, x in values.items() if x is None or not 0 <= x <= LIMITS[k]]
    return dict(stable=not failures, failed=failures, values=values, limits=LIMITS,
                J_H=arms["H"][-1]["J"], J_C=arms["C"][-1]["J"],
                J_min=min(currents), J_max=max(currents))


def point(cards, root, h):
    from qcl_negf_results.modular_phase_evolution import phase_start_report
    from qcl_negf_results.modular_phase_run import verify_modular_phases

    manifest = root/"summaries.sha256"
    index = cards/"index.toml"
    initial = {f: digest(f) for f in (manifest, index, cards/"expanded.toml")}
    hashes, plan = signatures(manifest), tomllib.loads(index.read_text())
    require(plan["schema"] == "qcl-v843-phase-cards/v1" and
            initial[cards/"expanded.toml"] == plan["base_sha256"], "wrong input index")
    base = tomllib.loads((cards/"expanded.toml").read_text())
    n = base["lo_steps"]
    require(n > 0 and n % 64 == 0 and base["study"] == "zero-140K.yaml", "V843 axis")
    results, refs, replay_steps = {}, {}, {}
    for key, parent, mode, count, repeat in stages(h):
        field = 0 if key in ("Z", "Zr") else h
        folder, card = root/key, cards/(key+".toml")
        entry = plan["cards"][key]
        initial[card] = digest(card)
        require(entry["index"] == field and entry["mV"] == field*UNIT_MV and
                entry["shift"] == field*(n//64) and entry["parent"] == parent and
                entry["from"] == (mode or "fresh") and entry["repeat"] is repeat
                and entry["sha256"] == initial[card], key+" inconsistent index")
        summary = folder/"summary.toml"
        require(not folder.is_symlink() and digest(summary) == hashes[key], key+" signature")
        t = tomllib.loads(summary.read_text())
        request = t["request"]
        require(t.get("restart_mode") == mode and t["model"]["id"] == plan["model"] and
                request["shift"] == entry["shift"] and request["base"] == "expanded.toml"
                and t["passport"]["lattice_K"] == 140 and t["axes"]["nz"] == 11 and
                math.isclose(t["voltage"]*t["axes"]["energy_scale_eV"]*1e3,
                             entry["mV"], rel_tol=1e-12), key+" wrong model, parent or voltage")
        stage = key.split("-")[-1]
        prepare = {"Z": "thermal", "H": "transfer", "C": "transfer"}.get(stage, "none")
        require(request["prepare"] == prepare and
                request["phase_rule"].get("exchange") == (.01 if stage == "C0" else None),
                key+" preparation or exchange")
        options = dict(restart=root/parent, digest=hashes[parent]) if parent else {}
        if repeat:
            original = results[parent.split("-")[-1]]["steps"]
            options["replay"] = [(*refs[parent], len(original))]
        checked = verify_modular_phases(card, folder, convolve_la=True, **options)
        require(checked["summary_sha256"] == hashes[key] and len(checked["steps"]) == count,
                key+" expected steps")
        refs[key] = (folder, hashes[key])
        if stage == "Z":
            identity = dict(model=plan["model"], variant=checked["variant"], versions=t["versions"],
                            base_sha256=plan["base_sha256"], profile_sha256=plan["profile_sha256"],
                            temperature_K=140, lo_steps=n, offgrid=request["offgrid"],
                            phase_rule=request["phase_rule"], faces_nm=t["axes"]["faces_nm"])
        steps = [measure(row, s) for row, s in zip(t["checks"], checked["steps"], strict=True)]
        if repeat:
            # Номер в повторе — 1. Файлы всех массивов попарно сверены
            # verify_modular_phases, включая родительский шаг последней подстановки.
            require(checked["steps"][0] == replay_steps[parent], key+" changed replay measurements")
            continue
        replay_steps[key] = checked["steps"][-1]
        results[stage] = dict(steps=steps, prepared=len(t.get("preparation", [])),
                          prepare=prepare, requested=request["steps"], history=request["history"],
                              blend=request["blend"], flux_steps=t.get("flux_steps", 0),
                              la_check=checked["la_check"], transfers=3*(len(steps)-1),
                              first_failure=next(([s["i"], s["failures"][0]]
                                                  for s in steps if s["failures"]), None))
        if "charge" in checked:
            results[stage]["charge"] = checked["charge"]
        if stage == "H":
            identity["field_rule"] = request["phase_rule"]

    diagnostic, comparison = None, None
    if h:
        def ref(stage):
            return refs[next(k for k in refs if k.endswith("-"+stage))]
        comparison = phase_start_report(ref("F"), ref("C0"), [ref("H")], [ref("C")])
        diagnostic = screen({k: results[k]["steps"] for k in ("H", "C")}, h)
    require(all(digest(f) == sha for f, sha in initial.items()) and
            all(digest(folder/"summary.toml") == sha for folder, sha in refs.values()),
            "changed during audit")
    return dict(schema=SCHEMA, verified=True, accepted=False, diagnostic_only=True,
                pending=["full_mass", "peaks", "refinement", "grid_convergence"],
                index_sha256=initial[index], manifest_sha256=initial[manifest],
                summaries={k: hashes[k] for k in refs}, identity=identity, h=h, mV=h*UNIT_MV,
                stages=results, comparison=comparison, diagnostic=diagnostic)


def collect(paths):
    """Дубли и отдельные варианты сохраняются раздельно, без усреднения."""
    rows = []
    for path in paths:
        sig = digest(path)
        data = json.loads(path.read_text())
        require(digest(path) == sig and data["schema"] == SCHEMA and data["verified"] is True
                and data["accepted"] is False and data["diagnostic_only"] is True
                and data["mV"] == data["h"]*UNIT_MV, "not a verified diagnostic report")
        stages_read = data["stages"]
        diag = None
        if data["h"]:
            diag = screen({k: stages_read[k]["steps"] for k in ("H", "C")}, data["h"])
        require(diag == data["diagnostic"], "inconsistent diagnostic screen")
        rows.append(dict(path=str(path), sha256=sig, identity=data["identity"], h=data["h"],
                         J_Z=stages_read["Z"]["steps"][-1]["J"],
                         mV=data["mV"], diagnostic=diag,
                         first={k: r["first_failure"] for k, r in stages_read.items()}))
    rows.sort(key=lambda r: (r["identity"]["variant"], r["h"]))
    return dict(schema="qcl-shift28-map/v1", diagnostic_only=True, accepted=False, points=rows)


def plot(report):
    """По одному ряду на вариант и меру. Непринятые точки не соединять."""
    groups = {}
    for row in report["points"]:
        identity = row["identity"]
        rule = identity["phase_rule"]
        label = (f'{identity["variant"]} · {identity["lo_steps"]}×{identity["offgrid"]}×'
                 f'{len(rule["nodes"])} · {identity["versions"]["core_revision"][:8]}')
        groups.setdefault(label, []).append(row)
    points = report["points"]
    fields = [r["mV"] for r in points]
    currents = [d[k] for r in points if (d := r["diagnostic"]) for k in ("J_min", "J_max")]
    currents.extend(r["J_Z"] for r in points if not r["h"])
    xmin, xmax = min([0, *fields]), max([1, *fields])
    ymin, ymax = min([0, *currents]), max([1, *currents])
    x = lambda v: 82 + 748*(v-xmin)/(xmax-xmin)
    y = lambda j: 240 - 175*(j-ymin)/(ymax-ymin)
    height = 88+len(groups)*289
    content = [f'<svg xmlns="http://www.w3.org/2000/svg" width="880" height="{height}" '
               f'viewBox="0 0 880 {height}" font-size="14" font-family="sans-serif" fill="#20354b">',
               '<rect width="100%" height="100%" fill="white"/>',
               '<text x="20" y="24" font-size="17">V843 · 140 К · только диагностика · J, А/см²</text>',
               '<text x="20" y="48">● Устойчивые H и C   × Не пройден фильтр   │ Размах по шагам и граням   □ Опора Z</text>']
    for i, (label, rows) in enumerate(groups.items()):
        content.extend([f'<g transform="translate(0 {60+289*i})">',
                        f'<text x="20" y="26" font-size="16">{html.escape(label)}</text>'])
        for k in range(5):
            tick = ymin+(ymax-ymin)*k/4
            yp = y(tick)
            content.append(f'<path d="M75 {yp}h765" stroke="#d7dee6"/>')
            content.append(f'<text x="65" y="{yp+5}" text-anchor="end">{tick:.1f}</text>')
        for k in range(6):
            tick = xmin+(xmax-xmin)*k/5
            content.append(f'<text x="{x(tick)}" y="263" text-anchor="middle">{tick:.2f}</text>')
        for r in rows:
            diag = r["diagnostic"]
            xp = x(r["mV"])
            if not diag:
                # Условное обозначение нуля не заменяет измеренного среднего тока.
                content.append(f'<rect x="{xp-4}" y="{y(r["J_Z"])-4}" width="8" height="8" '
                               'fill="none" stroke="#52687e"/>')
                continue
            shade = "#107466" if diag["stable"] else "#bd4f19"
            note = f'{r["mV"]:.6g} мВ · H {diag["J_H"]:.5g}, C {diag["J_C"]:.5g} · '+", ".join(diag["failed"])
            content.extend([f'<g stroke="{shade}" stroke-width="1.7" fill="{shade}">',
                            f'<title>{html.escape(note)}</title>',
                            f'<path d="M{xp} {y(diag["J_min"])}V{y(diag["J_max"])}"/>'])
            for start in ("J_H", "J_C"):
                yp = y(diag[start])
                if diag["stable"]:
                    content.append(f'<circle cx="{xp}" cy="{yp}" r="3"/>')
                else:
                    content.append(f'<path d="M{xp-4} {yp-4}l8 8m-8 0l8 -8"/>')
            content.append('</g>')
        content.append('</g>')
    content.append(f'<text x="450" y="{height-7}" text-anchor="middle">Падение за период, мВ</text></svg>')
    return "\n".join(content)


def write(path, content):
    with path.open("x", encoding="utf-8") as file:
        file.write(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    one = commands.add_parser("point")
    one.add_argument("cards", type=Path)
    one.add_argument("root", type=Path)
    one.add_argument("h", type=int)
    many = commands.add_parser("map")
    many.add_argument("files", nargs="+", type=Path)
    many.add_argument("--svg", type=Path)
    for command in (one, many):
        command.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = point(args.cards, args.root, args.h) if args.action == "point" else collect(args.files)
    write(args.output, json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True)+"\n")
    if args.action == "map" and args.svg:
        write(args.svg, plot(result))


if __name__ == "__main__":
    main()
