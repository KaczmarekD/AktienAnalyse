"""PIN und TAN (BANK-04): ein Wert, der sich nirgends ausgibt und nicht gespeichert werden kann.

``Secret`` zeigt sich in ``str``, ``repr`` und jedem Format nur als ``***``. Kopieren und
Pickeln scheitern, damit ein Geheimnis nicht nebenbei in einem Zustand, einer Datei oder einem
anderen Prozess landet. Den Wert liefert allein ``reveal()``, und das ruft nur der Adapter, der
ihn an die Bank schickt.
"""

from __future__ import annotations

from typing import Any, NoReturn, final

MASK = "***"


@final
class Secret:
    """Ein Geheimnis. Nie leer, nie sichtbar, nicht kopierbar."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not value:
            raise ValueError("Ein Geheimnis ist nie leer")
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return f"Secret({MASK})"

    def __str__(self) -> str:
        return MASK

    def __format__(self, format_spec: str) -> str:
        return format(MASK, format_spec)

    def __copy__(self) -> NoReturn:
        raise TypeError("Ein Geheimnis wird nicht kopiert")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        raise TypeError("Ein Geheimnis wird nicht kopiert")

    def __reduce_ex__(self, protocol: Any) -> NoReturn:
        raise TypeError("Ein Geheimnis wird nicht gespeichert")

    def __getstate__(self) -> NoReturn:
        raise TypeError("Ein Geheimnis wird nicht gespeichert")
