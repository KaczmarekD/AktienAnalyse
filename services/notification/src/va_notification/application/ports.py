"""Ports von notification: Versand des Reports und Lebenszeichen nach aussen; seit D7.5 der
Speicher der Depotberichte (``DigestStore``)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from datetime import datetime

    from va_contracts.events.v1 import DigestPreparedV1

    from ..domain.digest import DigestMail
    from ..domain.report import ReportArtifacts


@dataclass(frozen=True)
class DigestRecord:
    """Ein gespeicherter Depotbericht; ``html`` nur beim einzelnen Abruf."""

    id: int
    user_id: int
    subscription_id: int
    slot_id: int
    period_from: datetime
    period_to: datetime
    subject: str
    created_at: datetime
    delivered: bool
    csv_filename: str | None = None
    html: str | None = None


class DigestStore(Protocol):
    """D7.5: Depotberichte im Schema ``digest``."""

    def delivered(self, slot_id: int) -> int | None:
        """Der Bericht des Slots mit erfolgreichem Versand, sonst ``None``."""
        ...

    def save(self, prepared: DigestPreparedV1, mail: DigestMail, *, at: datetime) -> int:
        """Speichert den Bericht eines Versuchs einmal; gibt seine ID (auch die schon da war)."""
        ...

    def record_delivery(
        self, digest_id: int, *, recipient: str, ok: bool, error: str | None, at: datetime
    ) -> None: ...

    def digests(self, user_id: int, *, limit: int) -> list[DigestRecord]:
        """Die Berichte des Nutzers, neueste zuerst, ohne HTML."""
        ...

    def digest(self, digest_id: int) -> DigestRecord | None: ...


class ReportSender(Protocol):
    """Verschickt eine Mail. ``attachment`` = (Dateiname, Inhalt).

    Ohne ``recipient`` geht sie an ``MAIL_TO`` (Report, Fehlermail). Seit D1.6 auch an eine andere
    Adresse (Bestaetigungsmail), dann mit eigenem Klartext ``text`` neben dem HTML.
    """

    def send(
        self,
        subject: str,
        html_body: str,
        attachment: tuple[str, bytes] | None = None,
        *,
        recipient: str | None = None,
        text: str | None = None,
    ) -> None: ...


class Heartbeat(Protocol):
    """Meldet Erfolg oder Fehlschlag eines Laufs. None = nicht konfiguriert.

    Wirft nie: Ein Lebenszeichen darf den Lauf nicht abbrechen.
    """

    def ping(self, success: bool, message: str | None = None) -> bool | None: ...


class ReportStore(Protocol):
    """Speicher von notification: erzeugte Reports und jeder Versandversuch."""

    def record_report(
        self, run_id: int | None, scoring_run_id: int | None, report: ReportArtifacts
    ) -> int: ...

    def delivered_report(self, scoring_run_id: int) -> tuple[int, str] | None:
        """``(report_id, Betreff)``, wenn fuer den Bewertungslauf schon eine Report-Mail
        erfolgreich verschickt ist; sonst ``None`` (P4.3b, keine zweite Mail)."""
        ...

    def record_delivery(
        self,
        *,
        run_id: int | None,
        report_id: int | None,
        channel: str,
        kind: str,
        recipient: str | None,
        subject: str | None,
        success: bool,
        error: str | None = None,
    ) -> None: ...
