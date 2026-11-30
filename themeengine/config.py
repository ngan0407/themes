"""Settings loading. Everything lives in config/*.json next to this package."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    root: Path
    x_root: Path | None
    windows: dict
    thresholds: dict
    weights: dict
    penalties: dict
    expert_cohorts: set[str]
    independence_groups: dict[str, list[str]]
    prices: dict
    aliases: dict[str, str]
    context_tags: set[str]
    ai_basket: set[str]
    index_like: set[str]
    second_order: dict[str, list[str]]
    sections: list[str] = field(default_factory=list)
    early_sections: list[str] = field(default_factory=list)
    matrix_sections: list[str] = field(default_factory=list)
    keywords: dict[str, list[str]] = field(default_factory=dict)
    ticker_aliases: dict[str, str] = field(default_factory=dict)
    price_symbols: dict[str, str] = field(default_factory=dict)
    group_of: dict[str, str] = field(default_factory=dict)  # handle(lower) -> independence group
    transcripts_root: Path | None = None  # transcript engine folder (read-only); missing -> source skipped

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    def source_id(self, handle: str) -> str:
        """Independent-source id: handles in one group (e.g. the Aion squad) count once."""
        h = handle.lower()
        if h.startswith("discord:"):  # members of one server count as one source
            return ":".join(h.split(":")[:2]) + ":members"
        return self.group_of.get(h, h)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_settings(root: Path | None = None, x_root: str | None = None, transcripts_root: str | None = None) -> Settings:
    root = root or ROOT
    cfg = root / "config"
    s = _read(cfg / "settings.json")
    tags = _read(cfg / "tags.json")
    uni = _read(cfg / "universe.json")
    xr = x_root or os.environ.get("THEMES_X_ROOT") or s.get("inputs", {}).get("x_root")
    tr = transcripts_root or os.environ.get("THEMES_TRANSCRIPTS_ROOT") or s.get("inputs", {}).get("transcripts_root")
    groups = s.get("independence_groups", {})
    st = Settings(
        root=root,
        x_root=Path(xr) if xr else None,
        transcripts_root=Path(tr) if tr else None,
        windows=s["windows"],
        thresholds=s["thresholds"],
        weights=s["weights"],
        penalties=s["penalties"],
        expert_cohorts={c.upper() for c in s.get("expert_cohorts", [])},
        independence_groups=groups,
        prices=s.get("prices", {}),
        aliases={k.lower(): v.lower() for k, v in tags.get("aliases", {}).items()},
        context_tags={t.lower() for t in tags.get("context", [])},
        ai_basket={t.upper() for t in uni.get("ai_basket", [])},
        index_like={t.upper() for t in uni.get("index_like", [])},
        second_order={k.lower(): [t.upper() for t in v] for k, v in uni.get("second_order", {}).items()},
        sections=[x.lower() for x in tags.get("sections", [])],
        early_sections=[x.lower() for x in tags.get("early_sections", [])],
        matrix_sections=[x.lower() for x in tags.get("matrix_sections", [])],
        ticker_aliases={k.upper(): v.upper() for k, v in uni.get("ticker_aliases", {}).items()},
        price_symbols={k.upper(): v for k, v in uni.get("price_symbols", {}).items()},
        keywords={k.lower(): [w.lower() for w in v] for k, v in tags.get("keywords", {}).items()},
    )
    st.group_of = {h.lower(): g for g, hs in groups.items() for h in hs}
    return st
