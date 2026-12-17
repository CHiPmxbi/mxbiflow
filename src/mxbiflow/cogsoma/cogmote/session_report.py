"""The daily session report, sent to the device's subscribers through cogmoteGO."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from pymotego import Block, Client, Heading, KeyValue, Paragraph, Stats, Table

from ...infra.post_processing import SessionSummary, StageSummary, accuracy, summarize
from ...models.session import Session
from ...models.trial import TrialMark
from ...utils.logger import logger


def _format_timestamp(dt: datetime | None) -> str:
    if dt is None:
        return "N/A"

    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _format_duration(seconds: float) -> str:
    if seconds <= 0:
        return "N/A"
    hours, remainder = divmod(int(seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    elif minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _format_level(stage: StageSummary) -> str:
    change = stage.final_level - stage.initial_level
    if change == 0:
        return f"{stage.initial_level} (no change)"
    return f"{stage.initial_level} -> {stage.final_level} ({change:+d})"


def _format_levels(stages: Sequence[StageSummary]) -> str:
    if len(stages) == 1:
        return _format_level(stages[0])
    return "; ".join(f"{stage.name} {_format_level(stage)}" for stage in stages)


def _format_accuracy(value: float | None) -> str:
    return "N/A" if value is None else f"{value:.0%}"


def session_overview(
    summary: SessionSummary, trials: Sequence[TrialMark] = (), task: str = ""
) -> list[Block]:
    """The report's fixed part: subtitle, stats, animals and session details."""
    date = summary.start_at.astimezone().date().isoformat() if summary.start_at else ""
    subtitle = " · ".join(
        part for part in (f"Session #{summary.session_id}", date, task) if part
    )
    blocks: list[Block] = [
        Paragraph(subtitle),
        Stats(
            [
                ("Duration", _format_duration(summary.duration_seconds)),
                ("Animals", summary.total_animals),
                ("Trials", sum(a.total_trials for a in summary.animals)),
                ("Accuracy", _format_accuracy(accuracy(trials))),
            ]
        ),
    ]
    if summary.animals:
        blocks.append(
            Table(
                ["Animal", "Trials", "Accuracy", "Level change"],
                [
                    [
                        animal.name,
                        animal.total_trials,
                        _format_accuracy(accuracy(trials, animal.name)),
                        _format_levels(animal.stages),
                    ]
                    for animal in summary.animals
                ],
            )
        )
    details = [
        ("Start", _format_timestamp(summary.start_at)),
        ("End", _format_timestamp(summary.end_at)),
        ("Experimenter", summary.experimenter),
        ("Reward type", summary.reward_type),
    ]
    if summary.note:
        details.append(("Note", summary.note))
    blocks += [Heading("Session details"), KeyValue(details)]
    return blocks


@dataclass(frozen=True)
class SessionReport:
    """The daily report as pymoteGO ``Client.report`` takes it."""

    title: str
    summary: str
    blocks: list[Block]


def build_session_report(
    session: Session,
    trials: Sequence[TrialMark] = (),
    task: str = "",
    *,
    device_name: str,
) -> SessionReport:
    """Build the daily report.

    ``trials`` are the run's published trials, for accuracy; ``task`` names the
    experiment in the subtitle.
    """
    summary = summarize(session)
    total = sum(animal.total_trials for animal in summary.animals)
    return SessionReport(
        title=f"{device_name} daily report",
        summary=f"Session #{summary.session_id}: {summary.total_animals} animals, "
        f"{total} trials, {_format_duration(summary.duration_seconds)}",
        blocks=session_overview(summary, trials, task),
    )


def deliver_session_report(report: SessionReport) -> str:
    """Send ``report`` to the device's subscribers and return its URL."""
    try:
        with Client() as client:
            receipt = client.report(report.title, report.blocks, summary=report.summary)
        logger.info("session report sent: %s url=%s", report.title, receipt.url)
        return receipt.url
    except Exception:
        logger.exception("failed to send session report")
        raise
