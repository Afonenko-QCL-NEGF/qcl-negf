"""Сборка одноразового входа в измерение цены D поверх того же проверенного входа."""

from pathlib import Path

src = Path(__file__).with_name("probe.jl").read_text()
assert src.count("PhaseProfileProbe.probe(") == 1
code = (
    src.replace(
        "const LT =",
        """include(joinpath(@__DIR__,"phase_price_probe.jl"))
const LT =""",
    )
    .replace("1798546380", "1798546650")
    .replace("qcl-profile-check", "qcl-price-check")
)
code = code.replace(
    "r = PhaseProfileProbe.probe(q,x,raw,a,i->guard(tag,i))",
    """old = TOML.parsefile(verify("../t29profile1/result/batch/metrics.toml",
        "e46656241c298adbbf843fd96e069f1552708867ae7bb21dfd7830e900228bf1"))
    @assert old[tag]["summary"]==h && old[tag]["status"]=="completed"
    @assert old["versions"]==report["versions"] && old["instrument"]==report["instrument"]
    report["price"] = sha(joinpath(@__DIR__,"phase_price_probe.jl"))
    r = PhasePriceProbe.probe(q,x,raw,a,i->guard(tag,i),old[tag]["result"])""",
)
print(code)
