"""Учёт F, Jv и всех проб линейного поиска при полевой подготовке transfer_newton."""
import math

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical

WARMUP = 224
_OPTIONS = dict(outer=32, krylov=128, linear_rtol=.03, backtracks=12)
_LIMIT = 1.e-11
_METRICS = {"I", "wn", "wp", "width", "dU", "rP", "mean"}
_TRANSFER = _METRICS | {"after", "amount", "extension"}
_ROW = {"outer", "step", "accepted", "alpha", "previous", "merit", "metrics", "number_growth", "clip_max",
        "scales", "gmres", "trials", "f_calls", "jv_calls", "calls"}
_TRIAL = {"alpha", "accepted", "valid", "clipped", "amount", "clip_max", "clip_relative", "calls"}
_SUMMARY = {"warmup", "budget", "calls", "f_calls", "jv_calls", "status", "reason", "accepted",
            "initial", "metrics", "merit", "history", *_OPTIONS}


def _finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def _equal(a, b, label):
    _require(_finite(a) and math.isclose(a, b, rel_tol=2.e-14, abs_tol=0.), "modular Newton "+label)


def _metrics(m, *, warm=False):
    _require(isinstance(m, dict) and m.keys() == (_TRANSFER if warm else _METRICS)
             and all(map(_finite, m.values())) and min(m[k] for k in ("wn", "wp", "width", "dU", "rP")) >= 0,
             "modular Newton metrics")
    return max(m["wn"], m["wp"], m["width"], m["dU"], m["rP"], abs(m["mean"]), abs(1.-m["I"]))


def _measurable(m):
    return m["I"] > 0 and math.isfinite(1./m["I"])


def _clip(x, limit):
    n = x["clipped"]
    _require(type(n) is int and 0 <= n <= limit and _finite(x["amount"]) and x["amount"] >= 0
             and (n > 0 or x["amount"] == 0.), "modular Newton correction")


def _warmup(t, limit):
    """Проверка полевого переноса. Его последняя строка предшествует смешиванию."""
    depth = max(1, t["request"].get("history", 0))
    for row in t["preparation"]:
        m, mix = row["metrics"], row["mixing"]
        _metrics(m, warm=True)
        amount, extension, before = m["amount"], m["extension"], m["I"]
        _require(abs(m["after"]-1.) <= 1.e-10 and 0 <= extension <= 1
                 and (not extension or amount == -1.), "modular Newton transfer number")
        if abs(before-1.) <= 1.e-14:
            _equal(amount, 0., "transfer identity")
        elif before > 1.:
            _equal(amount, (before-1.)/before, "transfer surplus")
        else:
            _require(-1. <= amount < 0., "modular Newton transfer shortage")
        expected = {"clipped", "amount", "peak", "coeff"}
        if "anderson" in t["request"]:
            expected.add("joint")
        elif "failure" in mix:
            expected.add("failure")
            _require(mix["failure"] is True and mix["peak"] == 1.
                     and mix["coeff"] == [0.]*(len(mix["coeff"])-1)+[1.], "modular Newton rescue")
        _require(mix.keys() == expected, "modular Newton mixing fields")
        _clip(mix, limit)
        coeff, peak = mix["coeff"], mix["peak"]
        _require(type(coeff) is list and len(coeff) == min(row["step"], depth)
                 and all(map(_finite, coeff)) and abs(math.fsum(coeff)-1.) <= 1.e-10 and _finite(peak),
                 "modular Newton mixing")
        if peak > 50.:
            _require(coeff == [0.]*(len(coeff)-1)+[1.], "modular Newton mixing fallback")
        else:
            _equal(peak, max(map(abs, coeff)), "mixing peak")
    return max(m["wn"], m["wp"], m["width"], m["dU"], m["rP"], abs(m["I"]-1.)) <= _LIMIT


def _gmres(info, previous, depth):
    _require(isinstance(info, dict) and {"iterations", "stop"} <= info.keys(), "modular Newton GMRES")
    it, stop = info["iterations"], info["stop"]
    _require(type(it) is int and 0 <= it <= depth, "modular Newton GMRES iterations")
    if stop == "linear_failure":
        _require(info.keys() == {"iterations", "stop"}, "modular Newton failed direction")
        return it, stop
    fields = {"base", "ratio", "raw", "number", "bordered"}
    _require(info.keys() == fields | {"iterations", "stop"} and all(_finite(info[k]) for k in fields)
             and min(info[k] for k in fields-{"number"}) >= 0, "modular Newton GMRES residuals")
    if stop == "border_cancelled":
        _require(it == 0 and info["ratio"] == 1., "modular Newton cancelled direction")
        _equal(info["number"], 1.-previous["I"], "cancelled number")
        _equal(info["base"], math.hypot(info["raw"], info["number"]), "cancelled base")
        return it, stop
    _require(it >= 1 and info["base"] >= abs(1.-previous["I"]) and info["base"] > 0.,
             "modular Newton GMRES base")
    _equal(info["ratio"], math.hypot(info["raw"], info["number"])/info["base"], "GMRES ratio")
    ready = info["ratio"] <= _OPTIONS["linear_rtol"]
    _require((stop == "linear_tolerance" and ready) or (not ready and
             (stop == "invariant_space" or (stop == "krylov_limit" and it == depth))),
             "modular Newton GMRES stop")
    return it, None


def _trial(x, cut, calls, previous, merit, limit):
    _require(isinstance(x, dict) and _TRIAL <= x.keys() and type(x["valid"]) is bool
             and type(x["accepted"]) is bool and type(x["calls"]) is int
             and identical(x["alpha"], math.ldexp(1., -cut)), "modular Newton trial")
    _clip(x, limit)
    _require(_finite(x["clip_relative"]) and 0 <= x["clip_relative"] <= 1.
             and _finite(x["clip_max"]) and x["clip_max"] >= 0.
             and (x["clip_max"] > 0.) == (x["clipped"] > 0)
             and (x["clipped"] or x["clip_relative"] == 0.), "modular Newton trial clipping")
    if not x["valid"]:
        # Построение самой пробы может прерваться до вызова F.
        _require(x.keys() == _TRIAL | {"reason"} and isinstance(x["reason"], str) and x["reason"].strip()
                 and not x["accepted"] and (x["calls"] == calls+1 or (x["calls"] == calls and not x["clipped"])),
                 "modular Newton failed trial")
        return
    _require(x.keys() == _TRIAL | {"metrics", "merit", "number_growth", "measurable"}
             and x["calls"] == calls+1, "modular Newton F count")
    m = x["metrics"]
    new = _metrics(m)
    _equal(x["merit"], new, "trial merit")
    _equal(x["number_growth"], abs(m["I"]-1.)-abs(previous["I"]-1.), "trial number growth")
    measurable = _measurable(m)
    improved = measurable and new < merit and (new <= (1.-1.e-4*x["alpha"])*merit or new <= _LIMIT)
    _require(x["measurable"] is measurable and x["accepted"] is improved, "modular Newton trial decision")


def _stop(m, merit, remaining):
    if merit <= _LIMIT:
        return "prepared"
    if not _measurable(m):
        return "zero_number"
    return "budget" if remaining < 2 else None


def _counts(saved, f, jv):
    _require(identical(saved["f_calls"], f) and identical(saved["jv_calls"], jv)
             and identical(saved["calls"], f+jv), "modular Newton counters")


def _audit(t, newton, ready, limit):
    a = t["axes"]
    warm, budget = newton["warmup"], newton["budget"]
    history = newton["history"]
    _require(type(history) is list and len(history) <= _OPTIONS["outer"], "modular Newton outer count")
    previous = newton["initial"]
    skip = ready or budget == 0
    merit = _metrics(previous, warm=skip)
    f, jv, accepted, attempts, invalid = 0, 0, 0, 0, 0
    if skip:
        _require(identical(previous, t["preparation"][-1]["metrics"]), "modular Newton skipped state")
        status = "warmup_ready" if ready else "warmup_only"
    else:
        # Начальная сырая проверка уже расходует один вызов.
        f = 1
        status = _stop(previous, merit, budget-f)
    for outer, row in enumerate(history, 1):
        _require(status is None and isinstance(row, dict) and row.keys() == _ROW
                 and identical(row["outer"], outer) and type(row["accepted"]) is bool,
                 "modular Newton outer step")
        _equal(row["previous"], merit, "previous merit")
        scales = row["scales"]
        _require(isinstance(scales, dict) and scales.keys() == {"n", "p", "U"}
                 and all(_finite(v) and v > 0 for v in scales.values()) and scales["U"] >= a["kT"],
                 "modular Newton scales")
        depth = min(_OPTIONS["krylov"], 2*a["nz"]*a["ne"]*a["nk"]+a["nz"], budget-f-jv-1)
        it, status = _gmres(row["gmres"], previous, depth)
        jv += it
        trials = row["trials"]
        _require(type(trials) is list and bool(trials) == (status is None)
                 and len(trials) <= _OPTIONS["backtracks"]+1, "modular Newton line search")
        decision, alpha, peak, new = False, 0., 0., previous
        for cut, trial in enumerate(trials):
            _require(not decision and f+jv < budget, "modular Newton excess trial")
            _trial(trial, cut, f+jv, previous, merit, limit)
            attempts += 1
            invalid += int(not trial["valid"])
            f = trial["calls"]-jv
            peak = max(peak, trial["clip_max"])
            decision = trial["accepted"]
            if decision:
                alpha, new = trial["alpha"], trial["metrics"]
                accepted += 1
        _counts(row, f, jv)
        _require(identical(row["step"], warm+f+jv) and row["accepted"] is decision
                 and identical(row["metrics"], new), "modular Newton retained state or step")
        _equal(row["alpha"], alpha, "retained alpha")
        _equal(row["number_growth"], abs(new["I"]-1.)-abs(previous["I"]-1.), "number growth")
        _equal(row["clip_max"], peak, "peak correction")
        previous, merit = new, _metrics(new)
        _equal(row["merit"], merit, "retained merit")
        if decision:
            status = _stop(new, merit, budget-f-jv)
        elif trials:
            _require(f+jv == budget or len(trials) == _OPTIONS["backtracks"]+1,
                     "modular Newton truncated line search")
            status = "budget" if f+jv == budget else "line_search_failed"
    if status is None:
        _require(len(history) == _OPTIONS["outer"], "modular Newton early stop")
        status = "outer_limit"
    _counts(newton, f, jv)
    _require(newton["status"] == status and isinstance(newton["reason"], str) and newton["reason"].strip()
             and identical(newton["metrics"], previous) and identical(newton["accepted"], accepted),
             "modular Newton verdict")
    _equal(newton["merit"], merit, "final merit")
    return dict(status=status, warmup=warm, budget=budget, calls=f+jv, f_calls=f, jv_calls=jv,
                outer=len(history), accepted=accepted, trials=attempts, rejected=attempts-accepted,
                invalid=invalid, merit=merit, intermediate_matrices_replayed=False)


def verify_newton(t):
    """Проверить арифметику записанных проб и стык с первой полной свободной подстановкой."""
    n, req, model = t["newton"], t["request"], t["model"]
    _require(t["shift"] != 0 and model["id"] in ("M5", "M6", "M7", "M8") and model["covariance"] == "D"
             and model["representation"] == "bdd_coordinates" and req.get("backend", "band") == "band"
             and req.get("accelerator") == "diagonal", "modular Newton model")
    groups = t["groups"]
    _require(identical(groups["groups"], 1) and identical(groups["rings"]["groups"], 1)
             and groups["rings"]["split"] is False, "modular Newton connected groups")
    warm = len(t["preparation"])
    _require(isinstance(n, dict) and n.keys() == _SUMMARY and all(identical(n[k], v) for k, v in _OPTIONS.items())
             and identical(n["warmup"], warm) and identical(n["budget"], req["steps"]-warm),
             "modular Newton settings or budget")
    limit = 2*t["axes"]["ne"]*t["axes"]["nk"]
    ready = _warmup(t, limit)
    report = _audit(t, n, ready, limit)
    # При пропуске Ньютона последняя строка разогрева относится к состоянию
    # до смешивания, поэтому её нельзя приравнивать к первой свободной.
    mismatch = {}
    maximum = None
    if report["calls"]:
        first = t["checks"][0]["metrics"]
        errors = {key: abs(first[key]-n["metrics"][key]) for key in sorted(_METRICS)}
        maximum = max(errors.values())
        mismatch = {key: delta for key, delta in errors.items() if delta > 1.e-10}
    report.update(first_free_error=maximum, first_free_mismatches=mismatch,
                  diagnostic_failures=["newton_first_free"] if mismatch else [])
    return report
