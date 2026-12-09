"""Ports von scoring."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    import pandas as pd

    from va_contracts.events.v1 import PlacementV1

    from ..domain.profile import ActiveProfile, ProfileVersionRef
    from ..domain.scoring import ScoringConfig


class ScoringStore(Protocol):
    """Speichert einen Bewertungslauf und liefert seine ID (``scoring.scoring_run.id``).

    ``df_all``: alle Titel des Snapshots, ``scored``: die Ausgabe von ``score()``. Titel,
    die am Groessenfilter scheitern, werden mit ``passed_filter=False`` gespeichert.
    ``profile``: die Profil-Version, mit der gerechnet wurde (P2b.3); fehlt im Replay.
    """

    def record_scoring(
        self,
        fetch_run_id: int,
        df_all: pd.DataFrame,
        scored: pd.DataFrame,
        cfg: ScoringConfig,
        profile: ProfileVersionRef | None = None,
        instrument_ids: Mapping[str, int] | None = None,
    ) -> int: ...

    def record_placements(self, scoring_run_id: int, placements: Sequence[PlacementV1]) -> None:
        """D4.1: die Einordnungen der Depot-Aktien zu diesem Bewertungslauf."""
        ...


class ProfileStore(Protocol):
    """Die gespeicherten Scoring-Profile (ADR-0009)."""

    def ensure_default_profile(self, params: Mapping[str, Any]) -> ProfileVersionRef:
        """Legt das Profil "Standard" einmalig mit ``params`` an und liefert die aktive Version.

        Die Werte aus ENV dienen nur beim ersten Mal als Startwerte (ADR-0009, P2b.1). Seit F2.5b
        kommt dabei v2 nach ADR-0011 dazu und ist aktiv.
        """
        ...


@dataclass(frozen=True)
class Reference:
    """D4.6: das Referenzuniversum eines Bewertungslaufs, um nachtraeglich einzuordnen.

    ``frame``: die Eingangsdaten seines Abrufs (``input_snapshot``), ``config``: sein Profil.
    """

    scoring_run_id: int
    frame: pd.DataFrame
    config: ScoringConfig


class ReferenceSource(Protocol):
    def latest_reference(self) -> Reference | None:
        """Der juengste Bewertungslauf mit Eingangsdaten und Profil, sonst ``None``."""
        ...


class ScoringAdapter(ScoringStore, ProfileStore, ReferenceSource, Protocol):
    """Speicher von scoring: Bewertungslaeufe und Profile (P2b.3), wie ``PostgresScoringStore``."""


class ProfileSource(Protocol):
    """Woher ein Bewertungslauf seine Parameter nimmt (P2b.3)."""

    def active(self) -> ActiveProfile: ...
