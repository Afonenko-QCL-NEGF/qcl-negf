"""Проверка цепочки по уже независимо полученным сводкам."""
from copy import deepcopy
from shutil import copytree
import tomllib

import pytest

from test_equilibrium_bdd_causal_zero import _mass, _publish
from qcl_negf_results.equilibrium_bdd_causal_chain import audit_causal_chain
from qcl_negf_results.equilibrium_bdd_causal_zero import _controls, _options


def _case(root):
    seed = "c"*64
    versions = dict(tree_verified=True, core_revision="e"*40)
    cfg = dict(rank=3, rings=2)
    rule = dict(step=.125, first=-8, length=16, phase=.5, pad=2)
    nodes = [dict(phase=(j+.5)/48-.5, weight=1/48) for j in range(48)]
    transfer = dict(stride=0, correction=False, passed=True, rows=[
        dict(j=j, phase=.5+v["phase"], tile=15, passed=True, density=0., rn=0., rp=0., power=0., current=0.)
        for j, v in enumerate(nodes, 1)])
    common = dict(process="completed", physical_validation="pending")
    fields = dict(common, configuration=cfg, rule=rule, nodes=nodes, restart_sha256=seed, input_sha256="b"*64,
                  versions=versions, toolchain={}, source_identity={}, mode_endian="little",
                  discrete_stationary=False, discrete_residual_limit=1.e-8)
    plan = _publish(root, dict(versions=versions, configuration=cfg, input_sha256="b"*64), "check.toml")
    (root/"fine").mkdir()
    prior = _publish(root/"fine", dict(fields, causal=_controls(_options("fine", 48, 0)), fresh_mu=.3))
    summaries = dict(seed=seed, fine=prior)
    index = _publish(root, dict(common, summaries=summaries, replayed=True, first_failure="direct_number"))
    origin = dict(common, kind="bdd_causal_zero", diagnostic_only=True, versions=versions,
                  replayed=True, failure_agrees=True, first_failure="direct_number", summaries=summaries,
                  independent_first_failure="direct_number", summary_sha256=index, plan_sha256=plan,
                  input_sha256="b"*64)
    metrics = dict(I=1., L1=0., rP=0., psd=.2, kms=0., width=.01)
    steps = []
    for j in range(6):
        path = root/str(j)
        path.mkdir()
        op = _controls(_options("prepared" if not j else "free", 48, 0))
        report = dict(kind="bdd_causal_step", diagnostic_only=True, physical_validation="pending", controls=op,
                      rule=rule, source_sha256=seed, used_mu_E0=.2, result=dict(metrics=deepcopy(metrics)))
        files = {f"bdd_{name}_{key}": dict(sha256=f"{3*i+k:064x}") for k, key in enumerate(("n", "p", "U"))
                 for name, i in [("used", j), ("fresh", j+1)]}
        row = dict(fields, causal=op, metrics=dict(metrics, roots=int(j == 0)), previous_sha256=prior,
                   used_mu=.2, fresh_mu=.2, mode_files=files, currents={}, causal_sha256=str(j)*64)
        if not j:
            log = [dict(j=i, accepted=False, extra=False, c=[1.]) for i in range(1, 7)]
            row["preparation"] = report["preparation"] = dict(initial_mu=.3, log=log)
            prepared = path, report
        else:
            row["transfer"] = report["transfer"] = transfer
        prior = report["summary_sha256"] = _publish(path, row)
        if j:
            mass = path/"mass"
            mass.mkdir()
            _mass(mass)
            doc = tomllib.loads((mass/"summary.toml").read_text())
            digest = _publish(mass, dict(doc, causal_sha256=row["causal_sha256"]))
            steps.append((path, report, digest))
    replay = copytree(steps[0][0], root/"replay")
    return root, origin, prepared, replay, steps


def test_chain(tmp_path):
    args = _case(tmp_path)
    result = audit_causal_chain(*args)
    assert result["free_steps"] == 5 and result["diagnostic_only"]
    assert result["physical_validation"] == "pending" and result["initial_failure"] == "direct_number"
    assert all(not x["stationary"] and x["mass"]["status"] == "conditional" for x in result["steps"])


@pytest.mark.parametrize("damage", ["repeat", "swap", "mu", "number", "mass", "count", "replay", "source", "field"])
def test_reject_broken_chain(tmp_path, damage):
    args = _case(tmp_path)
    _, origin, _, replay, steps = args
    if damage == "repeat":
        steps[1] = steps[0]
    elif damage == "swap":
        steps[1], steps[2] = steps[2], steps[1]
    elif damage == "mu":
        steps[1][1]["used_mu_E0"] += 1.e-14
    elif damage == "number":
        steps[1][1]["result"]["metrics"]["I"] -= 1.e-5
    elif damage == "mass":
        steps[1] = (*steps[1][:2], steps[0][2])
    elif damage == "count":
        steps.pop()
    elif damage == "source":
        origin["input_sha256"] = "9"*64
    else:
        path = replay if damage == "replay" else steps[-1][0]
        row = tomllib.loads((path/"summary.toml").read_text())
        row["mode_files"]["bdd_used_p"]["sha256"] = "7"*64
        sha = _publish(path, row)
        if damage == "field":
            steps[-1][1]["summary_sha256"] = sha
    with pytest.raises(ValueError):
        audit_causal_chain(*args)
