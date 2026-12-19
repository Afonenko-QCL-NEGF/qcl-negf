"""Проверка передачи плотности БДД на малой аналитической модели без Julia."""
import json
import shutil
import sys
import tomllib

import numpy as np
import pytest

from test_equilibrium_bdd_export import _files, _read, _resume, _sha, _toml, exported
from test_equilibrium_bdd_free_zero import published
from qcl_negf_results import cli
from qcl_negf_results.equilibrium_bdd_charge import audit_bdd_charge
from qcl_negf_results.equilibrium_bdd_chain import _fermi
from qcl_negf_results.equilibrium_bdd_checkpoint import mass_guard
from qcl_negf_results.equilibrium_matsubara import _poisson


def _traces(t, files):
    b = t["matsubara"]
    rule = b["continuation"]["rule"]
    x = rule["step"]*(np.arange(rule["length"])+rule["first"]+rule["phase"])
    g = np.diagonal(files["contour_1_previous"], axis1=0, axis2=1).transpose(1, 0, 2)
    s = np.diagonal(files["bdd_lower"], axis1=0, axis2=1).transpose(1, 0, 2)
    # За краем полосы задаём обеим кинетикам положительный предел с тем же отношением.
    a = np.maximum(1e-100, -2*(1/(x[:, None]-s)).imag)
    l, v = (a*_fermi(sign*x[:, None]/b["kT"]) for sign in (1, -1))
    return g, l, v, a


def _write(path, arrays):
    data = b"".join(a.astype("<c16" if np.iscomplexobj(a) else "<f8").tobytes() for a in arrays)
    path.write_bytes(data)
    return _sha(data)


def _data(t):
    f = t["matsubara"]["continuation"]
    q = f["bridge"]["free_zero"]["initial"]["integrals"]
    t, d, i, fa = (np.array(q[k]).reshape(2, 3) for k in ("T", "D", "I", "FA"))
    h = t+d
    # Малое перемещение внутри кольца сохраняет число и различает аргументы Пуассона.
    a = h.copy()
    a[0, :2] += [2e-11, -2e-11]
    return a, h, t, d, i, fa


def _report(root, role, path):
    path.mkdir()
    t = _read(root/role)
    source = _sha((root/role/"summary.toml").read_bytes())
    f = t["matsubara"]["continuation"]
    u = np.asarray(f["potential"])
    spectra = _traces(t, _files(root/role, t))
    q = _data(t)
    journal = []
    for step in range(6):
        def measure(by_ring, sigma, order, phase):
            change, gauss = _poisson(t["passport"], u, by_ring.sum(0))
            check = {k: gauss[k] for k in ("r_P", "mean", "neutrality", "delta_U")}
            return u+change, dict(**check, sigma=sigma, order=order, phase=phase, number=by_ring.sum(),
                                  profile_L1=abs(by_ring-q[1]).sum(), smooth=[0.]*3, least=0.,
                                  status="conditional", reason="ok", cubic_L1=0., linear_L1=.01,
                                  reduced=0., negative=0., lost=0., sum_error=0.)
        new, first = measure(q[0], 2.5, 8, 0.)
        original, second = measure(q[1], 3., 9, .5)
        digest = _write(path/f"{step}.bin", [*q, u, original, new])
        spectral = _write(path/f"spectral-{step}.bin", spectra)
        journal.append(dict(step=step, sha256=digest, amount=0., applied=True, first=first, second=second,
                            reason="ok", guard=mass_guard(0, f["rule"]["pad"]), minimum_psd=0., jump_error=0.,
                            poisson_profile=q[0].sum(0), spectral_sha256=spectral))
        u = new
    return dict(schema="bdd-charge-v1", role=role, source=source, journal=journal, mu=f["mu"], nk=2, nz=3,
                implementation=t["source_identity"], status="conditional", reason="ok")


@pytest.fixture(scope="module")
def pair(published, tmp_path_factory):
    root = tmp_path_factory.mktemp("charge")
    shutil.copytree(published, root/"primary")
    _resume(published, root/"replay")
    for role in ("primary", "replay"):
        path = root/(role+"_charge")
        (path/"report.toml").write_bytes(_toml(_report(root, role, path)))
    return root


def test_feedback_and_restart(pair, monkeypatch, capsys):
    argv = ["results", "audit-bdd-charge", str(pair), str(pair/"primary_charge"),
            "--restart", str(pair/"replay_charge")]
    monkeypatch.setattr(sys, "argv", argv)
    cli.main()
    d = json.loads(capsys.readouterr().out)
    assert audit_bdd_charge(pair/"primary", pair/"primary_charge")["primary"] == d["primary"]
    with pytest.raises(ValueError, match="standalone source has no restart"):
        audit_bdd_charge(pair/"primary", pair/"primary_charge", restart=pair/"replay_charge")
    assert d["diagnostic_only"] and d["physical_validation"] == "pending"
    assert len(d["restart_differences"]) == 6 and all(not max(r["max_profile_L1"], r["max_potential_E0"])
                                                    for r in d["restart_differences"])
    for result in (d["primary"], d["replay"]):
        assert result["complete"] and result["same_implementation"]
        assert result["spectral_steps"] == result["feedback_steps"] == 6
        assert result["first_failure"] == dict(step=0, reason="direct_number")
        for r in result["rows"]:
            assert not r["spectrum"]["failures"]
            assert r["feedback_delta_E0"] > 0
            assert r["profiles"]["first"]["profile_L1"] == pytest.approx(4e-11)
            assert r["profiles"]["first"]["r_P_after"] < 1e-10
            assert r["profiles"]["I"]["r_P_after"] > 1e-9
            assert r["profiles"]["I"]["r_P_charge_floor"] > 1e-9


@pytest.fixture
def copy_report(pair, tmp_path):
    path = tmp_path/"report"
    shutil.copytree(pair/"primary_charge", path)
    return path, tomllib.loads((path/"report.toml").read_text())


def test_stop_before_and_after_measurement(pair, copy_report):
    path, record = copy_report
    r = record["journal"][0]
    record.update(status="unresolved", reason="moments", journal=[r])
    r.update(applied=False, reason="moments")
    del r["poisson_profile"]
    file = path/"0.bin"
    r["sha256"] = _write(file, [np.fromfile(file, "<f8")[:-6]])
    (path/"report.toml").write_bytes(_toml(record))
    result = audit_bdd_charge(pair, path)["primary"]
    assert not result["complete"] and not result["feedback_steps"] and result["spectral_steps"] == 1
    record.update(reason="extension", journal=[])
    (path/"report.toml").write_bytes(_toml(record))
    result = audit_bdd_charge(pair, path)["primary"]
    assert not result["complete"] and result["first_failure"] == dict(reason="extension", step=0)


def test_distinguish_measurement_version_from_original_and_restart(pair, copy_report):
    path, record = copy_report
    record["implementation"]["core"]["source_tree_sha256"] = "9"*64
    (path/"report.toml").write_bytes(_toml(record))
    assert not audit_bdd_charge(pair, path)["primary"]["same_implementation"]
    with pytest.raises(ValueError, match="restart identity"):
        audit_bdd_charge(pair, path, restart=pair/"replay_charge")


@pytest.mark.parametrize("kind", ["schema", "source", "length", "step", "amount", "order", "argument",
                                  "hash", "potential", "update", "spectral", "nan", "wrong_mu"])
def test_damage_and_hidden_transfer(pair, copy_report, kind):
    path, record = copy_report
    row = record["journal"][0]
    if kind == "schema":
        record["schema"] = "bdd-charge-v2"
    elif kind == "source":
        record["source"] = "0"*64
    elif kind == "length":
        record["journal"].pop()
    elif kind == "step":
        row["step"] = 1
    elif kind == "amount":
        row["amount"] = 1e-20
    elif kind == "order":
        row["first"]["order"] = 9
    elif kind == "argument":
        row["poisson_profile"] = _data(_read(pair/"primary"))[1].sum(0)
    elif kind == "hash":
        row["sha256"] = "0"*64
    elif kind == "wrong_mu":
        record["mu"] += 1e-20
    elif kind == "spectral":
        file = path/"spectral-0.bin"
        data = np.fromfile(file, "<f8")
        data[2*len(data)//5:] *= 1.01
        row["spectral_sha256"] = _write(file, [data])
    else:
        file = path/"0.bin"
        data = np.fromfile(file, "<f8")
        if kind == "nan":
            data[1] = np.nan
        else:
            data[-9 if kind == "potential" else -2] += 1e-10
        row["sha256"] = _write(file, [data])
    (path/"report.toml").write_bytes(_toml(record))
    with pytest.raises(ValueError):
        audit_bdd_charge(pair, path)


def test_spectrum_catches_changed_fill_at_constant_number(pair, copy_report):
    path, record = copy_report
    r = record["journal"][0]
    record.update(status="unresolved", reason="kinetics", journal=[r])
    file = path/"spectral-0.bin"
    data = np.fromfile(file, "<f8")
    l, v, _ = data[2*len(data)//5:].reshape(3, 2, -1, 3)
    # Перераспределение между энергиями сохраняет A, I и поправку D.
    j = np.argmax(l[0, :, 0]*v[0, :, 0])+3
    shift = .2*min(l[0, j+1, 0], v[0, j, 0])
    l[0, j:j+2, 0] += [shift, -shift]
    v[0, j:j+2, 0] -= [shift, -shift]
    r["spectral_sha256"] = _write(file, [data])
    (path/"report.toml").write_bytes(_toml(record))
    row, = audit_bdd_charge(pair, path)["primary"]["rows"]
    assert row["spectrum"]["identity"] < 1e-10
    assert "occupation" in row["failures"] and "first_reconstruction" in row["failures"]


def test_wrong_feedback_profile_with_same_number_and_potential(pair, copy_report):
    path, record = copy_report
    record.update(status="unresolved", reason="test", journal=record["journal"][:1])
    row = record["journal"][0]
    file = path/"0.bin"
    data = np.fromfile(file, "<f8")
    # Полное число и сумма по кольцам неизменны, подменена одна ячейка двух колец.
    data[0] += 1e-5
    data[3] -= 1e-5
    row["sha256"] = _write(file, [data])
    row["first"]["profile_L1"] = abs(data[:6]-data[6:12]).sum()
    (path/"report.toml").write_bytes(_toml(record))
    step, = audit_bdd_charge(pair, path)["primary"]["rows"]
    assert "first_profile" in step["failures"]
    assert "first_reconstruction" in step["failures"]
    assert step["profiles"]["first"]["worst"]["cell"] == 1


def test_unversioned_archive_needs_the_original_receipt(pair, copy_report):
    from qcl_negf_results.equilibrium_bdd_charge import _FREECELL

    path, record = copy_report
    t = _read(pair/"primary")
    f = t["matsubara"]["continuation"]
    rule = f["rule"]
    root = path.parent/"archive"
    (root/"primary").mkdir(parents=True)
    shutil.copyfile(pair/"primary/summary.toml", root/"primary/summary.toml")
    receipt = f'[outputs]\n"primary/summary.toml"="{record["source"]}"\n'.encode()
    (root/"receipt.toml").write_bytes(receipt)
    del record["schema"]
    record.update(source=_sha(receipt), script=_FREECELL, card=t["input_sha256"], kT=t["matsubara"]["kT"],
                  operator="e"*64, runner="d"*64, hashes=dict(op="e"*64), sheet=.03, n=rule["length"],
                  h=rule["step"])
    q = _data(t)
    control = record["journal"][0]["second"]
    for i, row in enumerate(record["journal"]):
        # Оба измерителя совпадают с H, чтобы сохранить исходную траекторию.
        row.update(first=control, second=control, direct=q[4].sum(), change=0., potential=f["potential"],
                   blob=_write(path/f"{i}.bin", [q[1], q[1]]), used=_write(path/f"used{i}.bin", q[2:]))
    (path/"report.toml").write_bytes(_toml(record))
    report = audit_bdd_charge(root, path)["primary"]
    with pytest.raises(ValueError, match="standalone source requires"):
        audit_bdd_charge(root/"primary", path)
    assert report["complete"] and not report["feedback_steps"]
    assert report["missing_steps"] == dict(spectrum=list(range(6)), feedback=list(range(6)))
    (root/"receipt.toml").write_bytes(receipt+b"\n")
    with pytest.raises(ValueError, match="archive source"):
        audit_bdd_charge(root, path)
