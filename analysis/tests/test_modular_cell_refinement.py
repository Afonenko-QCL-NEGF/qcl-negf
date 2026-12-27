"""Опора, цена и ограничения пилота в независимом чтении всей точки."""
from copy import deepcopy

import numpy as np
import pytest
from test_modular import _publish, _read, _sha, _toml
from test_modular_cell_reselect import _report, _setup
from test_modular_cell_support import _signed
from test_modular_kernels import _raw

from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_cell_panels import panel_rules
from qcl_negf_results.modular_cell_refinement import _signed as _pilot_file
from qcl_negf_results.modular_cells import verify_cell_plan


def _case(tmp_path, *, shift=1, parent=None, save=True):
    card, root = _signed(tmp_path, shift=shift, parent=parent, save=save)
    t = _read(root)
    for k in ("request", "operator", "iteration"):
        t[k]["cell_support"] = "refine"
    cell = t["plan"]["cell"]
    nodes, size = 15, 8*4*5*2
    pilot = 2*nodes*size+256*110+2**21
    logs = 2*(2**14+512*nodes)
    cell.update(cell_support="refine", pilot_bytes=pilot, pilot_nodes=nodes, extra_bytes=cell["extra_bytes"]+pilot)
    t["plan"]["required_bytes"] += pilot+3*logs
    env = t["environment"]
    env["required_memory_bytes"] += pilot+3*logs
    env["required_disk_bytes"] += len(t["cell_files"])*(nodes*size+48*110+2**14)+2*logs
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    for row in t["checks"]:
        info = row["cell"]
        p = info["panels"]
        q, stats, rules = _setup(p["summary"]["top"], level=5)
        assert rules == panel_rules(p["bounds"], p["orders"], info["level"])
        info["refinement"] = {**stats, "decision": _report(q, rules, "kept", level=5)}
    for entry in t["cell_files"]:
        area = (root if entry["step"] == 2 else root/"free_1")/"cell"
        info = t["checks"][entry["step"]-1]["cell"]
        point, = info["panels"]["summary"]["top"]
        data = np.zeros((4, 5, 2, len(info["refinement"]["limits"])))
        table = np.array([point[k] for k in ("phase", "spread", "score", "e", "k")]+[1.]).reshape(6, 1)
        entry["pilot"] = {"values": _raw(area/"pilot_values.bin", data),
                          "candidates": _raw(area/"pilot_candidates.bin", table)}
    _publish(root, t)
    return card, root


def test_complete_point_with_pilot_files(tmp_path):
    card, root = _case(tmp_path, shift=0)
    r = verify_modular(card, root)
    for item in (r["cell_replay"], r["history"]["earlier_free"][0]["cell_replay"]):
        assert item["checked_arrays"] == 30
        assert item["support_failures"] == ["support_mass"]
        assert item["refinement"]["selection"]["action"] == "kept"
        assert not item["refinement"]["pilot_values_recomputed"]
        assert not item["refinement"]["coverage_verified"]
    card2, root2 = _case(tmp_path, parent=root, save=False)
    assert verify_modular(card2, root2, restart=root)["cell_replay"]["refinement"]["limits"]["invalid"] == 0
    data = _read(root)
    f = root/"free_1/cell/pilot_values.bin"
    values = np.fromfile(f, dtype="<f8")
    values[0] = 1.
    values.tofile(f)
    data["cell_files"][0]["pilot"]["values"]["sha256"] = _sha(f.read_bytes())
    _publish(root, data)
    with pytest.raises(ValueError):
        verify_modular(card, root)


@pytest.mark.parametrize("key", ["count", "decision", "price", "cap", "address", "invalid", "phase",
                                 "missing", "extra", "recode", "rank", "shape", "changed"])
def test_resigned_pilot_record(tmp_path, key):
    card, root = _case(tmp_path)
    t = _read(root)
    info = t["checks"][0]["cell"]
    p = info["refinement"]
    signed = t["cell_files"][0]["pilot"]
    if key == "count":
        p["limits"].pop()
    elif key == "decision":
        p["decision"]["action"] = "invalid"
    elif key == "price":
        p["decision"]["count"] -= 1
    elif key == "cap":
        p["limits"][0]["cap"] = .9
    elif key == "address":
        p["gap"]["component"] = 4
    elif key == "invalid":
        p["invalid"] = 1
    elif key == "phase":
        p["gap"]["right"] = .125
    elif key == "missing":
        del t["cell_files"][0]["pilot"]
    elif key == "extra":
        signed["fake"] = {}
    elif key in ("recode", "rank"):
        path = root/"free_1/cell/pilot_candidates.bin"
        a = np.fromfile(path, dtype="<f8")
        a[5 if key == "recode" else 2] += 1.
        a.tofile(path)
        signed["candidates"]["sha256"] = _sha(path.read_bytes())
    elif key == "shape":
        signed["values"]["shape"][0] -= 1
    else:
        p["decision"]["changed"] = True
    _publish(root, t)
    with pytest.raises(ValueError):
        verify_modular(card, root)


def test_pilot_bytes_and_absence(tmp_path):
    _, root = _case(tmp_path, save=False)
    t = _read(root)
    verify_cell_plan(t)
    for group, key in (("cell", "pilot_bytes"), ("cell", "pilot_nodes"), ("cell", "extra_bytes"),
                       ("plan", "required_bytes"), ("environment", "required_memory_bytes"),
                       ("environment", "required_disk_bytes")):
        u = deepcopy(t)
        (u["plan"]["cell"] if group == "cell" else u[group])[key] -= 1
        with pytest.raises(ValueError):
            verify_cell_plan(u)
    path = tmp_path/"pilot_candidates.bin"
    path.write_bytes(b"")
    spec = {"element": "Float64", "shape": [6, 0], "sha256": _sha(b"")}
    assert _pilot_file(tmp_path, spec, "candidates", [6, 0]) == ()
    path.write_bytes(b"1")
    with pytest.raises(ValueError):
        _pilot_file(tmp_path, spec, "candidates", [6, 0])
