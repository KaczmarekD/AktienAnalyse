"""Profil "Standard" v2 nach ADR-0011 (F2.5)

Gibt es das Profil "Standard", bekommt es die naechste Version: die Faktoren mit belegter
Praemie, die Branchenregel und die Value-Trap-Regel mit Momentum, alles andere wie in der Vorlage.
Vorlage ist die aktive Version von "Standard", sonst seine neueste. Aktiviert wird nichts: Die
aktive Version bleibt aktiv, v2 schaltet der User nach dem Vergleich v1/v2 im UI ein (F2.5b,
entschieden am 07.12.2026). Ohne "Standard" (frische Datenbank) tut die Migration nichts.

Die Werte stehen hier als Literal, damit die Migration nicht vom spaeteren Code abhaengt. Ein
DB-Test haelt sie gleich mit ``va_scoring.domain.profile.standard_v2``. Nur Zeilen zum Anfuegen,
kein Schema. Track D hat 0038 bis 0043 zuerst gemergt; 0037 haengt deshalb an 0043, die Nummer
bleibt (mit der Depot-Session abgestimmt).

Revision ID: 0037
Revises: 0043
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "Standard"
CHANGES = {
    "value_factors": ["ev_ebit", "net_share_issuance", "p_fcf"],
    "quality_factors": ["cfo_assets", "f_score", "fcf_margin", "operating_accruals", "roic"],
    "industry_rules": True,
    "trap_momentum_rule": True,
}
COMMENT = (
    "ADR-0011 (F2.5): Faktoren mit belegter Praemie, Branchenregel und Value-Trap-Regel mit "
    "Momentum an"
)


def upgrade() -> None:
    bind = op.get_bind()
    profile_id = bind.execute(
        sa.text("SELECT id FROM scoring.profile WHERE name = :name"), {"name": NAME}
    ).scalar()
    if profile_id is None:
        return
    active = bind.execute(
        sa.text(
            "SELECT profile_id, version FROM scoring.profile_activation "
            "ORDER BY activated_at DESC, id DESC LIMIT 1"
        )
    ).one_or_none()
    newest = bind.execute(
        sa.text("SELECT max(version) FROM scoring.profile_version WHERE profile_id = :id"),
        {"id": profile_id},
    ).scalar()
    if newest is None:
        return
    template = active.version if active is not None and active.profile_id == profile_id else newest
    bind.execute(
        sa.text(
            """
            INSERT INTO scoring.profile_version (profile_id, version, params, parent_version, comment)
            SELECT profile_id, :version, params || CAST(:changes AS jsonb), version, :comment
            FROM scoring.profile_version
            WHERE profile_id = :id AND version = :template
            """
        ),
        {
            "id": profile_id,
            "version": newest + 1,
            "changes": json.dumps(CHANGES),
            "comment": COMMENT,
            "template": template,
        },
    )


def downgrade() -> None:
    msg = "Downgrades wuerden Daten loeschen und sind nicht vorgesehen"
    raise NotImplementedError(msg)
