include("lab/next/shift28/run.jl")
args29 = String.(split(readchomp("controls")))
if args29==["replay"]
    include("replay.jl")
elseif length(args29)==3
    model,la,phase = args29
    @assert model in ("S3","M6") && la in ("aligned","overlap") && phase=="zero"
    V843Shift.run(model,Int[];la,preview=false)
else
    include("field.jl")
    DriftField.run(args29...)
end
