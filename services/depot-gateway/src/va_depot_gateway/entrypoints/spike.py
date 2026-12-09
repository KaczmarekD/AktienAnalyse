"""``python -m va_depot_gateway.spike`` (D9.5a, depot/bankanbindung.md): der Spike an der DKB.

Der User startet das Werkzeug in seinem eigenen Terminal, am besten aus der ``.venv`` des
Repos. Es fragt die Produktnummer (oder nimmt ``DEPOT_GATEWAY_FINTS_PRODUCT_ID``), den
Anmeldenamen und verdeckt die PIN, führt einen Dialog mit der Bank (``adapters.fints.probe``:
nur lesend, Freigabe in der App) und schreibt in ein **neues** Verzeichnis (``--out``, sonst
``~/dkb-spike-<Zeitpunkt>``):

- ``bericht.md``: Freigabeverfahren, TAN je Geschäftsvorfall, Konten laut Kontodaten und HKSPA,
  je Depot was der Parser aus D9.2 aus der echten Aufstellung liest (nur Anzahlen), auf Wunsch ob
  der Saldo kommt (``--saldo``, nie der Betrag), die Rückmeldungen der Bank je Schritt.
- ``bankparameter.txt``: die Bankparameter (für alle Kunden der Bank gleich), FinTS-Text in
  ISO-8859-1, eine Zeile je Segment.
- ``depot-<n>.mt535``: die Depotaufstellung als Probe für die Tests des Parsers, ISO-8859-1 mit
  den Zeilenenden der Bank.

Alles ist anonymisiert (``domain.anonymize``). Vor dem Schreiben sucht das Werkzeug jedes
Original (Konten, IBAN, Namen, Kunden-ID, ISIN, WKN, Anmeldename) sowie PIN und Produktnummer in
der Ausgabe; findet es eines, schreibt es nichts (Exit 3). Es speichert keinen Zustand und
schreibt nichts ins Log außer Typen von Fehlern.

Exit: 0 vollständig, 1 an der Bank gescheitert (Bericht geschrieben), 2 Eingabe oder Verzeichnis
(nichts gesendet), 3 Original in der Ausgabe (nichts geschrieben), 130 abgebrochen (Strg+C,
Dialog beendet, nichts geschrieben).
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import random
import shutil
import tempfile
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Final, Protocol

import requests
from pydantic import ValidationError

from va_depot_gateway.adapters.fints import DKB, ProbeHoldings, ProbeResult, probe
from va_depot_gateway.application.ports import Challenge, ChallengeAnswer
from va_depot_gateway.domain.anonymize import Anonymizer, Mt535Sample, anonymize_mt535
from va_depot_gateway.domain.mt535 import Mt535Rejected, parse_mt535
from va_depot_gateway.domain.secrets import Secret
from va_depot_gateway.entrypoints.settings import SpikeSettings

__all__ = ["Console", "Terminal", "main"]

EXIT_OK: Final = 0
EXIT_BANK: Final = 1
EXIT_USAGE: Final = 2
EXIT_LEAK: Final = 3
EXIT_CANCELLED: Final = 130
WIRE: Final = "iso-8859-1"  # Zeichensatz von FinTS
NONE: Final = "\u2013"  # Gedankenstrich: kein Wert

NOTE: Final = (
    "> Anonymisiert: Konto- und Depotnummern, IBAN, Anmeldename, Kunden-ID, Namen, ISIN, WKN, "
    "Mengen und Beträge sind Platzhalter oder Zufallszahlen, Freitext und unbekannte Felder "
    "maskiert (X, 9), lange Zahlen in Texten der Bank `#`. Daten, Währungen, Codes und die "
    "Bankparameter (für alle Kunden der Bank gleich) bleiben. Bitte vor dem Weitergeben lesen."
)
INTRO: Final = (
    "Spike an der DKB (D9.5): Bankparameter, Konten und Depotaufstellung, nur lesend. "
    "Gespeichert wird nur die anonymisierte Ausgabe."
)


class Console(Protocol):
    """Ein- und Ausgabe des Werkzeugs; ``secret`` fragt verdeckt."""

    def say(self, text: str) -> None: ...

    def ask(self, prompt: str) -> str: ...

    def secret(self, prompt: str) -> str: ...


class Terminal:
    """Das Terminal des Users: PIN, TAN und Produktnummer über ``getpass`` (ohne Echo)."""

    def say(self, text: str) -> None:
        print(text, flush=True)

    def ask(self, prompt: str) -> str:
        return input(prompt)

    def secret(self, prompt: str) -> str:
        return getpass.getpass(prompt)


class _Approver:
    """Beantwortet die Freigaben des Spikes im Terminal. Entkoppelt: beim ersten Mal Enter nach
    der Freigabe in der App, danach fragt der Spike im Takt der Bank nach (ohne Takt bestätigt der
    User jede Nachfrage). Mit TAN: das Bild der Freigabe als Datei, die nach der Antwort weg ist."""

    def __init__(self, console: Console) -> None:
        self.console = console
        self.number: int | None = None
        self.directories: list[Path] = []

    def __call__(self, challenge: Challenge) -> ChallengeAnswer | None:
        first = challenge.number != self.number
        self.number = challenge.number
        if challenge.kind == "decoupled":
            if first:
                self.console.say(f"Freigabe {challenge.number}: {challenge.text}")
                self.console.ask("In der App freigeben, dann Enter drücken (Abbruch: Strg+C) ")
            elif challenge.poll is None:
                self.console.ask("Noch nicht freigegeben. Nach der Freigabe Enter drücken ")
            else:
                seconds = round(challenge.poll.total_seconds())
                self.console.say(f"Noch nicht freigegeben, ich frage in {seconds} s erneut nach.")
            return None
        self.console.say(f"Freigabe {challenge.number}: {challenge.text}")
        image = self._image(challenge.image) if challenge.image else None
        if image is not None:
            self.console.say(f"Bild der Freigabe: {image}")
        try:
            tan = self.console.secret("TAN (leer: abbrechen): ").strip()
        finally:
            if image is not None:
                image.unlink(missing_ok=True)
        return ChallengeAnswer(tan=Secret(tan)) if tan else None

    def _image(self, data: bytes) -> Path:
        directory = Path(tempfile.mkdtemp(prefix="va-spike-"))
        self.directories.append(directory)
        path = directory / "freigabe.png"
        path.write_bytes(data)
        return path

    def cleanup(self) -> None:
        for directory in self.directories:
            shutil.rmtree(directory, ignore_errors=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m va_depot_gateway.spike",
        description=(
            "Spike an der DKB (D9.5): liest Bankparameter, Konten und Depotaufstellung, nur "
            "lesend, und schreibt sie anonymisiert in ein neues Verzeichnis."
        ),
    )
    parser.add_argument(
        "--out", help="neues Verzeichnis für die Ausgabe (Standard: ~/dkb-spike-<Zeitpunkt>)"
    )
    parser.add_argument(
        "--saldo",
        action="store_true",
        help="auch fragen, ob die Bank den Saldo der Girokonten liefert (nie der Betrag)",
    )
    return parser


def _product_id(console: Console) -> str | None:
    """Aus ``DEPOT_GATEWAY_FINTS_PRODUCT_ID``, sonst verdeckt gefragt; ``None``: ungültig."""
    try:
        configured = SpikeSettings().depot_gateway_fints_product_id
    except ValidationError:
        console.say("DEPOT_GATEWAY_FINTS_PRODUCT_ID ist keine gültige Produktnummer.")
        return None
    product = configured or console.secret("Produktnummer der FinTS-Registrierung: ").strip()
    try:
        SpikeSettings(depot_gateway_fints_product_id=product)
    except ValidationError:
        console.say("Das ist keine gültige Produktnummer (Buchstaben und Ziffern, bis 25).")
        return None
    return product


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    text = " ".join(text.split()).replace("|", "\\|")
    return text or NONE


def _row(*values: object) -> str:
    return "| " + " | ".join(_cell(value) for value in values) + " |"


def _yes(value: bool | None) -> str:
    return NONE if value is None else "ja" if value else "nein"


def _holdings_summary(holdings: ProbeHoldings) -> str:
    """Was der Parser aus D9.2 aus der echten Aufstellung liest, nur Anzahlen und Gründe."""
    if holdings.empty:
        return "leer (3010, keine Einträge)"
    if holdings.error is not None and not holdings.text:
        return f"keine Aufstellung (Fehler {holdings.error})"
    try:
        statement = parse_mt535(holdings.text, source=DKB.source_id)
    except Mt535Rejected as error:
        return f"nicht lesbar: {error}"
    items = statement.holdings
    parts = [
        f"Positionen: {len(items)}",
        f"abgelehnt: {len(statement.rejected)}",
        f"mit Kurs: {sum(h.price is not None for h in items)}",
        f"mit Marktwert: {sum(h.market_value is not None for h in items)}",
        f"mit Einstand: {sum(h.cost_basis is not None for h in items)}",
        f"Kaufposten: {sum(len(h.lots) for h in items)}",
        f"Nennwert: {sum(h.unit == 'nominal' for h in items)}",
        f"Stichtag: {_yes(statement.as_of is not None)}",
    ]
    reasons = sorted({reject.reason for reject in statement.rejected})
    if reasons:
        parts.append("Gründe: " + "; ".join(reasons))
    if statement.warnings:
        parts.append("Warnungen: " + "; ".join(statement.warnings))
    return ", ".join(parts)


def _register(result: ProbeResult, anon: Anonymizer) -> None:
    """Jedes Original vorab, damit Texte der Bank und die Prüfung alle kennen."""
    for account in result.accounts:
        anon.account(account.number)
        if account.iban:
            anon.iban(account.iban)
        if account.customer_id:
            anon.customer(account.customer_id)
        for owner in account.owners:
            anon.name(owner)
    for sepa in result.sepa_accounts or ():
        if sepa.number:
            anon.account(sepa.number)
        if sepa.iban:
            anon.iban(sepa.iban)
    for item in (*result.holdings, *result.balances):
        anon.account(item.number)


def _report(
    result: ProbeResult,
    anon: Anonymizer,
    samples: dict[int, Mt535Sample],
    *,
    balances: bool,
    today: datetime,
) -> str:
    lines = [f"# Spike FinTS: DKB, {today:%d.%m.%Y}", "", NOTE, "", "## Ergebnis", ""]
    if result.failure is None:
        lines.append("- Spike: vollständig")
    else:
        lines.append(
            f"- Spike: abgebrochen ({result.failure}, {result.failure_type}): {result.failure_text}"
        )
    lines.append(
        f"- Bank: {_cell(result.bank)}, Bankparameter Version {_cell(result.bpd_version)}, "
        f"Kontodaten Version {_cell(result.upd_version)}"
    )
    chosen = {m.function: m for m in result.mechanisms}.get(result.chosen or "")
    name = f" ({chosen.name})" if chosen is not None and chosen.name else ""
    lines += [
        f"- Gewählt: {_cell(result.chosen)}{name}",
        f"- Depots laut Kontodaten: {len(result.holdings)}",
        "",
        "## Freigabeverfahren (für diesen Zugang zugelassen, HITANS)",
        "",
        "| Verfahren | Name | Technik | entkoppelt | Nachfragen (erste, weitere, höchstens) "
        "| automatisch | manuell | nutzbar |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in result.mechanisms:
        polls = f"{_cell(m.first_poll)} s, {_cell(m.next_poll)} s, {_cell(m.max_polls)}"
        lines.append(
            _row(
                m.function,
                m.name,
                m.technique,
                _yes(m.decoupled),
                polls if m.decoupled else NONE,
                _yes(m.automated),
                _yes(m.manual),
                _yes(m.usable),
            )
        )
    lines += ["", "## Freigabe je Geschäftsvorfall (HIPINS)", ""]
    lines += ["| Geschäftsvorfall | TAN nötig |", "|---|---|"]
    lines += [_row(kind, _yes(needed)) for kind, needed in sorted(result.tan_required.items())]
    lines += ["", "## Konten laut Kontodaten (UPD)", ""]
    lines += [
        "| Konto | Unterkonto | Kontoart | Währung | Produkt | Inhaber | Kunden-ID | IBAN | Limit "
        "| Erweiterung | Geschäftsvorfälle |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for a in result.accounts:
        lines.append(
            _row(
                anon.account(a.number),
                anon.account(a.subaccount) if a.subaccount else None,
                a.kind,
                a.currency,
                anon.text(a.product or ""),
                ", ".join(anon.name(owner) for owner in a.owners),
                anon.customer(a.customer_id) if a.customer_id else None,
                anon.iban(a.iban) if a.iban else None,
                _yes(a.limit),
                _yes(a.extension),
                ", ".join(a.operations),
            )
        )
    lines += ["", "## Konten laut HKSPA", ""]
    if result.sepa_accounts is None:
        lines.append(f"Keine Antwort ({_cell(result.sepa_error)}).")
    else:
        lines += ["| Konto | IBAN | BIC | SEPA |", "|---|---|---|---|"]
        lines += [
            _row(
                anon.account(s.number) if s.number else None,
                anon.iban(s.iban) if s.iban else None,
                s.bic,
                _yes(s.sepa),
            )
            for s in result.sepa_accounts
        ]
    lines += ["", "## Depotaufstellungen", ""]
    if not result.holdings:
        lines.append("Die Kontodaten nennen kein Depot mit Depotaufstellung (HKWPD).")
    for number, holdings in enumerate(result.holdings, start=1):
        sample = samples.get(number)
        lines += [
            f"### Depot {number} ({anon.account(holdings.number)})",
            "",
            f"- Datei: {f'depot-{number}.mt535' if sample is not None else NONE}",
            f"- Teile (Aufsetzpunkt): {holdings.parts}",
            f"- Fehler: {_cell(holdings.error)}",
            f"- Parser (D9.2) auf der echten Aufstellung: {_holdings_summary(holdings)}",
        ]
        if sample is not None:
            tags = ", ".join(f"{tag}: {n}" for tag, n in sorted(sample.tags.items()))
            masked = ", ".join(f"{tag}: {n}" for tag, n in sorted(sample.masked.items()))
            lines += [f"- Felder: {tags or NONE}", f"- maskiert: {masked or NONE}"]
        lines.append("")
    if balances:
        lines += ["## Saldo (HKSAL)", ""]
        lines += ["| Konto | geliefert | Währung | Fehler |", "|---|---|---|---|"]
        lines += [
            _row(anon.account(b.number), _yes(b.delivered), b.currency, b.error)
            for b in result.balances
        ]
        lines.append("")
    lines += ["## Rückmeldungen der Bank", ""]
    for step in result.steps:
        lines += [
            f"### {step.name}",
            "",
            "| Code | Segment | Text | Parameter |",
            "|---|---|---|---|",
        ]
        lines += [
            _row(
                answer.code,
                answer.segment or "Nachricht",
                anon.text(answer.text),
                ", ".join(anon.text(p) for p in answer.parameters),
            )
            for answer in step.answers
        ]
        lines.append("")
    return "\n".join(lines)


def _outputs(
    result: ProbeResult,
    *,
    login: str,
    balances: bool,
    rng: random.Random | None,
    today: datetime,
) -> tuple[dict[str, str], dict[str, str], Anonymizer]:
    """Die Dateien (Name → Inhalt), ihre Zeichensätze und der Anonymizer für die Prüfung."""
    anon = Anonymizer(rng=rng) if rng is not None else Anonymizer()
    anon.sensitive("Anmeldename", login)
    _register(result, anon)
    samples = {
        number: anonymize_mt535(holdings.text, anon)
        for number, holdings in enumerate(result.holdings, start=1)
        if holdings.text
    }
    files = {
        "bericht.md": _report(result, anon, samples, balances=balances, today=today),
        "bankparameter.txt": "".join(f"{segment}\n" for segment in result.parameters),
    }
    encodings = {"bericht.md": "utf-8", "bankparameter.txt": WIRE}
    for number, sample in samples.items():
        files[f"depot-{number}.mt535"] = sample.text
        encodings[f"depot-{number}.mt535"] = WIRE
    return files, encodings, anon


def _leaks(files: dict[str, str], anon: Anonymizer, *, pin: Secret, product: str) -> list[str]:
    found: set[str] = set()
    for content in files.values():
        found.update(anon.leaks(content))
        if pin.reveal() in content:
            found.add("PIN")
        if product.casefold() in content.casefold():
            found.add("Produktnummer")
    return sorted(found)


def _inputs(console: Console) -> tuple[str, str, Secret] | None:
    """Produktnummer, Anmeldename und PIN; ``None``: eines fehlt oder ist ungültig."""
    product = _product_id(console)
    if product is None:
        return None
    login = console.ask("Anmeldename bei der DKB: ").strip()
    if not login:
        console.say("Ohne Anmeldenamen kein Spike.")
        return None
    typed = console.secret("PIN (wird nicht angezeigt): ")
    if not typed:
        console.say("Ohne PIN kein Spike.")
        return None
    return product, login, Secret(typed)


def _write(out: Path, files: dict[str, str], encodings: dict[str, str], console: Console) -> bool:
    """Alle Dateien in das (leere) Verzeichnis ``out``; ``False``: Schreiben scheiterte."""
    try:
        for name, content in files.items():
            (out / name).write_bytes(content.encode(encodings[name], errors="replace"))
    except OSError as error:
        console.say(f"Schreiben nach {out} gescheitert ({type(error).__name__}).")
        return False
    return True


def _remove_if_empty(out: Path) -> None:
    with contextlib.suppress(OSError):
        if not any(out.iterdir()):
            out.rmdir()


def _spike(
    args: argparse.Namespace,
    out: Path,
    console: Console,
    *,
    now: datetime,
    session_factory: Callable[[], requests.Session],
    rng: random.Random | None,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> int:
    inputs = _inputs(console)
    if inputs is None:
        return EXIT_USAGE
    product, login, pin = inputs
    console.say(INTRO)
    approver = _Approver(console)
    try:
        result = probe(
            DKB,
            login=login,
            pin=pin,
            product_id=product,
            approve=approver,
            session=session_factory(),
            balances=args.saldo,
            clock=clock,
            sleep=sleep,
        )
    except KeyboardInterrupt:
        console.say("Abgebrochen, der Dialog ist beendet. Nichts geschrieben.")
        return EXIT_CANCELLED
    finally:
        approver.cleanup()
    files, encodings, anon = _outputs(result, login=login, balances=args.saldo, rng=rng, today=now)
    leaks = _leaks(files, anon, pin=pin, product=product)
    del pin
    if leaks:
        console.say(
            "Nichts geschrieben: In der Ausgabe stünde noch " + ", ".join(leaks) + ". "
            "Bitte melden, die Anonymisierung muss das abdecken."
        )
        return EXIT_LEAK
    if not _write(out, files, encodings, console):
        return EXIT_USAGE
    if result.failure is None:
        console.say(f"Spike vollständig: {len(result.holdings)} Depot(s).")
    else:
        console.say(f"Spike abgebrochen: {result.failure_text}")
    console.say(
        f"Geschrieben nach {out}: {', '.join(files)}. Bitte lesen, bevor du etwas weitergibst."
    )
    return EXIT_OK if result.failure is None else EXIT_BANK


def main(
    argv: Sequence[str] | None = None,
    *,
    console: Console | None = None,
    session_factory: Callable[[], requests.Session] = requests.Session,
    rng: random.Random | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    args = _parser().parse_args(argv)
    console = console or Terminal()
    now = datetime.now().astimezone()
    out = (
        Path(args.out).expanduser() if args.out else Path.home() / f"dkb-spike-{now:%Y%m%d-%H%M%S}"
    )
    if out.exists():
        console.say(f"{out} gibt es schon. Bitte ein neues Verzeichnis angeben (--out).")
        return EXIT_USAGE
    # Vor der Bank anlegen: Ein Verzeichnis, das sich nicht anlegen lässt, kostet keine Freigabe
    try:
        out.mkdir(parents=True)
    except OSError as error:
        console.say(f"{out} lässt sich nicht anlegen ({type(error).__name__}). Nichts gesendet.")
        return EXIT_USAGE
    try:
        return _spike(
            args,
            out,
            console,
            now=now,
            session_factory=session_factory,
            rng=rng,
            clock=clock,
            sleep=sleep,
        )
    except KeyboardInterrupt:  # bei einer Eingabe vor dem Dialog
        console.say("Abgebrochen. Nichts gesendet, nichts geschrieben.")
        return EXIT_CANCELLED
    finally:
        _remove_if_empty(out)
