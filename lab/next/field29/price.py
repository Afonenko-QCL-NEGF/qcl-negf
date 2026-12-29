"""Цена полосы D в сохранённой малой задаче. Не меняет состояние или критерии."""
import json
import math
from pathlib import Path
import sys

import numpy as np

from compare import need, read


def band(e, w, center, slope, gain, eta):
    """Минимум квадратичной цены по Q и контроль корнем её производной."""
    need(gain>0 and eta>0, "positive gain and tolerance")
    def excess(q):
        x = center + q*slope
        return x - min(eta,max(-eta,x))

    def cost(q):
        return math.hypot(np.linalg.norm(e+q*w), excess(q)/gain)

    def derivative(q):
        return float(w @ (e+q*w)) + slope*excess(q)/gain**2

    # На каждом из трёх участков достаточно его границ и стационарной точки.
    candidates = [-eta,0.,eta]
    if slope:
        candidates.extend((sign*eta-center)/slope for sign in (-1,1))
    for sign in (-1,0,1):
        a = slope/gain if sign else 0.
        b = (center-sign*eta)/gain if sign else 0.
        if (den := float(w @ w) + a*a) > 0.:
            candidates.append(-(float(e @ w)+a*b)/den)
    q = min((z for z in candidates if abs(z)<=eta), key=cost)
    lo, hi = -eta, eta
    for _ in range(80):
        mid = (lo+hi)/2
        if derivative(mid)<0:
            lo = mid
        else:
            hi = mid
    need(math.isclose(cost(q),cost((lo+hi)/2),rel_tol=1.e-10,abs_tol=1.e-22), "slack minimum")
    return cost(0.), cost(q), q


def projection(d, count):
    n = d["columns"]
    need(1<=count<=n and n==d["rank"]==d["basis_rank"] and d["drift_gain"]>d["drift_floor"],
         "full independent columns required")
    # Пересчёт по сохранённым столбцам. Никаких больших массивов.
    h = np.asarray(d["hessenberg"]).reshape(n+1,n,order="F")
    h = np.vstack((h,np.zeros(n)))[:,:count]
    rhs = np.zeros((n+2,2))
    rhs[0,0] = d["beta"]
    rhs[:,1] = d["slack_column"]
    g = np.asarray(d["drift_columns"])[:count]
    coeff,_,rank,_ = np.linalg.lstsq(h,-rhs,rcond=None)
    need(rank==count, "rank loss in prefix")
    e,w = (rhs+h@coeff).T
    center,slope = np.array([d["drift_offset"],d["DDu"]/d["DIu"]])+g@coeff
    gain = float(np.linalg.norm(np.linalg.lstsq(h.T,g,rcond=None)[0]))
    return e,w,center,slope,gain


def prefix_intervals(d):
    """Общая поправка к Q, затем первые j нейтральных направлений в том же порядке."""
    out = []
    previous = None
    r = d["initial_residual"]
    need(r>0., "positive initial norm")
    for j in range(1,d["columns"]+1):
        e,_,center,_,gain = projection(d,j)
        minimum = float(np.linalg.norm(e))
        zero_ratio = math.hypot(minimum,center/gain)/r if gain>0 else None
        record = dict(columns=j, minimum_ratio=minimum/r, center=center, gain=gain,
                      zero_ratio=zero_ratio)
        if minimum<=r:
            reach = gain*math.sqrt((r-minimum)*(r+minimum))
            lo,hi = center-reach,center+reach
            if previous is not None:
                tol = 1.e-9*max(abs(lo),abs(hi),abs(d["drift_offset"]),1.e-11)
                need(lo<=previous[0]+tol and hi>=previous[1]-tol,"non-nested intervals")
            record.update(low=lo,high=hi,feasible=bool(lo<=1.e-11 and hi>=-1.e-11))
            previous = lo,hi
        else:
            need(previous is None, "lost feasible prefix")
            record.update(low=None,high=None,feasible=False)
        out.append(record)
    if "drift_low" in d:
        need(previous is not None and np.allclose(previous,[d["drift_low"],d["drift_high"]],
                                                   rtol=1.e-9,atol=1.e-21),"final interval")
    return out


def price(d):
    e,w,center,slope,gain = projection(d,d["columns"])
    need(np.allclose([np.linalg.norm(e),center,gain],
                     [d["linear_minimum"],d["minimum_D"],d["drift_gain"]],
                     atol=1.e-22,rtol=1.e-9), "different projection")
    eta = 1.e-11
    exact,slack,q = band(e,w,center,slope,gain,eta)
    r = d["initial_residual"]
    need(r>0 and slack<=exact, "residual or slack")
    if "drift_slack_low" in d:
        inside = d["drift_slack_low"]<=eta and d["drift_slack_high"]>=-eta
        need(inside==(slack<=r) or math.isclose(r,slack,rel_tol=1.e-9), "slack interval")
    lost = [k for k,x in d.get("initial_norms",{}).items() if x<=eta<d["trial_norms"][k]]
    return dict(reason=d["reason"],exact_ratio=exact/r,slack_ratio=slack/r,
                best_linear_Q=q,lost_internal=lost,prefixes=prefix_intervals(d))


if __name__=="__main__":
    for arg in sys.argv[1:]:
        p = read(Path(arg))["point.json"]
        arm = p["arm"]
        c = p["stages"][arm]["charge"]
        need(p["mode"]==c["method"]=="drift_krylov" and
             len(c["trials"])==c["attempts"], "wrong method or trials")
        for d in c["trials"]:
            print(arg,d["step"],json.dumps(price(d),allow_nan=False))
