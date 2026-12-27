"""Порядок округления на внутренних гранях при очень малом потоке."""
import numpy as np
import pytest

from test_modular import _point, _publish, _read, _sha

from qcl_negf_results.modular import verify_modular


@pytest.mark.parametrize("sign", [-1, 1])
def test_internal_current_rounds_link_product_before_doubling(tmp_path, sign):
    card, root = _point(tmp_path, shift=0)
    t = _read(root)
    files = t["mode_files"]

    def update(key, entries):
        path = root/(key+".bin")
        kind = "<c16" if files[key]["element"] == "ComplexF64" else "<f8"
        data = np.fromfile(path, kind).reshape(files[key]["shape"], order="F")
        for index, value in entries.items():
            data[index] = value
        raw = data.tobytes(order="F")
        path.write_bytes(raw)
        files[key]["sha256"] = _sha(raw)

    tiny = float(np.finfo(np.float64).smallest_subnormal)
    imag = sign*tiny
    for key, value in (("L", imag), ("P", -imag)):
        update(key, {(1, 2, 0, 0): complex(0., value), (2, 1, 0, 0): complex(0., -value)})
    link = t["axes"]["links"][1]
    saved = 2.*(link*imag)
    reordered = (2.*link)*imag
    assert saved == -sign*2.*tiny and reordered == -sign*tiny

    def set_current(current):
        update("face_current", {(2, 0, 0): current})
        _publish(root, t)

    set_current(saved)
    verify_modular(card, root)
    for bad in (-saved, reordered, 0.):
        set_current(bad)
        with pytest.raises(ValueError, match="modular internal current"):
            verify_modular(card, root)
