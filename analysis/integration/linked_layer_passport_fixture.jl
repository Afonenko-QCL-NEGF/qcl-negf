using SHA, TOML

function fixture_layer_passport(root, archives)
    device = "device.toml"
    content = "period_nm = 3.0\nlayer_thickness_nm = [1.0, 1.0, 1.0]\n"
    write(joinpath(root,device),content)
    digest = bytes2hex(sha256(content))
    entries = [Dict("input_id"=>QCLNEGFRunner._read_linked_checkpoint(archive).identity["id"],
                    "origin_nm"=>0.0,"heterointerfaces_nm"=>[1.0],
                    "device_file"=>device,"device_sha256"=>digest) for archive in archives]
    path = joinpath(root,"layer-passport.toml")
    open(io -> TOML.print(io,Dict("schema"=>"qcl-negf-linked-layer-passport/v1","inputs"=>entries)),path,"w")
    return path
end
