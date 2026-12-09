"""Anonymisierung für das Spike-Werkzeug (D9.5a, depot/bankanbindung.md).

Was die Bank über die Konten und das Depot des Users liefert, soll Probe für die Tests des
Parsers werden, ohne ihn erkennbar zu machen:

- ``Anonymizer`` ersetzt je Lauf jede Konto- und Depotnummer, IBAN, ISIN, WKN, Kunden-ID und jeden
  Namen durch einen Platzhalter, denselben Wert immer durch denselben (eine Depotnummer im MT535
  und in den Kontodaten, eine Kontonummer mit führenden Nullen in der IBAN). Platzhalter haben
  die Form des Originals: Länge, gültige Prüfziffer bei ISIN und IBAN; eine ungültige ISIN bleibt
  ungültig, damit der Parser die Probe ablehnt wie das Original.
- Mengen und Beträge werden Zufallszahlen von 1 bis 999 mit derselben Zahl an Nachkommastellen
  (``N`` für negativ bleibt, Null bleibt Null). Daten, Währungen, Codes und Aufbau bleiben.
- ``anonymize_mt535`` liest Feld für Feld wie der Parser (fail closed): Felder, die nur Aufbau,
  Daten oder Codes tragen, bleiben; Depot, Wertpapier, Mengen, Kurse, Beträge und Einstand werden
  ersetzt; jedes andere Feld (Freitext, Inhaber, unbekannt) wird maskiert, Buchstaben zu ``X``,
  Ziffern zu ``9``, und gezählt.
- ``leaks`` sucht jedes Original, das der Anonymizer gesehen hat, in einer Ausgabe und nennt nur
  seine Art. Das Werkzeug schreibt nichts, wenn eines darin steht.

Reine Funktionen, kein Netz.
"""

from __future__ import annotations

import random
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from va_contracts.securities import valid_isin

__all__ = ["Anonymizer", "Mt535Sample", "anonymize_mt535", "mask"]

MIN_TRACKED: Final = 4  # kürzere Werte (Unterkonto „00“, Name „Li“) fänden sich überall
MIN_NAME: Final = 3
AMOUNT_RANGE: Final = (1, 999)
LONG_NUMBER: Final = re.compile(r"\d{4,}")  # in Texten der Bank: Konten, Aufträge, Beträge
# In Texten der Bank: eine Zahl für sich (nicht an Buchstaben), mit Trennzeichen (1.234,56,
# 123 456 789) oder vor einer Währung (850 EUR, 12 €) ist ein Betrag oder eine Nummer
_TEXT_NUMBER: Final = re.compile(
    r"(?<![A-Za-z0-9])(?P<number>\d+(?:[.,\u00a0 ]\d+)*)(?P<currency>\s?(?:[A-Z]{3}\b|€))?"
)
_TEXT_ISIN: Final = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b")

# MT535: Felder, deren Wert nur Aufbau, Daten oder Codes trägt (bleiben, wie sie sind)
KEPT_TAGS: Final = frozenset(
    {
        "16R",  # Block auf
        "16S",  # Block zu
        "28E",  # Seite
        "13A",  # Nummer der Aufstellung
        "23G",  # Funktion (NEWM)
        "22F",  # Merkmale (STTY//CUST)
        "22H",
        "17B",  # Kennzeichen (ACTI//Y)
        "94B",  # Handelsplatz (PRIC//LMAR/XETR)
        "98A",  # Datum
        "98B",
        "98C",  # Datum mit Uhrzeit
        "69A",  # Zeitraum
        "11A",  # Währung
        "92B",  # Wechselkurs
        "12A",  # Klassifizierung
        "12B",
        "12C",
        "25D",  # Status
    }
)
# Felder mit Mengen, Kursen und Beträgen: Zahlen werden ersetzt, Codes bleiben
NUMBER_TAGS: Final = frozenset({"90A", "90B", "93B", "93C", "19A", "92A", "99A", "36B"})
NO_REFERENCE: Final = "NONREF"

_FIELD = re.compile(r"^:(?P<tag>\d{2}[A-Z]):(?P<value>.*)$", re.DOTALL)
_QUALIFIER = re.compile(r"^(?P<prefix>:[A-Z0-9]{4}//)(?P<rest>.*)$", re.DOTALL)
_DK_NUMBER = re.compile(r"N?\d+,\d*")
_SAFE = re.compile(r"^(?P<prefix>:SAFE//(?:\d{8}/)?)(?P<number>[A-Za-z0-9]+)$")
_ISIN = re.compile(r"^(?P<prefix>ISIN\s+)(?P<isin>[A-Z0-9]{12})")
_WKN = re.compile(r"^(?P<prefix>\s*/DE/)(?P<code>[A-Z0-9]{6})")  # wie der Parser: sechs Zeichen
_NATIONAL = re.compile(r"^(?P<prefix>\s*/[A-Z]{2}/)(?P<code>[A-Z0-9]+)")
# Einstand im Format der Deutschen Kreditwirtschaft (wie der Parser): Zeile 1 „1“, Stückart,
# Felder mit „+“; Zeile 2 „2“, Kurs, „+Währung“ (auch ohne Umbruch)
_COST = re.compile(
    r"^(?P<kind>1[A-Z]{2,4})(?P<fields>(?:\+[^\n]*)?)(?P<break>\n?)2(?P<price>\d+,\d*)"
    r"(?P<currency>(?:\+[A-Z]{3})?)(?P<rest>.*)$",
    re.DOTALL,
)
_CODE = re.compile(r"[A-Z]{2,4}")
_DATE = re.compile(r"\d{8}")


def mask(value: str) -> str:
    """Nur die Form bleibt: Buchstaben werden ``X``, Ziffern ``9``, alles andere bleibt."""
    return "".join("9" if ch.isdigit() else "X" if ch.isalpha() else ch for ch in value)


def _plain(number: str) -> str:
    return "".join(ch for ch in number if ch.isascii() and ch.isalnum())


def _isin_check(body: str) -> int:
    """Prüfziffer (ISO 6166) zu den ersten elf Zeichen."""
    for digit in range(10):
        if valid_isin(f"{body}{digit}"):
            return digit
    msg = "Keine Prüfziffer gefunden"  # pragma: no cover - eine der zehn passt immer
    raise ValueError(msg)


def _iban(country: str, bban: str) -> str:
    """Eine IBAN mit gültiger Prüfsumme (ISO 13616, modulo 97)."""
    numeric = "".join(str(int(ch, 36)) for ch in f"{bban}{country}00")
    return f"{country}{98 - int(numeric) % 97:02d}{bban}"


def _valid_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y%m%d")  # nur die Form
    except ValueError:
        return False
    return True


@dataclass
class Anonymizer:
    """Platzhalter für einen Lauf. ``rng`` nur für Tests; sonst ``random.SystemRandom``."""

    rng: random.Random = field(default_factory=random.SystemRandom)
    _accounts: dict[str, int] = field(default_factory=dict, repr=False)
    _isins: dict[str, str] = field(default_factory=dict, repr=False)
    _codes: dict[str, str] = field(default_factory=dict, repr=False)
    _names: dict[str, str] = field(default_factory=dict, repr=False)
    _securities: dict[str, str] = field(default_factory=dict, repr=False)
    _security_names: dict[str, str] = field(default_factory=dict, repr=False)  # Name → Platzhalter
    _originals: dict[str, str] = field(default_factory=dict, repr=False)  # Wert → Art

    def __repr__(self) -> str:
        return "Anonymizer(…)"

    def _track(self, label: str, value: str, minimum: int = MIN_TRACKED) -> None:
        if len(value.strip()) >= minimum:
            self._originals.setdefault(value.strip(), label)

    def sensitive(self, label: str, value: str | None) -> None:
        """Ein Wert, der nie in einer Ausgabe stehen darf (Anmeldename, PIN)."""
        if value:
            self._track(label, value, MIN_NAME)

    def account(self, number: str) -> str:
        """Konto- oder Depotnummer → Ziffern in derselben Länge; führende Nullen zählen nicht
        (die Nummer in der IBAN ist dasselbe Konto)."""
        plain = _plain(number)
        key = plain.lstrip("0") or "0"
        index = self._accounts.setdefault(key, len(self._accounts) + 1)
        self._track("Kontonummer", key)
        return str(index).rjust(max(len(plain), len(str(index))), "0")

    def iban(self, iban: str) -> str:
        """IBAN → gleiches Land und (deutsche) Bankleitzahl, Konto als Platzhalter, gültige
        Prüfsumme."""
        plain = _plain(iban).upper()
        self._track("IBAN", plain)
        country, bban = plain[:2], plain[4:]
        if country == "DE" and len(bban) == 18:
            bank, number = bban[:8], bban[8:]
            return _iban(country, bank + self.account(number).rjust(10, "0")[-10:])
        return _iban(country or "XX", mask(bban).replace("X", "0").replace("9", "0"))

    def isin(self, isin: str) -> str:
        """ISIN → gleiches Land, ``ANON`` und laufende Nummer; gültig nur, wenn das Original
        gültig ist."""
        if isin not in self._isins:
            # Ohne Ländercode (ungültig) bekommt der Platzhalter einen, damit es eine Prüfziffer gibt
            country = isin[:2] if isin[:2].isascii() and isin[:2].isalpha() else "XX"
            body = f"{country}ANON{len(self._isins) + 1:05d}"
            check = _isin_check(body)
            if not valid_isin(isin):
                check = (check + 1) % 10
            self._isins[isin] = f"{body}{check}"
            self._track("ISIN", isin)
        return self._isins[isin]

    def security_id(self, code: str) -> str:
        """WKN oder andere nationale Kennung → gleiche Länge, ``A`` und laufende Nummer."""
        if code not in self._codes:
            number = str(len(self._codes) + 1)
            self._codes[code] = ("A" + number.rjust(len(code) - 1, "0"))[-len(code) :]
            self._track("WKN", code, 5)
        return self._codes[code]

    def security(self, key: str, name: str | None = None) -> str:
        """Name eines Wertpapiers → ``WERTPAPIER n`` (je ISIN dieselbe Nummer). Nicht in
        ``leaks``: Ein Wertpapier ist nicht persönlich, die ISIN wird geprüft. Den Namen ersetzt
        ``text`` auch in Texten der Bank."""
        label = self._securities.setdefault(key, f"WERTPAPIER {len(self._securities) + 1}")
        if name is not None and len(name.strip()) >= MIN_NAME:
            self._security_names.setdefault(name.strip().casefold(), label)
        return label

    def name(self, text: str, label: str = "Name", prefix: str = "NAME") -> str:
        """Name → ``NAME n`` (je Name dieselbe Nummer)."""
        key = f"{prefix}:{text.strip().casefold()}"
        if key not in self._names:
            count = sum(name.startswith(f"{prefix}:") for name in self._names)
            self._names[key] = f"{prefix} {count + 1}"
            self._track(label, text, MIN_NAME)
        return self._names[key]

    def customer(self, text: str) -> str:
        """Kunden-ID (oft der Anmeldename) → ``KUNDE n``."""
        return self.name(text, "Kunden-ID", "KUNDE")

    def amount(self, raw: str) -> str:
        """Zahl im Format der Aufstellung (``N12,50``) → Zufallszahl mit demselben Vorzeichen und
        derselben Zahl an Nachkommastellen; Null bleibt Null."""
        match = re.fullmatch(r"(?P<sign>N?)(?P<whole>\d+),(?P<fraction>\d*)", raw)
        if match is None:
            return mask(raw)
        if set(match["whole"] + match["fraction"]) <= {"0"}:
            return raw
        whole = self.rng.randint(*AMOUNT_RANGE)
        fraction = "".join(str(self.rng.randint(0, 9)) for _ in match["fraction"])
        return f"{match['sign']}{whole},{fraction}"

    def text(self, text: str) -> str:
        """Text der Bank: bekannte Namen (auch ihre Teile), Wertpapiere, ISIN und WKN werden
        Platzhalter oder ``#``; Beträge, Zahlen mit Trennzeichen und lange Zahlen ``#``. Kurze
        Zahlen für sich (Codes, Verfahren, Sekunden) bleiben."""
        # Platzhalter mit Ziffern bleiben beiseite (ein Zeichen aus dem privaten Bereich), bis
        # die Zahlen maskiert sind
        held: list[str] = []

        def hold(label: str) -> str:
            held.append(label)
            return chr(_HELD + len(held) - 1)

        people = [o for o, label in self._originals.items() if label in _PEOPLE]
        for original in sorted(people, key=len, reverse=True):
            text = re.sub(re.escape(original), "#", text, flags=re.IGNORECASE)
        parts = {p for o in people for p in re.split(r"\W+", o) if len(p) >= MIN_NAME}
        for part in sorted(parts, key=len, reverse=True):
            text = re.sub(rf"\b{re.escape(part)}\b", "#", text, flags=re.IGNORECASE)
        for name, label in sorted(self._security_names.items(), key=lambda i: -len(i[0])):
            text = re.sub(re.escape(name), lambda _m, x=label: hold(x), text, flags=re.IGNORECASE)
        for isin, label in self._isins.items():
            text = re.sub(re.escape(isin), lambda _m, x=label: hold(x), text, flags=re.IGNORECASE)
        text = _TEXT_ISIN.sub(lambda m: hold(self.isin(m[0])) if valid_isin(m[0]) else m[0], text)
        for code, label in self._codes.items():
            if len(code) >= MIN_TRACKED:
                pattern = rf"\b{re.escape(code)}\b"
                text = re.sub(pattern, lambda _m, x=label: hold(x), text, flags=re.IGNORECASE)
        text = _TEXT_NUMBER.sub(_masked_number, text)
        text = LONG_NUMBER.sub(lambda m: "#" * len(m[0]), text)
        return "".join(
            held[ord(ch) - _HELD] if _HELD <= ord(ch) < _HELD + len(held) else ch for ch in text
        )

    def leaks(self, text: str) -> list[str]:
        """Die Arten der Originale, die in ``text`` stehen (nie die Werte)."""
        folded = text.casefold()
        return sorted(
            {label for value, label in self._originals.items() if value.casefold() in folded}
        )


_PEOPLE: Final = frozenset({"Name", "Kunden-ID", "Anmeldename"})
_HELD: Final = 0xF0000  # private Zeichen, in Texten der Bank (ISO-8859-1) nie


def _masked_number(match: re.Match[str]) -> str:
    number, currency = match["number"], match["currency"] or ""
    if currency or not number.isdigit() or len(number) >= MIN_TRACKED:
        return "#" + currency
    return match[0]


@dataclass(frozen=True, slots=True)
class Mt535Sample:
    """Die anonymisierte Aufstellung, wie oft jedes Feld vorkam und welche maskiert wurden."""

    text: str
    tags: Counter[str] = field(default_factory=Counter)
    masked: Counter[str] = field(default_factory=Counter)


def _masked_rest(value: str) -> str:
    """Den Qualifier (``:QUAL//``) behalten, den Rest maskieren."""
    match = _QUALIFIER.match(value)
    if match is None:
        return mask(value)
    return match["prefix"] + mask(match["rest"])


def _numbers(value: str, anon: Anonymizer) -> str:
    """Zahlen im Format der Aufstellung ersetzen, übrige Ziffern maskieren, Codes behalten."""
    match = _QUALIFIER.match(value)
    prefix, rest = (match["prefix"], match["rest"]) if match else ("", value)
    parts: list[str] = []
    position = 0
    for number in _DK_NUMBER.finditer(rest):
        parts += [mask_digits(rest[position : number.start()]), anon.amount(number[0])]
        position = number.end()
    parts.append(mask_digits(rest[position:]))
    return prefix + "".join(parts)


def mask_digits(value: str) -> str:
    return re.sub(r"\d", "9", value)


def _safe(value: str, anon: Anonymizer) -> tuple[str, bool]:
    match = _SAFE.match(value)
    if match is None:
        return _masked_rest(value), True
    return match["prefix"] + anon.account(match["number"]), False


def _identification(lines: list[str], anon: Anonymizer) -> list[str]:
    """``:35B:``: ISIN, nationale Kennung (``/DE/WKN``) und Name, auch alles in einer Zeile."""
    out: list[str] = []
    isin: str | None = None
    for line in lines:
        rest = line.lstrip()  # der Parser liest jede Zeile ohne Leerzeichen am Rand
        new = line[: len(line) - len(rest)]
        if match := _ISIN.match(rest):
            isin = str(match["isin"])
            new += match["prefix"] + anon.isin(isin)
            rest = rest[match.end() :]
        if match := _WKN.match(rest) or _NATIONAL.match(rest):
            new += match["prefix"] + anon.security_id(match["code"])
            rest = rest[match.end() :]
        if name := rest.strip():
            gap = rest[: len(rest) - len(rest.lstrip())]
            new += gap + anon.security(isin or name.casefold(), name)
        out.append(new)
    return out


def _cost_fields(fields: str, anon: Anonymizer) -> str:
    """Felder nach der Stückart: Datum bleibt, Zahlen werden ersetzt, Codes bleiben, Text
    wird maskiert."""
    parts = []
    for part in fields.split("+"):
        if not part or (_DATE.fullmatch(part) and _valid_date(part)) or _CODE.fullmatch(part):
            parts.append(part)
        elif _DK_NUMBER.fullmatch(part):
            parts.append(anon.amount(part))
        else:
            parts.append(mask(part))
    return "+".join(parts)


def _cost(value: str, anon: Anonymizer) -> tuple[str, bool]:
    """``:70E::HOLD//``: Einstand im Format der Deutschen Kreditwirtschaft."""
    match = _QUALIFIER.match(value)
    if match is None or match["prefix"] != ":HOLD//":
        return _masked_rest(value), True
    cost = _COST.match(match["rest"])
    if cost is None:
        return _masked_rest(value), True
    rebuilt = (
        cost["kind"]
        + _cost_fields(cost["fields"], anon)
        + cost["break"]
        + "2"
        + anon.amount(cost["price"])
        + cost["currency"]
        + mask(cost["rest"])
    )
    return match["prefix"] + rebuilt, False


def _reference(value: str) -> tuple[str, bool]:
    match = _QUALIFIER.match(value)
    if match is not None and match["rest"] == NO_REFERENCE:
        return value, False
    return _masked_rest(value), True


def _transform(tag: str, lines: list[str], anon: Anonymizer) -> tuple[list[str], bool]:
    """Ein Feld (erste Zeile ohne ``:TAG:``, Folgezeilen) → neue Zeilen in derselben Zahl und ob
    es maskiert wurde."""
    value = "\n".join(lines)
    if tag == "35B":
        return _identification(lines, anon), False
    # Folgezeilen gibt es bei diesen Feldern nicht: kommen doch welche, nur ihre Form
    rest, extra = [mask(line) for line in lines[1:]], len(lines) > 1
    if tag in KEPT_TAGS:
        return [lines[0], *rest], extra
    if tag in NUMBER_TAGS:
        return [_numbers(lines[0], anon), *rest], extra
    if tag == "97A":
        new, masked = _safe(value, anon)
    elif tag == "70E":
        new, masked = _cost(value, anon)
    elif tag == "20C":
        new, masked = _reference(value)
    else:  # Freitext (70C, 70D), Inhaber (95P, 95R), unbekannt
        new, masked = _masked_rest(value), True
    return new.split("\n"), masked


def anonymize_mt535(text: str, anon: Anonymizer) -> Mt535Sample:
    """Eine Depotaufstellung als Probe: gleiche Zeilen und Zeilenenden, gleiche Felder; was
    persönlich ist oder unbekannt, ersetzt oder maskiert."""
    tags: Counter[str] = Counter()
    masked: Counter[str] = Counter()
    rows = []
    for piece in text.splitlines(keepends=True):
        content = (piece.splitlines() or [""])[0]
        rows.append((content, piece[len(content) :]))
    out: list[str] = [""] * len(rows)
    current: tuple[str, list[int]] | None = None  # Tag und Zeilen des offenen Felds
    ended = False

    def close() -> None:
        if current is None:
            return
        tag, indexes = current
        # Der Parser liest jede Zeile ohne Leerzeichen am Ende: so auch hier, danach wieder dran
        raw = [rows[i][0] for i in indexes]
        cores = [line.rstrip() for line in raw]
        trails = [line[len(core) :] for line, core in zip(raw, cores, strict=True)]
        first = _FIELD.match(cores[0])
        assert first is not None
        new, was_masked = _transform(tag, [first["value"], *cores[1:]], anon)
        if was_masked:
            masked[tag] += 1
        out[indexes[0]] = f":{tag}:{new[0]}{trails[0]}"
        for index, line, trail in zip(indexes[1:], new[1:], trails[1:], strict=True):
            out[index] = line + trail

    for index, (line, _ending) in enumerate(rows):
        match = _FIELD.match(line)
        if match:
            close()
            current = (match["tag"], [index])
            tags[match["tag"]] += 1
            ended = False
        elif not line.rstrip() or line.rstrip() == "-":  # wie der Parser
            out[index] = line
            if line.rstrip() == "-":
                close()
                current, ended = None, True
        elif current is not None and not ended:
            current[1].append(index)
        else:  # außerhalb eines Felds: nur die Form bleibt
            out[index] = mask(line)
    close()
    return Mt535Sample(
        text="".join(line + ending for line, (_, ending) in zip(out, rows, strict=True)),
        tags=tags,
        masked=masked,
    )
