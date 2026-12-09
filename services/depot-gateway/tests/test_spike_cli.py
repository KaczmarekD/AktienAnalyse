"""Spike-Werkzeug (D9.5a, ``python -m va_depot_gateway.spike``), gegen die nachgebildete Bank.

Der User startet es in seinem eigenen Terminal: Produktnummer (aus der Umgebung oder verdeckt
abgefragt), Anmeldename, PIN verdeckt, Freigabe in der App. Es schreibt in ein neues Verzeichnis
einen Bericht, die Bankparameter und je Depot die Aufstellung als MT535, alles anonymisiert.

- Nichts Persönliches in einer Datei oder auf dem Bildschirm: weder PIN, Produktnummer,
  Anmeldename, Konto- und Depotnummern, IBAN, Namen, ISIN, WKN noch Beträge.
- Steht trotzdem ein Original in der Ausgabe, schreibt es nichts (Exit 3).
- Fehler in der Eingabe senden nichts an die Bank (Exit 2), ein bestehendes Verzeichnis wird
  nie überschrieben.
- Scheitert der Spike an der Bank, gibt es trotzdem den Bericht (Exit 1); Strg+C schließt den
  Dialog und schreibt nichts (Exit 130).
"""

from __future__ import annotations

import random
import re
from pathlib import Path

import pytest

from va_depot_gateway.domain.anonymize import Mt535Sample
from va_depot_gateway.domain.mt535 import parse_mt535
from va_depot_gateway.entrypoints import spike
from va_depot_gateway.entrypoints.spike import Terminal, main

PRODUCT = "TESTPRODUKT4711"


class Script:
    """Ein Terminal mit festen Antworten; merkt sich, was es zeigte und fragte."""

    def __init__(
        self,
        bank,
        *,
        product: str | None = PRODUCT,
        login: str | None = None,
        pin: str | None = None,
        tan: str | None = None,
        interrupt: bool = False,
    ) -> None:
        self.product = product
        self.login = bank.LOGIN if login is None else login
        self.pin = bank.PIN if pin is None else pin
        self.tan = tan
        self.interrupt = interrupt
        self.said: list[str] = []
        self.asked: list[str] = []
        self.images_at_tan: list[bool] = []

    def say(self, text: str) -> None:
        self.said.append(text)

    def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        if "Anmeldename" in prompt:
            return self.login
        if self.interrupt:
            raise KeyboardInterrupt
        return ""

    def secret(self, prompt: str) -> str:
        self.asked.append(prompt)
        if "Produktnummer" in prompt:
            assert self.product is not None
            return self.product
        if "PIN" in prompt:
            return self.pin
        if "TAN" in prompt:
            self.images_at_tan += [Path(p).exists() for p in self.image_paths()]
            return self.tan or ""
        raise AssertionError(prompt)

    def image_paths(self) -> list[str]:
        return [m[1] for line in self.said if (m := re.search(r"Bild der Freigabe: (.+)$", line))]

    @property
    def output(self) -> str:
        return "\n".join(self.said + self.asked)


def _run(bank, out: Path, script: Script | None = None, *args: str) -> tuple[int, Script]:
    script = script or Script(bank)
    code = main(
        ["--out", str(out), *args],
        console=script,
        session_factory=lambda: bank,
        rng=random.Random(4711),
        sleep=lambda _seconds: None,
    )
    return code, script


def _files(out: Path) -> dict[str, str]:
    return {p.name: p.read_bytes().decode("utf-8") for p in sorted(out.iterdir())}


def _secrets(bank) -> list[str]:
    return [
        bank.PIN,
        PRODUCT,
        bank.LOGIN,
        bank.DEPOT,
        bank.GIRO,
        bank.GIRO_IBAN,
        bank.CARD,
        "Alice",
        "DE0005140008",
        "514000",
        "DEUTSCHE BANK",
        "210,5551139",
    ]


@pytest.fixture(autouse=True)
def _no_product_in_environment(monkeypatch) -> None:
    monkeypatch.delenv("DEPOT_GATEWAY_FINTS_PRODUCT_ID", raising=False)


class TestReport:
    def test_a_spike_writes_report_parameters_and_holdings(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        code, _ = _run(bank, out)
        assert code == 0
        assert sorted(_files(out)) == ["bankparameter.txt", "bericht.md", "depot-1.mt535"]

    def test_nothing_personal_in_a_file_or_on_the_screen(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        _, script = _run(bank, out, None, "--saldo")
        everything = "\n".join(_files(out).values()) + script.output
        for secret in _secrets(bank):
            assert secret.lower() not in everything.lower(), secret

    def test_the_report_names_what_the_spike_is_for(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        _run(bank, out)
        report = _files(out)["bericht.md"]
        for expected in (
            "# Spike FinTS: DKB",
            "Anonymisiert",
            "| 940 | DKB App |",  # Verfahren
            "Gewählt: 940",
            "| HKWPD | nein |",  # TAN je Geschäftsvorfall
            "| 30 | EUR |",  # Depot laut Kontodaten
            "HKWPD",
            "depot-1.mt535",
            "Positionen: 1",
            "mit Einstand: 1",
            "Kaufposten: 1",
            "Zugelassene Verfahren.",  # Rückmeldung der Bank
            "3920",
        ):
            assert expected in report, expected

    def test_the_parameters_are_the_bank_wide_segments(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        _run(bank, out)
        lines = _files(out)["bankparameter.txt"].splitlines()
        assert any(line.startswith("HIBPA:") for line in lines)
        assert any(line.startswith("HIWPDS:") for line in lines)
        assert any(line.startswith("HITANS:") for line in lines)
        assert not any(line.startswith(("HIUPA", "HIUPD")) for line in lines)

    def test_the_holdings_are_a_sample_for_the_parser(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        _run(bank, out)
        raw = (out / "depot-1.mt535").read_bytes()
        assert b"\r\n" in raw  # Zeilenenden wie von der Bank
        sample = parse_mt535(raw.decode("iso-8859-1"), source="dkb-fints")
        original = parse_mt535(bank.FIRST_PART, source="dkb-fints")
        (holding,) = sample.holdings
        assert holding.isin != original.holdings[0].isin
        assert [lot.bought_on for lot in holding.lots] == [
            lot.bought_on for lot in original.holdings[0].lots
        ]

    def test_the_balance_only_says_whether_it_came(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        _run(bank, out, None, "--saldo")
        report = _files(out)["bericht.md"]
        assert "## Saldo (HKSAL)" in report
        assert "| ja | EUR |" in report
        assert "1234" not in report

    def test_chiptan_shows_the_image_as_a_file_and_removes_it(self, make_bank, tmp_path) -> None:
        bank = make_bank(tan_mode="chiptan", image=True)
        script = Script(bank, tan=bank.TAN)
        code, _ = _run(bank, tmp_path / "spike", script)
        assert code == 0
        assert script.images_at_tan
        assert all(script.images_at_tan)
        assert not any(Path(p).exists() for p in script.image_paths())


class TestInput:
    def test_an_existing_directory_is_never_overwritten(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        out.mkdir()
        (out / "bericht.md").write_text("alt", encoding="utf-8")
        code, _ = _run(bank, out)
        assert code == 2
        assert (out / "bericht.md").read_text(encoding="utf-8") == "alt"
        assert bank.messages == []

    @pytest.mark.parametrize(
        ("product", "login", "pin"),
        [("mit Leerzeichen", None, None), (PRODUCT, " ", None), (PRODUCT, None, "")],
    )
    def test_invalid_input_sends_nothing(self, bank, tmp_path, product, login, pin) -> None:
        out = tmp_path / "spike"
        script = Script(bank, product=product, login=login, pin=pin)
        code, _ = _run(bank, out, script)
        assert code == 2
        assert bank.messages == []
        assert not out.exists()

    def test_the_product_id_may_come_from_the_environment(
        self, bank, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.setenv("DEPOT_GATEWAY_FINTS_PRODUCT_ID", PRODUCT)
        script = Script(bank, product=None)
        code, _ = _run(bank, tmp_path / "spike", script)
        assert code == 0
        assert not any("Produktnummer" in prompt for prompt in script.asked)

    def test_an_empty_product_id_in_the_environment_counts_as_unset(
        self, bank, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.setenv("DEPOT_GATEWAY_FINTS_PRODUCT_ID", "")
        script = Script(bank)
        code, _ = _run(bank, tmp_path / "spike", script)
        assert code == 0
        assert any("Produktnummer" in prompt for prompt in script.asked)

    def test_an_output_that_cannot_be_created_costs_no_approval(self, bank, tmp_path) -> None:
        blocker = tmp_path / "datei"
        blocker.write_text("x")
        script = Script(bank)
        code, _ = _run(bank, blocker / "spike", script)
        assert code == 2
        assert bank.messages == []
        assert not any("PIN" in prompt for prompt in script.asked)

    def test_ctrl_c_at_a_prompt_sends_and_writes_nothing(self, bank, tmp_path) -> None:
        class Interrupting(Script):
            def secret(self, prompt: str) -> str:
                if "PIN" in prompt:
                    raise KeyboardInterrupt
                return super().secret(prompt)

        out = tmp_path / "spike"
        code, _ = _run(bank, out, Interrupting(bank))
        assert code == 130
        assert bank.messages == []
        assert not out.exists()

    def test_help(self, capsys) -> None:
        with pytest.raises(SystemExit) as exit_:
            main(["--help"])
        assert exit_.value.code == 0
        assert "--saldo" in capsys.readouterr().out


class TestFailures:
    def test_a_failed_spike_still_writes_its_report(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        code, script = _run(bank, out, Script(bank, pin="Falsch-0000"))
        assert code == 1
        report = _files(out)["bericht.md"]
        assert "9931" in report
        assert "abgelehnt" in report
        assert "Falsch-0000" not in report + script.output

    def test_a_leak_writes_nothing(self, bank, tmp_path, monkeypatch) -> None:
        """Ließe die Anonymisierung eine Depotnummer stehen, hält die Prüfung sie auf."""
        monkeypatch.setattr(spike, "anonymize_mt535", lambda text, _anon: Mt535Sample(text=text))
        out = tmp_path / "spike"
        code, script = _run(bank, out)
        assert code == 3
        assert not out.exists()
        assert any("Kontonummer" in line for line in script.said)
        assert bank.DEPOT not in script.output

    def test_ctrl_c_closes_the_dialog_and_writes_nothing(self, bank, tmp_path) -> None:
        out = tmp_path / "spike"
        code, _ = _run(bank, out, Script(bank, interrupt=True))
        assert code == 130
        assert not out.exists()
        assert "HKEND" in bank.messages[-1]


class TestTerminal:
    def test_secrets_are_asked_without_echo(self, monkeypatch) -> None:
        asked: list[str] = []
        monkeypatch.setattr(spike.getpass, "getpass", lambda prompt: asked.append(prompt) or "x")
        monkeypatch.setattr("builtins.input", lambda prompt: asked.append("input:" + prompt) or "y")
        terminal = Terminal()
        assert terminal.secret("PIN: ") == "x"
        assert terminal.ask("Anmeldename: ") == "y"
        assert asked == ["PIN: ", "input:Anmeldename: "]

    def test_the_module_can_be_started_with_python_m(self) -> None:
        import va_depot_gateway.spike as module

        assert module.main is main
