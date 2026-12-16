# Run as task.jl in a prepared batch. Wait for a callback while fd 1 is redirected.
using TOML
path = joinpath("result", "summary.toml")
open(path, "w") do io
    redirect_stdout(io) do
        println("process = true")
        done = Channel{Nothing}(1)
        timer = Timer(0.01) do _
            Main.QCLBatch.stamp("running")
            put!(done, nothing)
        end
        try
            timedwait(() -> isready(done), 15.0) == :ok || error("No heartbeat")
        finally
            close(timer)
        end
        println("heartbeat = true")
        flush(stdout)
    end
end
TOML.parsefile(path) == Dict("process" => true, "heartbeat" => true) ||
    error("Heartbeat corrupted redirected TOML")
