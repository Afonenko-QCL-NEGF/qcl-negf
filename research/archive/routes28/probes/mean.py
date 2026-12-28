"""Два варианта передачи на малой геометрии test_modular_phase_run.py."""
import numpy as np
from unittest.mock import patch
from qcl_negf_results import modular_phase_response as r
from qcl_negf_results import modular_phase_refinement as m
from qcl_negf_results.modular_kernels import Kernel
from qcl_negf_results.modular_phase_run import _scatter
geometry=(np.tile(np.arange(4)*.03, (2,1)),np.array([-.31]),(-.27,.02,-.04))
axes=dict(step=.1,en=np.arange(12)*.1-.55,ne=12,nz=2,nk=4,kT=.12,
          wk=[1.,8.,16.,11.],spin=2.,target_dimless=1.,current_scale=1.,
          energy_scale_eV=1.,faces_nm=[0.,1.,2.])
op=dict(dispersion='causal',tails=0,backend='band',periods=3,
        rule=dict(gamma_degree=7,gamma_interpolation='positive_bernstein_v1',transfer="resolved"))
t=dict(axes=axes,operator=op,model=dict(covariance="D"),shift=1,
       configuration=dict(eta_meV=0.),mu=-.023,voltage=.1,passport={})
rule=np.array([-.25,.25]),np.array([.5,.5]),None
n=np.full((2,12,4,2),.001,order="F")
n[:,4:6]=.15
v=dict(used_n=n,used_p=.2-n,used_U=np.zeros(2))
kernel=Kernel([1]*4,[0],[.5],[.5],np.ones((2,1,1,1)),None)
# Сравнение проходит до Пуассона. Внешнее решение U в тесте не участвует.
with patch.object(r,"_geometry",return_value=geometry), patch.object(m,"_poisson",return_value=(np.zeros(2),dict(r_P=0.))):
    v.update(r.phase_response(t,v,rule,0.,mass=True))
    v["fresh_n"],v["fresh_p"]=_scatter(kernel,v["L"],v["P"],np.asarray(axes["wk"]))
    def inspect():
        return m._quadrature(t,v,rule,dict(impurity=kernel),*m._panels(1))
    print("resolved",inspect()["identities"]["fresh_n"])
    op["rule"]["transfer"]="mean"
    for field in ("fresh_n","fresh_p"):
        a=v[field]
        b=np.broadcast_to(np.einsum("zeka,a->zek",a,rule[1])[...,None],a.shape)
        assert not np.allclose(a,b)
        v[field]=b
    try:
        inspect()
    except ValueError as exc:
        print("mean",exc)
        assert "shifted grid fails direct check fresh_n" in str(exc)
    else:
        raise AssertionError("mean match")
    op["rule"]=dict(transfer="resolved")
    try:
        r.phase_response(t,v,(np.array([-.3,.3]),rule[1],None))
    except ValueError as exc:
        print("irregular",exc)
        assert "uniform" in str(exc)
    else:
        raise AssertionError("irregular axes")
