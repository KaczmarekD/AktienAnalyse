"""Passwoerter aus dem Woerterbuch und einfache Muster (NUT-05, seit S13): rein, ohne Netz.

Die Liste ``common-passwords.txt`` liegt im Paket. Sie entsteht einmalig mit ``build`` aus
Listen von SecLists (MIT-Lizenz, Quelle und Lizenztext im Kopf der Datei) und enthaelt:
- den Kern jedes Eintrags (``core``): klein geschrieben, ohne Ziffern und Zeichen am Rand, mit
  ``0`` als ``o``, ``@`` als ``a`` usw.; nur, wenn er aus mindestens ``MIN_CORE`` Buchstaben
  besteht. Damit faellt ``Dezember2026!`` wie ``dezember``.
- jeden anderen Eintrag ab ``MIN_LENGTH`` Zeichen, klein geschrieben (``123456789012``).
Dazu ``EXTRA_WORDS``: Woerter aus dem Umfeld des Projekts, die in keiner Liste stehen muessen.

Abgelehnt wird ein Passwort, wenn es selbst, sein Kern oder der Kern der kleinsten
Wiederholungseinheit (``Schalke04Schalke04`` → ``schalke04``) in der Liste steht, oder wenn
die Einheit zu wenig Zeichen hat, die sich nicht aus dem vorigen ergeben (``variety``: gleiches
Zeichen, Nachbar im Alphabet oder auf der Tastatur). Zur Laufzeit laedt nichts aus dem Internet.

Erzeugen (die Listen vorher herunterladen, je die ersten ``TOP`` Zeilen zaehlen)::

    python -m va_web_api.identity.passwords <Ziel> <Liste> [<Liste> ...]
"""

from __future__ import annotations

import re
import sys
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

DATA_FILE = "common-passwords.txt"
TOP = 50_000  # Zeilen je Quelle; rund 33.000 Eintraege, 280 KB
MIN_CORE = 4  # kuerzere Kerne (``abc``, ``ich``) waeren zu oft Teil guter Passwoerter
MIN_LENGTH = 12  # wie MIN_PASSWORD_LENGTH: kuerzere Eintraege scheitern schon an der Laenge
MAX_ENTRY = 64
MIN_VARIETY = 6

# Zeichen, die fuer einen Buchstaben stehen (Leetspeak)
_LEET = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"}
)
_EDGES = re.compile(r"^[\W\d_]+|[\W\d_]+$")

# Tastaturreihen deutsch (QWERTZ) und englisch (QWERTY); die Reihe darunter ist um eine halbe
# Taste nach rechts versetzt: Nachbarn unten sind Index i - 1 und i
_LAYOUTS = (
    ("1234567890ß", "qwertzuiopü", "asdfghjklöä", "yxcvbnm,.-"),
    ("1234567890-", "qwertyuiop[", "asdfghjkl;'", "zxcvbnm,./"),
)

# Von Hand: Begriffe aus dem Umfeld (Projekt, NAS, Banken, Boerse) und haeufige deutsche Woerter,
# auch wenn sie schon in einer Quelle stehen
EXTRA_WORDS = frozenset(
    {
        "valueanalyzer",
        "valueanalyser",
        "aktienanalyse",
        "aktien",
        "depot",
        "boerse",
        "börse",
        "dividende",
        "synology",
        "diskstation",
        "sparkasse",
        "dkbbanking",
        "volksbank",
        "comdirect",
        "consorsbank",
        "commerzbank",
        "deutschebank",
        "passwort",
        "kennwort",
        "password",
        "geheim",
        "willkommen",
        "welcome",
        "hallo",
        "admin",
        "administrator",
        "changeme",
        "bitteaendern",
        "bitteändern",
        "bitte-aendern",
        "bitte-ändern",
        "letmein",
        "iloveyou",
        "qwertz",
        "qwerty",
        "januar",
        "februar",
        "maerz",
        "märz",
        "april",
        "juni",
        "juli",
        "august",
        "september",
        "oktober",
        "november",
        "dezember",
        "montag",
        "dienstag",
        "mittwoch",
        "donnerstag",
        "freitag",
        "samstag",
        "sonnabend",
        "sonntag",
        "fruehling",
        "frühling",
        "sommer",
        "herbst",
        "winter",
        "weihnachten",
        "ostern",
    }
)


def _neighbours() -> frozenset[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for rows in _LAYOUTS:
        for r, row in enumerate(rows):
            for i, key in enumerate(row):
                if i + 1 < len(row):
                    pairs.add((key, row[i + 1]))
                if r + 1 < len(rows):
                    below = rows[r + 1]
                    pairs.update((key, below[j]) for j in (i - 1, i) if 0 <= j < len(below))
    return frozenset(pairs | {(b, a) for a, b in pairs})


_NEIGHBOURS = _neighbours()


def core(password: str) -> str:
    """Klein geschrieben, ohne Ziffern und Zeichen am Rand, Leetspeak als Buchstaben."""
    return _EDGES.sub("", password.lower()).translate(_LEET)


def unit(password: str) -> str:
    """Die kleinste Einheit, aus der das Passwort durch Wiederholung besteht (sonst es selbst)."""
    text = password.lower()
    for size in range(1, len(text) // 2 + 1):
        if len(text) % size == 0 and text[:size] * (len(text) // size) == text:
            return text[:size]
    return text


def _predictable(previous: str, char: str) -> bool:
    if previous == char or (previous, char) in _NEIGHBOURS:
        return True
    same_kind = (previous.isdigit() and char.isdigit()) or (
        previous.isalpha() and char.isalpha() and previous.isascii() and char.isascii()
    )
    return same_kind and abs(ord(previous) - ord(char)) == 1


def variety(text: str) -> int:
    """Wie viele Zeichen sich nicht aus dem vorigen ergeben: ``aaaaaaaaaaab`` hat 1,
    ``qwertzuiop12`` 2, ``1q2w3e4r5t6z`` 1."""
    lowered = text.lower()
    return sum(
        1 for i, char in enumerate(lowered) if i == 0 or not _predictable(lowered[i - 1], char)
    )


@cache
def common_words() -> frozenset[str]:
    """Die mitgelieferte Liste und ``EXTRA_WORDS``; einmal je Prozess gelesen."""
    text = files("va_web_api.identity").joinpath(DATA_FILE).read_text(encoding="utf-8")
    words = (line.strip() for line in text.splitlines())
    return frozenset(w for w in words if w and not w.startswith("#")) | EXTRA_WORDS


def is_common(password: str) -> bool:
    """Steht das Passwort, sein Kern oder der Kern seiner Wiederholungseinheit in der Liste?"""
    words = common_words()
    candidates = {password.lower(), core(password), unit(password), core(unit(password))}
    return any(c in words for c in candidates if len(c) >= MIN_CORE)


def is_simple(password: str) -> bool:
    """Zu wenig Vielfalt: Wiederholung, Reihe (``abcd``, ``1234``) oder Tastaturfolge."""
    return variety(unit(password)) < MIN_VARIETY


def entries(lines: Iterable[str]) -> set[str]:
    """Was aus den Zeilen einer Quelle in die Liste kommt (siehe Modul-Doku)."""
    found: set[str] = set()
    for line in lines:
        entry = line.strip()
        if not entry or len(entry) > MAX_ENTRY or not entry.isprintable():
            continue
        word = core(entry)
        if len(word) >= MIN_CORE and word.isalpha():
            found.add(word)
        elif len(entry) >= MIN_LENGTH and not entry.startswith("#"):  # "#" leitet Kommentare ein
            found.add(entry.lower())
    return found


def build(sources: list[str], *, top: int = TOP) -> list[str]:
    """Die Eintraege aus den ersten ``top`` Zeilen jeder Quelle, sortiert."""
    found: set[str] = set()
    for source in sources:
        with Path(source).open(encoding="utf-8", errors="replace") as handle:
            lines = (line for _, line in zip(range(top), handle, strict=False))
            found |= entries(lines)
    return sorted(found)


HEADER = """\
# Haeufige Passwoerter und ihre Kerne fuer va_web_api.identity.passwords (S13, NUT-05).
# Erzeugt mit `python -m va_web_api.identity.passwords`, je die ersten {top} Zeilen aus:
{sources}
# Quelle: SecLists von Daniel Miessler u. a., https://github.com/danielmiessler/SecLists
#
# MIT License
#
# Copyright (c) 2018 Daniel Miessler
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""


def main(argv: list[str]) -> int:
    if len(argv) < 2:  # Ziel und mindestens eine Quelle
        print(__doc__, file=sys.stderr)
        return 2
    target, sources = Path(argv[0]), argv[1:]
    header = HEADER.format(
        top=TOP, sources="\n".join(f"#   {Path(source).name}" for source in sources)
    )
    lines = [header, *(f"{entry}\n" for entry in build(sources))]
    target.write_text("".join(lines), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
