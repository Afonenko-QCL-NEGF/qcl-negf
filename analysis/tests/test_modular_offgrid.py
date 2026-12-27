"""Подцентры, неизменные физические переходы и контроль переноса последнего шага."""
import hashlib
import math

import numpy as np
import pytest

from qcl_negf_results.modular import _model
from qcl_negf_results.modular_kernels import _thermal, read_kernels
from qcl_negf_results.modular_offgrid import _dispersion, offgrid_axis, offgrid_factor, verify_offgrid


def _direct_dispersion(t, source, transfer, *, pad=None):
    """Малая полная матрица интеграла Коши, без БПФ и эрмитова сокращения."""
    ne = t["axes"]["ne"]
    if pad is None:
        pad = t["plan"]["pad"]
    lag = np.arange(-pad, ne+pad)[:, None]-np.arange(ne)
    kernel = np.log(np.abs((lag+.5)/(lag-.5)))/(2*np.pi)

    def apply(files):
        raw = files["used_n"]+files["used_p"]
        width = .5*(raw+raw.conj().swapaxes(0, 1))
        h = np.einsum("ed,ijdk->ijek", kernel, width)
        h[:, :, pad:pad+ne] += .5j*(raw-width)
        return h*np.sqrt(t["axes"]["wk"])

    a, b = apply(source), apply(transfer)
    return float(np.linalg.norm(a-b)/max(np.linalg.norm(a), np.linalg.norm(b), np.sqrt(np.finfo(float).tiny)))


def _point(s=3, shift=-2, model="M8", order="F"):
    # Пять родительских центров, фаза 1/4, окно [-9/16, 11/16].
    en0 = np.arange(-2, 3)*.25+.0625
    en = -.5625+(.5+np.arange(5*s))*(.25/s)
    m = _model(model)
    shifts = {"acoustic": [0, s, 2*s] if m["la"] == "inelastic_paired" else [0]}
    if m["lo"] != "off":
        shifts["LO"] = [2*s]
    for name in ("impurity", "alloy", "IFR"):
        if m[name.lower()]:
            shifts[name] = [0]
    classes = abs(shift) or 5
    lengths = sorted({len(en0[i::classes]) for i in range(classes)})
    extra = 12*1440*(1+s)+128*(5+5*s)*2*7+2**20
    coarse = dict(factor=s, ne=5, shift=shift, step=.25, pad=2*abs(shift),
                  classes=classes, matrix=1440, extra_bytes=extra)
    plan = dict(offgrid=coarse, ne=5*s, shift=shift*s, step=.25/s, voltage=shift*s*(.25/s),
                pad=2*abs(shift)*s, classes=classes*s, matrix=1440*s, lengths=lengths, nz=3, nk=2, periods=5,
                chain_bytes=1_000_000, kernel_bytes=2048, history=0)
    arrays = (15+2*len(shifts))*1440*s+288*s*(5+4*abs(shift))+80*s*44
    plan["required_bytes"] = arrays+1_000_000+2048+extra
    storage = dict(matrix=1440*s, kernel_bytes=2048, history=0, required_bytes=plan["required_bytes"])
    disk = (2*s+1)*(7*1440+320)+3*(96+65536)+2**20+2048+2**24+2048*(5*s+9)+32768+384
    passport = dict(energy_meV=(200*en0).tolist(), E0_eV=.2, width_meV=50., lo_steps=2,
                    acoustic=dict(shifts=2), bose=1/math.expm1(16.))
    t = dict(axes=dict(ne=len(en), step=.25/s, en=en.tolist(), kT=.03125, nz=3, nk=2, wk=[.01, .07]),
             passport=passport, model=m, plan=plan, shift=shift*s, voltage=plan["voltage"], mu=-.023,
             request=dict(offgrid=s, shift=shift), iteration=dict(prepare="none", check_pairs=True, steps=0, free=1),
             storage=storage, environment=dict(required_memory_bytes=plan["required_bytes"], required_disk_bytes=disk),
             operator=dict(offgrid=s, quadrature="centres", dispersion="causal", periods=5),
             kernel_witness={k: dict(shifts=v) for k, v in shifts.items()},
             channels=dict.fromkeys(shifts), offgrid_files=dict(centres={}, transfer={}),
             offgrid_controls=dict(centres={}, transfer={}), offgrid={}, offgrid_resources={})
    source = dict(used_U=np.array([.02, -.03, 0.]))
    i, j, e, k = np.indices((3, 3, 5*s, 2))
    for r, name in enumerate(("used_n", "used_p", "G"), 1):
        x = (1.+j+i+3*e+16*k+r)*(1.+2*(i == j))+(i-j)*1j*r
        source[name] = np.array(x/(16*r), order=order)
    centres = {key: np.array(x[:, :, s//2::s, :], order=order) if x.ndim == 4 else x.copy()
               for key, x in source.items()}
    transfer = {key: np.array(x.repeat(s, axis=2), order=order) if x.ndim == 4 else x.copy()
                for key, x in centres.items()}
    if shift == 0:
        # Отдельная скалярная формула, обе кинетики считаем независимо.
        width = transfer["used_n"]+transfer["used_p"]
        for e, value in enumerate(en):
            arg = (value-t["mu"])/.03125
            for name, sign in (("used_n", 1), ("used_p", -1)):
                transfer[name][:, :, e, :] = width[:, :, e, :]/(1.+math.exp(sign*arg))
    t["offgrid"]["dispersion"] = _direct_dispersion(t, source, transfer)
    return t, source, centres, transfer


def _check(t, source, centres, transfer):
    return verify_offgrid(t, source, centres=centres, transfer=transfer)


def test_off_and_legacy():
    axis = np.arange(5.)
    assert offgrid_factor({}) == 1
    assert offgrid_axis({}, axis, 1.)[0] is axis
    assert verify_offgrid({}, {}) is None
    for bad in (dict(offgrid_files={}), dict(offgrid_controls={}), dict(offgrid={}), dict(offgrid_resources={}),
                dict(plan={"offgrid": {}}), dict(operator={"offgrid": 3})):
        with pytest.raises(ValueError, match="offgrid"):
            verify_offgrid(bad, {})
    with pytest.raises(ValueError, match="offgrid"):
        verify_offgrid({}, {}, centres={})


@pytest.mark.parametrize("factor", [True, 1, 2, 3., "3", -3, 16, 17])
def test_invalid_factor(factor):
    with pytest.raises(ValueError, match="offgrid"):
        offgrid_factor(dict(request=dict(offgrid=factor)))


@pytest.mark.parametrize("factor", range(3, 16, 2))
@pytest.mark.parametrize("shift", [0, 1, -2, 3])
def test_common_phase_and_fixed_outer_edges(factor, shift):
    t, source, centres, transfer = _point(factor, shift, order="C" if shift == 3 else "F")
    en0 = np.asarray(t["passport"]["energy_meV"])/200.
    en, h = offgrid_axis(t, en0, .25)
    np.testing.assert_array_equal(en[factor//2::factor], en0)
    np.testing.assert_allclose([en[0]-h/2, en[-1]+h/2], [-.5625, .6875], rtol=2.e-15)
    out = _check(t, source, centres, transfer)
    assert out["factor"] == factor and out["coarse_shift"] == shift and not out["coverage_verified"]
    assert out["transfer"] == ("copy" if shift else "thermal")
    assert out["centre_green_relative"]["value"] == 0.
    assert out["dispersion_error"] < 1.e-14
    assert out["dispersion_budget"]["estimated_bytes"] <= 64*2**20
    assert out["partners"]["LO"] == [2*factor] and out["partners"]["acoustic"] == [0, factor, 2*factor]


@pytest.mark.parametrize("name", ["E0", "M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10"])
def test_channels_before_and_after_enabling_inelastic_la(name):
    t, *data = _point(model=name)
    out = _check(t, *data)
    assert ("LO" in out["partners"]) == (name != "E0")
    for channel, offsets in out["partners"].items():
        assert _thermal(t, channel)[0] == offsets


@pytest.mark.parametrize("path,value", [
    (("request", "shift"), 2), (("shift",), -2), (("request", "offgrid"), 5),
    (("operator", "offgrid"), 3.), (("iteration", "offgrid"), 3), (("operator", "dispersion"), "truncated"),
    (("request", "dispersion"), "truncated"), (("request", "radial_rule"), "gauss"),
    (("request", "check_pairs"), False), (("iteration", "check_pairs"), 1),
    (("request", "offset"), True), (("request", "prepare"), "transfer_newton"),
    (("request", "mass_order"), 2), (("request", "quadrature"), "adaptive"),
    (("axes", "ne"), 5), (("axes", "step"), .25), (("axes", "en", 3), -.125),
    (("passport", "width_meV"), 51.), (("plan", "pad"), 4), (("plan", "classes"), 2),
    (("plan", "lengths"), [3, 2]), (("plan", "offgrid", "matrix"), 4320),
    (("plan", "offgrid", "ne"), 15), (("plan", "offgrid", "step"), .2),
    (("plan", "offgrid", "pad"), 12), (("plan", "offgrid", "extra_bytes"), 1),
    (("storage", "matrix"), 1440), (("plan", "chain_bytes"), 128),
    (("environment", "required_memory_bytes"), True),
    (("offgrid_files",), {"transfer": {}}), (("kernel_witness", "LO", "shifts"), [2]),
    (("kernel_witness", "acoustic", "shifts"), [0, 1, 2]),
    (("kernel_witness", "acoustic", "shifts"), [0, 6, 3]),
    (("kernel_witness", "acoustic", "shifts"), [0, 3, 6, 9]),
    (("kernel_witness", "impurity", "shifts"), [False]),
    (("offgrid", "dispersion"), -1.), (("offgrid", "dispersion"), False),
])
def test_patched_metadata_partners_or_dispersion(path, value):
    t, *data = _point()
    obj = t
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value
    with pytest.raises(ValueError, match="offgrid"):
        _check(t, *data)


@pytest.mark.parametrize("name", ["used_n", "used_p"])
@pytest.mark.parametrize("shift", [0, -1])
def test_change_one_centre_or_one_subcentre(name, shift):
    t, source, centres, transfer = _point(shift=shift)
    centres[name][1, 0, 3, 1] += .001j
    with pytest.raises(ValueError, match="centres"):
        _check(t, source, centres, transfer)
    t, source, centres, transfer = _point(shift=shift)
    # Сохраняем Γ, чтобы подмену можно было заметить только по отдельным источникам.
    transfer[name][1, 0, 5, 1] += .001j
    other = "used_n" if name == "used_p" else "used_p"
    transfer[other][1, 0, 5, 1] -= .001j
    with pytest.raises(ValueError, match="thermal|transfer"):
        _check(t, source, centres, transfer)


def test_copy_signed_zero_and_field_not_thermal():
    t, source, centres, transfer = _point()
    transfer["used_U"][-1] = -0.
    with pytest.raises(ValueError, match="potential"):
        _check(t, source, centres, transfer)
    transfer["used_U"][-1] = 0.
    transfer["used_n"].imag[0, 0, 1, 0] = -0.
    with pytest.raises(ValueError, match="transfer"):
        _check(t, source, centres, transfer)


def test_zero_reoccupies_every_subcentre_including_the_middle():
    t, source, centres, transfer = _point(shift=0)
    for key in ("used_n", "used_p"):
        transfer[key][:, :, 1::3, :] = centres[key]
    with pytest.raises(ValueError, match="thermal"):
        _check(t, source, centres, transfer)


def test_zero_thermal_checks_extremely_small_hole_population():
    t, source, centres, transfer = _point(shift=0)
    a = t["axes"]
    a["kT"] = (t["mu"]-a["en"][0])/724.
    width = (centres["used_n"]+centres["used_p"]).repeat(3, axis=2)
    for e, value in enumerate(a["en"]):
        x = (value-t["mu"])/a["kT"]
        z = math.exp(-abs(x))
        f, b = (z, 1.) if x >= 0 else (1., z)
        transfer["used_n"][:, :, e, :] = width[:, :, e, :]*(f/(1.+z))
        transfer["used_p"][:, :, e, :] = width[:, :, e, :]*(b/(1.+z))
    t["offgrid"]["dispersion"] = _direct_dispersion(t, source, transfer)
    _check(t, source, centres, transfer)
    assert 0. < transfer["used_p"][0, 0, 0, 0].real < np.finfo(float).tiny
    transfer["used_p"][0, 0, 0, 0] = 0.
    with pytest.raises(ValueError, match="thermal p"):
        _check(t, source, centres, transfer)


@pytest.mark.parametrize("role", ["source", "centres", "transfer"])
def test_source_shape_and_type_are_mandatory(role):
    t, source, centres, transfer = _point()
    files = dict(source=source, centres=centres, transfer=transfer)[role]
    original = files["used_n"]
    for bad in (original.swapaxes(2, 3), original.astype(np.complex64), original[:, :, :-1]):
        files["used_n"] = bad
        with pytest.raises(ValueError, match="source dimensions"):
            _check(t, source, centres, transfer)


def test_offgrid_exact_centre_step_even_if_roundoff_hides_a_patched_axis():
    t, *data = _point()
    en = t["axes"]["en"]
    en[-2] = math.nextafter(en[-2], math.inf)
    en[-2] = math.nextafter(en[-2], math.inf)
    with pytest.raises(ValueError, match="central spacing"):
        _check(t, *data)


def test_green_telescope_is_diagnostic_and_relative_per_cell():
    t, source, centres, transfer = _point()
    # Вклад с большой энергией и очень слабое кольцо сравниваются отдельно.
    for e, k, scale in ((0, 0, 1.e180), (4, 1, 1.e-280)):
        centres["G"][:, :, e, k] *= scale
        transfer["G"][:, :, 3*e+1, k] *= scale
    transfer["G"][:, :, 13, 1] *= 2.
    transfer["G"][:, :, 0, 0] *= 10.
    out = _check(t, source, centres, transfer)
    assert out["centre_green_relative"] == dict(e=5, k=2, value=.5)
    assert not out["coverage_verified"]


def test_full_causal_tails_and_cross_phase_dispersion_required():
    t, source, centres, transfer = _point()
    value = t["offgrid"]["dispersion"]
    t["offgrid"]["dispersion"] = _direct_dispersion(t, source, transfer, pad=0)
    assert abs(t["offgrid"]["dispersion"]-value) > 1.e-4
    with pytest.raises(ValueError, match="dispersion"):
        _check(t, source, centres, transfer)
    t["offgrid"]["dispersion"] = value
    # Уничтожаем связь фаз в Γ между центрами, сохранив каждую опору.
    for key in ("used_n", "used_p"):
        source[key][:] = transfer[key]
    with pytest.raises(ValueError, match="dispersion"):
        _check(t, source, centres, transfer)
    t["offgrid"]["dispersion"] = 0.
    assert _check(t, source, centres, transfer)["dispersion"] == 0.


def test_dispersion_complex_entries_batched_and_budgeted():
    t, source, _, transfer = _point()
    source["used_p"][1, 2, 0, 0] += 3+7j
    source["used_n"][0, 0, 3, 1] -= .25j
    source["used_n"][2, 0, -1, 1] -= 8j
    ref = _direct_dispersion(t, source, transfer)
    value, budget = _dispersion(t, source, transfer, max_bytes=17_300)
    assert budget["batch"] == 1
    assert value == pytest.approx(ref, abs=1.e-14)
    with pytest.raises(ValueError, match="dispersion budget"):
        _dispersion(t, source, transfer, max_bytes=budget["estimated_bytes"]-1)


@pytest.mark.parametrize("part", ["required_memory_bytes", "required_disk_bytes"])
@pytest.mark.parametrize("copies,fill", [(1, False), (3, False), (3, True)])
def test_budget_for_free_copies_both_controls_and_initial_pair(part, copies, fill):
    t, *data = _point()
    t["request"].update(save_free=True, free=copies)
    t["iteration"]["free"] = copies
    env = t["environment"]
    env["required_disk_bytes"] += (copies-1)*(7*4320+960+96+65536+32768+384)
    if fill:
        t["request"]["start_fraction"] = .5
        env["required_memory_bytes"] += 2*4320+24
        env["required_disk_bytes"] += 2*4320+24+65536
    _check(t, *data)
    env[part] -= 1
    with pytest.raises(ValueError, match="budget"):
        _check(t, *data)


@pytest.mark.parametrize("shift", [0, 1, -2])
def test_offcentre_dispersion_matches_unsplit_cauchy_integral(tmp_path, shift):
    """У кусочно-постоянной Γ подцентры дают точный исходный интеграл Коши."""
    from test_modular_green import _dense, _point as coarse_point
    from qcl_negf_results.modular_green import verify_green

    parent, raw = coarse_point(tmp_path, shift)
    a = parent["axes"]
    s = 5
    t = dict(parent, request=dict(offgrid=s), operator=dict(parent["operator"], offgrid=s))
    en, h = offgrid_axis(t, a["en"], a["step"])
    t.update(axes=dict(a, en=en, step=h, ne=len(en)), shift=s*shift, voltage=s*shift*h)
    files = {key: (x.repeat(s, axis=-2) if x.ndim > 1 else x.copy()) for key, x in raw.items()}
    e, k, j = 1, 0, 4
    pos = s*e+j
    phase = (j-s//2)/s
    if not shift:
        width = raw["used_n"]+raw["used_p"]
        x = (en-t["mu"])/a["kT"]
        for key, sign in (("used_n", 1), ("used_p", -1)):
            files[key] = width.repeat(s, axis=2)/(1.+np.exp(sign*x))[:, None]
            raw[key][:, :, e, k] = files[key][:, :, pos, k]

    def support(hilbert_phase):
        # Прямое обращение использует 5 исходных ячеек и смещённую
        # точку наблюдения, проверяемая цепь — 25 новых центров.
        _dense(parent, raw, e, k, phase=phase, hilbert_phase=hilbert_phase)
        for key in ("G", "L", "P", "face_current"):
            files[key][..., pos, k] = raw[key][..., e, k]

    support(phase)
    checked = verify_green(t, files, [(pos, k)])
    assert checked["max_error"] < 1.e-12
    support(0.)
    with pytest.raises(ValueError, match="Green G"):
        verify_green(t, files, [(pos, k)])


def test_physical_acoustic_weights_and_common_phase_indices(tmp_path):
    t, *_ = _point(5, 1, "M5")
    area = tmp_path/"kernels"
    area.mkdir()
    for key, witness in t["kernel_witness"].items():
        if key == "LO":
            group, pairs = [1, 2], 3
            b = t["passport"]["bose"]
            em, ab = [1.+b], [b]
        else:
            group, pairs = [1, 1], 1
            em = [.5]+[.5*x/(1.-math.exp(-x)) for x in (8., 16.)]
            ab = [.5]+[.5*x/math.expm1(x) for x in (8., 16.)]
        data = np.ones((3, 1, len(em), pairs), dtype="<f8")
        raw = data.tobytes(order="F")
        (area/(key+"_covariance.bin")).write_bytes(raw)
        witness.update(group=group, emission=em, absorption=ab,
                       covariance=dict(shape=list(data.shape), element="Float64", sha256=hashlib.sha256(raw).hexdigest()))
    kernels = read_kernels(tmp_path, t)
    assert kernels["LO"].shifts == [10] and kernels["acoustic"].shifts == [0, 5, 10]
    row = t["kernel_witness"]["acoustic"]
    row["shifts"] = [0, 1, 2]
    with pytest.raises(ValueError, match="indices"):
        read_kernels(tmp_path, t)
    row["shifts"] = [0, 5, 10]
    row["emission"][1] /= 5
    with pytest.raises(ValueError, match="emission"):
        read_kernels(tmp_path, t)
