"""Core records shared by every stage of the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

# kind of evidence, per the design brief: opinion / data point / action. Calls are opinions with
# a position attached, kept separate so they can feed conviction.
KINDS = ("opinion", "data", "action", "call")
# sources that are evidence, not people: never breadth, never create a theme, never acceleration
NOT_PEOPLE = ("records", "transcript")


@dataclass
class Mention:
    id: str
    source: str                 # "x-insight" | "x-call" | "discord" | "records" | "transcript"
    day: date
    handle: str
    text: str
    tickers: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)      # normalised theme tags
    kind: str = "opinion"
    verified: str = "n/a"       # verified | partly | unverified | contradicted | n/a
    url: str = ""
    report: str = ""
    direction: str = ""         # calls: long | short
    horizon: str = ""           # calls: tactical | structural
    status: str = ""            # calls: open | target_hit | stopped | closed_by_author
    stop: float | None = None
    theses: list[str] = field(default_factory=list)
    early: bool = False         # came from an under-the-radar section


@dataclass
class ThesisRec:
    id: str
    title: str
    status: str                 # active | broken | resolved
    confidence: str             # High | Medium | Low
    opened: date | None
    updated: date | None
    supporters: list[str] = field(default_factory=list)
    opposers: list[str] = field(default_factory=list)
    invalidation: str = ""
    history: list[dict] = field(default_factory=list)


@dataclass
class Harvest:
    mentions: list[Mention]
    theses: list[ThesisRec]
    cohorts: dict[str, str]                 # handle(lower) -> primary cohort
    warnings: list[str] = field(default_factory=list)
    sources: dict[str, int] = field(default_factory=dict)  # files read per source


@dataclass
class Theme:
    key: str                                # main tag
    tags: list[str]                         # main + merged sub-tags
    mentions: list[Mention] = field(default_factory=list)
    calls: list[Mention] = field(default_factory=list)
    theses: list[ThesisRec] = field(default_factory=list)
    first_order: list[str] = field(default_factory=list)
    second_order: list[str] = field(default_factory=list)
    also_mentioned: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    direction: str = "mixed"
    flags: list[str] = field(default_factory=list)
    kill_criteria: list[str] = field(default_factory=list)
    killed_by: list[str] = field(default_factory=list)
    notes: dict[str, str] = field(default_factory=dict)
