"""Синтетические файлы двух ячеек. На месте уравнений стоят заданные отклики."""
from copy import deepcopy

import numpy as np
import pytest
from test_equilibrium_bdd_assess import _cli
from test_equilibrium_bdd_export import _sha, _toml

from qcl_negf_results import equilibrium_bdd_causal as causal
from qcl_negf_results import equilibrium_bdd_causal_direct as direct
from qcl_negf_results import equilibrium_bdd_field_probe as probe
from qcl_negf_results.equilibrium_bdd_history import BALANCE


def _write(root, row, name="summary.toml"):
    data = _toml(row)
    (root/name).write_bytes(data)
    return _sha(data)


def _array(root, key, values):
    a = np.asarray(values, dtype="<c16" if key.endswith("_h") else "<f8")
    data = a.tobytes(order="F")
    (root/(key+".bin")).write_bytes(data)
    return dict(shape=list(a.shape), element="ComplexF64" if np.iscomplexobj(a) else "Float64", sha256=_sha(data))


def _response(i):
    # В сумме H=I, а в каждой ячейке и на каждом кольце есть расхождение.
    charge = np.full((2, 2), .25)
    charge[0, 0] += i/16
    gap = np.array([[1., -1.], [-1., 1.]])/32 if i else np.zeros((2, 2))
    terms = np.stack((charge+2*gap, -gap, charge, charge))
    current = np.array([i, i+2., i+4.]) if i else np.zeros(3)
    plain = current.copy()
    if i:
        plain[1] -= 1.
    balance = dict.fromkeys(BALANCE, 0.)
    balance.update(field=-i/32., spread=float(np.ptp(current)))
    flow = dict(current=current, direct=plain, source=np.diff(plain), flux=np.zeros(3), balance=balance)
    metrics = dict(kms=float(i > 0), psd=0., jump=0., width=0., wn=0., wp=0., window=0.)
    return terms, metrics, flow


def _step(root, earlier, hashes, role, n, u, i, fresh_n):
    op = dict(mode="free", interpolation="hermite5", limiter="continuous", subdivisions=1, area_order=2,
              area_rule="midpoint", area_stencil=5, area_format="hermitian-v1", verify_transfer=True)
    if i:
        op.update(mode="driven", drive_boundary="shared_paired", drive_shift=-1, voltage=-.125)
    terms, metrics, flow = _response(i)
    metrics.update(I=1.+i/16, H=1.+i/16, L1=.125 if i else 0., mean=0., rP=0., dU=float(i), roots=0)
    flow.update(equation=np.zeros(2), maximum_current=float(max(abs(flow["current"]))))
    values = dict(zip(("T", "D", "I", "FA"), terms, strict=True))
    for prefix, x, v in (("used_", n, u), ("fresh_", fresh_n, u+i)):
        values[prefix+"U"] = [v, -v]
        for key, scalar in (("n", x), ("p", 5-x)):
            values[prefix+key] = np.full((1, 1, 2, 2, 4), scalar)
    values.update(used_r=np.zeros((1, 1, 2, 2, 4)), used_h=np.zeros((1, 1, 2, 2, 4)))
    files = {"bdd_"+k: _array(root, "bdd_"+k, a) for k, a in values.items()}
    row = dict(schema="qcl-bdd-causal/v2", causal=op, used_mu=.5, fresh_mu=.5, mode_endian="little",
               mode_files=files, metrics=metrics, currents=flow, versions={}, rule=dict(length=2),
               dimensions=dict(rank=1, rings=2, cells=2), previous_sha256=hashes.get(earlier, "a"*64),
               environment=dict(field_storage=dict(flow_buffers=True)), energy_groups={}, transfer=dict(passed=True),
               nodes=[dict(phase=(j+.5)/4-.5, weight=.25) for j in range(4)])
    if role in ("B", "D"):
        row["field_probe"] = dict(role="pair" if role == "B" else "potential",
                                  zero_sha256=hashes["Z"], first_sha256=hashes["A"])
    seal = {k: row[k] for k in (*causal._SEAL, "field_probe") if k in row}
    row["causal_sha256"] = _write(root, seal, "causal.toml")
    hashes[role] = _write(root, row)


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    paths = {k: tmp_path/k for k in ("source", "previous", "Z", "A0", "A", "R", "B", "C", "D")}
    for root in paths.values():
        root.mkdir()
    source = paths["source"]
    files = {k: _array(source, k, [0.]) for k in ("bdd_frame", "bdd_links", "bdd_diagonal", "bdd_lower")}
    card_sha = _write(tmp_path, {}, "card.toml")
    passport = dict(E0_eV=.25, faces_nm=[0., 1., 4.], sheet_cm2=1e10)
    digest = _write(source, dict(input_sha256=card_sha, passport=passport, configuration={},
                                 mode_files=files, mode_endian="little"))
    hashes = {}
    for role, parent, n, u, i, fresh in (("previous", None, .5, 0, 0, .5), ("Z", "previous", .5, 0, 0, 1),
                                          ("A0", "Z", 1, 0, 0, 1), ("A", "Z", 1, 0, 1, 2),
                                          ("R", "Z", 1, 0, 1, 2), ("B", "A", 2, 0, 3, 2),
                                          ("C", "A", 2, 1, 11, 2), ("D", "A", 1, 1, 5, 2)):
        _step(paths[role], parent, hashes, role, n, u, i, fresh)

    def quadrature(src, t, measure, files, parent, used, fresh):
        for key in ("n", "p", "U"):
            a, b = used[key], parent[key]
            np.testing.assert_array_equal(a if key == "U" else a[..., 0], b if key == "U" else b[..., 0])
        n = used["n"][..., 0, 0].real.item(0)
        i = {(1, 0): 1, (2, 0): 3, (1, 1): 5, (2, 1): 11}[n, used["U"][0]] if "voltage" in t["causal"] else 0
        terms, metrics, flow = _response(i)
        if i:
            # В пределах допуска на повтор. В отчёте должен быть именно пересчёт.
            flow["current"][1] += 1e-7
        return terms, metrics, dict(currents=flow, inverse=0.), {}

    def poisson(p, u, profile):
        i = (sum(profile)-1.)*16
        return np.array([i, -i]), dict(delta_U=i, r_P=0., r_P_roundoff_bound=0., mean=0.)

    # Здесь проверяем чтение всех файлов, причинную связь и обработку откликов.
    # Подлинность физической исходной задачи проверяется отдельно на выходе Runner.
    for module in (causal, probe):
        monkeypatch.setattr(module, "_header", lambda *args, **kwargs: {})
        monkeypatch.setattr(module, "_measure", lambda *args: ())
    origin = dict(continuation=dict(status="completed", checkpoint=True), summary_sha256=digest)
    monkeypatch.setattr(causal, "verify_equilibrium", lambda *args: origin)
    monkeypatch.setattr(direct, "_quadrature", quadrature)
    monkeypatch.setattr(direct, "_poisson", poisson)
    args = [tmp_path/"card.toml", source, *(paths[k] for k in "ZARBCD")]
    return args, paths


def test_two_steps_and_controls(bundle, monkeypatch, capsys):
    args, paths = bundle
    result = _cli(monkeypatch, capsys, "verify-bdd-field-probe", *args,
                  "--restart", paths["previous"], "--baseline", paths["A0"])
    assert result["kind"] == "bdd_field_probe" and result["diagnostic_only"]
    assert result["physical_validation"] == "pending" and result["replayed"] and result["failure_agrees"]
    assert result["bias_mV"] == -31.25 and result["field_steps"] == 2 and result["independent_steps"] == 7
    assert result["first_failure"] == result["first_field_failure"] == dict(stage="A", criterion="direct_number")
    assert result["diagnosis"] == dict(sequence=["Z", "A", "C"], status="failure", same_input_zero="A0")
    a = result["stages"]["A"]
    assert a["failures"] == ["direct_number", "profile", "dU", "spread"]
    assert a["mean_current_A_cm2"] == pytest.approx(3.50000005, abs=1e-14)
    assert a["field_minus_mean_JV_W_cm2"] == pytest.approx(2.50000005/32, abs=1e-14)
    assert a["charge"]["H_minus_I"]["signed_N0"] == 0.
    assert a["charge"]["H_minus_I"]["L1_N0"] == .125
    assert a["charge"]["T_minus_FA"]["L1_N0"] == .25
    assert a["charge"]["D_plus_FA_minus_I"]["L1_N0"] == .125
    assert a["charge"]["T_minus_FA"]["by_cell_ring_N0"] == [[.0625, -.0625], [-.0625, .0625]]
    assert a["direct_residual_N0"] == .0625
    assert result["stages"]["Z"]["failures"] == []
    assert result["inputs"]["B"] == dict(pair="A", potential="Z")
    assert result["inputs"]["D"] == dict(pair="Z", potential="A")
    for name, value in dict(field=1, pair=2, potential=4, combined=10, interaction=4).items():
        effect = result["effects"][name]
        assert effect["charge"]["I"]["signed_N0"] == value/16
        assert effect["delta_U_E0"] == [value, -value]
        assert effect["comparison"]["number_N0"]["exceeds_gaps"]
    assert not result["effects"]["interaction"]["comparison"]["profile_N0"]["exceeds_gaps"]
    assert result["effects"]["interaction"]["comparison"]["profile_N0"]["sum_of_gaps"] == .5
    assert result["effects"]["interaction"]["formula"] == "C-B-D+A"
    assert result["effects"]["interaction"]["unresolved"] == ["profile_N0", "current_Linf_A_cm2"]
    without = probe.verify_field_probe(*args, restart=paths["previous"])
    assert without["effects"]["field"] is None and "A0" not in without["stages"]
    assert without["independent_steps"] == 6


def test_mixed_step_cannot_be_a_restart_or_a_regular_step(bundle):
    args, paths = bundle
    causal.verify_causal_step(*args[:2], paths["A"], restart=paths["Z"])
    causal.verify_causal_step(*args[:2], paths["C"], restart=paths["A"])
    for role in ("B", "D"):
        with pytest.raises(ValueError, match="field probe identity"):
            causal.verify_causal_step(*args[:2], paths[role], restart=paths["A"])
        t, _ = probe._document(paths[role], "summary.toml")
        seal, _ = probe._document(paths[role], "causal.toml")
        del seal["field_probe"]
        t["causal_sha256"] = _write(paths[role], seal, "causal.toml")
        with pytest.raises(ValueError, match="causal seal"):
            causal._arrays(paths[role], t, field_probe=t["field_probe"])


def test_wrong_parents_measure_roles_or_replay(bundle):
    _, paths = bundle
    rows, hashes = {}, {}
    for role in ("Z", "A0", "A", "R", "B", "C", "D"):
        rows[role], hashes[role] = probe._document(paths[role], "summary.toml")
    for role, key, value in (("B", "field_probe", rows["D"]["field_probe"]), ("A", "field_probe", {}),
                             ("D", "previous_sha256", hashes["Z"]), ("R", "used_mu", .6),
                             ("C", "causal", dict(rows["C"]["causal"], drive_shift=1)),
                             ("A0", "nodes", []), ("R", "currents", {}), ("B", "energy_groups", {"groups": 7}),
                             ("R", "causal_sha256", "0"*64)):
        changed = deepcopy(rows)
        changed[role][key] = value
        with pytest.raises(ValueError, match="BDD probe"):
            probe._links(changed, hashes)
    for role, key in (("B", "n"), ("B", "p"), ("D", "U"), ("C", "U"), ("A0", "n")):
        changed = deepcopy(rows)
        changed[role]["mode_files"]["bdd_used_"+key]["sha256"] = "0"*64
        with pytest.raises(ValueError, match="input "+role+" "+key):
            probe._links(changed, hashes)
    for key, value, reason in (("prepare_charge", True, "prepared input"),
                               ("drive_boundary", "shared", "shared paired boundary")):
        changed = deepcopy(rows)
        for row in changed.values():
            if row["causal"]["mode"] == "driven":
                row["causal"][key] = value
        with pytest.raises(ValueError, match=reason):
            probe._links(changed, hashes)


def test_real_files_checked_even_when_record_matches(bundle):
    args, paths = bundle
    with pytest.raises(ValueError, match="distinct directories"):
        probe.verify_field_probe(*args[:4], paths["A"], *args[5:], restart=paths["previous"])
    (paths["D"]/"bdd_used_n.bin").write_bytes((paths["B"]/"bdd_used_n.bin").read_bytes())
    with pytest.raises(ValueError, match="SHA-256 bdd_used_n"):
        probe.verify_field_probe(*args, restart=paths["previous"])


def test_changed_card_is_not_accepted_after_replay(bundle):
    args, paths = bundle
    args[0].write_text("x = 1")
    with pytest.raises(ValueError, match="sources changed"):
        probe.verify_field_probe(*args, restart=paths["previous"])


def test_zero_failures_do_not_hide_field_failures():
    _, m, flow = _response(0)
    m.update(I=1., H=1., rP=0., L1=0., dU=0., mean=0., kms=.1)
    flow.update(maximum_current=.06)
    flow["balance"].update(field_plus_fresh=-5.1e-5, collision_fresh=-.05)
    field = probe._failures(m, flow, dict(passed=True), zero=False)
    zero = probe._failures(m, flow, dict(passed=False), zero=True)
    assert zero == ["transfer", "kms", "maximum_current", "field_plus_fresh"]
    assert field == ["field_plus_fresh"]
    stages = {"Z": dict(failures=zero), "A": dict(failures=[]), "C": dict(failures=field)}
    assert probe._first_failure(stages, "ZAC") == dict(stage="Z", criterion="transfer")
    assert probe._first_failure(stages, "AC") == dict(stage="C", criterion="field_plus_fresh")
