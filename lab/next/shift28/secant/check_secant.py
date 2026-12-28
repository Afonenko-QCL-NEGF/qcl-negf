"""Малая сверка арифметики сводки. Не заменяет независимое чтение матриц."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import tomllib

PIN = "2b7c2ae2b7e6bab07a5eb4a435c6b4fcc5029c84"
TREE = "2d4b902a8aafb0b146649667ff51326c94d31220"
BASE = Path(__file__).resolve().parent
PARTS = ("filling", "width", "potential")


def sha(p):
    assert p.is_file() and not p.is_symlink() and p.stat().st_size < 32*2**20, p
    return hashlib.sha256(p.read_bytes()).hexdigest()


def close(a, b, atol=1e-27, rtol=2e-10):
    assert math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=rtol, abs_tol=atol), (a, b)


def check_observation(x, w, phi):
    close(x["norm"], math.hypot(x["n"], x["p"], x["U"]))
    close(x["norm"], math.hypot(x["projection"], x["perp"]))
    y = x["moment"]
    b = y["by_phase"]
    avg = math.fsum(u*v for u, v in zip(w, b, strict=True))
    sq = math.fsum(u*v*v for u, v in zip(w, phi, strict=True))
    slope = math.fsum(t*p*(v-avg) for t, p, v in zip(w, phi, b, strict=True))/sq
    rms = math.sqrt(math.fsum(u*v*v for u, v in zip(w, b, strict=True)))
    close(y["mean"], avg, atol=2e-12*rms+1e-30)
    close(y["slope"], slope, atol=2e-12*rms+1e-30)
    close(y["rms"], rms)
    close(rms, math.hypot(y["mean"], y["slope"]*math.sqrt(sq), y["nonlinear_rms"]))


def verify_direct(d, w, phi):
    for k in ("v", "after", "rx", "ry", "dr"):
        check_observation(d[k], w, phi)
    close(d["gain"], d["after"]["norm"]/d["v"]["norm"])
    close(d["dr_to_v"], d["dr"]["norm"]/d["v"]["norm"])
    close(d["gain"]**2, 1 + d["dr_to_v"]**2 + 2*(d["v_rayleigh"]-1))
    for j in range(len(w)):
        a, b = d["lhs13"][j], d["rhs13"][j]
        close(a-b, d["closure13"][j])
        close(a, d["dr"]["moment"]["by_phase"][j])
        close(a-b - (d["ell_y_ry"][j]-d["rx"]["moment"]["by_phase"][j]), d["roundoff13"][j])
        assert abs(b) <= d["bound13"][j]*(1+1e-9)+1e-28
    return dict(moment_slope=d["v"]["moment"]["slope"], projected_norm=d["v"]["projection"],
                v_perp=d["v"]["perp"], dr_perp=d["dr"]["perp"],
                max_bound13=max(d["bound13"]), max_closure13=max(map(abs, d["closure13"])))


def verify_end(row, w, phi):
    d = row["direct"]
    stats = verify_direct(d, w, phi)
    verify_direct(row["archive"], w, phi)
    check_observation(row["A_error"], w, phi)
    close(row["A_error_relative"], row["A_error"]["norm"]/d["dr"]["norm"])
    close(row["A_error_per_v"], row["A_error"]["norm"]/d["v"]["norm"])
    by = row["terms"]
    for k in (*PARTS, "combined"):
        term = by[k]
        check_observation(term["A"], w, phi)
        check_observation(term["input"], w, phi)
        close(term["D_I"], math.fsum(term["D_profile"]),
              atol=1e-13*math.fsum(map(abs, term["D_profile"]))+1e-28)
        close(term["err11_relative"],
              math.hypot(*(a+b for a, b in zip(term["lhs11"], term["term_row11"], strict=True)))/
              max(math.hypot(*term["scale11"]), float.fromhex("0x1p-1022")))
    c = by["combined"]
    close(c["input"]["norm"], d["v"]["norm"])
    close(row["A_per_v"], c["A"]["norm"]/d["v"]["norm"])
    close(row["DI_error"], c["D_I"]-row["dI"])
    close(row["DI_additivity"], sum(by[k]["D_I"] for k in PARTS)-c["D_I"])
    close(row["dI_reproduction"], row["dI"]-row["archive_dI"])
    assert row["within_branch"] == (c["branch_radius"] > 1 and c["active"] == 0)
    return dict(**stats, v=d["v"]["norm"], gain=d["gain"], dr_to_v=d["dr_to_v"],
                A_per_v=row["A_per_v"], relative_secant_error=row["A_error_relative"],
                reproduction_per_dr=row["dr_reproduction"]/d["dr"]["norm"],
                additivity_per_dr=row["A_additivity"]/d["dr"]["norm"],
                max_err11=max(t["err11_relative"] for t in by.values()),
                signed_shares_dr={k: by[k]["dot_dr"]/d["dr"]["norm"]**2 for k in PARTS},
                norms_per_dr={k: by[k]["A"]["norm"]/d["dr"]["norm"] for k in PARTS},
                D_I={k: by[k]["D_I"] for k in (*PARTS,"combined")},
                delta_I=row["dI"], within_branch=row["within_branch"])


def check(batch, expected_app=None):
    assert __debug__
    receipt = batch/"receipt.sha256"
    metrics = batch/"metrics.toml"
    assert receipt.read_text().split() == [sha(metrics), "metrics.toml"]
    result = tomllib.loads(metrics.read_text())
    assert result["schema"] == "qcl-v843-secants/v1" and result["step"] == 8
    assert result["process"] == "completed" and result["rss"] < result["cap"]
    assert result["script_sha256"] == sha(BASE/"run_secant.jl")
    assert result["parents_sha256"] == sha(BASE/"parents.toml")
    assert result["physical_validation"] == "pending" and result["diagnostic_only"] is True
    assert result["versions"]["tree_verified"] and result["pin"] == result["versions"]["core_revision"] == PIN
    assert result["versions"]["core_git_tree_sha1"] == TREE
    if expected_app is not None:
        assert result["app"] == expected_app
    parents = tomllib.loads((BASE/"parents.toml").read_text())
    assert result["source"] == parents["revision"]
    suite = batch.parent/"suite.toml"
    if suite.exists():
        t = tomllib.loads(suite.read_text())
        assert (batch.parent/"tests.log").read_text().split() == [sha(suite), "suite.toml"]
        assert t["receipt"] == sha(receipt) and t["app"] == result["app"] and t["revision"] == PIN
        assert t["versions"] == result["versions"] and "run_secant" in t["controls"]
    report = {"metrics_sha256": sha(metrics), "app": result["app"], "diagnostic_only": True}
    for model, first, n in (("M6",10090,9), ("S3",10141,12)):
        case = result["cases"][model]
        second = 10091 if model == "M6" else 10184
        assert case["jobs"] == [first, second]
        assert case["parent_sha256"] == [next(r["sha7"] for r in parents["case"] if r["job"] == j)
                                          for j in case["jobs"]]
        for tag in ("H", "C"):
            arm = case[tag]
            assert arm["verified"] == (max(arm["relative"].values()) < 1e-10 and abs(arm["charge_error"]) < 5e-14)
        assert case["verified"] == (case["H"]["verified"] and case["C"]["verified"])
        w, phi = case["phase_weights"], case["phase_nodes"]
        assert len(w) == len(phi) == n
        for j in range(n):
            close(w[j], 1/n)
            close(phi[j], (j+.5)/n-.5)
        close(sum(case["U_weights"]), 1.)
        assert min(case["qk"]) > 0 and min(case["U_weights"]) > 0
        assert case["need"] <= case["max_bytes"] <= result["cap"]
        a,b = case["H_to_C"],case["C_to_H"]
        for k in ("v","after","dr"):
            close(a["direct"][k]["norm"], b["direct"][k]["norm"])
        close(a["dI"], -b["dI"])
        check_observation(case["average_A_error"], w, phi)
        close(case["average_A_error_relative"], case["average_A_error"]["norm"]/a["direct"]["dr"]["norm"])
        close(case["average_DI_error"], (a["terms"]["combined"]["D_I"]-b["terms"]["combined"]["D_I"])/2-a["dI"])
        report[model] = dict(archive_verified=case["verified"], average_relative=case["average_A_error_relative"],
                             H_to_C=verify_end(a,w,phi), C_to_H=verify_end(b,w,phi))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch",type=Path)
    parser.add_argument("--app")
    args = parser.parse_args()
    print(json.dumps(check(args.batch,args.app), ensure_ascii=False, indent=2, allow_nan=False))
