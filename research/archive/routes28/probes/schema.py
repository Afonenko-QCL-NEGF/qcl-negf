"""Локализация отказа в формате одного узла по штатной малой фикстуре."""
import runpy
from qcl_negf_results.modular_cell_history import verify_cell_history
sample=runpy.run_path("analysis/tests/test_modular_cell_history.py")["_sample"]
for level in (2,3,5,8):
    op, row=sample(level)
    def verify():
        return verify_cell_history(op,row,free=True,compact=False)
    assert verify()==[]
    for z in row["cell"]["rows"]:
        if z["phase"]:
            z["collisions"]={k:0. for k in z["powers"]}
    try:
        verify()
    except ValueError as exc:
        print(level,exc)
        assert "modular cell node fields" in str(exc)
    else:
        raise AssertionError("extra fields accepted")
    for z in row["cell"]["rows"]:
        z.pop("collisions",None)
    assert verify()==[]
