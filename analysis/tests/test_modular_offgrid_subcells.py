"""Две фиксированные оси состояния и адаптивная мера внутри подцентров."""
from copy import deepcopy
import json
import math
import shutil

import numpy as np
import pytest

from qcl_negf_results.modular import _arrays
from qcl_negf_results.modular_kernels import read_kernels
from qcl_negf_results.modular_offgrid import verify_offgrid
from qcl_negf_results.modular_offgrid_replay import offgrid_replay
from test_modular import _read
from test_modular_kernels import _raw
from test_modular_offgrid import _point
from test_modular_phase_transfer import _signed, _signed_step, _template, _write_files


def _adaptive(t, free=1):
    """Цена Fejer-3 по формату Runner сверх опор offgrid."""
    for side in ("request", "operator", "iteration"):
        t[side].update(quadrature="adaptive", cell_level=2, guard_order=2)
    t["request"].update(free=free, save_free=free > 1)
    t["operator"].update(backend="band")
    t["iteration"]["free"] = free
    t["cell_files"] = [dict(step=i+1) for i in range(free)]
    t["plan"]["cell"] = dict(level=2, max_nodes=3, extra_bytes=2**21, rule="fejer2")
    m, e = t["plan"]["matrix"], t["axes"]["ne"]
    record = 7*m+64*e+96+65536
    log = free*(3*16384+3*(16384+768))
    env = t["environment"]
    env["required_disk_bytes"] += free*(record+2*m)+2*log
    env["available_disk_bytes"] = env["required_disk_bytes"]
    t["offgrid"]["within"] = dict(used_n=0., used_p=0.)


def _small(s=3, shift=1, model="M8", free=1):
    t, main, centres, transfer = _point(s=s, shift=shift, model=model)
    # Дополнительные обычные записи свободных шагов в базовой цене.
    t["environment"]["required_disk_bytes"] += (free-1)*(7*1440*s+320*s+96+65536+32768+384)
    _adaptive(t, free)
    return t, main, dict(centres=centres, transfer=transfer, direct=deepcopy(main))


@pytest.mark.parametrize("s,shift,model,free", [(3, 0, "M3", 1), (5, -1, "M5", 2), (3, 2, "M8", 3)])
def test_subcell_references_and_exact_disk(s, shift, model, free):
    t, data, refs = _small(s, shift, model, free)
    assert verify_offgrid(t, data, **refs)["transfer"] == ("copy" if shift else "thermal")
    for field in ("required_disk_bytes", "available_disk_bytes"):
        t["environment"][field] -= 1
        with pytest.raises(ValueError, match="disk budget"):
            verify_offgrid(t, data, **refs)
        t["environment"][field] += 1


@pytest.mark.parametrize("part", [
    "direct", "missing", "legacy", "number", "used_n", "used_p", "used_U", "operator", "iteration", "plan",
    "free", "disk", "factor", "model", "history", "start_fraction", "phase_power", "phase_start", "group_start",
    "save_history", "anderson", "la_sampling", "backend"])
def test_subcell_metadata_cannot_change_the_comparison(part):
    t, main, refs = _small(s=7 if part == "factor" else 3, model="M9" if part == "model" else "M5", free=2)
    if part == "direct":
        refs.pop("direct")
    elif part == "missing":
        t["offgrid"].pop("within")
    elif part == "legacy":
        t["operator"]["quadrature"] = t["request"]["quadrature"] = "centres"
        del t["plan"]["cell"], t["cell_files"]
        refs.pop("direct")
    elif part == "number":
        t["offgrid"]["within"]["used_n"] = 1.e-300
    elif part.startswith("used_"):
        refs["direct"][part].flat[-1] += .01
    elif part in ("operator", "iteration"):
        t[part]["quadrature"] = "centres"
    elif part == "plan":
        t["plan"].pop("cell")
    elif part == "free":
        t["request"]["save_free"] = False
    elif part == "disk":
        t["environment"]["required_disk_bytes"] += 1
        t["environment"]["available_disk_bytes"] += 1
    elif part == "backend":
        t["operator"]["backend"] = t["request"]["backend"] = "direct"
    elif part not in ("factor", "model"):
        t["request"][part] = 1 if part == "history" else False
    with pytest.raises(ValueError):
        verify_offgrid(t, main, **refs)


def _gap(t, a, b, power):
    """Эталон на маленьких полных тензорах с общей мерой по кольцам."""
    w, h = np.asarray(t["axes"]["wk"]), t["axes"]["step"]
    delta = (a["L"]-b["L"]).real.diagonal(axis1=0, axis2=1)
    result = dict(number=float(sum(b["profile"])-sum(a["profile"])),
                  profile=float((np.abs(delta).sum(axis=(0, 2)) @ w)*h/(math.pi*t["axes"]["target_dimless"])),
                  potential=float(max(abs(b["fresh_U"]-a["fresh_U"]))),
                  current=float(max(abs(b["current"]-a["current"]))), power=abs(power))
    for k in ("G", "L", "P", "fresh_n", "fresh_p", "used_n", "used_p"):
        x, y = a[k]*np.sqrt(w), b[k]*np.sqrt(w)
        result[k] = float(np.linalg.norm(x-y)/max(np.linalg.norm(x), np.linalg.norm(y)))
    return result


@pytest.fixture(scope="module")
def signed(tmp_path_factory):
    """К прямому шагу на тонкой сетке добавляем иной синтетический отклик.

    Здесь проверяется привязка файлов, знаки и разности. Само среднее
    на вещественных узлах независимо проверяет verify_cell_green.
    """
    base = tmp_path_factory.mktemp("subcell")
    _, root = _signed(base, _template(base), "fine", power=False)
    t = _read(root)
    kernels = read_kernels(root, t)
    data = _arrays(root, t)
    _adaptive(t)
    meta = dict(t)
    used = {name: x for name, x in data.items() if name.startswith("used_")}
    direct = _signed_step(meta, used, kernels, dense=True)
    records = _write_files(root/"cell"/"centres", direct)
    record = dict(step=1, mode_files=records, metrics={k: float(v) for k, v in meta["metrics"].items()},
                  channels=meta["channels"], window=meta["window"])
    t["cell_files"] = [record]
    channels = record["channels"]
    for row in channels.values():
        row["pairs"]["power_error"] = float(row["power"]-row["pairs"]["power"])
    t["checks"][-1]["cell"] = dict(rows=[dict(
        phase=0., dyson=0., profile=direct["profile"], current=direct["current"], balance={},
        powers={k: v["power"] for k, v in channels.items()},
        pair_error=max(abs(v["pairs"]["power_error"]) for v in channels.values()))])
    transfer = _arrays(root/"offgrid"/"transfer", dict(t, mode_files=t["offgrid_files"]["transfer"]))
    pt = t["offgrid_controls"]["transfer"]["metrics"]
    m = record["metrics"]
    for key, a, b, x, y in (("sources", transfer, direct, pt, m), ("within", direct, data, m, t["metrics"])):
        t["offgrid"][key] = _gap(t, a, b, y["fresh"]-x["fresh"])
        t["offgrid"][key]["number"] = y["I"]-x["I"]
    return root, t


def _check(root, t, **kwargs):
    return offgrid_replay(root, t, _arrays(root, t), _arrays, kernels=read_kernels(root, t), **kwargs)


def test_signed_parent_and_last_step_keep_distinct_endpoints(signed):
    root, t = signed
    out = _check(root, t, parent=True)
    assert out["checked_arrays"] == 36 and not out["coverage_verified"]
    assert out["within_reference"] == "cell/centres"
    assert out["sources"]["L"] > .01 and out["within"]["L"] > .01
    assert out["sources"]["number"] == pytest.approx(-out["within"]["number"])
    assert out["within"]["number"] != 0.
    assert out["within"]["fresh_n"] > .01 and out["within"]["fresh_p"] > .01
    assert out["within"]["used_n"] == out["within"]["used_p"] == 0.
    assert json.loads(json.dumps(out, allow_nan=False)) == out
    cells = dict(step=1, status="checked", centre_I=out["direct_replay"]["I"],
                 centre_power_W_cm2=out["direct_replay"]["power"])
    child = _check(root, t, cells=cells, measured_power=out["result_replay"]["power"])
    assert child["direct_replay"]["source"] == "cell_replay"
    assert child["within"] == out["within"]


@pytest.mark.parametrize("part", ["number", "power", "fresh_n", "fresh_p", "current", "sources",
                                  "within", "legacy", "stale", "resigned"])
def test_signed_subcell_rejects_relabelled_anchors(signed, tmp_path, part):
    root, original = signed
    t = deepcopy(original)
    if part in ("stale", "resigned"):
        root = shutil.copytree(root, tmp_path/"copy")
        key = "fresh_p"
        path = root/"cell"/"centres"/(key+".bin")
        x = np.fromfile(path, dtype="<c16").reshape((3, 3, 15, 2), order="F")
        x[0, 0, 0, 0] += .02
        entry = _raw(path, x)
        if part == "resigned":
            t["cell_files"][-1]["mode_files"][key] = entry
    elif part == "number":
        t["offgrid"]["within"]["number"] *= -1.
    elif part == "power":
        t["offgrid"]["within"]["power"] += .001
    elif part in ("fresh_n", "fresh_p", "current"):
        t["offgrid"]["within"][part] += 1.e-4
    elif part == "legacy":
        t["offgrid"]["sources"] = dict.fromkeys(t["offgrid"]["sources"], 0.)
    else:
        t["offgrid"][part] = deepcopy(t["offgrid"]["within" if part == "sources" else "sources"])
    with pytest.raises(ValueError):
        _check(root, t, parent=True)
