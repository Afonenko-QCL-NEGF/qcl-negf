"""Differentiating fixtures for the campaign's independent return reader."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from campaign_read import classify_quadrature, resolve_contrast, result_entry


def write_packet(path, data, expected, *, entry=True):
    sha = "1" * 64
    receipt = {"schema": "v843-worker-receipt-v1", "case_id": "READY_H_LINUX", "family": "H",
               "attempt": 1, "classification": "completed", "ok": True,
               "case_sha256": sha, "case_sha256_observed": sha,
               "source_sha256": sha, "source_sha256_observed": sha,
               "artifacts": {"result.toml": expected} if entry else {}, "result_sha256": expected}
    with ZipFile(path, "w") as packet:
        packet.writestr("status.json", json.dumps(receipt))
        if entry:
            packet.writestr("result.toml", data)


def main():
    with TemporaryDirectory() as work:
        path = Path(work) / "READY_H_LINUX.a01.zip"
        data = b'schema = "fixture/1"\n'
        correct = hashlib.sha256(data).hexdigest()
        write_packet(path, data, correct)
        assert result_entry(path, "1"*64)["status"] == "fixture"
        write_packet(path, data, "0"*64)
        assert result_entry(path, None)["status"] == "technical"
        write_packet(path, data, correct, entry=False)
        assert result_entry(path, None)["status"] == "missing_measurement"
    assert classify_quadrature(0.040, 0.001, 0.01, 0.005) == "reject"
    assert classify_quadrature(0.0105, 0.001, 0.01, 0.005) == "unresolved"
    assert classify_quadrature(0.001, 0.005, 0.01, 0.005) == "unresolved"
    assert classify_quadrature(0.004, 0.001, 0.01, 0.005) == "pass"
    assert resolve_contrast(-4e-4, -3e-4, 1e-6)["direction"] == "decreases"
    assert resolve_contrast(-4e-4, -1e-4, 2e-4)["direction"] == "unresolved"
    print("verified packet, corrupted hash, missing measurement, scientific outcomes, and H resolution")


if __name__ == "__main__":
    main()
