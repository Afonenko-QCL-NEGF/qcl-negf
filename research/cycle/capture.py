"""Подготовить метаданные до открытия транзакции общей памяти."""

import os
import time
from pathlib import Path

from . import catalog, delivery, evidence, local_catalog, memory, pool_catalog


def settings(db, config):
    if config is None:
        config = memory.DB.with_name("catalog.toml")
        if db.resolve() != memory.DB.resolve() or not config.is_file():
            return {}
    options = memory.read(config)
    if (
        options.keys() - {"pool", "since", "roots", "archive"}
        or type(options.get("pool", False)) is not bool
        or type(options.get("since", 0)) is not int
        or options.get("since", 0) < 0
        or not isinstance(options.get("roots", []), list)
    ):
        raise ValueError(f"Проверьте параметры каталога в {config}")
    options["roots"] = [
        Path(os.path.abspath(config.parent / p)) for p in options.get("roots", [])
    ]
    if "archive" in options:
        options["archive"] = config.parent / options["archive"]
    return options


def _job(ad, history):
    job, proc = int(ad["ClusterId"]), int(ad["ProcId"])
    status = ad["JobStatus"]
    state = {
        1: "idle",
        2: "running",
        3: "removed",
        4: "completed",
        5: "held",
        6: "transferring",
        7: "suspended",
    }.get(status, "unknown")
    if status == 4:
        if ad.get("ExitBySignal"):
            state = "signal"
        elif type(ad.get("ExitCode")) is int:
            state = "exit" + str(ad["ExitCode"])
    key = ad.get("GlobalJobId") or f"{job}.{proc}#{ad.get('QDate', 0)}"
    metadata = {k: v for k, v in ad.items() if k != "files"}
    metadata["history"] = history
    receipts = {
        item["sha256"]
        for item in ad.get("files", [])
        if item["path"].replace("\\", "/") in ("receipt.toml", "result/receipt.toml")
        and item.get("sha256")
        and item["state"] in ("observed", "verified")
    }
    if len(receipts) == 1:
        metadata["receipt_sha256"] = receipts.pop()
    return {
        "key": "pool:" + key,
        "job": job,
        "proc": proc,
        "root": "qcl-condor:" + ad["Iwd"],
        "state": state,
        "metadata": metadata,
        "files": ad.get("files", []),
        "pending": not history or bool(ad.get("incomplete")),
    }


def _poll(db, start, since=None):
    last, pending = catalog.checkpoint(db)
    retry = {
        key: ad["Iwd"]
        for key, ad in pending.items()
        if ad.get("history") and Path(ad.get("Cmd", "")).name != "condor_dagman"
    }
    live = sorted(pending.keys() - retry.keys())
    floor = last or start
    if since is not None:
        floor = min(last, since) if last else since
    data = pool_catalog.fetch(floor, live, retry)
    if data.get("error") or type(data["as_of"]) is not int or data["as_of"] <= 0:
        raise ValueError(data.get("error") or "Нет времени среза HTCondor")
    by_key = {}
    missing = set(pending)
    for history, ads in ((False, data["ads"]), (True, data["history"])):
        for ad in ads:
            item = _job(ad, history)
            by_key[item["key"]] = item
            missing.discard(f"{item['job']}.{item['proc']}")
    for key, files in data.get("rechecked", {}).items():
        ad = dict(pending[key])
        for field in ("incomplete", "identity", "receipt_sha256"):
            ad.pop(field, None)
        item = _job(ad | files, True)
        by_key[item["key"]] = item
        missing.discard(key)
    warnings = []
    if missing:
        warnings.append(
            "Нет в очереди и истории, оставлены для сверки "
            + ", ".join(sorted(missing))
        )
    return data["as_of"], list(by_key.values()), warnings


def prepare(db, options, inbox, incoming, offline, *, since=None):
    """Отказ SSH не продвигает курсор и не препятствует местной регистрации."""
    batch = {
        "seen": time.time_ns(),
        "pool": "disabled",
        "warnings": [],
        "items": [],
        "archive": options.get("archive"),
    }
    if options.get("pool"):
        batch["pool"] = "offline"
        if not offline:
            try:
                stamp, rows, warnings = _poll(db, options.get("since", 0), since)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                batch["pool"] = "unavailable"
                batch["warnings"].append(str(exc))
            else:
                batch.update(pool="ok", as_of=stamp)
                batch["warnings"].extend(warnings)
                batch["items"].extend(rows)
    # Совпадение с принятыми копиями проверяется в транзакции по пути и SHA.
    # По прежнему пути уже может лежать другое задание.
    batch["items"].extend(delivery.catalog_entries(inbox))
    seen = set()
    roots = list(options.get("roots", []))
    if incoming.is_dir():
        roots.append(incoming)
    known = catalog.local_stamps(db)
    batch["unchanged"] = {}
    for folder in roots:
        try:
            if not folder.is_dir():
                raise FileNotFoundError(folder)
            for item in local_catalog.entries(
                folder, known, unchanged=batch["unchanged"]
            ):
                if item["root"] not in seen:
                    seen.add(item["root"])
                    batch["items"].append(item)
        except OSError as exc:
            batch["warnings"].append(f"Ошибка чтения {folder} · {exc}")
    return batch


def reviewed(summary, bundle, spec, *, stamps=None):
    """Только выводы независимого читателя могут заполнить поле physical."""
    root = bundle.resolve()
    program = summary["name"]
    origin = summary.get("provenance") or {}
    for attempt in summary["attempts"]:
        receipt = attempt.get("receipt_sha256")
        identity = receipt or memory.fingerprint(
            [attempt.get(k) for k in ("id", "cluster", "attempt", "primary_sha256")]
        )
        metadata = {
            k: attempt[k]
            for k in (
                "attempt",
                "id",
                "physical",
                "assessment",
                "first_violation",
                "input_sha256",
                "core_revision",
                "receipt_sha256",
                "primary_sha256",
                "restart_sha256",
                "files",
            )
            if attempt.get(k) is not None
        }
        metadata["program"] = program
        folder = root
        files = []
        if receipt and origin.get("receipt_sha256") == receipt:
            folder = (root / spec["pair"]).resolve()
            receipt_path = evidence.output_file(folder, "receipt.toml")
            receipt_stamp = evidence.output_stamp(receipt_path)
            outputs = memory.read(receipt_path)["outputs"]
            if evidence.digest(receipt_path) != receipt:
                raise ValueError("Квитанция изменилась после сверки")
            if "receipt.toml" in outputs:
                raise ValueError("Квитанция не может включать саму себя")
            for name, sha in {"receipt.toml": receipt, **outputs}.items():
                verified = (
                    name == "receipt.toml"
                    or name in origin["hashes"]
                    or origin["verified_outputs"] == len(outputs)
                )
                state = "verified" if verified else "declared"
                path = evidence.output_file(folder, name, allow_missing=not verified)
                if path is None:
                    size, state = None, "missing"
                else:
                    stamp = evidence.output_stamp(path)
                    expected = (
                        receipt_stamp
                        if name == "receipt.toml"
                        else (stamps or {}).get(name)
                    )
                    if verified and stamp != expected:
                        raise ValueError(f"Файл изменился после сверки: {name}")
                    size = stamp[0]
                files.append(
                    {
                        "path": name,
                        "state": state,
                        "sha256": sha,
                        "size": size,
                        "evidence": "receipt.toml",
                    }
                )
        yield {
            "key": f"review:{program}:{identity}",
            "root": str(folder),
            "job": attempt.get("cluster"),
            "state": "reviewed",
            "metadata": metadata,
            "files": files,
        }
    reports = [
        {"path": p, "state": "observed", "sha256": h, "evidence": "review"}
        for p, h in summary.get("reports", {}).items()
        if not p.startswith("inbox/")
    ]
    if reports:
        yield {
            "key": f"reports:{program}",
            "root": str(root),
            "state": "observed",
            "metadata": {"program": program},
            "files": reports,
        }
