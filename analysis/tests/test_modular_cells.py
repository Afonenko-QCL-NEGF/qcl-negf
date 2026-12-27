"""Сопоставление центров и средних на одной сохранённой паре."""
from copy import deepcopy
import math

import numpy as np
import pytest

from qcl_negf_results.modular_cells import _compare_mass, _distance, _fft_size, verify_cell_plan, verify_cells


def _plan():
    cell = dict(level=2, guard_order=2, max_nodes=3, max_complex=12, max_real=7, extra_bytes=1132384,
                rule="fejer2", check="split_gauss_7_16")
    return dict(plan=dict(cell=cell, pad=1, matrix=1440, required_bytes=1200000),
                environment=dict(julia_threads=2, required_memory_bytes=1200000, required_disk_bytes=2**20),
                axes=dict(nz=3, ne=5, nk=2), operator=dict(cell_level=2, guard_order=2),
                storage=dict(required_bytes=32000), cell_files=[dict(step=1), dict(step=2)],
                request=dict(save_free=True), iteration=dict(free=2))


@pytest.mark.parametrize("kind", ["count", "nodes", "complex", "disk", "memory", "order", "files", "type"])
def test_checked_plan_and_negative_controls(kind):
    t = _plan()
    verify_cell_plan(t)
    cell = t["plan"]["cell"]
    if kind == "count":
        cell["max_real"] += 1
    elif kind == "nodes":
        cell["max_nodes"] -= 1
    elif kind == "complex":
        cell["max_complex"] -= 1
    elif kind == "disk":
        t["environment"]["required_disk_bytes"] = 16*1440*2-1
    elif kind == "memory":
        t["plan"]["required_bytes"] = cell["extra_bytes"]+32000-1
    elif kind == "order":
        t["operator"]["guard_order"] = 4
    elif kind == "files":
        t["cell_files"].reverse()
    else:
        t["cell_files"][0]["step"] = True
    with pytest.raises(ValueError):
        verify_cell_plan(t)


def test_next_transform_and_last_record_only():
    t = _plan()
    t["request"]["save_free"] = False
    t["cell_files"].pop(0)
    verify_cell_plan(t)
    allowed = sorted({2**x*3**y*5**z for x in range(13) for y in range(9) for z in range(7)})
    for n in (1, 2, 7, 10, 11, 12, 13, 61, 1107, 2488):
        assert _fft_size(n) == next(v for v in allowed if v >= n)


def test_same_cell_noncompensated_profile_and_currents():
    t = _plan()
    t["axes"].update(wk=[.25, .75], spin=2., step=math.pi, target_dimless=2., current_scale=5.)
    x = {name: np.zeros((3, 3, 5, 2), dtype=complex, order="F")
         for name in ("L", "P", "fresh_n", "fresh_p", "used_n", "used_p")}
    x["face_current"] = np.zeros((4, 5, 2))
    x["used_n"][0, 0, 0, 0] = 1.
    x["L"][0, 0, 0, 1] = 4.
    c = deepcopy(x)
    c["L"][0, 0, 0, 1] = 2.
    c["L"][0, 0, 1, 1] = 2.
    c["face_current"][2, :2, 0] = [1., -1.]
    c["fresh_n"][0, 0, 0, 0] = 1.
    c["fresh_p"][0, 0, 0, 0] = 3.
    a, empty = _distance(t, x, c)
    assert empty == 1
    assert a == pytest.approx(dict(profile=1.5, current=2.5, L=math.sqrt(.5), P=0., wn=1., wp=1., width=1.))


def test_stale_peak_is_rejected_even_with_matching_mass():
    guard = dict(guard_error=1.e-7, minimum_psd=1.e-12, hermitian_error=0.)
    mass = dict(mass_error=.04, green_error=.04, peak=dict(e=3, k=1, value=.038))
    measured = deepcopy(dict(mass, **guard))
    _compare_mass(measured, mass, guard)
    mass["peak"]["e"] = 1
    with pytest.raises(ValueError, match="position"):
        _compare_mass(measured, mass, guard)


def test_adaptive_directory_is_required_and_cannot_be_relabelled(tmp_path):
    with pytest.raises(ValueError, match="directory"):
        verify_cells(tmp_path, dict(operator=dict(quadrature="adaptive")), {}, 1, None)
    (tmp_path/"cell").mkdir()
    with pytest.raises(ValueError, match="unexpected"):
        verify_cells(tmp_path, {}, {}, 1, None)


@pytest.mark.parametrize("kind", ["memory", "disk", "switch", "missing", "extra"])
def test_moments_consume_memory_and_disk_on_every_saved_step(kind):
    t = _plan()
    t["operator"]["cell_moments"] = True
    nbytes = 28*1440+32*10+128*2*3+16*9
    cell = t["plan"]["cell"]
    cell.update(cell_moments=True, extra_bytes=cell["extra_bytes"]+nbytes, moment_bytes=nbytes)
    need = cell["extra_bytes"]+32000
    t["plan"]["required_bytes"] = need
    t["environment"].update(required_memory_bytes=need, required_disk_bytes=2*(24*1440+16*10+2**14))
    verify_cell_plan(t)
    if kind == "memory":
        t["plan"]["required_bytes"] -= 1
    elif kind == "disk":
        t["environment"]["required_disk_bytes"] -= 1
    elif kind == "switch":
        t["operator"]["cell_moments"] = 1
    elif kind == "missing":
        del cell["moment_bytes"]
    else:
        cell["extra_bytes"] -= 1
    with pytest.raises(ValueError):
        verify_cell_plan(t)
