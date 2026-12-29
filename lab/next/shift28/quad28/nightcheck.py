"""Сверка малых возвратов сравнения Γ7 с уже проверенной точкой 10399."""
import json
import math
from pathlib import Path
import sys

if __package__:
    from . import validate as audit
else:
    import validate as audit


def collect(folder, parents):
    digest, require = audit.read.digest, audit.require
    launch = audit.receipt(folder/"launch.sha256")
    require("plan" in launch and all(digest(folder/f) == sha for f, sha in launch.items()),
            "изменена поставка")
    require(digest(folder/"launch.sha256") == parents["launch"]
            and digest(folder/"job.log") == parents["event_log"], "подмена возврата")
    seen, jobs, rows = set(), [], []
    for i, line in enumerate((folder/"plan").read_text().splitlines()):
        tag, key, orders = line.split()
        job = folder/f"job{i}"
        origin = parents["jobs"][str(i)]
        require(origin["key"] == key and origin["step"] == 8
                and origin["version"] == audit.CORE, "исходная версия или шаг")
        names = ["gl"+x for x in orders.split(",")]
        for name in names:
            token = (origin["model"], origin["shift"], origin["mu"], tuple(origin["nodes"]),
                     tuple(origin["weights"]), tuple(origin["used"]), name)
            require(token not in seen, "дубль "+str(token))
            seen.add(token)
        info = dict(proc=i, tag=tag, stage=key, requested=names, returned=[], complete=False)
        jobs.append(info)
        if not (job/"receipt").exists():
            info["reason"] = "no receipt"
            continue
        require(digest(job/"receipt") == origin["receipt"], "квитанция задания")
        receipt = audit.receipt(job/"receipt")
        require("outcome" in receipt and all(digest(job/f) == sha for f, sha in receipt.items()),
                f"неверная подпись {i}")
        info["exit"] = int((job/"outcome").read_text())
        filename = key+"_8.json"
        if filename not in receipt or "direct.json" not in receipt:
            info["reason"] = "no signed trial"
            continue
        d = json.loads((job/filename).read_text())
        base = json.loads((job/"direct.json").read_text())
        point = base["point"]
        audit.routes.verify_split(point)
        require(key == d["stage"] == base["key"] and d["step"] == point["i"] == 8
                and d["summary_sha256"] == base["digest"] == origin["summary"]
                and d["model"] == base["model"] == origin["model"] and d["mu"] == origin["mu"]
                and d["storage_nodes"] == origin["nodes"] and d["storage_weights"] == origin["weights"]
                and receipt["direct.json"] == origin["direct"]
                and d["schema"] == "quad28-night/v1" and d["diagnostic_only"] is True
                and d["accepted"] is False and d["degree"] == 7 and d["coverage_verified"] is False
                and d["orders"] == names and set(d["trials"]) == set(names[:len(d["trials"])]),
                f"неверное происхождение {i}")
        info.update(reason=d["reason"], returned=names[:len(d["trials"])])
        require((info["exit"] == 0 and d["complete"] is True and d["reason"] == "completed"
                 and info["returned"] == names) or
                (info["exit"] in (75, 124) and d["complete"] is False
                 and d["reason"] in ("QUAD_STOP", "QUAD_MARGIN", "running")), "выход процесса")
        info["complete"] = info["exit"] == 0
        for name in info["returned"]:
            t = d["trials"][name]
            n = int(name[2:])
            x, w = t["offsets"], t["weights"]
            require(len(set(x)) == len(x) == len(w) == t["calls"] == 2*n
                    and min(w) > 0 and abs(math.fsum(w)-1.) <= 1.e-14, name)
            for sign in (-1, 1):
                pairs = [(a,b) for a,b in zip(x,w) if 0 < sign*a < .5]
                require(len(pairs) == n, "разбиение")
                for power in range(2*n):
                    actual = math.fsum(b*a**power for a,b in pairs)
                    expected = sign**power*.5**(power+1)/(power+1)
                    require(abs(actual-expected) < 1.e-14, "момент панели")
            require(len(t["faces"]) == 12 and len(t["profile"]) == 11 and len(t["mass"]) == 4
                    and min(t["profile"]) >= 0 and min(t["mass"]) >= 0
                    and abs(math.fsum(t["profile"])-t["number"]) <= 1.e-10, "профиль или масса")
            rows.append(dict(proc=i, tag=tag, stage=key, rule=name, model=d["model"],
                             source=d["summary_sha256"], failures=point["failures"],
                             dN=t["number"]-point["N"], dJ=t["mean"]-point["J"], N=t["number"],
                             dProfile=math.fsum(abs(a-b) for a,b in zip(t["profile"], point["profile"], strict=True)),
                             dFaces=max(abs(a-b) for a,b in zip(t["faces"], point["faces"], strict=True)),
                             Bphi=t["Bphi"], B0=t["B0"], calls=t["calls"], cpu=t["cpu_seconds"]))
    require(set(parents["jobs"]) == {str(j["proc"]) for j in jobs}, "состав возврата")
    return dict(diagnostic_only=True, accepted=False, jobs=jobs, rows=rows)


if __name__ == "__main__":
    result = collect(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
