module LinkedActionTests
using HDF5, Test
import QCLNEGFRunner as Runner

@testset "Запись LO без копии непрерывного канала" begin
    mktempdir() do directory
        p = (;en=collect(1.0:64), we=ones(64), wk=[0.25,0.75], energy_scale_eV=0.1)
        source = reshape(collect(1.0:1024*2*64*2*5),1024,2,64,2,5)
        path = joinpath(directory,"lo.h5")
        receipt = Runner._write_linked_action(path,p,source,"test")
        expected = source[:,:,:,:,1]
        h5open(path,"r") do file
            @test read(file,"lo_action") == expected
            binding = read(file,"binding_toml")
            @test read(file,"action_sha256") == receipt.sha256 ==
                Runner._linked_state_digest(binding,(p.en,p.we,p.wk,expected))
        end
        second = joinpath(directory,"second.h5")
        bytes = @allocated Runner._write_linked_action(second,p,source,"test")
        @test bytes < sizeof(expected)

        # Первый шаг в памяти не показывает пропуски между срезами энергии.
        strided = view(source,:,:,1:2:64,:,:)
        half = merge(p,(;en=p.en[1:2:64], we=p.we[1:2:64]))
        sampled = joinpath(directory,"sampled.h5")
        Runner._write_linked_action(sampled,half,strided,"test")
        @test h5read(sampled,"lo_action") == strided[:,:,:,:,1]
        @test_throws BoundsError Runner._write_linked_action(path,p,source[:,:,:,:,1:0],"test")
    end
end
end
