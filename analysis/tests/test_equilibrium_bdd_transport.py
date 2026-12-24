"""Проверка состава, целостности и публикации компактного входа."""
import hashlib
import tomllib

import pytest
from test_equilibrium_bdd_export import _toml

from qcl_negf_results import equilibrium_bdd_transport as transport


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def paths(tmp_path):
    card, source, step, prior = (tmp_path/name for name in ("card.toml", "seed", "current", "prior"))
    card.write_text("test = true\n")
    for path in (source, step, prior):
        path.mkdir()
        (path/"summary.toml").write_text(f'name = "{path.name}"\n')
    return card, source, step, tmp_path/"packed", prior


def test_real_reader_rejects_incomplete_step(paths):
    card, source, step, dest, prior = paths
    with pytest.raises(ValueError, match="BDD causal step"):
        transport.pack_causal_transport(card, source, step, dest, restart=prior)
    assert not dest.exists()


@pytest.fixture
def archive(paths, monkeypatch):
    # Изолируем протокол копирования от решения матричной задачи.
    card, source, step, dest, prior = paths
    files = {}
    for name in ("bdd_fresh_n", "bdd_fresh_p", "bdd_fresh_U", *(f"extra{i}" for i in range(9))):
        path = step/(name+".bin")
        path.write_bytes(name.encode())
        files[name] = dict(element="Float64", sha256=_sha(path), shape=[1] if name.endswith("_U") else [1]*5)
    seal = step/"causal.toml"
    seal.write_text('schema = "qcl-bdd-causal/v1"\n')
    row = dict(restart_sha256=_sha(source/"summary.toml"), input_sha256=_sha(card),
               previous_sha256=_sha(prior/"summary.toml"), causal_sha256=_sha(seal),
               causal=dict(mode="free", area_format="hermitian-v1"), radial=dict(order=2),
               mode_files=files)

    def verified(c, s, current, *, restart):
        assert (c, s, current, restart) == (card, source, step, prior)
        return dict(kind="bdd_causal_step", source_status="causal_seed", checked_arrays=len(files),
                    summary_sha256=_sha(step/"summary.toml"), source_sha256=_sha(source/"summary.toml"))

    monkeypatch.setattr(transport, "verify_causal_step", verified)

    def pack():
        (step/"summary.toml").write_bytes(_toml(row))
        return transport.pack_causal_transport(card, source, step, dest, restart=prior)

    return row, pack


@pytest.mark.parametrize("prepared", [False, True])
def test_transport_exact_members_and_receipt(paths, archive, prepared):
    card, source, step, dest, _ = paths
    row, pack = archive
    if prepared:
        row["causal"].update(mode="neutral", prepare_steps=6)
        width = step/"bdd_width.bin"
        width.write_bytes(b"width")
        row["mode_files"]["bdd_width"] = dict(element="Float64", sha256=_sha(width), shape=[1]*3)
    signature = pack()
    names = {"summary.toml", "causal.toml", "bdd_fresh_n.bin", "bdd_fresh_p.bin", "bdd_fresh_U.bin"}
    assert {p.name for p in dest.iterdir()} == names | {"transport.toml"}
    for name in names:
        assert not (dest/name).is_symlink() and not (dest/name).samefile(step/name)
        assert _sha(dest/name) == _sha(step/name)
    assert signature == _sha(dest/"transport.toml")
    assert tomllib.loads((dest/"transport.toml").read_text()) == dict(
        schema="qcl-negf-bdd-transport/v1", input_sha256=_sha(card), source_sha256=_sha(source/"summary.toml"),
        summary_sha256=_sha(step/"summary.toml"), causal_sha256=_sha(step/"causal.toml"),
        verified_arrays=12+prepared)
    with pytest.raises(ValueError, match="destination"):
        pack()
    assert signature == _sha(dest/"transport.toml")


@pytest.mark.parametrize("fault", [
    "mix", "node", "unpacked", "axes", "metadata", "source", "symlink", "copy", "mutation", "prior",
])
def test_transport_fails_before_publication(paths, archive, fault, monkeypatch):
    _, _, step, dest, prior = paths
    row, pack = archive
    if fault == "mix":
        row["causal"]["width_mix"] = .5
    elif fault == "node":
        del row["radial"]
    elif fault == "unpacked":
        del row["causal"]["area_format"]
    elif fault == "axes":
        row["mode_files"]["bdd_fresh_p"]["shape"].pop()
    elif fault == "metadata":
        row["mode_files"]["extra0"]["outside"] = "file.bin"
    elif fault == "source":
        (step/"bdd_fresh_n.bin").write_bytes(b"changed")
    elif fault == "symlink":
        src = step/"bdd_fresh_p.bin"
        src.rename(step/"other")
        src.symlink_to(step/"other")
    elif fault == "copy":
        monkeypatch.setattr(transport.shutil, "copyfileobj", lambda src, dst, length: dst.write(b"bad"))
    elif fault == "mutation":
        original = transport.shutil.copyfileobj

        def mutate(src, dst, length):
            original(src, dst, length)
            if src.name == str(step/"bdd_fresh_U.bin"):
                (step/"bdd_fresh_n.bin").write_bytes(b"changed")

        monkeypatch.setattr(transport.shutil, "copyfileobj", mutate)
    elif fault == "prior":
        (prior/"summary.toml").write_bytes(b"changed")
    with pytest.raises(ValueError):
        pack()
    assert not dest.exists() and not list(dest.parent.glob(".bdd-transport-*"))
