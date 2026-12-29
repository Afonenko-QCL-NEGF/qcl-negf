"""Независимая расшифровка профилей modular27 и s27 для Analysis."""
from __future__ import annotations

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical

# Канонические имена проверяются целиком. В БДД modes = 0 обозначает
# координаты, даже если унаследованная карточка содержит modes = 5.
_MODES = {"bdd_coordinates": 0, **{f"wannier_{n}": n for n in (5, 8, 11, 14, 17)}}


def representation_modes(rep):
    _require(isinstance(rep, str) and rep in _MODES, "modular representation")
    return _MODES[rep]


# Имя S задаёт состав каналов. Пространственный базис задаётся отдельно.
# Во всех S активна неупругая LA. S2 отличается от S0 только примесями.
_ANGLE_IDS = frozenset(("S3IIAngle", "M6IIAngle"))
PAIR_IDS = frozenset(("S3IIPairs", "M6IIPairs"))
II_IDS = _ANGLE_IDS | PAIR_IDS | {"S3IIArea", "M6IIArea"}
_M6_II = frozenset(("M6IIAngle", "M6IIArea", "M6IIPairs"))
_S_CHANNELS = {
    "S0": (),
    "S1": ("LO",),
    "S2": ("impurity",),
    "S3": ("LO", "impurity"),
    **{key: ("LO", "impurity") for key in II_IDS - _M6_II},
    "S4": ("LO", "impurity", "alloy"),
    "S5": ("LO", "impurity", "alloy", "IFR"),
}
S_IDS = frozenset(_S_CHANNELS)
PROFILE_IDS = S_IDS | _M6_II
# Для каждого из этих наборов отдельно требуется representation=bdd_coordinates.
INELASTIC_BDD_IDS = PROFILE_IDS | {"M5", "M6", "M7", "M8"}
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
    if name in _ANGLE_IDS:
        n = 64 if impurity_angular_order is None else impurity_angular_order
        _require(type(n) is int and 2 <= n <= 128 and impurity_pair_order is None,
                 "modular impurity angle")
        ii = dict(impurity_radial="node", impurity_angular_order=n)
    elif name in II_IDS:
        n = 24 if impurity_pair_order is None else impurity_pair_order
        _require(type(n) is int and 16 <= n <= 128 and impurity_angular_order is None,
                 "modular impurity cell pair")
        ii = dict(impurity_radial="cell_pair", impurity_pair_order=n)
    else:
        _require(impurity_angular_order is None and impurity_pair_order is None,
                 "unexpected modular impurity order")
    if name in S_IDS:
        rep = "bdd_coordinates" if representation is None else representation
        _require(isinstance(rep, str) and rep in _MODES and
                 (rep == "bdd_coordinates" or name in ("S0", "S1", "S2", "S3")), "modular S representation")
        channels = _S_CHANNELS[name]
        return {
            "id": name, "representation": rep, "lo": "bulk_single_mode" if "LO" in channels else "off",
            "la": "inelastic_paired", "impurity": "impurity" in channels, "alloy": "alloy" in channels,
            "ifr": "IFR" in channels, "covariance": "D",
            "groups": "impurity_rings" if name == "S3IIPairs" else "one_per_channel", **ii,
        }
    if name in _M6_II:
        _require(representation is None, "modular control representation")
        groups = "two_lo_impurity_rings" if name in PAIR_IDS else "two_lo_one_elsewhere"
        return dict(model("M6"), id=name, groups=groups, **ii)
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
        _require(name == "E0" and isinstance(representation, str) and representation in _MODES,
                 "modular control representation")
        spec["representation"] = representation
    return spec


def group_count(spec, channel, nk):
    """Число радиальных групп для каждого канала, до упаковки пар."""
    groups = spec["groups"]
    if channel == "alloy":
        return 1
    if groups == "all_rings" or (channel == "impurity" and groups in ("impurity_rings", "two_lo_impurity_rings")):
        return nk
    if channel == "LO" and groups in ("two_lo_one_elsewhere", "two_lo_impurity_rings"):
        return 2
    return 1


def kernel_pairs(spec, channel, nk):
    count = group_count(spec, channel, nk)
    return count*(count+1)//2


def kernel_scratch(z, k, workers, channels, spec=None):
    """Байты рабочих массивов сборки. Во всех профилях активна LA."""
    square = 6*z*z if {"LO", "impurity", "IFR"}.intersection(channels) else 0
    reserve = 0
    if spec and spec.get("id") in II_IDS:
        angle = spec["id"] in _ANGLE_IDS
        n = spec["impurity_angular_order" if angle else "impurity_pair_order"]
        reserve = 4*n*n+(64 if angle else 1024)*n+4*k
        if spec["id"] in PAIR_IDS:
            reserve += z*k*(k+1)//2
    return 8*(workers*z*(z+256)+(k*k if "IFR" in channels else 0)+square+reserve)


def verify_profile_record(t):
    """В S и уточнениях примеси M6 обязательны граф, ядра и физический проектор."""
    spec = t["model"]
    label = "modular "+spec["id"]
    header = {"request", "operator", "iteration", "kernel_witness", "storage", "plan", "checks",
              "source_identity", "projector_re", "projector_im", "groups", "environment"}
    _require(header <= t.keys() and isinstance(t["groups"], dict)
             and {"rings", "transfers", "channels", "charge", "exchange", "errors"} <= t["groups"].keys(),
             label+" signatures or groups")
    _require(t.get("measure") == "spin dE/(2pi) k dk/(2pi)" and t.get("energy_origin") == "Eref"
             and identical(t.get("units"), _UNITS), label+" units or measure")
    req = t["request"]
    _require(identical(spec, request_model(req)), label+" model")
    # Даже при проекции Ванье исходная карточка задаёт полный координатный
    # материал. Отключение рассеяния на примесях не убирает доноры из Пуассона.
    cfg, passport = t["configuration"], t["passport"]
    _require(cfg.get("bdd_coordinates") is True and cfg.get("bdd_interface") == "local_product"
             and cfg.get("roughness") == "exponential" and cfg.get("lo_longitudinal") == "continuum"
             and cfg.get("impurity_radial", "node") == "node" and "bdd_quadrature" not in cfg
             and type(cfg["eta_meV"]) in (int, float) and cfg["eta_meV"] == 0.
             and cfg.get("acoustic_model") == "inelastic" and passport["acoustic"]["algorithm"] == "direct"
             and {"donor_cells_cm2", "donor_centroid_nm"} <= passport.keys(), label+" material")
    # Базовый план относится к нераздробленным LA даже при наличии
    # resolved. Цена новых оболочек и контрольных пар сверяется отдельно.
    channels = ("LO", "impurity") if spec["id"] in _M6_II else _S_CHANNELS[spec["id"]]
    z, k = t["axes"]["nz"], t["axes"]["nk"]
    workers, shifts = t["environment"]["julia_threads"], t["passport"]["acoustic"]["shifts"]
    _require(all(type(n) is int and n > 0 for n in (z, k, workers, shifts)), label+" kernel axes")
    raw = 8*z*(1+shifts+sum(kernel_pairs(spec, name, k) for name in channels))
    scratch = kernel_scratch(z, k, workers, channels, spec)
    _require(identical(t["plan"]["kernel_bytes"], raw+scratch)
             and type(t["storage"]["kernel_bytes"]) is int and t["storage"]["kernel_bytes"] >= raw,
             label+" kernel budget")
