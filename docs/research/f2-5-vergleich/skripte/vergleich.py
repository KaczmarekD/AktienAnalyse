"""Vergleich "Standard" v1 gegen v2 auf einer Replay-Fixture (F2.5b, ADR-0011).

Beide Profile rechnen mit dem Code des Produkts (``src.regression.replay``): v1 mit der
gespeicherten Konfiguration des Laufs, v2 mit ``standard_v2()`` auf derselben Vorlage, wie es die
Seed-Migration 0037 anlegt. Ausgabe als Markdown auf stdout.

    uv run python docs/research/f2-5-vergleich/skripte/vergleich.py \
        tests/fixtures/replay/<datei>.json
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

# Das Repo-Wurzelverzeichnis fuer ``src.regression`` (das Skript liegt unter docs/)
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from src.regression.case import ReplayCase
from src.regression.replay import replay, run_config
from va_scoring.domain.profile import (
    ScoringProfileParams,
    profile_params,
    standard_v2,
)
from va_scoring.domain.scoring import ScoringConfig

if TYPE_CHECKING:
    import pandas as pd

TOP_N = 20
FLOP_N = 10
COVERAGE = (
    "ev_ebit",
    "pb_ratio",
    "p_fcf",
    "shareholder_yield",
    "net_share_issuance",
    "roic",
    "fcf_margin",
    "operating_margin",
    "net_debt_ebitda",
    "earnings_stability",
    "f_score",
    "operating_accruals",
    "cfo_assets",
    "momentum_12_1",
)


def _ranked(scores: pd.DataFrame) -> pd.DataFrame:
    ranked = scores[scores["composite_score"].notna()].sort_values("rank_overall")
    return ranked.set_index("symbol")


def _table(header: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def main(path: Path) -> None:
    # Pfeile und Umlaute auch in einer Windows-Konsole (cp1252)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    case = ReplayCase.from_json(path.read_text(encoding="utf-8"))
    cfg_v1 = run_config(case, ScoringConfig())
    cfg_v2 = ScoringProfileParams.model_validate(standard_v2(profile_params(cfg_v1))).to_config()
    v1, v2 = (_ranked(replay(case, cfg).scores) for cfg in (cfg_v1, cfg_v2))
    names = case.snapshots.set_index("symbol")["name"]
    snaps = case.snapshots.set_index("symbol")

    def name(symbol: str) -> str:
        return str(names.get(symbol, symbol))

    print(f"# Vergleich v1/v2 auf {path.name}\n")
    print(f"Abruf vom {case.fetched_on:%d.%m.%Y}, {len(case.snapshots)} Titel.\n")

    print("## Abdeckung der Kennzahlen\n")
    print(
        _table(["Kennzahl", "Titel mit Wert"], [[c, int(snaps[c].notna().sum())] for c in COVERAGE])
    )

    common = v1.index.intersection(v2.index)
    top1, top2 = set(v1.index[:TOP_N]), set(v2.index[:TOP_N])
    flop1, flop2 = set(v1.index[-FLOP_N:]), set(v2.index[-FLOP_N:])
    # Spearman = Pearson der Raenge, ohne scipy
    rho = v1.loc[common, "rank_overall"].rank().corr(v2.loc[common, "rank_overall"].rank())
    print("\n## Kennzahlen des Rankings\n")
    print(
        _table(
            ["", "v1", "v2"],
            [
                ["Titel mit Composite", len(v1), len(v2)],
                [f"in den Top {TOP_N} beider", len(top1 & top2), ""],
                [f"in den Flop {FLOP_N} beider", len(flop1 & flop2), ""],
                ["Rangkorrelation (Spearman, gemeinsame Titel)", f"{rho:.2f}", ""],
                [
                    "Value-Trap-Flag",
                    int(v1["value_trap_flag"].sum()),
                    int(v2["value_trap_flag"].sum()),
                ],
            ],
        )
    )

    print(f"\n## Top {TOP_N} (fett: neu gegenüber v1)\n")
    rows = []
    for i in range(TOP_N):
        a = v1.index[i] if i < len(v1) else ""
        b = v2.index[i] if i < len(v2) else ""
        rows.append(
            [i + 1, name(a) if a else "", f"**{name(b)}**" if b and b not in top1 else name(b)]
        )
    print(_table(["Rang", "v1", "v2"], rows))

    print(f"\n## Flop {FLOP_N}\n")
    tail1, tail2 = list(v1.index[-FLOP_N:]), list(v2.index[-FLOP_N:])
    print(
        _table(
            ["", "v1", "v2"],
            [[i + 1, name(a), name(b)] for i, (a, b) in enumerate(zip(tail1, tail2, strict=True))],
        )
    )

    moves = (v1.loc[common, "rank_overall"] - v2.loc[common, "rank_overall"]).sort_values()
    print("\n## Größte Bewegungen (Rang v1 → v2)\n")
    up = moves[::-1][:8]
    down = moves[:8]
    fmt = lambda s: f"{name(s)} {int(v1.at[s, 'rank_overall'])} → {int(v2.at[s, 'rank_overall'])}"  # noqa: E731
    print("- hoch: " + ", ".join(fmt(s) for s in up.index))
    print("- runter: " + ", ".join(fmt(s) for s in down.index))

    only1 = sorted(set(v1.index) - set(v2.index))
    only2 = sorted(set(v2.index) - set(v1.index))
    print("\n## Nur in einem Ranking\n")
    print("- nur v1: " + (", ".join(name(s) for s in only1) or "keiner"))
    print("- nur v2: " + (", ".join(name(s) for s in only2) or "keiner"))

    traps1 = sorted(v1.index[v1["value_trap_flag"]])
    traps2 = sorted(v2.index[v2["value_trap_flag"]])
    print("\n## Value-Trap-Flag\n")
    print("- v1: " + (", ".join(name(s) for s in traps1) or "keiner"))
    print("- v2: " + (", ".join(name(s) for s in traps2) or "keiner"))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
