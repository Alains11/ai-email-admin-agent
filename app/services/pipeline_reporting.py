"""Pipeline/conversion reporting for recruiter email threads.

Inspired by Career board analytics: counts by stage, conversion between
stages (threads that reached at least a stage), breakdowns by source and
company, and stale-thread detection. Pure stdlib; accepts dataclasses or
plain dicts so callers can feed it from email labels, a board export, or
a spreadsheet without a schema migration.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

# Ordered funnel. Terminal stages sit outside the funnel: a closed thread
# still counts as having reached every stage up to its furthest_stage.
STAGES = ["lead", "outreach", "replied", "screen", "interview", "onsite", "offer"]
TERMINAL_STAGES = {"closed", "rejected", "withdrawn"}
_STAGE_ALIASES = {
    "applied": "outreach",
    "contacted": "outreach",
    "response": "replied",
    "phone_screen": "screen",
    "recruiter_screen": "screen",
    "hiring_manager": "interview",
    "final": "onsite",
    "dead": "closed",
}


def normalize_stage(stage: str) -> str:
    """Map free-form stage labels onto the canonical funnel."""
    key = stage.strip().lower().replace(" ", "_").replace("-", "_")
    return _STAGE_ALIASES.get(key, key)


@dataclass
class RecruiterThread:
    """One recruiter/company thread in the pipeline."""

    company: str
    stage: str = "lead"
    source: str = "unknown"
    recruiter: str = ""
    # Furthest funnel stage reached; defaults to current stage. Set this
    # for terminal threads (e.g. rejected after a screen).
    furthest_stage: Optional[str] = None
    last_activity: Optional[datetime] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.stage = normalize_stage(self.stage)
        if self.furthest_stage is not None:
            self.furthest_stage = normalize_stage(self.furthest_stage)

    @property
    def is_terminal(self) -> bool:
        return self.stage in TERMINAL_STAGES

    @property
    def reached_index(self) -> int:
        """Highest funnel index reached, or -1 if none/unknown."""
        candidate = self.furthest_stage or self.stage
        return STAGES.index(candidate) if candidate in STAGES else -1


def _coerce(item: Any) -> RecruiterThread:
    if isinstance(item, RecruiterThread):
        return item
    if isinstance(item, Mapping):
        data = dict(item)
        last = data.get("last_activity")
        if isinstance(last, str):
            data["last_activity"] = datetime.fromisoformat(last.replace("Z", "+00:00"))
        known = {f for f in RecruiterThread.__dataclass_fields__}
        return RecruiterThread(**{k: v for k, v in data.items() if k in known})
    raise TypeError(f"Unsupported thread type: {type(item)!r}")


def counts_by_stage(threads: Iterable[Any]) -> dict[str, int]:
    """Current-stage counts, funnel stages first, then terminal."""
    counts = Counter(_coerce(t).stage for t in threads)
    ordered = {stage: counts.get(stage, 0) for stage in STAGES}
    for stage in sorted(TERMINAL_STAGES):
        if counts.get(stage):
            ordered[stage] = counts[stage]
    for stage, count in sorted(counts.items()):
        ordered.setdefault(stage, count)
    return ordered


def conversion_rates(threads: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """Per-stage reached counts and conversion from the previous stage."""
    coerced = [_coerce(t) for t in threads]
    reached = [sum(1 for t in coerced if t.reached_index >= i) for i in range(len(STAGES))]
    result: dict[str, dict[str, Any]] = {}
    for i, stage in enumerate(STAGES):
        previous = reached[i - 1] if i else None
        result[stage] = {
            "reached": reached[i],
            "conversion_from_previous": (
                round(reached[i] / previous, 4) if previous else None
            ),
            "conversion_from_lead": (
                round(reached[i] / reached[0], 4) if reached and reached[0] else None
            ),
        }
    return result


def breakdown(threads: Iterable[Any], key: str) -> dict[str, dict[str, Any]]:
    """Counts, deepest stage, and screen+ rate grouped by source/company."""
    groups: dict[str, list[RecruiterThread]] = {}
    for item in threads:
        thread = _coerce(item)
        groups.setdefault(str(getattr(thread, key) or "unknown"), []).append(thread)
    screen_index = STAGES.index("screen")
    return {
        name: {
            "total": len(group),
            "by_stage": counts_by_stage(group),
            "screen_or_beyond": sum(1 for t in group if t.reached_index >= screen_index),
            "screen_rate": round(
                sum(1 for t in group if t.reached_index >= screen_index) / len(group), 4
            ),
        }
        for name, group in sorted(groups.items())
    }


def stale_threads(
    threads: Iterable[Any],
    stale_days: int = 14,
    now: Optional[datetime] = None,
) -> list[RecruiterThread]:
    """Non-terminal threads with no activity for at least stale_days."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    stale = []
    for item in threads:
        thread = _coerce(item)
        if thread.is_terminal or thread.last_activity is None:
            continue
        last = thread.last_activity
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if (moment - last).days >= stale_days:
            stale.append(thread)
    return sorted(stale, key=lambda t: t.last_activity or moment)


def pipeline_report(
    threads: Iterable[Any],
    stale_days: int = 14,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Full report: totals, stages, conversion, breakdowns, stale list."""
    coerced = [_coerce(t) for t in threads]
    stale = stale_threads(coerced, stale_days=stale_days, now=now)
    return {
        "total": len(coerced),
        "active": sum(1 for t in coerced if not t.is_terminal),
        "counts_by_stage": counts_by_stage(coerced),
        "conversion": conversion_rates(coerced),
        "by_source": breakdown(coerced, "source"),
        "by_company": breakdown(coerced, "company"),
        "stale_days": stale_days,
        "stale": [
            {
                "company": t.company,
                "recruiter": t.recruiter,
                "stage": t.stage,
                "source": t.source,
                "last_activity": t.last_activity.isoformat() if t.last_activity else None,
            }
            for t in stale
        ],
    }


def report_markdown(report: Mapping[str, Any]) -> str:
    """Render pipeline_report output as a compact Markdown summary."""
    lines = [
        f"## Recruiter pipeline ({report['total']} threads, {report['active']} active)",
        "",
        "| Stage | Current | Reached | Conv. from prev |",
        "|---|---:|---:|---:|",
    ]
    for stage in STAGES:
        conv = report["conversion"][stage]
        rate = conv["conversion_from_previous"]
        lines.append(
            f"| {stage} | {report['counts_by_stage'].get(stage, 0)} | "
            f"{conv['reached']} | {'—' if rate is None else f'{rate:.0%}'} |"
        )
    if report["stale"]:
        lines += ["", f"Stale (≥{report['stale_days']}d): " + ", ".join(
            f"{s['company']} ({s['stage']})" for s in report["stale"]
        )]
    return "\n".join(lines) + "\n"
