"""Проверки границы CLI до чтения больших состояний."""
import sys

import pytest

from qcl_negf_results import cli, modular_phase_audit, multipart, spectrum


@pytest.mark.parametrize(("main", "args", "reason"), [
    (cli.main, "verify-modular card out --restart a --restart=b", "duplicate option --restart"),
    (cli.main, "verify-equilibrium card out --rest a", "unrecognized arguments"),
    (cli.main, "preview path --profile science --profile full-state", "duplicate option --profile"),
    (modular_phase_audit.main, "card out --sha256=a --sha256 b", "duplicate option --sha256"),
    (modular_phase_audit.main, "card out --restart a --restart b", "duplicate option --restart"),
    (modular_phase_audit.main, "card out --repeat", "requires --restart"),
    (modular_phase_audit.main, "card out --restart a", "together"),
    (multipart.main, "verify part --receipt a --receipt b", "duplicate option --receipt"),
    (spectrum.main, "a b --projector-atol 1 --projector-atol 2", "duplicate option --projector-atol"),
])
def test_command_rejects_ambiguous_source(monkeypatch, capsys, main, args, reason):
    monkeypatch.setattr(sys, "argv", ["qcl", *args.split()])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2 and reason in capsys.readouterr().err


def test_separate_controls_still_accumulate(monkeypatch):
    from qcl_negf_results import equilibrium_bdd_assess
    captured = {}
    def read(*args, **kwargs):
        captured.update(kwargs)
        return {}
    monkeypatch.setattr(equilibrium_bdd_assess, "assess_bdd", read)
    monkeypatch.setattr(sys, "argv", "qcl assess-bdd card out --control a b --control c d".split())
    cli.main()
    assert [[str(x) for x in pair] for pair in captured["controls"]] == [["a", "b"], ["c", "d"]]
