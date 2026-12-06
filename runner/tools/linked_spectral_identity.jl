using HDF5, LinearAlgebra, SHA, TOML
using QCLNEGF.LinkedTransport: TailGeometry, linked_spectral_identity

file_sha(path) = open(io -> bytes2hex(sha256(io)), path)
function checked_asset(directory, metadata, filename, ::Type{T}) where {T}
    entry = metadata["assets"][filename]
    bytes = read(joinpath(directory, filename))
    bytes2hex(sha256(bytes)) == entry["sha256"] || error("SHA-256 mismatch: $filename")
    return reshape(reinterpret(T, bytes), Tuple(entry["shape"]))
end

function run_audit(plan_path, grid_directory, held_plan_path, archive_path, output_path)
    BLAS.set_num_threads(1)
    Base.ENDIAN_BOM == 0x04030201 || error("The archived binary arrays require little endian")
    plan = TOML.parsefile(plan_path)
    plan["schema"] == "qcl-qd011-held/v1" || error("Unknown spectral audit plan")
    grid_path = joinpath(grid_directory, "grid.toml")
    file_sha(grid_path) == plan["grid_sha256"] || error("Grid SHA-256 mismatch")
    file_sha(held_plan_path) == plan["held_plan_sha256"] || error("Held plan SHA-256 mismatch")
    file_sha(archive_path) == plan["held_hdf_sha256"] || error("Archive SHA-256 mismatch")
    grid = TOML.parsefile(grid_path)
    asset(name, type) = checked_asset(grid_directory, grid, name * ".bin", type)

    q = asset("Q", ComplexF64)
    faces = asset("faces_nm", Float64)
    passport = plan["passport_faces_nm"]
    length(faces) == size(q, 1) + 1 &&
        all(isfinite, faces) && all(>(0), diff(faces)) || error("Invalid physical faces")
    all(isfinite, passport) && all(>(0), diff(passport)) || error("Invalid passport faces")
    rounding = 8eps(last(passport))
    abs(first(faces) - first(passport)) <= rounding &&
        abs(last(faces) - last(passport)) <= rounding || error("Period endpoints differ")
    errors = [minimum(abs.(faces .- boundary)) for boundary in passport]
    maximum(errors) <= rounding || error("Missing physical layer or interface face")

    radial = asset("radial", Float64)
    energy = plan["energy_scaled"]
    ring = plan["radial_index"]
    isapprox(radial[ring] / grid["nm_per_scaled_length"], plan["k_nm_inv"]; rtol=8eps()) ||
        error("Radial address mismatch")
    grid["eV_per_scaled_energy"] * 1000 == plan["energy_scale_meV"] ||
        error("Energy scale mismatch")
    modes, h = asset("W", ComplexF64), asset("H", ComplexF64)
    shifted, offsets, triplets = h5open(archive_path, "r") do archive
        (vec(read(archive["shifted_energies"])), read(archive["offsets"]),
            complex.(read(archive["triplets_ref_real"]), read(archive["triplets_ref_imag"])))
    end
    all(isapprox.(shifted, energy .+ offsets .* grid["voltage_scaled"]; atol=8eps(), rtol=0)) ||
        error("Shifted archive energies differ from the frozen node")
    geometry = TailGeometry(modes, q, div(size(modes, 2), length(offsets)),
        offsets, grid["voltage_scaled"], length(offsets) - 1)

    ispath(output_path) && error("Audit output already exists")
    mktemp(dirname(abspath(output_path))) do temporary, stream
        close(stream)
        h5open(temporary, "w") do out
            out["schema"] = plan["schema"]
            out["plan_sha256"] = file_sha(plan_path)
            out["archive_sha256"] = plan["held_hdf_sha256"]
            out["held_plan_sha256"] = plan["held_plan_sha256"]
            out["grid_sha256"] = plan["grid_sha256"]
            out["faces_nm"] = faces
            out["passport_face_error_nm"] = errors
            out["energy_scaled"] = energy
            for (name, eta) in (("archived", 0.0), ("regulated", plan["eta_scaled"]))
                group = create_group(out, name)
                group["eta_scaled"] = eta
                result = linked_spectral_identity(geometry, energy, h[:, :, ring], triplets; eta)
                for key in keys(result)
                    group[string(key, "_real")] = real(result[key])
                    group[string(key, "_imag")] = imag(result[key])
                end
            end
        end
        mv(temporary, output_path)
    end
end

length(ARGS) == 5 || error("Usage: linked_spectral_identity.jl PLAN GRID HELD_PLAN ARCHIVE OUTPUT")
run_audit(ARGS...)
