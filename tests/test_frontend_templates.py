"""Gesperrte Bedienelemente zeigen ihren Grund (Styleguide, Tooltips und Begriffe).

Ein Material-Element mit ``disabled`` nimmt keine Mausereignisse an, sein Tooltip erscheint dann
nie. Deshalb trägt jedes, das sich sperren lässt, ``disabledInteractive`` und einen Tooltip, der
im gesperrten Zustand den Grund nennt (Befunde F07 und F08 der UI-Sichtung 12/2026). Statisch
geprüft über alle Templates, auch Zweige, die kein Test rendert. Ob der Tooltip wirklich den
Grund nennt, prüfen die Tests der Ansichten.

Native ``input`` und ``select`` kennen kein ``disabledInteractive`` und zählen hier nicht.
"""

from __future__ import annotations

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
APP = FRONTEND / "src" / "app"

# Öffnendes Tag mit seinen Attributen; Werte in Anführungszeichen dürfen ">" enthalten
TAG = re.compile(r"<([a-zA-Z][\w-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>", re.DOTALL)
DISABLED = re.compile(r"(?<![\w.-])\[?disabled\]?(?=[\s=/]|$)")
INTERACTIVE = re.compile(r"(?<![\w.-])disabledInteractive(?=[\s=/]|$)")
TOOLTIP = re.compile(r"(?<![\w.-])\[?matTooltip\]?=")

# Material-Elemente, die ``disabledInteractive`` kennen
MATERIAL_TAGS = {"mat-slide-toggle", "mat-checkbox", "mat-button-toggle"}
BUTTON_DIRECTIVES = re.compile(r"(?<![\w-])\[?(?:matButton|matIconButton|matFab|matMiniFab)\]?")


# Begründete Ausnahmen, je Verzeichnis unter app/. Die Berichte baut der Branch
# feat/berichte-befunde um (F17, F30) und stellt ihre Buttons dabei selbst um; wer ihn auf diesen
# Stand bringt, streicht die Ausnahme.
PENDING = ("reports/",)


def _templates() -> list[tuple[str, int, str]]:
    """Templates als (Pfad relativ zu app, Zeile des Anfangs, Text): HTML-Dateien und inline."""
    found = [
        (path.relative_to(APP).as_posix(), 0, path.read_text(encoding="utf-8"))
        for path in sorted(APP.rglob("*.html"))
        if not path.relative_to(APP).as_posix().startswith(PENDING)
    ]
    for path in sorted(APP.rglob("*.ts")):
        relative = path.relative_to(APP).as_posix()
        if relative.startswith(("api/", *PENDING)) or relative.endswith(".spec.ts"):
            continue
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"template:\s*`(.*?)`", text, re.DOTALL):
            found.append((relative, text[: match.start(1)].count("\n"), match.group(1)))
    return found


def _lockable(tag: str, attributes: str) -> bool:
    """Ein Button (nativ mit Material-Direktive) oder ein Material-Element mit Sperre."""
    if tag in MATERIAL_TAGS:
        return True
    return tag in {"button", "a"} and bool(BUTTON_DIRECTIVES.search(attributes))


def _locked_elements() -> list[tuple[str, str]]:
    """Alle sperrbaren Elemente mit ``disabled``, je als (Fundstelle, Attribute)."""
    elements = []
    for path, offset, text in _templates():
        for match in TAG.finditer(text):
            tag, attributes = match.group(1), match.group(2)
            if _lockable(tag, attributes) and DISABLED.search(attributes):
                line = offset + text[: match.start()].count("\n") + 1
                elements.append((f"{path}:{line} <{tag}>", attributes))
    return elements


def test_finds_the_locked_buttons():
    # Schutz gegen einen Test, der still nichts mehr findet (etwa nach einem Umbau der Templates)
    assert len(_locked_elements()) >= 40


def test_locked_elements_stay_hoverable():
    missing = [
        where for where, attributes in _locked_elements() if not INTERACTIVE.search(attributes)
    ]
    assert missing == [], "disabled ohne disabledInteractive: " + ", ".join(missing)


def test_locked_elements_have_a_tooltip():
    missing = [where for where, attributes in _locked_elements() if not TOOLTIP.search(attributes)]
    assert missing == [], "disabled ohne Tooltip: " + ", ".join(missing)
