"""Упаковать исторические входы MS30 без сети, HTCondor и численного решения."""

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import subprocess as sp
import sys
import tarfile
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cards

ROOT = Path(__file__).resolve().parents[4]
APP_PATHS = (
    "LICENSE",
    "runner/src",
    "runner/bin",
    "runner/schema",
    "runner/ext",
    "runner/scripts",
    "runner/Project.toml",
    "runner/Manifest.toml",
    "runner/examples",
    "runner/test",
    "analysis/src",
    "analysis/tests",
    "examples/v843-spectrum",
    "lab/next/iv29/spectrum",
    "lab/next/ms30",
    "lab/next/shift28/test_inputs.jl",
)
URL = "https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl.git"
UUID = "25d1ffa8-5cfa-41e3-b02e-8fca5bf51027"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(repo, *args):
    return sp.check_output(["git", "--no-replace-objects", "-C", repo, *args])


def revision(repo, ref):
    return git(repo, "rev-parse", "--verify", ref).decode().strip()


def checked(path):
    path = path.absolute()
    require(path.resolve() == path, f"symlink or non-canonical path: {path}")
    return path


def read_site(path):
    site = json.loads(checked(path).read_text())
    require(
        set(site) == {"machine", "execute", "python", "julia_version", "depots"},
        "site fields",
    )
    require(
        re.fullmatch(r"[a-zA-Z0-9.-]+", site["machine"]) and site["machine"] != "QC",
        "machine",
    )
    require(
        re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", site["julia_version"]),
        "Julia version",
    )
    require(isinstance(site["depots"], list) and site["depots"], "empty depots")
    for p in (site["execute"], site["python"], *site["depots"]):
        require(
            Path(p).is_absolute()
            and ".." not in Path(p).parts
            and all(c.isprintable() and c != ":" for c in p),
            "site path",
        )
    return site


def head(repo, remote):
    require(
        Path(git(repo, "rev-parse", "--show-toplevel").decode().strip()) == repo,
        "repository root",
    )
    require(git(repo, "branch", "--show-current").strip() == b"main", f"branch {repo}")
    rev = revision(repo, "HEAD")
    require(
        rev
        == revision(repo, "refs/heads/main")
        == revision(repo, f"refs/remotes/{remote}/main"),
        f"HEAD must match {remote}/main in {repo}",
    )
    return rev


def archive(repo, rev, target, paths=()):
    # Коммит фиксирован до чтения файлов. В пакете проверяем каждый blob,
    # в том числе исполняемый бит. Режимы gitlink/symlink не поддерживаются.
    listing = git(repo, "ls-tree", "-r", "-z", rev, "--", *paths)
    expected = {}
    for entry in listing.split(b"\0")[:-1]:
        info, rel = entry.decode().split("\t", 1)
        mode, kind, oid = info.split()
        require(kind == "blob" and mode in {"100644", "100755"}, rel)
        expected[rel] = mode, oid
    tar = git(repo, "archive", "--format=tar", rev, "--", *paths)
    with tarfile.open(fileobj=io.BytesIO(tar), mode="r:") as tf:
        require(all(m.isdir() or m.isfile() for m in tf), "unexpected archive entry")
        tf.extractall(target, filter="data")
    files = {
        f.relative_to(target).as_posix(): f for f in target.rglob("*") if f.is_file()
    }
    require(files.keys() == expected.keys(), f"git archive incomplete {repo}")
    for rel, f in files.items():
        mode, oid = expected[rel]
        data = f.read_bytes()
        blob = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        require(
            blob == oid and bool(f.stat().st_mode & 0o100) == (mode == "100755"), rel
        )


def pytest_deps(out, deps):
    # Из установленных колёс нужны только модули Python и их метаданные.
    # Скрипты .venv/bin, байткод, пути установки и плагины не переносим.
    for name in ("pytest", "pluggy", "iniconfig", "packaging", "pygments"):
        (meta,) = deps.glob(f"{name}-*.dist-info")
        packages = {name, meta.name}
        if name == "pytest":
            packages.update({"_pytest", "py.py"})
        require("Root-Is-Purelib: true" in checked(meta / "WHEEL").read_text(), name)
        recorded = []
        with checked(meta / "RECORD").open(newline="") as stream:
            for rel, signature, size in csv.reader(stream):
                p = Path(rel)
                if p.parts[0] not in packages or "__pycache__" in p.parts:
                    continue
                require(".." not in p.parts and not p.is_absolute(), rel)
                if p.parts[0] == meta.name:
                    if (
                        p.name
                        not in {
                            "METADATA",
                            "WHEEL",
                            "entry_points.txt",
                            "top_level.txt",
                        }
                        and "licenses" not in p.parts
                    ):
                        continue
                elif p.suffix not in {".py", ".pyi", ".typed"}:
                    raise ValueError(f"unrecognised Python payload {rel}")
                src = deps / p
                require(src.resolve() == src and src.is_file(), rel)
                data = src.read_bytes()
                value = (
                    base64.urlsafe_b64encode(hashlib.sha256(data).digest())
                    .decode()
                    .rstrip("=")
                )
                require(
                    len(data) == int(size)
                    and signature == "sha256=" + value
                    and b"\0" not in data,
                    rel,
                )
                dest = out / p
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as target:
                    target.write(data)
                recorded.append((rel, signature, size))
        require(
            (out / name / "__init__.py").is_file()
            and any((out / meta.name / "licenses").glob("LICENSE*")),
            name,
        )
        with (out / meta.name / "RECORD").open("x", newline="") as stream:
            csv.writer(stream).writerows(
                sorted(recorded) + [(f"{meta.name}/RECORD", "", "")]
            )
    require(
        (out / "py.py").is_file() and (out / "_pytest/__init__.py").is_file(),
        "pytest compatibility shim",
    )
    sp.run(
        [
            sys.executable,
            "-ISB",
            "-c",
            "import sys; sys.path.insert(0,'testdeps'); import pytest,py,pluggy,iniconfig,packaging,pygments; print('pytest',pytest.__version__)",
        ],
        cwd=out.parent,
        check=True,
    )


def install_solver(pack, solver, core, tree):
    runner = pack / "runner"
    (dep,) = tomllib.loads((runner / "Manifest.toml").read_text())["deps"]["QCLNEGF"]
    project = tomllib.loads((runner / "Project.toml").read_text())
    require(
        (dep["repo-rev"], dep["git-tree-sha1"], dep["uuid"], dep["repo-url"])
        == (core, tree, UUID, URL)
        and "path" not in dep
        and project["sources"]["QCLNEGF"] == {"rev": core, "url": URL}
        and project["deps"]["QCLNEGF"] == UUID,
        "unpublished or unpinned QCLNEGF",
    )
    # slug задаёт Julia. Повторно вычисляем идентификатор по распакованным
    # файлам, чтобы исключить загрузку другой сборки из общего депо.
    julia = [
        "julia",
        "--startup-file=no",
        "--history-file=no",
        "--threads=1",
        "--project=@stdlib",
        "-e",
    ]
    slug = sp.check_output(
        [
            *julia,
            "print(Base.version_slug(Base.UUID(ARGS[1]), Base.SHA1(ARGS[2])))",
            UUID,
            tree,
        ],
        text=True,
    )
    require(re.fullmatch("[a-zA-Z0-9]{5}", slug), "invalid Julia slug")
    root = pack / "packages/QCLNEGF" / slug
    archive(solver, core, root)
    sp.run(
        [
            *julia,
            """
        using Pkg
        actual = bytes2hex(Pkg.GitTools.tree_hash(ARGS[3]))
        @assert actual == ARGS[2]
        @assert basename(ARGS[3]) == Base.version_slug(Base.UUID(ARGS[1]), Base.SHA1(actual))
        """,
            UUID,
            tree,
            root,
        ],
        check=True,
    )
    return slug


def package_inputs(pack, *, zeros=False, replay_ms30=False):
    cards.require_replay(replay_ms30)
    for name in ("cards", "zeros") if zeros else ("cards",):
        for flag in ("--replay-ms30", "--verify"):
            sp.run(
                [sys.executable, "-IB", f"lab/next/ms30/{name}.py", name, flag],
                cwd=pack,
                check=True,
            )
    # Выбор относится только к перечисленным входам. Исходные описи и
    # карточки MS30 остаются неизменными, отметка входит в sources.sha256.
    with (pack / cards.REPLAY_FILE).open("x") as stream:
        stream.write(cards.replay_manifest(pack))


def compose(attempt, solver, deps, site_file, *, zeros=False, replay_ms30=False):
    cards.require_replay(replay_ms30)
    attempt, solver, deps = map(checked, (attempt, solver, deps))
    site = read_site(site_file)
    app = head(ROOT, "origin")
    core = head(solver, "github")
    tree = revision(solver, core + "^{tree}")
    attempt.mkdir(parents=True, exist_ok=False)
    pack = attempt / "pack"
    pack.mkdir()
    archive(ROOT, app, pack, APP_PATHS)
    script = Path(__file__).resolve()
    require(
        sha(pack / script.relative_to(ROOT)) == sha(script),
        "bundle.py differs from main",
    )
    for name, value in (("app", app), ("core", core), ("tree", tree)):
        (pack / (name + ".rev")).write_text(value + "\n")
    slug = install_solver(pack, solver, core, tree)
    pytest_deps(pack / "testdeps", deps)
    package_inputs(pack, zeros=zeros, replay_ms30=replay_ms30)
    files = sorted(pack.rglob("*"))
    for f in files:
        require(
            not f.is_symlink()
            and (f.is_file() or f.is_dir())
            and not any(c in str(f) for c in "\n\r\\")
            and "__pycache__" not in f.parts,
            str(f),
        )
    require(
        head(solver, "github") == core and head(ROOT, "origin") == app, "HEAD changed"
    )
    source = pack / "sources.sha256"
    source.write_text(
        "".join(
            f"{sha(f)}  {f.relative_to(pack).as_posix()}\n"
            for f in files
            if f.is_file()
        )
    )
    sp.run(
        ["sha256sum", "--check", "--strict", "--quiet", "sources.sha256"],
        cwd=pack,
        check=True,
    )
    sp.run(
        [sys.executable, "-IB", "pack/lab/next/ms30/night/graph.py", "plan"],
        cwd=attempt,
        check=True,
    )
    # На неполную сборку отсутствует паспорт площадки.
    with (attempt / "site.json").open("x") as stream:
        json.dump(site, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print("PACKAGED, NO SUBMISSION", attempt, slug, sha(source))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("attempt", type=Path, help="новый каталог попытки")
    parser.add_argument(
        "--solver", required=True, type=Path, help="корень Git-копии Solver"
    )
    parser.add_argument(
        "--site-packages", required=True, type=Path, help="чистые модули pytest"
    )
    parser.add_argument("--site", required=True, type=Path, help="локальный site.json")
    parser.add_argument(
        "--zeros", action="store_true", help="отдельный граф нулевого поля"
    )
    args = cards.parse_ms30_args(parser)
    compose(
        args.attempt,
        args.solver,
        args.site_packages,
        args.site,
        zeros=args.zeros,
        replay_ms30=args.replay_ms30,
    )
