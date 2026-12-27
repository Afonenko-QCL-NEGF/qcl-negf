"""Малые точки с раздельными файлами старта, нулевой и полевой точек."""
import numpy as np
import pytest

from test_modular import _point, _publish, _read, _series, _sha, _toml
from test_modular_kernels import _raw, _sample
from test_modular_steps import _advance

from qcl_negf_results.modular import verify_modular


def _update(card, root, t):
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    _publish(root, t)


def _get(root, records, name):
    entry = records[name]
    dt = "<c16" if entry["element"] == "ComplexF64" else "<f8"
    return np.fromfile(root/(name+".bin"), dt).reshape(entry["shape"], order="F")


def _start(tmp_path, fraction=.5, *, prepare=False, free=1, save=False, shift=1, previous=0):
    _, parent = _point(tmp_path, previous)
    if save:
        card, root = _sample(tmp_path, "M3", shift, previous=parent)
        t = _read(root)
        t["restart_mode"] = "fresh"
    else:
        card, root = _point(tmp_path, shift, previous=parent)
        t = _series(card, root, "fresh", prepare="transfer" if prepare else "none", steps=int(prepare), free=free)
    folder = root/"fill_start"
    folder.mkdir()
    old = _read(parent)
    if prepare or (free > 1 and not save):
        # После подготовки первая used уже не совпадает с исходной парой.
        n, p, u = (_get(parent, old["mode_files"], "fresh_"+k) for k in ("n", "p", "U"))
        if fraction != 1.:
            n, p = fraction*n, p+(1.-fraction)*n
    else:
        # Строим совместимую пробу непосредственной подстановки обратным
        # преобразованием, оставляя все измерения первого шага неизменными.
        n, p, u = (_get(root, t["mode_files"], "used_"+k) for k in ("n", "p", "U"))
        a = n/fraction if fraction != 1. else n
        b = p-(1.-fraction)*a if fraction != 1. else p
        for key, x in (("fresh_n", a), ("fresh_p", b), ("fresh_U", u)):
            old["mode_files"][key] = _raw(parent/(key+".bin"), x)
        _publish(parent, old)
    t["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    t["request"]["start_fraction"] = fraction
    files = {k: _raw(folder/(k+".bin"), x) for k, x in (("n", n), ("p", p), ("U", u))}
    t["fill_start"] = dict(fraction=float(fraction), files=files)
    _update(card, root, t)
    if save:
        _advance(card, root, free)
    return card, root, parent


@pytest.mark.parametrize("fraction,shift", [(1, 1), (1., -1), (.5, 1), (.75, -1)])
def test_direct_transfer_preserves_width_and_input(tmp_path, fraction, shift):
    card, root, parent = _start(tmp_path, fraction, shift=shift)
    report = verify_modular(card, root, restart=parent)
    restart = report["restart"]
    assert restart["input_verified"] and restart["mode"] == "fresh" and restart["previous_shift"] == 0
    assert restart["fresh_matches_input"] == dict(n=fraction == 1, p=fraction == 1, U=True)
    start = restart["fill_start"]
    assert start["fraction"] == fraction and start["source_verified"] and start["first_free_verified"]
    assert start["checked_arrays"] == 3 and not start["first_free_after_preparation"]
    assert start["limits_ulp"] == dict(n=1, p=1, gamma=4)
    assert max(start["max_error_ulp"].values()) <= 1


def test_first_saved_free_and_unsaved_are_distinguished(tmp_path):
    card, root, parent = _start(tmp_path, .75, free=2, save=True)
    report = verify_modular(card, root, restart=parent)
    assert report["restart"]["fill_start"]["first_free_verified"]
    assert "fill_start_first_free" not in report["unverified"]
    t = _read(root)
    first = t["free_files"][0]
    assert first["used_n"] != t["mode_files"]["used_n"]
    first["used_n"] = t["mode_files"]["used_n"]
    _publish(root, t)
    with pytest.raises(ValueError, match="fill_start first free n"):
        verify_modular(card, root, restart=parent)
    trial = tmp_path/"unsaved"
    trial.mkdir()
    card, root, parent = _start(trial, free=2)
    report = verify_modular(card, root, restart=parent)
    start = report["restart"]["fill_start"]
    assert start["source_verified"] and not start["first_free_verified"]
    assert "fill_start_first_free" in report["unverified"]


def test_witness_precedes_transfer_and_cannot_be_substituted_after_resealing(tmp_path):
    card, root, parent = _start(tmp_path, .37, prepare=True)
    report = verify_modular(card, root, restart=parent)
    start = report["restart"]["fill_start"]
    assert start["source_verified"] and start["first_free_after_preparation"] and not start["first_free_verified"]
    assert "intermediate_step_matrices" in report["unverified"]
    folder = root/"fill_start"
    t = _read(root)
    records = t["fill_start"]["files"]
    for key in ("n", "p", "U"):
        data = _get(folder, records, key)
        x = data.copy()
        if key == "U":
            x[-1] = np.nextafter(x[-1], np.inf)
        else:
            x[1, 2, -1, -1] += 1.e-250j
        records[key] = _raw(folder/(key+".bin"), x)
        _publish(root, t)
        with pytest.raises(ValueError, match="fill_start (copy )?"+key):
            verify_modular(card, root, restart=parent)
        records[key] = _raw(folder/(key+".bin"), data)


def test_last_bit_per_component_including_subnormal_imaginary_tail(tmp_path):
    card, root, parent = _start(tmp_path, prepare=True)
    old, t = _read(parent), _read(root)
    records, folder = t["fill_start"]["files"], root/"fill_start"
    tiny = np.finfo(float).smallest_subnormal
    pair, source = {}, {}
    for key in ("n", "p"):
        src = "fresh_"+key
        x = source[key] = _get(parent, old["mode_files"], src)
        y = pair[key] = _get(folder, records, key)
        x[-1, -1, -1, -1] = 1. if key == "n" else 0.
        y[-1, -1, -1, -1] = np.nextafter(.5, 1.)
        x[0, 1, -1, -1] = complex(.5, 8*tiny) if key == "n" else 0.
        y[0, 1, -1, -1] = complex(.25, (5 if key == "n" else 3)*tiny)
        x[1, 0, -1, -1] = x[0, 1, -1, -1].conjugate()
        y[1, 0, -1, -1] = y[0, 1, -1, -1].conjugate()
        old["mode_files"][src] = _raw(parent/(src+".bin"), x)
        records[key] = _raw(folder/(key+".bin"), y)
    _publish(parent, old)
    t["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, t)
    start = verify_modular(card, root, restart=parent)["restart"]["fill_start"]
    assert start["max_error_ulp"] == dict(n=1., p=1., gamma=1.)
    # Две ошибки противоположных знаков сохраняют Γ, но ломают разбиение.
    for key in pair:
        pair[key][0, 1, -1, -1] = complex(.25, (6 if key == "n" else 2)*tiny)
        records[key] = _raw(folder/(key+".bin"), pair[key])
    assert (pair["n"]+pair["p"])[0, 1, -1, -1] == (source["n"]+source["p"])[0, 1, -1, -1]
    _publish(root, t)
    with pytest.raises(ValueError, match="fill_start n"):
        verify_modular(card, root, restart=parent)


@pytest.mark.parametrize("fraction", [True, 0, -.5, 1.01, "0.5"])
def test_invalid_fraction_in_card_and_summary(tmp_path, fraction):
    card, root, parent = _start(tmp_path)
    t = _read(root)
    t["request"]["start_fraction"] = fraction
    t["fill_start"]["fraction"] = float(fraction)
    _update(card, root, t)
    with pytest.raises(ValueError, match="fill_start fraction"):
        verify_modular(card, root, restart=parent)


def test_absent_weight_or_declared_start_is_not_silently_ignored(tmp_path):
    card, root, parent = _start(tmp_path, 1)
    t = _read(root)
    t["fill_start"]["fraction"] = 1
    _publish(root, t)
    with pytest.raises(ValueError, match="fill_start fraction"):
        verify_modular(card, root, restart=parent)
    witness = t.pop("fill_start")
    _publish(root, t)
    with pytest.raises(ValueError, match="fill_start"):
        verify_modular(card, root, restart=parent)
    del t["request"]["start_fraction"]
    _update(card, root, t)
    with pytest.raises(ValueError, match="unexpected modular fill_start"):
        verify_modular(card, root, restart=parent)
    (root/"fill_start").rename(root/"other")
    t["fill_start"] = witness
    _publish(root, t)
    with pytest.raises(ValueError, match="unexpected modular fill_start"):
        verify_modular(card, root, restart=parent)


def test_cannot_downgrade_to_legacy_history_or_seed_without_source(tmp_path):
    card, root = _point(tmp_path)
    legacy = _read(root)
    t = _series(card, root)
    t["request"]["start_fraction"] = .5
    _update(card, root, t)
    with pytest.raises(ValueError, match="fill_start fraction or restart"):
        verify_modular(card, root)
    _publish(root, dict(legacy, input_sha256=t["input_sha256"]))
    with pytest.raises(ValueError, match="fill_start request"):
        verify_modular(card, root)


@pytest.mark.parametrize("shift,previous", [(0, -1), (1, -1)])
def test_only_zero_to_field(tmp_path, shift, previous):
    card, root, parent = _start(tmp_path, shift=shift, previous=previous)
    with pytest.raises(ValueError, match="fill_start"):
        verify_modular(card, root, restart=parent)


def test_resealed_parent_and_wrong_side(tmp_path):
    card, root, parent = _start(tmp_path, prepare=True)
    t = _read(root)
    _publish(root, dict(t, restart_mode="used"))
    with pytest.raises(ValueError, match="fill_start fraction or restart"):
        verify_modular(card, root, restart=parent)
    old = _read(parent)
    for key in ("mu", "axes", "fresh_n"):
        if key == "mu":
            _publish(parent, dict(old, mu=.1))
        elif key == "axes":
            _publish(parent, dict(old, axes=dict(old["axes"], wk=old["axes"]["wk"][::-1])))
        else:
            data = _get(parent, old["mode_files"], key)
            data[-1, -1, -1, -1] += .1
            old["mode_files"][key] = _raw(parent/(key+".bin"), data)
            _publish(parent, old)
        _publish(root, dict(t, previous_sha256=_sha((parent/"summary.toml").read_bytes())))
        with pytest.raises(ValueError, match="restart axes|fill_start (source or mu|n)"):
            verify_modular(card, root, restart=parent)


def test_shapes_files_and_digest_checked_before_copy(tmp_path):
    card, root, parent = _start(tmp_path, 1., prepare=True)
    folder = root/"fill_start"
    t = _read(root)
    data = _get(folder, t["fill_start"]["files"], "p")
    entry = t["fill_start"]["files"]["p"]
    entry["shape"][-2:] = entry["shape"][-2:][::-1]
    _publish(root, t)
    with pytest.raises(ValueError, match="fill_start array p"):
        verify_modular(card, root, restart=parent)
    entry["shape"] = list(data.shape)
    _publish(root, t)
    data[0, 0, 0, 0] = np.nextafter(data[0, 0, 0, 0].real, np.inf)
    t["fill_start"]["files"]["p"] = _raw(folder/"p.bin", data)
    with pytest.raises(ValueError, match="SHA-256 p"):
        verify_modular(card, root, restart=parent)
    _publish(root, t)
    with pytest.raises(ValueError, match="fill_start copy p"):
        verify_modular(card, root, restart=parent)
    (folder/"unexpected").touch()
    with pytest.raises(ValueError, match="fill_start file set"):
        verify_modular(card, root, restart=parent)


def test_used_replay_does_not_repeat_start_or_require_grandparent(tmp_path):
    _, parent, zero = _start(tmp_path, .75)
    card, root = _point(tmp_path, -1, parent)
    t = _series(card, root, "used")
    zero.rename(tmp_path/"archived")
    report = verify_modular(card, root, restart=parent)
    restart = report["restart"]
    assert restart["input_verified"] and "fill_start" not in restart
    start = restart["parent_fill_start"]
    assert start["first_free_verified"] and not start["source_verified"] and start["max_error_ulp"] is None
    assert "parent_fill_start_source" in report["unverified"]
    old = _read(parent)
    records = old["fill_start"]["files"]
    folder = parent/"fill_start"
    data = _get(folder, records, "n")
    data[0, 0, -1, -1] += .1
    records["n"] = _raw(folder/"n.bin", data)
    with pytest.raises(ValueError, match="SHA-256 n"):
        verify_modular(card, root, restart=parent)
    _publish(parent, old)
    _publish(root, dict(t, previous_sha256=_sha((parent/"summary.toml").read_bytes())))
    with pytest.raises(ValueError, match="fill_start first free n"):
        verify_modular(card, root, restart=parent)
