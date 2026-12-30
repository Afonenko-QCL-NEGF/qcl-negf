"""Независимые инварианты именованной диагностической серии V843 при 140 К."""
import math

from .equilibrium import _gauss_panels, _require, _same
from .equilibrium_bdd_checkpoint import identical
from .modular_models import II_IDS


_FINE = {"S3": (192, 12), "M6": (256, 9)}
_FAMILY = {"S4": "S3", "S5": "S3", "M7": "M6", "M8": "M6"}
_PREVIEW = _FINE.keys() | _FAMILY.keys() | II_IDS
_WINDOW = dict(energy_lo_min=-8, energy_lo_max=36)
_CELLS = [1, 2, 1, 1, 1, 2, 1, 2]
_FACES = [0., 4.4, 10.65, 11.74, 18.39, 20.67, 29.15, 30.06, 36.16]
_PROFILE = dict(schema="qcl-v843-phase-profile/v1", base="modular-140K.toml", points=[0, -1, 1, 27, 35],
                unit_mV=.5734375, offgrid=3, gamma_degree=7, thermal_free=5, field_free=8, exchange=.01, **_WINDOW)


def _profile_table(plan):
    # Только оси и бюджет общие. Каналы и родителя сверяем по точной модели.
    # В архивных индексах без версии уточнённая мера была только у S3 и M6.
    name = plan["model"]
    return _FAMILY.get(name, name) if identical(plan.get("series_version"), 1) else name


def series_measure(plan, t):
    preview, name = plan.get("preview"), plan["model"]
    req, p = t["request"], t["passport"]
    n, m = t["configuration"].get("lo_steps"), len(req["phase_rule"]["nodes"])
    # 192 × 3 × 12 и 256 × 3 × 9 дают одинаковую плотность, но разные операторы.
    _require(type(preview) is bool and type(n) is int and isinstance(name, str) and identical(req.get("offgrid"), 3)
             and ((name in _PREVIEW and n == 64 and m in (2, 3, 4)) if preview
                  else _FINE.get(_profile_table(plan)) == (n, m)),
             "phase series measure")
    _require(p.get("device") == "dupont-v843" and p.get("lattice_K") == p.get("lo_K") == 140
             and p.get("lo_meV") == 36.7 and identical(p.get("lo_steps"), n)
             and p.get("spin") == 2 and p.get("sheet_cm2") == 3.25e10 and p.get("donor_center_nm") == 2.2
             and p.get("voltage_per_period_V") == 0 and identical(p.get("cells"), _CELLS), "phase series material")
    # Сравнение с исходной геометрией не зависит от того, согласованы ли между
    # собой изменённые входные файлы. Все грани сетки далее проверяет _measure.
    tol = 16*math.ulp(1.)*_FACES[-1]
    cell_faces = [lo+(hi-lo)*i/n for lo, hi, n in zip(_FACES[:-1], _FACES[1:], _CELLS, strict=True)
                  for i in range(n)] + [_FACES[-1]]
    _same(p.get("faces_nm"), cell_faces, "phase series grid faces", atol=tol, rtol=0.)
    _same(p.get("required_faces_nm"), _FACES, "phase series layer faces", atol=tol, rtol=0.)
    _same(p.get("interfaces_nm"), _FACES[:-1], "phase series interfaces", atol=tol, rtol=0.)


def series_profile(plan, src):
    settings, name = plan["settings"], plan["model"]
    counts = {"positive_flux_steps", "thermal_history", "transfer_steps"}
    options = {"phase_la", "charge_method", "balance_flux"}
    _require(src.keys() <= _PROFILE.keys() | _FINE.keys() | counts | options
             and all(identical(src.get(k), v) for k, v in _PROFILE.items())
             and all(identical(src.get(k), settings[k]) for k in counts | (options & src.keys()))
             and 2 <= settings["thermal_history"] <= 24
             and 0 < settings["positive_flux_steps"] < settings["transfer_steps"] <= 1040,
             "phase series profile settings")
    # Обе таблицы входят в профиль, в том числе у обзорных карточек.
    for model, axes in _FINE.items():
        spec = src.get(model)
        _require(isinstance(spec, dict) and spec.keys() == {"lo_steps", "midpoints", "thermal_steps", "field_history"}
                 and all(type(v) is int for v in spec.values())
                 and (spec["lo_steps"], spec["midpoints"]) == axes
                 and 1 <= spec["thermal_steps"] <= 1045 and 2 <= spec["field_history"] <= 24,
                 "phase series profile "+model)
    budget = (dict(thermal_steps=224, field_history=16 if name.startswith("S") else 20)
              if plan["preview"] else src[_profile_table(plan)])
    _require(all(identical(v, settings[k]) for k, v in budget.items()), "phase series profile settings")


def series_base(plan, t):
    cfg = t["configuration"]
    fixed = dict(study="zero-140K.yaml", bdd_coordinates=True, bdd_periods=9, rank=11,
                 cells=_CELLS, lo_steps=plan["settings"]["lo_steps"], kmax_nm_inv=.6, **_WINDOW)
    _require(all(identical(cfg.get(k), v) for k, v in fixed.items())
             and all(type(cfg.get(k)) in (int, float) and cfg[k] == 0 for k in ("eta_meV", "phase")),
             "phase series BDD or window")
    # Сначала нормируем радиусы, затем возводим в квадрат, как в опубликованной базе.
    _require(type(cfg.get("rings")) is int and cfg.get("gauss_edges") == [0., (1/6)**2, .25, (5/6)**2, 1.]
             and _gauss_panels(cfg) is not None, "phase series Gauss panels")
    _require(all(type(cfg.get(k)) is int and cfg[k] >= limit
                 for k, limit in (("angles", 64), ("la_nangle", 16), ("la_order", 16)))
             and type(cfg.get("la_cutoff_meV")) in (int, float) and 19 <= cfg["la_cutoff_meV"] < math.inf,
             "phase series scattering")
    if "series_version" in plan:
        _require(identical(cfg.get("seed_meV"), .5), "phase series seed width")
        _require(cfg.get("la_vertex") == "cell" and type(cfg.get("la_phase_limit")) in (int, float)
                 and 0 < cfg["la_phase_limit"] <= 8, "phase series LA resolution")
