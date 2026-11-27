using TOML, SHA

const FLOOR = 1e-14
const ALGEBRA = 1e-10
const ACTION_LIMIT = 0.01
const REFINEMENT_LIMIT = 0.005
const REFERENCE_COUNTS = (1024, 2048, 4096)
const Q_CASE_SCHEMA = "v843-fullq-case/1"
const COORDINATE_BLOCK = 128

sha(path) = bytes2hex(open(sha256,path))

function quadrature(rule, count, divisor)
    rule in ("uniform", "sector_midpoint") || error("Unknown angular rule")
    count >= 4 && count % 4 == 0 || error("Require a budget divisible by four")
    if rule == "uniform"
        divisor == 0 || error("Uniform rule has no sector")
        return (; angles=2π .* collect(0:count-1) ./ count,
            weights=fill(1/count,count), sectors=fill("full",count), half_width=0.0,
            recipe="periodic trapezoid, angle=2pi*j/N for j=0..N-1, weight=1/N")
    end
    divisor in (32,64) || error("Unsupported sector half-width")
    h = π/divisor
    quarter = count÷4
    near = h .* ((0:quarter-1) .+ 0.5) ./ quarter
    far = h .+ (π-h) .* ((0:quarter-1) .+ 0.5) ./ quarter
    wnear, wfar = h/(2π*quarter), (π-h)/(2π*quarter)
    return (; angles=[-reverse(far); -reverse(near); near; far],
        weights=[fill(wfar,quarter); fill(wnear,2quarter); fill(wfar,quarter)],
        sectors=[fill("rest",quarter);fill("forward",2quarter);fill("rest",quarter)],
        half_width=h,
        recipe="midpoints in equal bins on each of [-pi,-h],[-h,0],[0,h],[h,pi]; N/4 bins each; weight=angular bin width/(2pi)")
end

function read_case(path)
    c = TOML.parsefile(path)
    Set(keys(c)) == Set(("schema","id","rule","nodes","sector_half_width_pi_divisor")) ||
        error("Unexpected Q case keys")
    c["schema"] == Q_CASE_SCHEMA || error("Invalid Q case schema")
    c["id"] isa String && occursin(r"^Q_[a-zA-Z0-9_]+$",c["id"]) || error("Invalid Q case ID")
    c["nodes"] in (64,128,256,512,1024) || error("Unfrozen angular budget")
    return c, quadrature(c["rule"],c["nodes"],c["sector_half_width_pi_divisor"])
end

function rule_record(c, rule; evaluated=nothing)
    row = Dict{String,Any}(
        "schema"=>"v843-fullq-angular-rule/1", "case_id"=>c["id"], "name"=>c["rule"],
        "recipe"=>rule.recipe, "sector_half_width_rad"=>rule.half_width,
        "sector_half_width_pi_divisor"=>c["sector_half_width_pi_divisor"],
        "planned_kernel_evaluations_per_pair"=>length(rule.angles), "angles_rad"=>rule.angles,
        "normalized_weights"=>rule.weights, "sectors"=>rule.sectors)
    if !isnothing(evaluated)
        row["actual_kernel_evaluations_per_pair"] = evaluated
    end
    return row
end

function decision(err, refine; limit=ACTION_LIMIT)
    return if !isfinite(err) || !isfinite(refine)
        "not_measured"
    elseif abs(err-limit) <= refine || refine >= REFINEMENT_LIMIT
        "unresolved"
    elseif err <= limit
        "pass"
    else
        "reject"
    end
end

function write_toml(path, payload)
    temp = path*".partial"
    ispath(path) && error("Existing output: $path")
    open(io->TOML.print(io,payload;sorted=true),temp,"w")
    mv(temp,path)
end
