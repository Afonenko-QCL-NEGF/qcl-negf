"""Конечная мера адаптивного нуля. Данные разных сегментов не склеиваются."""
from __future__ import annotations

from .equilibrium import _read_modes, _require
from .equilibrium_bdd_integral import held_terms, projected
from .equilibrium_bdd_replay import _MATRIX
from .equilibrium_bdd_zero_arrays import ROLES, matrix, record


def _samples(root, result, measure, role, row):
    last = result["history"][-1]
    nodes = last["energy"]["nodes"]
    rank, count = measure["rank"], measure["length"]
    k = len(row["axes"][role]["wk"])
    shape = (rank, rank, count, k)
    for phase, weight in zip(row["energy"]["nodes"], row["energy"]["weights"], strict=True):
        j = nodes.index(phase)+1
        prefix = f"zero_{role}_proposal_previous_{j}_"
        g, l = [matrix(root, result["state_files"], prefix+key, shape) for key in ("G", "L")]
        yield weight, g, l


def _observable(root, result, measure, frame, role, row, state):
    last = result["history"][-1]
    if measure["rank"] != measure["cells"]:
        return None
    if row is last:
        relation = "same_row"
    else:
        earlier = state.get("earlier_measure_on_last_arrays")
        if not (earlier and earlier["round"] == row["round"] and row["step"] == last["step"] == 0):
            return None
        support = {r["phase"] for r in state["support_map"] if r["support_round"] == row["round"]}
        _require(support == set(row["energy"]["nodes"]) and row["edges"] == last["edges"],
                 "BDD missing common phases")
        relation = "same_support_on_last_arrays"
    diag = row["diagnostics"][role]
    wk = row["axes"][role]["wk"]
    integral = projected(_samples(root, result, measure, role, row), wk, measure, frame,
                         diag["number"], direct=diag["profile"])
    for value, reference in zip(integral["sampled_spectrum"], diag["error"], strict=True):
        _require(max(abs(x-reference) for x in value["interval"]) <= _MATRIX, "BDD adaptive spectral norm")
    return dict(relation=relation, matrix_round=last["round"], matrix_step=last["step"], **integral)


def recorded_zero(roots, report):
    m = report["measure"]
    failures, out, checked = [], [], {}
    for root, item in zip(roots, report["segments"], strict=True):
        t, sha = record(root/"summary.toml", item["summary_sha256"])
        data = t["matsubara"]["adaptive_zero"]
        frame = _read_modes(root, t, "bdd_frame", (m["cells"], m["rank"]), real=True)
        for row in data["history"]:
            key = row["round"], row["step"]
            if key in checked:
                # audit_bdd_zero уже проверил тождество общей строки и файлов конечного состояния.
                continue
            _require(not row["replay"], "BDD replay cannot be a new measurement")
            checked[key] = sha
            observations = {}
            for role in ROLES:
                diag = row["diagnostics"][role]
                terms = held_terms(diag["independent"]["rows"])
                sample = _observable(root, data, m, frame, role, row, item["last_state"][role])
                if sample is not None and sample["relation"] == "same_row":
                    if sample["direct_number"]["comparison"] == "outside":
                        failures.append("zero_direct_number")
                if any(term["comparison"] == "outside" for term in terms.values()):
                    failures.append("zero_held_out_recorded_terms")
                observations[role] = dict(recorded_integrals=sample, held_out_recorded_terms=terms)
            out.append(dict(round=key[0], step=key[1], summary_sha256=sha, roles=observations))
    _require(len(out) == report["distinct_measurements"], "BDD adaptive coverage")
    return out, failures
