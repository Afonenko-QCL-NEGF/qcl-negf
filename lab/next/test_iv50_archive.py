"""Малые проверки лабораторного архива через окружение Analysis."""
import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
    import qcl_negf_results
except ModuleNotFoundError:
    np = None

if np is not None:
    from iv50_archive import pack_pair, restore_pair


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipIf(np is None, "нужно окружение Analysis")
class ArchiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.summary = self.root / "summary.toml"
        self.archive = self.root / "archive"
        self.dest = self.root / "new"
        text = """
process="completed"
mode_endian="little"
used_mu=0.0
previous_sha256="previous"
nodes=[{phase=-0.375,weight=0.25},{phase=-0.125,weight=0.25},
       {phase=0.125,weight=0.25},{phase=0.375,weight=0.25}]
causal={area_order=2,area_rule="midpoint",area_stencil=7,area_format="hermitian-v1",interpolation="hermite5"}
configuration={rank=2,rings=2}
passport={lattice_K=50.0,E0_eV=0.1}
rule={first=-1,length=3,phase=0.5,step=0.01}
"""
        rng = np.random.default_rng(20261223)
        self.fields = [self.root / f"bdd_fresh_{key}.bin" for key in "np"]
        for path in self.fields:
            a = rng.normal(size=96).astype("<f8")
            a[:3] = (-0., 0., 1e-310)
            path.write_bytes(a.tobytes())
            text += f'[mode_files.{path.stem}]\nelement="Float64"\nshape=[2,2,3,2,4]\nsha256="{sha(path)}"\n'
        self.summary.write_text(text)
        self.origin = sha(self.summary)

    def test_roundtrip(self):
        checksum = pack_pair(self.root, self.origin, self.archive)
        restore_pair(self.summary, self.origin, self.archive, checksum, self.dest)
        self.assertEqual((self.dest / "pair.sha256").read_text().strip(), sha(self.archive))
        for path in self.fields:
            self.assertEqual(sha(path), sha(self.dest / path.name))
        with self.assertRaises(FileExistsError):
            pack_pair(self.root, self.origin, self.archive)
        with self.assertRaises(FileExistsError):
            restore_pair(self.summary, self.origin, self.archive, checksum, self.dest)

    def test_bad_source(self):
        self.fields[0].write_bytes(self.fields[1].read_bytes())
        with self.assertRaisesRegex(ValueError, "changed bdd"):
            pack_pair(self.root, self.origin, self.archive)
        self.assertFalse(self.archive.exists())

    def test_truncated(self):
        checksum = pack_pair(self.root, self.origin, self.archive)
        self.archive.write_bytes(self.archive.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, "archive SHA"):
            restore_pair(self.summary, self.origin, self.archive, checksum, self.dest)
        self.assertFalse(self.dest.exists())
        with self.assertRaisesRegex(ValueError, "truncated"):
            restore_pair(self.summary, self.origin, self.archive, sha(self.archive), self.dest)
        self.assertFalse((self.dest / "pair.sha256").exists())

    def test_changed_generation(self):
        checksum = pack_pair(self.root, self.origin, self.archive)
        self.summary.write_bytes(self.summary.read_bytes() + b"\n")
        for expected in [self.origin, sha(self.summary)]:
            with self.assertRaises(ValueError):
                restore_pair(self.summary, expected, self.archive, checksum, self.dest)
        self.assertFalse(self.dest.exists())

    @unittest.skipUnless(os.getenv("QCL_TEST_JULIA") == "1", "нужна Julia")
    def test_julia_seeks(self):
        checksum = pack_pair(self.root, self.origin, self.archive)
        code = r"""
        include(ARGS[1])
        path, checksum, summary, origin = ARGS[2:5]
        getpair = IV50Archive.reader(path, checksum, summary, origin)
        for k in 2:-1:1, j in 4:-1:1
            pair = getpair(j,k)
            for (file,a) in zip(ARGS[6:7],pair)
                expected = open(file) do io
                    seek(io, ((j-1)*2+k-1)*96)
                    read(io,96)
                end
                @assert expected == reinterpret(UInt8,vec(a))
            end
        end
        # После открытия изменить один бит выбора поля во второй энергии.
        open(path, "r+") do io
            offset = sizeof("QCL-pair-1") + 1 + 32 + 3*8 + 1
            seek(io,offset)
            b = read(io,UInt8)
            seek(io,offset)
            write(io,xor(b,0x01))
        end
        try
            getpair(1,1)
            error("changed pair accepted")
        catch err
            @assert err isa ArgumentError && err.msg == "changed ring"
        end
        """
        subprocess.run(
            ["julia", "--startup-file=no", "--history-file=no", "--check-bounds=yes",
             "-e", code, str(Path(__file__).with_name("iv50_archive.jl").resolve()),
             self.archive, checksum, self.summary, self.origin, *self.fields],
            check=True,
        )


if __name__ == "__main__":
    unittest.main()
