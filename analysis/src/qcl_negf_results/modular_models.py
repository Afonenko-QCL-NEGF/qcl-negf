"""Независимая расшифровка профилей modular27 и s27 для Analysis."""
from __future__ import annotations

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical

# Имя S задаёт состав каналов. Пространственный базис задаётся отдельно.
# Во всех S активна неупругая LA. S2 отличается от S0 только примесями.
II_IDS = frozenset(("S3IIAngle", "S3IIArea", "S3IIPairs"))
_S_CHANNELS = {
    "S0": (),
    "S1": ("LO",),
    "S2": ("impurity",),
    "S3": ("LO", "impurity"),
    **{key: ("LO", "impurity") for key in II_IDS},
    "S4": ("LO", "impurity", "alloy"),
    "S5": ("LO", "impurity", "alloy", "IFR"),
}
S_IDS = frozenset(_S_CHANNELS)
# Для каждого из этих наборов отдельно требуется representation=bdd_coordinates.
INELASTIC_BDD_IDS = S_IDS | {"M5", "M6", "M7", "M8"}
DIAGONAL_BDD_IDS = INELASTIC_BDD_IDS | {"M3", "M4"}
BDD_IDS = DIAGONAL_BDD_IDS | {"E0", "M9", "M10"}

_UNITS = {"energy": "E0", "voltage": "E0/e", "current": "A/cm^2", "power": "W/cm^2", "profile": "N0"}


def request_model(req):
    orders = {k: req[k] for k in ("impurity_angular_order", "impurity_pair_order") if k in req}
    _require(all(type(v) is int for v in orders.values()), "modular impurity order")
    return model(req["model"], req.get("representation"), **orders)


def model(name, representation=None, *, impurity_angular_order=None, impurity_pair_order=None):
    """Раскрыть профиль из карточки без обращения к параметрам, записанным Solver."""
    _require(isinstance(name, str), "modular model id")
    ii = {}
    if name == "S3IIAngle":
        n = 64 if impurity_angular_order is None else impurity_angular_order
        _require(type(n) is int and 2 <= n <= 128 and impurity_pair_order is None,
                 "modular impurity angle")
        ii = dict(impurity_radial="node", impurity_angular_order=n)
    elif name in ("S3IIArea", "S3IIPairs"):
        n = 24 if impurity_pair_order is None else impurity_pair_order
        _require(type(n) is int and 16 <= n <= 128 and impurity_angular_order is None,
                 "modular impurity cell pair")
        ii = dict(impurity_radial="cell_pair", impurity_pair_order=n)
    else:
        _require(impurity_angular_order is None and impurity_pair_order is None,
                 "unexpected modular impurity order")
    if name in S_IDS:
        rep = "bdd_coordinates" if representation is None else representation
        _require(rep == "bdd_coordinates" or (name in ("S0", "S1", "S2", "S3")
                 and rep in ("wannier_5", "wannier_8")), "modular S representation")
        channels = _S_CHANNELS[name]
        return {
            "id": name, "representation": rep, "lo": "bulk_single_mode" if "LO" in channels else "off",
            "la": "inelastic_paired", "impurity": "impurity" in channels, "alloy": "alloy" in channels,
            "ifr": "IFR" in channels, "covariance": "D",
            "groups": "impurity_rings" if name == "S3IIPairs" else "one_per_channel", **ii,
        }
    spec = {
        "id": "E0", "representation": "wannier_5", "lo": "off", "la": "elastic_cutoff",
        "impurity": False, "alloy": False, "ifr": False, "covariance": "D", "groups": "one_per_channel",
    }
    changes = (("lo", "bulk_single_mode"), ("representation", "wannier_8"),
               ("representation", "bdd_coordinates"), ("groups", "two_lo_one_elsewhere"),
               ("la", "inelastic_paired"), ("impurity", True), ("alloy", True), ("ifr", True),
               ("covariance", "full"), ("groups", "all_rings"))
    for level, (key, value) in enumerate(changes, 1):
        if spec["id"] == name:
            break
        spec["id"] = f"M{level}"
        spec[key] = value
    _require(name == spec["id"], "modular model id")
    if representation is not None:
        _require(name == "E0" and representation in ("wannier_5", "wannier_8", "bdd_coordinates"),
                 "modular control representation")
        spec["representation"] = representation
    return spec


def kernel_scratch(z, k, workers, channels, spec=None):
    """Байты рабочих массивов сборки. Во всех профилях активна LA."""
    square = 6*z*z if {"LO", "impurity", "IFR"}.intersection(channels) else 0
    reserve = 0
    if spec and spec.get("id") in II_IDS:
        angle = spec["id"] == "S3IIAngle"
        n = spec["impurity_angular_order" if angle else "impurity_pair_order"]
        reserve = 4*n*n+(64 if angle else 1024)*n+4*k
        if spec["id"] == "S3IIPairs":
            reserve += z*k*(k+1)//2
    return 8*(workers*z*(z+256)+(k*k if "IFR" in channels else 0)+square+reserve)


def verify_s_record(t):
    """Выполненная S всегда содержит полные показания, включая граф и физический проектор."""
    header = {"request", "operator", "iteration", "kernel_witness", "storage", "plan", "checks",
              "source_identity", "projector_re", "projector_im", "groups", "environment"}
    _require(header <= t.keys() and isinstance(t["groups"], dict)
             and {"rings", "transfers", "channels", "charge", "exchange", "errors"} <= t["groups"].keys(),
             "modular S signatures or groups")
    _require(t.get("measure") == "spin dE/(2pi) k dk/(2pi)" and t.get("energy_origin") == "Eref"
             and identical(t.get("units"), _UNITS), "modular S units or measure")
    req = t["request"]
    _require(identical(t["model"], request_model(req)), "modular S model")
    # Даже при проекции Ванье исходная карточка задаёт полный координатный
    # материал. Отключение рассеяния на примесях не убирает доноры из Пуассона.
    cfg, passport = t["configuration"], t["passport"]
    _require(cfg.get("bdd_coordinates") is True and cfg.get("bdd_interface") == "local_product"
             and cfg.get("roughness") == "exponential" and cfg.get("lo_longitudinal") == "continuum"
             and cfg.get("impurity_radial", "node") == "node" and "bdd_quadrature" not in cfg
             and type(cfg["eta_meV"]) in (int, float) and cfg["eta_meV"] == 0.
             and cfg.get("acoustic_model") == "inelastic" and passport["acoustic"]["algorithm"] == "direct"
             and {"donor_cells_cm2", "donor_centroid_nm"} <= passport.keys(), "modular S material")
    # Базовый план относится к нераздробленным LA даже при наличии
    # resolved. Цена новых оболочек и контрольных пар сверяется отдельно.
    channels = _S_CHANNELS[t["model"]["id"]]
    z, k = t["axes"]["nz"], t["axes"]["nk"]
    workers, shifts = t["environment"]["julia_threads"], t["passport"]["acoustic"]["shifts"]
    _require(all(type(n) is int and n > 0 for n in (z, k, workers, shifts)), "modular S kernel axes")
    extra = k*(k+1)//2-1 if t["model"]["id"] == "S3IIPairs" else 0
    raw = 8*z*(1+shifts+len(channels)+extra)
    scratch = kernel_scratch(z, k, workers, channels, t["model"])
    _require(identical(t["plan"]["kernel_bytes"], raw+scratch)
             and type(t["storage"]["kernel_bytes"]) is int and t["storage"]["kernel_bytes"] >= raw,
             "modular S kernel budget")
