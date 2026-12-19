"""Арифметика выбранных вкладов. Узловые значения не требуются."""
from copy import deepcopy
import json
import math

import pytest

from qcl_negf_results.equilibrium_bdd_resonance import verify_resonances


def _values(x, ring=True):
    v = dict(number=x, profile=[x/4, 3*x/4], current=[x, -x/2, -x], power=-x)
    if ring:
        v["spectrum"] = [[dict(re=x, im=0.)]]
    return v


def _errors(x, ring=True):
    return dict.fromkeys(_values(0., ring), x)


def _active(k, delta, ring=True):
    return dict(ring=k, channel="total", j=3, index=-1, lo=-1., hi=0., axis="energy",
                signed=_values(delta, ring), shift=_values(-delta/2, ring), error=_errors(abs(delta)+.001, ring))


def _case(*, missing=False, pilot=False):
    # Две противоположные величины. Абсолютные ошибки 0.061 и 0.051
    # проходят по отдельности, сумма превышает общий допуск 0.08.
    wk = [.25/(4*math.pi), .75/(4*math.pi)]
    opts = dict(axis="energy", method="direct", scan=1, max_depth=3, max_evaluations=100,
                order=2, atol=.08, rtol=.01)
    controls, cells, rings = [], [], []
    for k, x, delta in ((1, 1., .06), (2, -1., -.05)):
        cap = 0 if missing and k == 2 else 3 if pilot else 100
        control = dict(j=3, k=k, options=dict(opts, max_evaluations=cap))
        controls.append(deepcopy(control))
        m = dict(step=1., wk=wk[k-1], expected=1., rule="d_energy")
        c = dict(**control, channel="total", index=-1, energy=-.5, lo=-1., hi=0., peaks=[], hints=[],
                 poles=[], unresolved=0, method="direct", measure=m, panels=[])
        g = dict(k=k, axis="energy", channel="total", count=1, atol=.08, rtol=.01)
        cells.append(c)
        rings.append(g)
        failure = dict(ring=k, channel="total", j=3, index=-1, reason="budget")
        if not cap:
            c.update(accepted=False, reason="budget", evaluations=0, fallback="budget", rule="none")
            g.update(accepted=False, reason="incomplete", first_failure=1, failure=failure, influential=[])
            continue
        m.update(weights=1., applied=1.)
        nodes = [-1., -.5, 0.] if pilot else [-1., -.5-2**-.5/2, -.5, -.5+2**-.5/2, 0.]
        weights = [.25, .5, .25] if pilot else [1/30, 4/15, 2/5, 4/15, 1/30]
        error = abs(delta)+.001
        panel = dict(lo=-1., hi=0., depth=0, nodes=nodes, weights=weights,
                     error=_errors(error), numerical_error=_errors(.001))
        c.update(accepted=not pilot, reason="budget" if pilot else "tolerance", fallback="requested",
                 evaluations=3 if pilot else 14, rule="trapezoid" if pilot else "clenshaw_curtis",
                 panels=[panel], signed=_values(delta), value=_values(x), error=_errors(error),
                 numerical_error=_errors(.001))
        if k == 2:
            c["value"]["spectrum"][0][0]["re"] = 1.
        g.update(value=deepcopy(c["value"]), accepted=not pilot, reason="incomplete" if pilot else "tolerance",
                 error=_errors(error), numerical_error=_errors(.001), remainder=_errors(0.),
                 influential=[_active(k, delta)])
        if pilot:
            g.update(first_failure=1, failure=failure)
            g["influential"][0].pop("shift")
        else:
            c.update(shift=_values(-delta/2))
    combined = dict(axis="energy", channels=["total"], count=2, atol=.08, rtol=.01, accepted=False)
    if missing:
        partial = dict(count=1, value=_values(1., False), error=_errors(.061, False), remainder=_errors(0., False),
                       numerical_error=_errors(.001, False), influential=[_active(1, .06, False)])
        combined.update(reason="incomplete", first_failure=2, failure=deepcopy(rings[1]["failure"]),
                        influential=[], partial=partial)
    else:
        combined.update(reason="total", value=_values(0., False), error=_errors(.112, False),
                        numerical_error=_errors(.002, False), remainder=_errors(0., False),
                        influential=[_active(1, .06, False), _active(2, -.05, False)])
        if pilot:
            combined.update(reason="incomplete", first_failure=1, failure=deepcopy(rings[0]["failure"]))
            for p in combined["influential"]:
                p.pop("shift")
    report = dict(accepted=False, scope="selected_cells_at_fixed_sources", channel_scope="combined_sources_only",
                  spectrum_scope="per_ring", cells=cells, by_axis_and_ring=rings, by_axis=[combined])
    return dict(rule=dict(first=-3, length=5, step=1., phase=.5), dimensions=dict(cells=2, rank=1, rings=2),
                bdd_layout=dict(axes=dict(k=dict(nodes=[0., 1.], weights=wk))),
                replay=dict(mode="step", controls=controls), resonances=report)


def test_opposite_currents():
    t = _case()
    result = verify_resonances(t)
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["verified"] and not result["accepted"] and result["physical_validation"] == "pending"
    assert all(r["accepted"] for r in result["by_axis_and_ring"])
    g, = result["by_axis"]
    assert g["error"]["current"] == pytest.approx(.112) and g["reason"] == "total"
    assert g["influential"][0]["index"] == -1 and "spectrum" not in g["error"]
    # Одновременное изменение порога меняет решение только после пересчёта.
    for obj in [*t["replay"]["controls"], *t["resonances"]["cells"]]:
        obj["options"]["atol"] = .12
    for obj in [*t["resonances"]["by_axis_and_ring"], *t["resonances"]["by_axis"]]:
        obj["atol"] = .12
    with pytest.raises(ValueError, match="group decision"):
        verify_resonances(t)
    t["resonances"]["by_axis"][0].update(reason="tolerance", accepted=True)
    t["resonances"]["accepted"] = True
    assert verify_resonances(t)["accepted"]


def test_partial_and_pilot():
    t = _case(missing=True)
    g, = verify_resonances(t)["by_axis"]
    assert not g["accepted"] and g["reason"] == "incomplete" and g["failure"]["ring"] == 2
    assert g["measured"] == 1 and g["count"] == 2
    t["resonances"]["by_axis"][0]["partial"]["accepted"] = True
    with pytest.raises(ValueError):
        verify_resonances(t)
    t = _case(pilot=True)
    g, = verify_resonances(t)["by_axis"]
    assert g["measured"] == 2 and g["reason"] == "incomplete" and g["failure"]["ring"] == 1
    t["resonances"]["cells"][0]["accepted"] = True
    with pytest.raises(ValueError):
        verify_resonances(t)
    t = _case(pilot=True)
    for request in (t["resonances"]["cells"][0], t["replay"]["controls"][0]):
        request["options"]["max_evaluations"] = 100
    with pytest.raises(ValueError, match="evaluation count"):
        verify_resonances(t)


def test_pole_control_belongs_to_whole_cell():
    t = _case()
    r = t["resonances"]
    c = r["cells"][0]
    for request in (c, t["replay"]["controls"][0]):
        request["options"]["method"] = "auto"
    # Добавочная абсолютная оценка 0.013 + 0.001 относится к обеим
    # квадратурам целиком и не заменяет оценку прямого правила.
    c.update(poles=[dict(re=-.5, im=.5)], fallback="none", method="poles", rule="gauss", evaluations=20,
             rule_candidate=dict(nodes=[-.9, -.6, -.4, -.1], weights=[.25]*4),
             signed=_values(.013), shift=_values(-.0065), error=_errors(.075), numerical_error=_errors(.002))
    for ring, g in ((True, r["by_axis_and_ring"][0]), (False, r["by_axis"][0])):
        g["influential"].append(_active(1, .013, ring))
        g.update(error=_errors(.075 if ring else .126, ring), numerical_error=_errors(.002 if ring else .003, ring))
    assert verify_resonances(t)["by_axis"][0]["error"]["power"] == pytest.approx(.126)
    c["unresolved"] = 1
    with pytest.raises(ValueError):
        verify_resonances(t)


def test_eight_influential_and_remainder():
    t = _case()
    r = t["resonances"]
    c, ring, both = r["cells"][0], r["by_axis_and_ring"][0], r["by_axis"][0]
    for request in (c, t["replay"]["controls"][0]):
        request["options"].update(max_depth=4, max_evaluations=344)
    c["evaluations"] = 344
    proto, = c["panels"]
    c["panels"] = []
    ring["influential"] = []
    both["influential"].pop(0)
    for i in range(16):
        a = -1+i/16
        c["panels"].append(dict(lo=a, hi=a+1/16, depth=4, error=_errors(.061/16),
                                 numerical_error=_errors(.001/16), weights=[x/16 for x in proto["weights"]],
                                 nodes=[a+(1+x)/16 for x in proto["nodes"]]))
        for g in (ring, both):
            if len(g["influential"]) < 8:
                v = _active(1, .06/16, g is ring)
                v.update(lo=a, hi=a+1/16, error=_errors(.061/16, g is ring))
                g["influential"].append(v)
    ring["remainder"] = _errors(8*.061/16)
    both["remainder"] = _errors(9*.061/16, False)
    summary, = verify_resonances(t)["by_axis"]
    assert len(summary["influential"]) == 8 and summary["influential"][0]["ring"] == 2
    assert summary["remainder"]["current"] == pytest.approx(.061*9/16)
    both["remainder"]["current"] = 0.
    with pytest.raises(ValueError, match="remainder"):
        verify_resonances(t)


@pytest.mark.parametrize("path", [
    "cells.1.j", "cells.0.index", "cells.1.energy", "cells.0.lo", "cells.0.measure.wk",
    "cells.0.measure.applied", "cells.0.evaluations", "cells.0.options.max_depth",
    "cells.0.panels.0.lo", "cells.0.panels.0.weights.1", "cells.0.panels.0.nodes.1",
    "cells.0.panels.0.depth", "cells.1.panels.0.error.power", "cells.0.signed.number",
    "cells.0.shift.current.0", "cells.0.value.spectrum.0.0.im", "cells.0.value.profile.1",
    "by_axis_and_ring.0.value.spectrum.0.0.re", "by_axis_and_ring.0.influential.0.signed.spectrum.0.0.re",
    "by_axis_and_ring.0.influential.0.ring", "by_axis_and_ring.1.error.current",
    "by_axis.0.value.power", "by_axis.0.numerical_error.profile", "by_axis.0.error.current",
    "by_axis.0.influential.0.signed.power", "by_axis.0.influential.0.lo", "by_axis.0.influential.1.j",
    "by_axis.0.influential.0.index", "by_axis.0.remainder.number", "by_axis.0.count", "by_axis.0.rtol",
])
def test_changed_quantity(path):
    t = _case()
    data = t["resonances"]
    *prefix, last = [int(k) if k.isdecimal() else k for k in path.split(".")]
    for k in prefix:
        data = data[k]
    data[last] += .01
    with pytest.raises(ValueError):
        verify_resonances(t)


@pytest.mark.parametrize("bad", ["order", "spectrum", "channel", "duplicate", "signed", "by_axis"])
def test_wrong_scope_or_rank(bad):
    t = _case()
    r = t["resonances"]
    if bad == "order":
        r["by_axis"][0]["influential"].reverse()
    elif bad == "spectrum":
        r["by_axis"][0]["value"]["spectrum"] = []
    elif bad == "channel":
        r["cells"][0]["channel"] = "LO"
    elif bad == "duplicate":
        r["cells"].append(deepcopy(r["cells"][0]))
        t["replay"]["controls"].append(deepcopy(t["replay"]["controls"][0]))
    elif bad == "signed":
        r["cells"][0].pop("signed")
    else:
        r.pop("by_axis")
    with pytest.raises(ValueError):
        verify_resonances(t)


def test_old_report_metadata_only():
    t = _case()
    r = t["resonances"]
    for k in ("channel_scope", "spectrum_scope", "by_axis"):
        del r[k]
    with pytest.raises(ValueError):
        verify_resonances(t)
    for c in r["cells"]:
        del c["measure"], c["channel"]
    result = verify_resonances(t)
    assert not result["verified"] and "accepted" not in result


_CHANNELS = ["LO", "acoustic", "impurity", "IFR", "alloy"]


def _comparison_case(*, missing=False, scale=5.):
    t = _case(missing=missing)
    t["channels"] = list(_CHANNELS)
    t["replay"]["compare_update"] = True
    used = t["resonances"]
    for entry in [*t["replay"]["controls"], *used["cells"]]:
        entry["options"]["atol"] = 1.
    for g in [*used["by_axis_and_ring"], *used["by_axis"]]:
        g["atol"] = 1.
    if not missing:
        used["accepted"] = True
        used["by_axis"][0].update(accepted=True, reason="tolerance")
    updated, injections = deepcopy(used), deepcopy(used)
    injections.update(cells=[], by_axis_and_ring=[], channel_scope="separate_contributions")
    changes = []
    for i, x in enumerate((1., -1.)):
        def response(factor):
            v = _values(x*factor)
            v["spectrum"][0][0]["re"] = factor
            return v

        change = dict(k=i+1, j=3, axis="energy", original=response(.25), source_error=1.e-14)
        if "value" in used["cells"][i]:
            updated["cells"][i]["value"] = response(scale)
            updated["by_axis_and_ring"][i]["value"] = response(scale)
            change.update(measurement_change=response(.75), solution_change=response(scale-1.))
        changes.append(change)
        for channel in _CHANNELS:
            injections["cells"].append(dict(deepcopy(used["cells"][i]), channel=channel))
        for channel in sorted(_CHANNELS):
            group = dict(deepcopy(used["by_axis_and_ring"][i]), channel=channel)
            for active in group["influential"]:
                active["channel"] = channel
            if "failure" in group:
                group["failure"]["channel"] = channel
            injections["by_axis_and_ring"].append(group)
    both = injections["by_axis"][0]
    both.update(count=10, channels=sorted(_CHANNELS))
    active = [dict(_active(1, .06, False), channel=ch) for ch in _CHANNELS]
    if missing:
        updated["by_axis"][0]["partial"]["value"] = _values(scale, False)
        both["failure"]["channel"] = "LO"
        both["first_failure"] = 6
        both["partial"].update(count=5, influential=active, value=_values(5., False),
                               error=_errors(.305, False), numerical_error=_errors(.005, False))
    else:
        active.extend(dict(_active(2, -.05, False), channel=ch) for ch in _CHANNELS[:3])
        both.update(influential=active, remainder=_errors(.102, False), error=_errors(.56, False),
                    numerical_error=_errors(.01, False))
    used["comparison"] = dict(scope="one_full_update", accepted=not missing, updated=updated,
                              injections=injections, changes=changes)
    return t


def test_five_channels_and_full_update():
    t = _comparison_case(scale=5.02)
    before = deepcopy(t)
    result = verify_resonances(t)
    assert t == before and json.loads(json.dumps(result, allow_nan=False)) == result
    comparison = result["comparison"]
    assert comparison["accepted"] and comparison["injections"]["cells"] == 10
    assert len(comparison["injections"]["by_axis_and_ring"]) == 10
    combined, = comparison["injections"]["by_axis"]
    assert combined["error"]["number"] == pytest.approx(.56)
    assert combined["channels"] == sorted(_CHANNELS) and "spectrum" not in combined["error"]
    assert [a["channel"] for a in combined["influential"][:5]] == _CHANNELS
    a, b = comparison["changes"]
    assert a["measurement_change"]["number"] == .75 and b["measurement_change"]["number"] == -.75
    assert b["solution_change"]["current"][0] == pytest.approx(-4.02)
    assert a["injection_gap"]["spectrum"] == pytest.approx(.02)
    assert a["injection_error_sum"]["spectrum"] == pytest.approx(.366)


def test_partial_comparison():
    t = _comparison_case(missing=True)
    comp = verify_resonances(t)["comparison"]
    assert not comp["accepted"]
    g, = comp["injections"]["by_axis"]
    assert g["measured"] == 5 and g["failure"]["channel"] == "LO" and not g["accepted"]
    change = comp["changes"][1]
    assert not {"solution_change", "measurement_change", "injection_gap"} & change.keys()
    t["resonances"]["comparison"]["changes"][1]["solution_change"] = _values(0.)
    with pytest.raises(ValueError, match="availability"):
        verify_resonances(t)


def test_only_combined_injections_fail():
    t = _comparison_case()
    comp = t["resonances"]["comparison"]
    for opt in t["replay"]["controls"]:
        opt["options"]["atol"] = .2
    for report in (t["resonances"], comp["updated"], comp["injections"]):
        for cell in report["cells"]:
            cell["options"]["atol"] = .2
        for g in [*report["by_axis"], *report["by_axis_and_ring"]]:
            g["atol"] = .2
    comp["accepted"] = comp["injections"]["accepted"] = False
    comp["injections"]["by_axis"][0].update(accepted=False, reason="total")
    result = verify_resonances(t)
    assert result["accepted"] and result["comparison"]["updated"]["accepted"]
    assert not result["comparison"]["accepted"]


@pytest.mark.parametrize("bad", [
    "selector", "accepted", "scope", "channels", "order", "channel_scope", "ring", "axis", "j", "source",
    "original", "measurement", "solution", "missing", "injection_error", "mixed_spectrum",
])
def test_bad_update(bad):
    t = _comparison_case()
    comp = t["resonances"]["comparison"]
    inj, change = comp["injections"], comp["changes"][0]
    if bad == "selector":
        t["replay"]["compare_update"] = False
    elif bad == "accepted":
        comp["accepted"] = False
    elif bad == "scope":
        comp["scope"] = "same_state"
    elif bad == "channels":
        t["channels"].reverse()
    elif bad == "order":
        inj["cells"][0], inj["cells"][1] = inj["cells"][1], inj["cells"][0]
    elif bad == "channel_scope":
        inj["channel_scope"] = "combined_sources_only"
    elif bad == "ring":
        inj["by_axis_and_ring"][0]["channel"] = "total"
    elif bad == "axis":
        change["axis"] = "k2"
    elif bad == "j":
        change["j"] = -1
    elif bad == "source":
        change["source_error"] = 1.01e-10
    elif bad == "original":
        change["original"]["power"] *= -1
    elif bad == "measurement":
        change["measurement_change"]["profile"][1] *= -1
    elif bad == "solution":
        change["solution_change"]["spectrum"][0][0]["im"] = .01
    elif bad == "missing":
        change.pop("solution_change")
    elif bad == "injection_error":
        inj["by_axis"][0]["error"]["current"] = 0.
    else:
        inj["by_axis"][0]["value"]["spectrum"] = []
    with pytest.raises(ValueError):
        verify_resonances(t)
