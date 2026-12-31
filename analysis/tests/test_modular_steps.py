"""Подписи и фактические входы, в том числе у непоследнего свободного шага."""
from copy import deepcopy
from shutil import copyfile

import numpy as np
import pytest

from test_modular import _point, _publish, _read, _series, _sha, _toml
from test_modular_kernels import _refresh, _sample

from qcl_negf_results.modular import verify_modular


def _advance(card, root, free=2):
    """Пусть отклик L,P фиксирован. После первого шага свежая пара и U уже не меняются."""
    t = _read(root)
    t["request"].update(save_free=True, free=free)
    card.write_bytes(_toml(t["request"]))
    t.update(input_sha256=_sha(card.read_bytes()), free_files=[], steps=free)
    for i in range(1, free):
        area = root/f"free_{i}"
        area.mkdir()
        t["free_files"].append(deepcopy(t["mode_files"]))
        for path in root.glob("*.bin"):
            copyfile(path, area/path.name)
        t["checks"].append(deepcopy(t["checks"][-1]))
        t["checks"][-1]["step"] = i+1
        if i > 1:
            continue
        for key in ("n", "p", "U"):
            copyfile(root/f"fresh_{key}.bin", root/f"used_{key}.bin")
            t["mode_files"]["used_"+key] = t["mode_files"]["fresh_"+key]
        files = {key: np.fromfile(root/(key+".bin"), "<c16" if row["element"] == "ComplexF64" else "<f8")
                 .reshape(row["shape"], order="F") for key, row in t["mode_files"].items()}
        a, m = t["axes"], t["metrics"]
        width = np.diff(a["faces_nm"])
        q = a["target_dimless"]*(np.array([1., 0., 0.])-files["profile"])
        rp = np.sqrt(len(width))*abs(q.sum())/width.sum()/(np.linalg.norm(q/width)+1e-14)
        rates = np.einsum("ijek,jiek->ek", files["fresh_n"], files["P"]).real
        rates -= np.einsum("ijek,jiek->ek", files["fresh_p"], files["L"]).real
        face = files["face_current"]
        residual = (face[-1]-face[0]-rates)@a["wk"]
        m.update(energy_continuity=m["energy_continuity"]+m["used"]-m["fresh"], used=m["fresh"],
                 continuity_L1=abs(residual).sum()*a["spin"]*a["step"]*a["current_scale"]/(2*np.pi),
                 collision_used=m["collision_fresh"], field_plus_used=m["field_plus_fresh"],
                 rP=rp, dU=0., mean=0.)
        _refresh(t, files)
    _publish(root, t)
    return _read(root)


@pytest.mark.parametrize("free", [1, 2, 3])
def test_full_free_chain_and_restart_input(tmp_path, free):
    _, parent = _sample(tmp_path)
    card, root = _sample(tmp_path, shift=-1, previous=parent)
    t = _advance(card, root, free)
    report = verify_modular(card, root, restart=parent)
    assert report["restart"]["input_verified"]
    assert report["history"]["matrix_steps_checked"] == free
    assert "intermediate_step_matrices" not in report["unverified"]
    early = report["history"]["earlier_free"]
    assert [row["step"] for row in early] == list(range(1, free))
    for row, check in zip(early, t["checks"][:-1], strict=True):
        assert max(row["fresh_relative"].values()) < 2e-14
        for key in ("used", "fresh", "field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power"):
            assert row["metrics"][key] == pytest.approx(check["metrics"][key], abs=1.e-10)


def test_zero_maximum_current_full_matrix_chain(tmp_path):
    card, root = _sample(tmp_path, shift=0)
    t = _advance(card, root, free=5)
    for row in t["checks"]:
        row["metrics"]["maximum_current"] = max(map(abs, row["current"]))
    t["metrics"]["maximum_current"] = t["checks"][-1]["metrics"]["maximum_current"]
    _publish(root, t)
    report = verify_modular(card, root)
    assert "maximum_current" not in report["unverified_metrics"]
    assert report["metrics"]["maximum_current"] == 0.
    history = report["history"]
    assert history["matrix_steps_checked"] == 5
    assert [row["step"] for row in history["earlier_free"]] == [1, 2, 3, 4]
    assert all(row["metrics"]["maximum_current"] == 0. for row in history["earlier_free"])
    for step in [*history["earlier_free"], report]:
        assert step["metrics"]["window"] > 1e-3
        assert "window" in step["diagnostic_failures"]


def test_free_files_not_inferred_from_final_or_only_read_as_digests(tmp_path):
    card, root = _sample(tmp_path)
    t = _advance(card, root)
    for rows in (None, [], t["free_files"]*2):
        changed = deepcopy(t)
        if rows is None:
            del changed["free_files"]
        else:
            changed["free_files"] = rows
        _publish(root, changed)
        with pytest.raises(ValueError, match="free file count"):
            verify_modular(card, root)
    for key in ("n", "p", "U"):
        changed = deepcopy(t)
        changed["free_files"][0]["fresh_"+key]["sha256"] = "1"*64
        _publish(root, changed)
        with pytest.raises(ValueError, match="free chain "+key):
            verify_modular(card, root)
    changed = deepcopy(t)
    changed["checks"][0]["metrics"]["wn"] += .001
    _publish(root, changed)
    with pytest.raises(ValueError, match="modular wn"):
        verify_modular(card, root)
    _publish(root, t)
    (root/"free_1").rename(root/"free_2")
    with pytest.raises(ValueError, match="free directories"):
        verify_modular(card, root)


def test_parent_free_matrix_digest_checked_before_restart(tmp_path):
    seed, parent = _sample(tmp_path)
    _advance(seed, parent)
    card, root = _sample(tmp_path, shift=-1, previous=parent)
    path = parent/"free_1/L.bin"
    values = np.fromfile(path, "<f8")
    values[0] += .01
    path.write_bytes(values.tobytes())
    with pytest.raises(ValueError, match="SHA-256 L"):
        verify_modular(card, root, restart=parent)


def test_transfer_only_prepares_field_and_preserves_mu(tmp_path):
    card, root = _point(tmp_path, 1)
    t = _series(card, root, prepare="transfer", steps=2)
    assert verify_modular(card, root)["history"]["prepared"] == 2
    t["preparation"][0]["mu"] = 1.
    _publish(root, t)
    with pytest.raises(ValueError, match="preparation mu"):
        verify_modular(card, root)
    card, root = _point(tmp_path, 0)
    _series(card, root, prepare="transfer", steps=1)
    with pytest.raises(ValueError, match="history plan"):
        verify_modular(card, root)


def test_impossible_mixing_counts_in_sealed_result(tmp_path):
    card, root = _sample(tmp_path)
    t = _advance(card, root)
    usage = dict(requested_steps=0, inherited=0, preparation_steps=0, free_steps=2,
                 flux_steps=0, blend_steps=0, history_depth=0, linear_steps=0, history_steps=0,
                 multi_column_steps=0, combined_steps=0, joint_steps=0)
    _publish(root, dict(t, method_usage=usage))
    verify_modular(card, root)
    for key in usage:
        _publish(root, dict(t, method_usage=dict(usage, **{key: 77})))
        with pytest.raises(ValueError, match="method usage"):
            verify_modular(card, root)


def test_usage_counts_only_new_columns_after_inherited_prefix():
    from qcl_negf_results.modular_usage import verify_method_usage

    rows = [dict(metrics={}, mixing=dict(coeff=c)) for c in ([1.], [.25, .75], [0., 1.], [.5, .5])]
    usage = dict(requested_steps=4, inherited=2, preparation_steps=2, free_steps=1, flux_steps=0,
                 blend_steps=2, history_depth=2, linear_steps=0, history_steps=2, multi_column_steps=2,
                 combined_steps=1, joint_steps=0)
    t = dict(preparation=rows, checks=[{}], history_window=dict(inherited=2), request=dict(history=2, steps=4))
    assert verify_method_usage(t) is None
    assert verify_method_usage(dict(t, method_usage=usage)) == usage
    for bad in (dict(inherited=0), dict(combined_steps=2), dict(preparation_steps=4), dict(combined_steps=True)):
        with pytest.raises(ValueError, match="method usage"):
            verify_method_usage(dict(t, method_usage=usage | bad))


def test_field_reports_both_lists_for_every_saved_step(tmp_path):
    card, root = _sample(tmp_path)
    t = _advance(card, root)
    first, last = t["checks"]
    first["metrics"]["dyson"] = 2.e-8
    first["failures"].insert(first["failures"].index("width")+1, "dyson")
    _publish(root, t)
    report = verify_modular(card, root)
    assert report["history"]["solver_failures"] == [first["failures"], last["failures"]]
    for point in [*report["history"]["earlier_free"], report]:
        assert "dyson" in point["unverified_metrics"] and "continuity_max" in point["unverified_metrics"]
        assert "dyson" not in point["direct_failures"]
        assert point["diagnostic_failures"][:len(point["direct_failures"])] == point["direct_failures"]


def test_newton_and_radial_usage_have_their_own_keys():
    from qcl_negf_results.modular_usage import verify_method_usage

    common = dict(requested_steps=0, inherited=0, preparation_steps=0, free_steps=1, flux_steps=0,
                  blend_steps=0, history_depth=0, linear_steps=0, history_steps=0, multi_column_steps=0,
                  combined_steps=0, joint_steps=0)
    newton = dict(status="prepared", calls=7, f_calls=4, jv_calls=3, accepted=2)
    record = dict(request={}, checks=[{}], newton=dict(newton, outer=2), method_usage=dict(common, newton=newton))
    verify_method_usage(record)
    with pytest.raises(ValueError, match="method usage"):
        verify_method_usage(dict(record, method_usage=dict(common, newton=dict(newton, calls=8))))
    radial = dict(rank_scope="poles", primary_node_budget=True, preparation_fallback_rings=0,
                  free_fallback_rings=1, saved_free_steps=1, saved_rational_rings=1, saved_gauss_rings=1,
                  saved_fallback_rings=1)
    rings = [dict(rule=dict(mode=m)) for m in ("gauss", "rational", "direct")]
    plan = dict(modes=0, radial=dict(radial_rule="rational", radial_inertia=True, use_poles=True))
    record = dict(request={}, checks=[dict(radial=dict(fallback=1))], plan=plan, radial_files=[dict(rings=rings)],
                  method_usage=dict(common, radial=radial))
    verify_method_usage(record)
    with pytest.raises(ValueError, match="method usage"):
        verify_method_usage(dict(record, method_usage=dict(common, radial=dict(radial, saved_fallback_rings=0))))
