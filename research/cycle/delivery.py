"""Атомарная регистрация завершённых пакетов. Каталог расчёта открываем только для чтения."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import tomllib
from pathlib import Path

from .evidence import digest, output_file, verify_outputs
from .local_catalog import job_identity
from .maintenance import raise_error
from .memory import fingerprint, read


def packets(inbox, *, receipt=None):
    if not inbox or not inbox.exists():
        return
    if not inbox.is_dir() or inbox.is_symlink():
        raise ValueError("Нужен локальный каталог возвратов без ссылок")
    for folder in sorted(inbox.iterdir()):
        if receipt is not None and folder.name != receipt:
            continue
        if not re.fullmatch("[0-9a-f]{64}", folder.name):
            continue
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Недопустимый пакет возврата")
        marker = output_file(folder, "seal.json")
        hashes = json.loads(marker.read_bytes())
        if (
            set(hashes)
            - {"primary.toml", "replay.toml", "assessment.json", "pass1.json"}
            or not {"primary.toml", "pass1.json"} <= hashes.keys()
        ):
            raise ValueError("Неполный пакет возврата")
        verify_outputs(folder, hashes, hashes)
        if (
            json.loads((folder / "pass1.json").read_bytes())["results"][0][
                "receipt_sha256"
            ]
            != folder.name
        ):
            raise ValueError("Неверная связь с квитанцией")
        yield folder, hashes


def _stamp(path):
    stat = path.stat()
    return [stat.st_size, stat.st_dev, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns]


def _source_path(packet, root):
    return packet / "sources" / (fingerprint(str(root)) + ".json")


def _check_job(result, receipt):
    if (result.parent / "job.toml").is_file() and digest(
        output_file(result.parent, "job.toml")
    ) != receipt.get("job_sha256"):
        raise ValueError("Квитанция чужого задания")


def _save_source(packet, card, result, signature, *, checked=None):
    """Опись вне seal.json. Сводки Analysis не зависят от места хранения."""
    root = result.resolve()
    dest = _source_path(packet, root)
    if dest.parent.is_symlink():
        raise ValueError("Ссылка в каталоге описей")
    dest.parent.mkdir(exist_ok=True)
    raw = output_file(result, "receipt.toml").read_bytes()
    if hashlib.sha256(raw).hexdigest() != signature:
        raise ValueError("Квитанция изменилась")
    receipt = tomllib.loads(raw.decode())
    _check_job(result, receipt)
    names = receipt.get("outputs", {})
    stats = {name: _stamp(output_file(result, name)) for name in names}
    if checked is not None and checked != stats:
        raise ValueError("Выходы изменились после сверки")
    record = {
        "root": str(root),
        "card": str(card.resolve()),
        "receipt": raw.decode(),
        "checked": checked is not None,
        "stats": stats,
    }
    record.update(job_identity(result.parent))
    record["checksum"] = fingerprint(record)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        tmp.write(json.dumps(record, sort_keys=True).encode())
    try:
        if checked is None:
            # Параллельный явный receive мог уже полностью проверить эту копию.
            try:
                os.link(tmp.name, dest)
            except FileExistsError:
                pass
        else:
            Path(tmp.name).replace(dest)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _source_entry(packet, source, metadata):
    record = json.loads(output_file(source.parent, source.name).read_bytes())
    checksum = record.pop("checksum", None)
    if checksum != fingerprint(record):
        raise ValueError("Опись повреждена")
    root = Path(record["root"])
    raw = record["receipt"]
    if (
        not root.is_absolute()
        or _source_path(packet, root) != source
        or hashlib.sha256(raw.encode()).hexdigest() != packet.name
    ):
        raise ValueError("Опись не соответствует пакету")
    receipt = tomllib.loads(raw)
    outputs = receipt["outputs"]
    if record["stats"].keys() != outputs.keys():
        raise ValueError("Состав описи не совпадает с квитанцией")
    # По старому пути уже может находиться другая попытка.
    present = root.resolve() == root and root.is_dir()
    has_receipt = present and (root / "receipt.toml").is_file()
    if has_receipt:
        present = digest(output_file(root, "receipt.toml")) == packet.name
    files = []
    for name, sha in sorted({"receipt.toml": packet.name, **outputs}.items()):
        stamp = record["stats"].get(name)
        size = stamp[0] if stamp else len(raw.encode())
        state = "missing"
        if present and (root / name).is_file():
            path = output_file(root, name)
            verified = (
                has_receipt
                if stamp is None
                else record["checked"] and _stamp(path) == stamp
            )
            state = "verified" if verified else "declared"
        role = name.removeprefix("bdd/").split("/")[0].removesuffix(".toml")
        files.append(
            {
                "path": name,
                "size": size,
                "sha256": sha,
                "role": role,
                "evidence": "receipt.toml" if stamp else "pass1.json",
                "state": state,
            }
        )
    states = {f["state"] for f in files}
    return {
        "key": f"receipt:{packet.name}:{source.stem}",
        "root": str(root),
        "state": next(s for s in ("missing", "declared", "verified") if s in states),
        "metadata": {
            **metadata,
            "card": record["card"],
            "job_sha256": receipt.get("job_sha256"),
            "slot": receipt.get("slot", {}),
            "verified_at_receive": record["checked"],
        },
        "files": files,
        **{k: record[k] for k in ("job", "proc") if k in record},
    }


def catalog_entries(inbox: Path, receipt: str | None = None):
    """Места возврата одной квитанции не образуют новых физических попыток."""
    for packet, hashes in packets(inbox, receipt=receipt):
        row = json.loads((packet / "pass1.json").read_bytes())["results"][0]
        metadata = {
            "receipt_sha256": packet.name,
            "input_sha256": row["input"]["card_sha256"],
            "input": row["input"],
            "resources": row.get("resources", {}),
            "packet": str(packet.resolve()),
        }
        sources = packet / "sources"
        if sources.is_symlink():
            raise ValueError("Ссылка в каталоге описей")
        records = sorted(sources.glob("*.json"))
        for source in records:
            yield _source_entry(packet, source, metadata)
        if not records:
            # Для старых пакетов известны только принятые сводки.
            yield {
                "key": f"receipt:{packet.name}:{fingerprint(metadata['packet'])}",
                "root": metadata["packet"],
                "state": "verified",
                "metadata": metadata,
                "files": [
                    {
                        "path": name,
                        "size": (packet / name).stat().st_size,
                        "sha256": sha,
                        "role": Path(name).stem,
                        "state": "verified",
                        "evidence": "seal.json",
                    }
                    for name, sha in sorted(hashes.items())
                ],
            }


def inspect(card, result, *, checked=None):
    if result.is_symlink() or not result.is_dir():
        raise ValueError("Нужен каталог результата без ссылок")
    receipt = output_file(result, "receipt.toml")
    signature = digest(receipt)
    data = read(receipt)
    outputs = data["outputs"]
    prefix = "bdd/" if "bdd/check.toml" in outputs else ""
    actual = set()
    for root, dirs, files in os.walk(result, onerror=raise_error):
        if any((Path(root) / d).is_symlink() for d in dirs):
            raise ValueError("Ссылка в результате")
        actual.update((Path(root) / f).relative_to(result).as_posix() for f in files)
    if actual != {"receipt.toml", *outputs}:
        raise ValueError("Состав результата не совпадает с квитанцией")
    if checked is not None:
        checked.update((name, _stamp(output_file(result, name))) for name in outputs)
    verify_outputs(result, outputs, outputs)
    pair = result / prefix
    plan = read(pair / "check.toml")
    if plan["input_sha256"] != digest(card):
        raise ValueError("Карточка не соответствует возврату")
    _check_job(result, data)
    passport = plan["passport"]
    if (
        not passport["faces_nm"]
        or not 0 <= passport["error_nm"] <= passport["tolerance_nm"]
    ):
        raise ValueError("Не подтверждены грани")
    paths = {}
    first = {}
    for role in ("primary", "replay"):
        name = f"{role}/summary.toml"
        if prefix + name not in outputs:
            if role == "primary" or first.get("checkpoint"):
                raise ValueError("Нет первичной сводки или требуемого повтора")
            continue
        p = pair / name
        t = read(p)
        if any(
            t[k] != plan[k]
            for k in (
                "input_sha256",
                "configuration",
                "source_identity",
                "execution_options",
                "measure",
            )
        ):
            raise ValueError("Сводка и план различаются")
        if any(
            t["passport"].get(k) != passport[k]
            for k in ("faces_nm", "error_nm", "tolerance_nm", "interfaces_nm")
        ):
            raise ValueError("Грани результата и плана различаются")
        field = t["matsubara"]["continuation"]
        if field.get("checkpoint") and field.get("checkpoint_sha256") != outputs.get(
            prefix + role + "/bdd_checkpoint.toml"
        ):
            raise ValueError("Подменена контрольная точка")
        if field["resume"] != (role == "replay"):
            raise ValueError("Неверная роль повтора")
        if role == "primary":
            first = field
        elif t.get("restart_sha256") != outputs[prefix + "primary/summary.toml"]:
            raise ValueError("Рестарт относится к другой первичной сводке")
        paths[role] = p
    return pair, paths, signature, data, plan


def receive(card, result, inbox, *, matrices=False):
    from .review import component

    checked = {}
    pair, paths, signature, receipt, plan = inspect(card, result, checked=checked)
    if inbox.is_symlink() or inbox.resolve().is_relative_to(result.resolve()):
        raise ValueError("Каталог приёма должен находиться вне результата")
    inbox.mkdir(parents=True, exist_ok=True)
    target = inbox / signature
    upgrading = target.exists()
    if upgrading:
        seals = dict(packets(inbox, receipt=signature))[target]
        if not matrices or "assessment.json" in seals:
            _save_source(target, card, result, signature, checked=checked)
            return {"receipt": signature, "status": "reused"}
    staging = Path(tempfile.mkdtemp(dir=inbox, prefix=".receive-"))
    try:
        docs = []
        for role, src in paths.items():
            dest = staging / (role + ".toml")
            shutil.copyfile(src, dest)
            if digest(dest) != receipt["outputs"][src.relative_to(result).as_posix()]:
                raise ValueError("При копировании изменилась сводка")
            docs.append(dest)
        values = component(
            "analysis",
            "from qcl_negf_results.equilibrium_bdd_delivery import describe; result=[describe(p) for p in paths]",
            docs,
        )
        cfg = plan["configuration"]
        identity = plan["source_identity"]
        row = {
            "attempt": signature,
            "status": "receipt_only",
            "scheduler": {},
            "receipt_sha256": signature,
            "errors": [],
            "warnings": ["scheduler_not_checked"],
            "input": {
                "card_sha256": plan["input_sha256"],
                "core_revision": plan.get("versions", {}).get("core_revision"),
                "stride": cfg["field_stride"],
                "runner_tree": identity["runner"]["source_tree_sha256"],
                "core_tree": identity["core"]["source_tree_sha256"],
            },
            "resources": {
                k: receipt[k]
                for k in (
                    "task_cpu_seconds",
                    "elapsed_task_seconds",
                    "returned_unix_s",
                    "maxrss_bytes",
                )
                if k in receipt
            },
            "comparison": {"link": "verified" if len(paths) == 2 else "no_checkpoint"},
            **dict(zip(paths, values, strict=True)),
        }
        payload = {
            "schema": "qcl-weekend-pass1/v1",
            "physical_assessment": "not_performed",
            "attempts": 1,
            "statuses": {"receipt_only": 1},
            "metadata_only": False,
            "results": [row],
        }

        def save(name, data):
            p = staging / name
            p.write_text(
                json.dumps(data, sort_keys=True, allow_nan=False), encoding="utf-8"
            )
            docs.append(p)

        save("pass1.json", payload)
        if matrices:
            assessment = component(
                "analysis",
                "from qcl_negf_results.equilibrium_bdd_assess import assess_bdd; "
                "card,p=paths; present=lambda n:p/n if (p/n).is_dir() else None; "
                "result=assess_bdd(card,p/'primary',restart=present('replay'),free=present('primary_free'),restart_free=present('replay_free'))",
                [card, pair],
                timeout=None,
            )
            save("assessment.json", assessment)
        component(
            "analysis",
            "from qcl_negf_results.equilibrium_bdd_batch import review_bdd; result=review_bdd(paths,allow_matrices=False)",
            docs,
        )
        if digest(result / "receipt.toml") != signature:
            raise ValueError("Квитанция изменилась")
        hashes = {p.name: digest(p) for p in docs}
        save("seal.json", hashes)
        if upgrading:
            if seals != {k: v for k, v in hashes.items() if k != "assessment.json"}:
                raise ValueError("Изменились ранее зарегистрированные сводки")
            _save_source(target, card, result, signature, checked=checked)
            # Публикуем индекс последним. До замены читатели видят прежний пакет.
            (staging / "assessment.json").replace(target / "assessment.json")
            (staging / "seal.json").replace(target / "seal.json")
        else:
            _save_source(staging, card, result, signature, checked=checked)
            staging.rename(target)
    finally:
        if staging.is_dir():
            shutil.rmtree(staging)
    return {
        "receipt": signature,
        "status": "registered",
        "outputs": len(receipt["outputs"]),
        "assessed": matrices,
    }


def _find_card(directory, expected=None):
    cards = [
        output_file(directory, p.relative_to(directory).as_posix())
        for p in sorted(directory.glob("inputs/*/case.toml"))
    ]
    if expected is None:
        # Единственную карточку сверит inspect вместе с проверкой плана.
        if len(cards) == 1:
            return cards[0]
        for name in ("result/bdd/check.toml", "result/check.toml"):
            if (directory / name).is_file():
                expected = read(output_file(directory, name))["input_sha256"]
                break
    for card in cards:
        if digest(card) == expected:
            return card
    raise ValueError("Нет карточки, соответствующей возврату")


def scan(incoming, inbox):
    """Только локальная выкладка исполнителя с завершённым stdout, без опроса очереди."""
    if (
        not incoming.is_dir()
        or incoming.is_symlink()
        or inbox.resolve().is_relative_to(incoming.resolve())
        or incoming.resolve().is_relative_to(inbox.resolve())
    ):
        raise ValueError("Отделите каталог полученных попыток от реестра")
    inbox.mkdir(parents=True, exist_ok=True)
    known = {d.name for d, _ in packets(inbox)}
    for directory in sorted(incoming.iterdir()):
        if directory.is_symlink() or not directory.is_dir():
            continue
        receipt = directory / "result/receipt.toml"
        stdout = directory / "job.out"
        if not (receipt.is_file() and stdout.is_file()):
            continue
        key = digest(output_file(directory, "result/receipt.toml"))
        result = directory / "result"
        packet = inbox / key
        if key in known and _source_path(packet, result.resolve()).is_file():
            continue
        with output_file(directory, "job.out").open("rb") as stream:
            if not any(
                line.strip() == b"QCL_RECEIPT " + key.encode() for line in stream
            ):
                continue
        if key in known:
            row = json.loads((packet / "pass1.json").read_bytes())["results"][0]
            card = _find_card(directory, row["input"]["card_sha256"])
            _save_source(packet, card, result, key)
        else:
            receive(_find_card(directory), result, inbox)
            known.add(key)
