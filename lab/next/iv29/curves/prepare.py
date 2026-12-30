"""Опись первого набора IV6 от генератора. Никаких подач или вызовов Solver."""
import argparse
import re
import sys
import tomllib
from pathlib import Path

if __package__:
    from . import build
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import build

bind, read, require = build.bind, build.read, build.require


def inventory(root, app):
    require(re.fullmatch("[0-9a-f]{40}", app), "need full application revision")
    require({d.name for d in root.iterdir() if d.is_dir()} == set(bind.IV6), "wrong IV6 model set")
    ref = Path(__file__).resolve().parents[1]/"spectrum"/"reference.toml"
    materials = {name: sha for name, sha in tomllib.loads(ref.read_text())["input_sha256"].items()
                 if name.endswith(".yaml")}
    indexes = {}
    for model in bind.IV6:
        folder = root/model/"examples"/"v843-spectrum"
        for name, signature in materials.items():
            require(read.digest(root/model/name) == signature, model+" changed material "+name)
        index = folder/"index.toml"
        indexes[model] = read.digest(index)
        data = bind.load(index, indexes[model])
        settings = build.settings(model, False, "overlap")
        n = settings["lo_steps"]
        require(data["schema"] == "qcl-v843-phase-cards/v1" and data["model"] == model
                and data["preview"] is False and type(data["series_version"]) is int and data["series_version"] == 1
                and build.diagnose.canonical(data["settings"]) == build.diagnose.canonical(settings)
                and read.digest(folder/"profile.toml") == data["profile_sha256"] == build.PROFILE
                and read.digest(folder/"expanded.toml") == data["base_sha256"] == build.BASE[n],
                model+" wrong IV6 profile")
        stages = set()
        for h in build.FIELDS:
            for key, parent, mode, count, repeat in read.stages(h):
                if key in stages:  # Собственные Z и Zr нужны только один раз.
                    continue
                stages.add(key)
                spec = data["cards"][key]
                card = bind.load(folder/(key+".toml"), spec["sha256"])
                role = key.split("-")[-1]
                transfer = role in ("H", "C")
                steps = settings["transfer_steps"] if transfer else settings["thermal_steps"] if role == "Z" else 0
                history = settings["field_history"] if transfer else settings["thermal_history"]
                require(spec["index"] == h and spec["mV"] == h*read.UNIT_MV
                        and spec["shift"] == card["shift"] == h*(n//64)
                        and spec["repeat"] is repeat and spec["parent"] == parent
                        and spec["from"] == (mode or "fresh") and card["series_stage"] == key
                        and card["model"] == model and card["free"] == count
                        and card["base"] == "expanded.toml" and card["offgrid"] == 3
                        and card["schema"] == "qcl-modular-phase-input/v1" and card["la_sampling"] == "resolved"
                        and card["check_pairs"] is True and card["save_free"] is True
                        and card["prepare"] == ("transfer" if transfer else "thermal" if role == "Z" else "none")
                        and card["steps"] == steps and card["history"] == history
                        and build.diagnose.canonical(card["phase_rule"]) ==
                        build.diagnose.canonical(build.phase_rule(settings, role, h)),
                        model+" changed stage "+key)
        require(stages == data["cards"].keys(), model+" wrong IV6 field set")
    return dict(schema="qcl-iv6-inputs/v1", app=app, solver=bind.IV6_CORE, tree=bind.IV6_TREE,
                diagnostic_only=True, indices=list(build.FIELDS), indexes=indexes, materials=materials)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--app", required=True, help="полная проверенная ревизия приложения")
    args = parser.parse_args()
    data = inventory(args.inputs, args.app)
    read.write(args.output, build.diagnose.canonical(data)+"\n")
    print(read.digest(args.output), args.output)


if __name__ == "__main__":
    main()
