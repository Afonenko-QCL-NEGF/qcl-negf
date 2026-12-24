using Pkg, TOML
import QCLNEGFRunner as Runner

# Сам расчёт получает только исходную опору, пакет и независимо переданный
# хеш. Полный родитель нужен на стороне Analysis после возврата.
length(ARGS)==5 || error("expected CARD SEED PACKAGE SHA256 OUTPUT")
card, seed, packet, signature, dest = ARGS
options = last(Runner._zero_route(0)).options
@assert Runner._bdd_versions()["tree_verified"]
@assert Runner._linked_file_digest(joinpath(packet,"transport.toml"))==signature
row = @time Runner._causal_step(card,seed,dest;
    restart=packet,transport_sha256=signature,mass=true,options...)
@assert row["process"]=="completed" && row["physical_validation"]=="pending"
@assert row["radial"]["order"]==2 && row["metrics"]["roots"]==0
@assert row["used_mu"]==row["fresh_mu"] && !row["transfer"]["correction"]
@assert row["previous_sha256"]==Runner._linked_file_digest(joinpath(packet,"summary.toml"))
saved = TOML.parsefile(joinpath(dest,"summary.toml"))
@assert isequal(Runner._bdd_causal_seal(row),Runner._bdd_causal_seal(saved))
@show row["metrics"] Sys.maxrss()
