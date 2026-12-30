"""Воспроизведение MS30 при 140 К. Две прямые подстановки Runner.

python3 lab/next/ms30/cards.py OUT --replay-ms30
python3 lab/next/ms30/cards.py OUT --verify

Все пути plan.json относительны к OUT. Для каждой строки нужна отдельная
проверка ресурсов Runner через modular CARD OUT_CASE --check true. Входы
не разрешают подачу и не дают физической приёмки. Сравнение свежих
инжекций на одном первом ответе возможно только на совпадающих осях.
"""

import argparse
import hashlib
import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEVICE = "examples/v843-spectrum"
BASE = f"{DEVICE}/modular-140K.toml"
REPLAY_FILE = "replay-ms30.sha256"
REPLAY_REQUIRED = (
    "Для новой серии из корня проекта выполните "
    "julia --startup-file=no runner/examples/13_v843_phase_inputs.jl "
    "examples/v843-spectrum/phases-140K.toml NEW_DIRECTORY. "
    "Только для воспроизведения MS30 (64 интервала на LO, верхняя граница +20 LO, "
    "центры) укажите --replay-ms30 или replay_ms30=True в Python."
)
# Сохраняем структуру путей devices.yaml, включая исходную карточку 2019 г.
INPUTS = {
    BASE: "3ad3b01db9ae8654c9aa5c31f68156c7f5e301d98923c6cabe5382b84c0bbc4d",
    f"{DEVICE}/zero-140K.yaml": "ca4871499a426f4277e235614f5161adfc3cfffa5cfcd8c0b3387dc193043063",
    f"{DEVICE}/devices.yaml": "cff96291ed7494cd9b23b90eb49d3378a055bbd293731b8531994b1aba799eb2",
    f"{DEVICE}/dupont-v843.yaml": "b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725",
    "runner/examples/config/reference-2019-70k.yaml": "0faeedd211f3292c9bc1278685a199540cf410dde993fd48f6147892e834c831",
}


def require_replay(replay_ms30):
    if replay_ms30 is not True:
        raise ValueError(REPLAY_REQUIRED)


def parse_ms30_args(parser):
    parser.add_argument(
        "--replay-ms30",
        action="store_true",
        help="воспроизвести исторические входы MS30",
    )
    args = parser.parse_args()
    if not args.replay_ms30 and not getattr(args, "verify", False):
        parser.error(REPLAY_REQUIRED)
    return args


def digest(data):
    return hashlib.sha256(data).hexdigest()


def replay_manifest(pack):
    """Явный выбор MS30 в пакете, включая точные пути карт и их баз."""
    entries = {}
    for name in ("cards", "zeros"):
        if name == "zeros" and not (pack / name).exists():
            continue
        data = (pack / name / "plan.json").read_bytes()
        entries[f"{name}/plan.json"] = digest(data)
        for row in json.loads(data)["cases"]:
            entries[f"{name}/{row['card']}"] = row["sha256"]
            entries[f"{name}/{row['base']}"] = row["base_sha256"]
    return "".join(f"{sha}  {path}\n" for path, sha in sorted(entries.items()))


def flat_toml(values):
    """Входы здесь плоские. Проверяем обратное чтение, включая массивы."""
    data = "".join(
        f"{key} = {json.dumps(value, allow_nan=False)}\n" for key, value in sorted(values.items())
    )
    if tomllib.loads(data) != values:
        raise ValueError("Карточка изменилась после записи TOML")
    return data.encode()


def single_axis():
    """ID, модель, ось сравнения, контроль, изменения базы и опций Runner."""
    yield "s3", "S3", "reference", None, {}, {}
    yield "m6", "M6", "lo_groups", "s3", {}, {}
    for model in ("S3", "M6"):
        ref = model.lower()
        for rings in (8, 16, 32):
            change = {"rings": rings, "gauss_orders": [rings // 4] * 4}
            yield f"{ref}-k{rings}", model, "rings", ref, change, {}

        # Добавляем только внешнюю панель. При пяти узлах в первой группе
        # LO модели M6 по-прежнему два узла, граница 0,3 нм⁻¹. Среднее ядро
        # зависит от диска, это не оценка одного хвоста заполнения.
        extension = {
            "kmax_nm_inv": 0.8,
            "rings": 5,
            "gauss_orders": [1] * 5,
            "gauss_edges": [(i / 8) ** 2 for i in (0, 1, 3, 5, 6, 8)],
        }
        yield f"{ref}-cap8", model, "kmax_nm_inv", ref, extension, {}
        for key, label, values in (
            ("la_nangle", "la", (32, 64, 128)),
            ("la_order", "order", (32,)),
            ("angles", "phi", (128, 256)),
            ("lo_steps", "e", (128, 192, 256)),
            ("energy_lo_min", "low", (-12,)),
            ("energy_lo_max", "high", (36,)),
            ("bdd_periods", "p", (13, 17)),
        ):
            for value in values:
                yield f"{ref}-{label}{abs(value)}", model, key, ref, {key: value}, {}

        yield (
            f"{ref}-angle",
            model + "IIAngle",
            "impurity_angle",
            ref,
            {},
            {"impurity_angular_order": 64},
        )
        area = f"{ref}-area"
        yield area, model + "IIArea", "impurity_area", ref, {}, {"impurity_pair_order": 24}
        yield (
            area + "48",
            model + "IIArea",
            "impurity_pair_order",
            area,
            {},
            {"impurity_pair_order": 48},
        )
        yield (
            f"{ref}-pairs",
            model + "IIPairs",
            "impurity_groups",
            area,
            {},
            {"impurity_pair_order": 24},
        )

    for model, axis, control in (
        ("S1", "without_impurity", "s3"),
        ("M5", "without_impurity", "m6"),
        ("S4", "alloy", "s3"),
        ("S5", "ifr", "s4"),
        ("M7", "alloy", "m6"),
        ("M8", "ifr", "m7"),
        ("M9", "covariance", "m8"),
        ("M10", "all_rings", "m9"),
    ):
        yield model.lower(), model, axis, control, {}, {}


def variants():
    rows = list(single_axis())
    for row in rows:
        yield 1, *row
    # Отдельные прямые входы. Переноса состояния между полями нет.
    # Две опоры +1 при k16 уже заданы выше, повторять их нельзя.
    refined = {"rings": 16, "gauss_orders": [4] * 4}
    repeat = {
        "la_nangle",
        "impurity_angle",
        "impurity_area",
        "impurity_groups",
        "without_impurity",
        "alloy",
        "ifr",
        "covariance",
        "all_rings",
    }
    for point in (1, 27, 35):
        suffix = "-k16" if point == 1 else f"-k16-v{point}"
        if point != 1:
            for model in ("S3", "M6"):
                name = model.lower()
                yield point, name + suffix, model, "point", name + "-k16", refined, {}
        for key, model, axis, control, change, options in rows:
            if axis in repeat:
                yield point, key + suffix, model, axis, control + suffix, refined | change, options
        # Четвёртый угол сравнения II × LA на каждом напряжении.
        for family in ("S3", "M6"):
            ref, model = family.lower(), family + "IIArea"
            anchor = f"{ref}-area-la64{suffix}"
            yield (
                point,
                anchor,
                model,
                "la_nangle",
                ref + "-area" + suffix,
                refined | {"la_nangle": 64},
                {"impurity_pair_order": 24},
            )
            if point != 1:
                continue
            for label, axis, rings, nang, order, ii in (
                ("area-la64-k32", "rings", 32, 64, 16, 24),
                ("area-la128-k16", "la_nangle", 16, 128, 16, 24),
                ("area-la64-order32-k16", "la_order", 16, 64, 32, 24),
                ("area48-la64-k16", "impurity_pair_order", 16, 64, 16, 48),
                ("area48-la128-order32-k32", "joint", 32, 128, 32, 48),
            ):
                change = {
                    "rings": rings,
                    "gauss_orders": [rings // 4] * 4,
                    "la_nangle": nang,
                    "la_order": order,
                }
                yield (
                    point,
                    f"{ref}-{label}",
                    model,
                    axis,
                    anchor,
                    change,
                    {"impurity_pair_order": ii},
                )


def build(root, *, replay_ms30=False):
    require_replay(replay_ms30)
    files = {}
    for name, expected in INPUTS.items():
        path = root / name
        data = path.read_bytes()
        if path.is_symlink() or digest(data) != expected:
            raise ValueError(f"Изменён вход V843 {name}")
        files[name] = data
    source = tomllib.loads(files[BASE].decode())
    cases = []
    seen = set()
    signatures = set()
    for point, key, model, axis, control, change, options in variants():
        if key in seen or (control is not None and control not in seen):
            raise ValueError(f"Повтор или неизвестный контроль {key}")
        seen.add(key)
        cfg = source | change
        base = BASE
        if change:
            base = f"{DEVICE}/base-{key}.toml"
            files[base] = flat_toml(cfg)
        # Индекс поля в единицах 36,7/64 мВ, независимо от ΔE.
        shift, remainder = divmod(point * cfg["lo_steps"], 64)
        if shift <= 0 or remainder:
            raise ValueError("Напряжение не кратно шагу энергии")
        request = dict(
            schema="qcl-modular-input/v1",
            base=Path(base).name,
            model=model,
            shift=shift,
            backend="band",
            dispersion="causal",
            quadrature="centres",
            accelerator="none",
            prepare="none",
            steps=0,
            free=2,
            seed_factor=1.0,
            history=0,
            blend=0.5,
            check_pairs=True,
            save_free=True,
            phases=17,
            tails=0,
            **options,
        )
        if model.startswith("S"):
            request["representation"] = "bdd_coordinates"
        signature = flat_toml(cfg), flat_toml({k: v for k, v in request.items() if k != "base"})
        if signature in signatures:
            raise ValueError(f"Дублирующий вход {key}")
        signatures.add(signature)
        card = f"{DEVICE}/{key}.toml"
        files[card] = flat_toml(request)
        ne = 1 + (cfg["energy_lo_max"] - cfg["energy_lo_min"]) * cfg["lo_steps"]
        cases.append(
            {
                "id": key,
                "model": model,
                "axis": axis,
                "control": control,
                "command": "modular",
                "card": card,
                "base": base,
                "sha256": digest(files[card]),
                "base_sha256": digest(files[base]),
                "free": request["free"],
                "rings": cfg["rings"],
                "energy_nodes": ne,
                "shift": shift,
                "point": point,
                "voltage_mV": point * 36.7 / 64,
                "lo_steps": cfg["lo_steps"],
                "bdd_periods": cfg["bdd_periods"],
                "kmax_nm_inv": cfg["kmax_nm_inv"],
                "angles": cfg["angles"],
                "la_nangle": cfg["la_nangle"],
                "la_order": cfg["la_order"],
            }
        )
        if model.endswith("IIArea") and axis == "la_nangle" and cfg["la_nangle"] == 64:
            secondary = key.replace("-area-la64-", "-la64-")
            if secondary == key or secondary not in seen:
                raise ValueError(f"Не найден узловой контроль {key}")
            cases[-1]["secondary_control"] = secondary
    plan = {
        "schema": "ms30-cards/v1",
        "diagnostic_only": True,
        "temperature_K": 140,
        "seed": {"width_meV": source["seed_meV"], "mu_meV": 0, "potential_meV": 0},
        "cases": cases,
        "files": {path: digest(data) for path, data in files.items()},
    }
    files["plan.json"] = (json.dumps(plan, sort_keys=True, indent=2) + "\n").encode()
    return plan, files


def generate(out, *, verify=False, root=ROOT, replay_ms30=False):
    # При --verify ожидаемые байты нужны только для сверки готовых файлов.
    plan, files = build(root, replay_ms30=verify is True or replay_ms30)
    if not verify:
        out.mkdir(parents=True, exist_ok=False)
        # Опись появляется только после всех карточек и паспортов.
        for name, data in files.items():
            path = out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
    for name, data in files.items():
        path = out / name
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise ValueError(f"Не совпал файл плана {name}")
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("out", metavar="OUT", type=Path)
    parser.add_argument(
        "--verify", action="store_true", help="проверить готовый вход без перезаписи"
    )
    args = parse_ms30_args(parser)
    plan = generate(args.out, verify=args.verify, replay_ms30=args.replay_ms30)
    print(f"{args.out / 'plan.json'} · {len(plan['cases'])} диагностических карточек")
