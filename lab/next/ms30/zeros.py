"""Воспроизведение 24 независимых тепловых нулей MS30 для V843."""

import argparse
import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cards

THERMAL = {
    "shift": 0,
    "prepare": "thermal",
    "steps": 224,
    "free": 5,
    "history": 10,
    "blend": 0.5,
    "accelerator": "diagonal",
    "check_pairs": True,
    "save_free": True,
}


def build(root=cards.ROOT, *, replay_ms30=False):
    direct, source = cards.build(root, replay_ms30=replay_ms30)
    index = {r["id"]: r for r in direct["cases"]}
    files = {path: source[path] for path in cards.INPUTS}
    cases = {}
    seen = set()
    for ref in ("s3", "m6"):
        for suffix in (
            "",
            "-k8",
            "-k16",
            "-la64",
            "-area",
            "-area-la64",
            "-la64-k16",
            "-area-k16",
            "-area-la64-k16",
            "-area-la128-k16",
            "-area-la64-order32-k16",
            "-area48-la64-k16",
        ):
            key = ref + suffix
            row = index[ref + "-area" if suffix == "-area-la64" else key].copy()
            if suffix == "-area-la64":
                # Для четырёх колец берём базу LA64 и запрос примеси GL24.
                base = index[ref + "-la64"]
                for field in ("base", "base_sha256", "la_nangle"):
                    row[field] = base[field]
                row.update(
                    axis="la_nangle",
                    control=ref + "-area",
                    secondary_control=ref + "-la64",
                )
            elif suffix == "-k16":
                row["control"] = ref + "-k8"
            for field in ("control", "secondary_control"):
                if row.get(field):
                    row[field] = "z-" + row[field]
                    if row[field] not in cases:
                        raise ValueError(f"Нет опоры для {key}")
            data = source[row["base"]]
            cfg = tomllib.loads(data.decode())
            req = tomllib.loads(source[row["card"]].decode()) | THERMAL
            if (cfg["lo_steps"], cfg["seed_meV"], req["quadrature"]) != (
                64,
                0.5,
                "centres",
            ):
                raise ValueError(f"Изменён вход нуля {key}")
            signature = (
                cards.flat_toml(cfg),
                cards.flat_toml({k: v for k, v in req.items() if k != "base"}),
            )
            if signature in seen:
                raise ValueError(f"Дублирующий нуль {key}")
            seen.add(signature)
            name = "z-" + key
            card = f"{cards.DEVICE}/{name}.toml"
            req["base"] = Path(row["base"]).name
            files[row["base"]] = data
            files[card] = cards.flat_toml(req)
            row.update(
                id=name,
                card=card,
                point=0,
                voltage_mV=0.0,
                sha256=cards.digest(files[card]),
                **THERMAL,
            )
            cases[name] = row
    plan = direct | {
        "zeros_only": True,
        "cases": list(cases.values()),
        "files": {k: cards.digest(v) for k, v in files.items()},
    }
    files["plan.json"] = (json.dumps(plan, sort_keys=True, indent=2) + "\n").encode()
    return plan, files


def generate(out, *, verify=False, root=cards.ROOT, replay_ms30=False):
    if verify is not True:
        cards.require_replay(replay_ms30)
    cards.generate(out.parent / "cards", verify=True, root=root)
    plan, files = build(root, replay_ms30=verify is True or replay_ms30)
    if not verify:
        out.mkdir(parents=True, exist_ok=False)
        for rel, data in files.items():
            path = out / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
    if out.is_symlink() or any(p.is_symlink() for p in out.rglob("*")):
        raise ValueError("Ссылка в плане нулей")
    if {str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()} != files.keys():
        raise ValueError("Изменён состав нулей")
    for rel, data in files.items():
        if (out / rel).read_bytes() != data:
            raise ValueError(f"Не совпал файл нуля {rel}")
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--verify", action="store_true", help="сверить нули и опорные карточки"
    )
    args = cards.parse_ms30_args(parser)
    plan = generate(args.out, verify=args.verify, replay_ms30=args.replay_ms30)
    print(f"{args.out / 'plan.json'} · число нулей {len(plan['cases'])}")
