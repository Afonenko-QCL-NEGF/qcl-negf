import json
import sys

import pytest

from qcl_negf_results.cli import main


def test_free_tail_cli_exposes_late_failure_and_missing_observations(tmp_path, monkeypatch, capsys):
    source = tmp_path / "tail.json"
    monkeypatch.setattr(sys, "argv", ["qcl-negf-results", "audit-free-tail", str(source)])
    rows = [{"source_sha256": "6"*64, "step": step, "free": True,
             "values": {"charge_fraction": 2e-11 + (step-537)*3.4e-12}}
            for step in range(537, 817)]
    record = dict(first_step=537, expected_steps=280, rows=rows)
    source.write_text(json.dumps(record))
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "violation" and result["incomplete"]
    assert result["physical_validation"] == "pending" and result["missing"]["r_P"] == 280
    assert result["first_violation"] == 561 and result["violating_steps"] == 256
    assert result["metrics"]["charge_fraction"]["drift_per_step"] == pytest.approx(3.4e-12, abs=1e-23)
    rows[23]["free"] = False
    for bad in [record, dict(record, first_step=539), {"rows": []}, None]:
        source.write_text(json.dumps(bad))
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == 2 and capsys.readouterr().err
    source.write_text('{"rows":[],"rows":[]}')
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2 and "duplicate" in capsys.readouterr().err
