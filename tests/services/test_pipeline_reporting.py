from datetime import datetime, timedelta, timezone

from app.services.pipeline_reporting import (
    RecruiterThread,
    breakdown,
    conversion_rates,
    counts_by_stage,
    pipeline_report,
    report_markdown,
    stale_threads,
)

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)


def sample():
    return [
        RecruiterThread("Acme", "lead", source="linkedin", last_activity=NOW),
        RecruiterThread("Beta", "outreach", source="linkedin", last_activity=NOW),
        RecruiterThread("Core", "replied", source="referral", last_activity=NOW),
        RecruiterThread("Delta", "screen", source="referral", last_activity=NOW),
        RecruiterThread(
            "Echo", "rejected", source="linkedin",
            furthest_stage="screen", last_activity=NOW,
        ),
        RecruiterThread("Foxtrot", "offer", source="referral", last_activity=NOW),
    ]


def test_counts_by_stage_includes_terminal_and_zeros():
    counts = counts_by_stage(sample())
    assert counts["lead"] == 1
    assert counts["interview"] == 0
    assert counts["rejected"] == 1
    assert counts["offer"] == 1


def test_conversion_uses_furthest_stage_for_terminal():
    conv = conversion_rates(sample())
    assert conv["lead"]["reached"] == 6
    assert conv["screen"]["reached"] == 3  # Delta, Echo (rejected), Foxtrot
    assert conv["offer"]["reached"] == 1
    assert conv["screen"]["conversion_from_lead"] == 0.5


def test_breakdown_by_source_screen_rate():
    by_source = breakdown(sample(), "source")
    assert by_source["referral"]["total"] == 3
    assert by_source["referral"]["screen_or_beyond"] == 2
    assert by_source["linkedin"]["screen_rate"] == round(1 / 3, 4)


def test_stale_excludes_terminal_and_recent():
    threads = sample() + [
        RecruiterThread(
            "Old", "outreach", last_activity=NOW - timedelta(days=30)
        ),
        RecruiterThread(
            "Dead", "closed", last_activity=NOW - timedelta(days=90)
        ),
    ]
    stale = stale_threads(threads, stale_days=14, now=NOW)
    assert [t.company for t in stale] == ["Old"]


def test_dict_input_and_aliases():
    report = pipeline_report(
        [
            {"company": "Acme", "stage": "Applied", "source": "site",
             "last_activity": "2026-12-01T00:00:00Z"},
            {"company": "Beta", "stage": "phone screen", "source": "site"},
        ],
        now=NOW,
    )
    assert report["counts_by_stage"]["outreach"] == 1
    assert report["counts_by_stage"]["screen"] == 1
    assert report["by_company"]["Acme"]["total"] == 1
    assert [s["company"] for s in report["stale"]] == ["Acme"]


def test_markdown_report():
    md = report_markdown(pipeline_report(sample(), now=NOW))
    assert "6 threads" in md
    assert "| screen |" in md
