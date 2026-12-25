"""Два физических старта. Моделируем только связь проверенных отчётов."""
from copy import deepcopy

import pytest
from test_equilibrium_bdd_decision import _batch, _report

from qcl_negf_results.equilibrium_bdd_decision import decide_field
from qcl_negf_results.equilibrium_bdd_record import _hash
from qcl_negf_results.equilibrium_bdd_start import _ERRORS, _first_row, start_keys


def test_first_occupied_transfer():
    errs = dict.fromkeys(_ERRORS, .02)
    occ = dict(response=2., thermal_response=.5)
    transfer = dict(occ, before=1., amount=-.5)
    row = dict(errs, step=1, mode="prepare", occupied_transfer=occ, before=1., amount=-.5)
    f = dict(resume=False, history=[row])
    d = dict(step=1, mode="prepare", transfer=transfer, direct_number=2., errors=errs)
    _first_row(f, d)
    for bad in (dict(d, direct_number=2.01), dict(d, transfer=dict(transfer, thermal_response=.51)),
                dict(d, transfer=dict(transfer, thermal_response=1.))):
        with pytest.raises(ValueError):
            _first_row(f, bad)
    row["halving"] = {}
    with pytest.raises(ValueError):
        _first_row(f, d)


def _seal(t):
    f, a = t["continuation"], t["comparison_record"]
    a["reading_sha256"] = _hash(f)
    a["field_input"] = deepcopy(f["field_input"])
    del a["record_sha256"]
    a["record_sha256"] = _hash(a)
    t["physical_decision"] = decide_field(f)
    return t


def _trial(name, *, dx=0., df=0., card="base", seed=.5, state="fixed", source="fresh"):
    t = _report(name, card=card, seed=seed)
    f, a = t["continuation"], t["comparison_record"]
    a.update(state_sha256=_hash(state), checkpoint_sha256=_hash("prepared-"+name))
    a["axes"]["rule"]["length"] = 2
    f["free_zero"] = dict(passed=source == "fresh", field_start=source, anchor_agrees=True,
                          integral_agrees=True, measured_count=5, numerical_passed=True,
                          checked_integrals=[deepcopy(f["replay"]["charge"]) for _ in range(6)],
                          replayed_steps=0)
    f["field_input"] = dict(
        rule="first-map-v2", source=source, frame_sha256=a["frame_sha256"], input_sha256=a["input_sha256"],
        index_sha256=_hash("start-"+name), origin_sha256=_hash("start-"+name),
        states={k: _hash(name+k) for k in "rnphU"}, profile=[.5+dx, .5-dx],
        occupied=[[.1+df, .2-df], [.1, .2], [.1, .3]], empty=[[.5-df, .3+df], [.5, .3], [.5, .3]])
    return _seal(t)


@pytest.mark.parametrize(("seed", "card"), [(1., "new"), (.5, "base")])
def test_distinct_starts_can_reach_identical_solution(seed, card):
    d = _batch(_trial("x"), _trial("y", dx=.01, df=.02, seed=seed, card=card))
    delta = d["controls"][0]["start_difference"]
    assert delta["profile_L1_N0"] == pytest.approx(.02)
    assert delta["occupation_L1_N0"] == pytest.approx(.04)
    assert "second_start" not in d["missing"]
    assert d["verdict"] == "unknown"


@pytest.mark.parametrize(("dx", "df"), [(.01, 0.), (0., .02), (1e-12, .02), (.01, 1e-12), (0., 0.)])
def test_seed_or_hash_is_not_a_physical_start(dx, df):
    b = _trial("b", dx=dx, df=df, seed=1., card="changed", state="other")
    assert "second_start" in _batch(_trial("a"), b)["missing"]


@pytest.mark.parametrize("target", ["matrix", "origin", "old", "anchor", "frame", "input", "same_index"])
def test_ignore_or_reject_unbound_initial_state(target):
    a = _trial("a")
    b = _trial("b", dx=.01, df=.02, seed=1., card="changed", state="other",
               source="anchor" if target == "anchor" else "fresh")
    s = b["continuation"]["field_input"]
    if target == "matrix":
        s["states"] = a["continuation"]["field_input"]["states"]
    if target == "old":
        s["rule"] = "first-map-v1"
    if target in ("frame", "origin", "input"):
        s[target+"_sha256"] = _hash("corrupt")
        with pytest.raises(ValueError, match="identities"):
            _batch(a, _seal(b))
        return
    if target == "same_index":
        s["index_sha256"] = s["origin_sha256"] = a["continuation"]["field_input"]["index_sha256"]
    assert "second_start" in _batch(a, _seal(b))["missing"]


def test_missing_free_zero_is_not_a_second_start():
    a, b = _trial("a"), _trial("b", dx=.01, df=.02)
    b["continuation"]["free_zero"]["checked_integrals"].pop()
    assert "second_start" in _batch(a, _seal(b))["missing"]


def test_resealed_report_does_not_replace_verified_start():
    a, b = _trial("a"), _trial("b", dx=.01, df=.02)
    r = b["comparison_record"]
    r["field_input"]["occupied"][0][0] += .2
    del r["record_sha256"]
    r["record_sha256"] = _hash(r)
    with pytest.raises(ValueError, match="changed first input"):
        _batch(a, b)


def test_separate_proof_before_selecting_the_candidate():
    a = _trial("a")["continuation"]["field_input"]
    z = dict(step=5, used_sha256=a["states"], fresh_sha256=a["states"], anchor_sha256=a["states"])
    f = dict(start_rule=a["rule"], start_sha256=a["index_sha256"], start_origin_sha256=a["origin_sha256"],
             zero_rule="free-zero-v1", resume=False, zero_transfer=z,
             bridge=dict(free_zero=dict(history=[{}]*5, passed=True)))
    assert "zero_transfer" in start_keys(f, True)
    for key in ("start_sha256", "start_origin_sha256", "zero_transfer"):
        with pytest.raises(ValueError, match="missing"):
            start_keys({k: v for k, v in f.items() if k != key}, True)
    z["step"] = 0
    with pytest.raises(ValueError, match="zero transfer"):
        start_keys(f, True)


def test_requested_start_cannot_be_dropped():
    from qcl_negf_results.equilibrium_bdd_field import _storage

    cfg = dict(bdd_start="first-map-v2", rings=4, rank=7, bdd_periods=9, field_steps=8,
               matsubara_grid="standard", max_dress=100)
    for field in ({}, {"start_rule": "first-map-v1"}):
        with pytest.raises(ValueError, match="required first map"):
            _storage({"julia_threads": 2}, cfg, 27, 4, 21, 3, field)


@pytest.mark.parametrize("resume", [False, True])
def test_first_input_matches_selected_state_or_checkpoint(tmp_path, resume):
    import hashlib
    import numpy as np
    from qcl_negf_results.equilibrium_bdd_start import _input

    shape, cells = (2, 2, 7, 2), 3
    meta, hashes, prior = {}, {}, {}
    for i, key in enumerate(("r", "n", "p", "h", "U", "occupied", "empty", "upper"), 1):
        name = "bdd_start_"+key
        dims = (cells,) if key == "U" else shape if len(key) == 1 else (cells, 7, 2)
        real = key in ("U", "occupied", "empty")
        blob = np.full(dims, float(i), dtype="<f8" if real else "<c16").tobytes(order="F")
        digest = hashlib.sha256(blob).hexdigest()
        meta[name] = dict(element="Float64" if real else "ComplexF64", shape=list(dims), sha256=digest)
        (tmp_path/(name+".bin")).write_bytes(blob)
        if len(key) == 1:
            hashes[key] = digest
            prior["bdd_prepared_"+key] = deepcopy(meta[name])
    t = dict(matsubara=dict(continuation=dict(resume=resume, history=[{}, {}])),
             mode_endian="little", mode_files=prior)
    d = dict(files=meta, source="prepared" if resume else "fresh", zero_transfer=dict(fresh_sha256=hashes),
             transfer=dict(amount=0.), used_sha256=deepcopy(hashes), fresh_sha256=deepcopy(hashes))
    x = _input(tmp_path, t, shape, cells, d)
    assert x["n"].shape == shape and (x["n"] == 2).all()
    if resume:
        prior["bdd_prepared_n"]["sha256"] = hashes["p"]
    else:
        hashes["n"] = hashes["p"]
    with pytest.raises(ValueError, match="prepared start n|zero to field n"):
        _input(tmp_path, t, shape, cells, d)
