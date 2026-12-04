"""Konto- und Depotnummern nur maskiert (BANK-03): ``…`` und die letzten vier Zeichen."""

from __future__ import annotations

ELLIPSIS = "…"
VISIBLE = 4


def mask_account(number: str) -> str:
    """``DE12 5001 0517 0648 4898 90`` → ``…9890``. Leerzeichen und Trenner zaehlen nicht."""
    plain = "".join(ch for ch in number if ch.isascii() and ch.isalnum())
    return ELLIPSIS + plain[-VISIBLE:]
