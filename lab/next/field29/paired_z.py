"""Контроль суммы по кольцам из кратких отчётов переноса и старого D."""
from pathlib import Path
import sys

from compare import need, read
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"theory29"))
from horizon import profiles


def report(h, c):
    need(all(not s["independent"]["disagreements"] and len(s["profile"])==11
             for s in (h,c)), "inconsistent short profiles")
    gap, bound = profiles(h,c)
    print("gap",gap,"lower",bound,"delta_N",c["N"]-h["N"],"delta_J",c["J"]-h["J"])
    return gap


def compare_warm(root, tag):
    a,b = (read(root/"c2"/(tag+"w"+s))["point.json"] for s in "hc")
    need(a["arm"]=="H" and b["arm"]=="C" and a["bridge"] and b["bridge"], "bridge pair")
    need(a["model"]==b["model"]=={"s":"S3","m":"M6"}[tag] and a["la"]==b["la"]=="aligned"
         and all(a["source"][k]==b["source"][k] for k in ("versions","app","source")), "assembly")
    for k in ("common","zero","archive_app"):
        need(a["archive"][k]==b["archive"][k], "different "+k)
    for k in ("start","sha256"):
        need(a["archive"][k]!=b["archive"][k], "same "+k)
    print(a["model"],a["archive"]["zero"],a["archive"]["common"])
    x = report(a["direct"],b["direct"])
    if tag=="s":
        return
    records = read(root/"r3"/"rd3")
    pair = records["review.json"]["pair"]
    need(pair["identity"]==[a["model"],a["la"],"krylov",a["archive"]["common"]], "different roots")
    for s in (a,b):
        arm = s["arm"]
        row = records["exp1md"+arm.lower()+".json"]
        old = s["archive"]
        field = pair["arms"][arm]
        need(row["source"]["app"]==old["archive_app"] and row["seed"]["source"]==old["source"]
             and row["seed"]["sha256"]==old["sha256"] and max(s["relative"].values())<1.e-10
             and row["stages"][arm]==field and field["prepared"]==80 and len(field["steps"])==8,
             "different preparation")
    y,z = (report(*(pair["arms"][arm]["steps"][n] for arm in "HC")) for n in (0,-1))
    if min(x,y,z)>0:
        print("factors",x/y,y/z,"step ratios",(y/x)**(1/80),(z/y)**(1/7))


if __name__=="__main__":
    for model in "sm":
        compare_warm(Path(sys.argv[1]), model)
