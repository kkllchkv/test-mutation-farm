"""What a run of the tests means. Pure logic: no commands and no files."""
from dataclasses import dataclass

from .junit import Result
from .model import Change

Report = dict[str, Result]


@dataclass(frozen=True)
class Baseline:
    """The tests on the clean version."""

    # Passed every time. Only these take part in the measurement.
    stable: frozenset[str]
    # Passed at some runs and failed at others.
    unstable: frozenset[str]
    # Failed every time.
    broken: frozenset[str]
    requirements: frozenset[str]


def baseline(reports: list[Report]) -> Baseline:
    names = set().union(*reports)
    statuses = {name: {report[name].status if name in report else "missing" for report in reports} for name in names}
    return Baseline(
        stable=frozenset(name for name, seen in statuses.items() if seen == {"passed"}),
        unstable=frozenset(name for name, seen in statuses.items() if len(seen) > 1),
        broken=frozenset(name for name, seen in statuses.items() if seen == {"failed"}),
        requirements=frozenset(req for report in reports for result in report.values() for req in result.requirements),
    )


def failures(base: Baseline, report: Report) -> frozenset[str]:
    return frozenset(name for name in base.stable if name in report and report[name].status == "failed")


def is_complete(base: Baseline, report: Report | None) -> bool:
    """False when the run broke off: a test that is gone has not passed."""
    return report is not None and base.stable <= report.keys()


@dataclass(frozen=True)
class Verdict:
    # caught, missed, unconfirmed; for a harmless change false_alarm, quiet, unconfirmed;
    # for both start_failed and tests_failed: the tests said nothing.
    outcome: str
    failed: tuple[str, ...] = ()
    # Only for "caught": confirmed, other (tests of other requirements failed) or unknown (no ids in the tests).
    reason: str = ""
    details: str = ""


def judge(change: Change, base: Baseline, first: Report, second: Report | None) -> Verdict:
    """The second run is needed only when something failed at the first one."""
    failed = failures(base, first)
    if not failed:
        return Verdict("quiet" if change.harmless else "missed")
    if second is None:
        raise ValueError("A failure has to be repeated")
    repeated = failed & failures(base, second)
    if not repeated:
        return Verdict("unconfirmed", tuple(sorted(failed)))
    if change.harmless:
        return Verdict("false_alarm", tuple(sorted(repeated)))
    named = frozenset(req for name in repeated for req in first[name].requirements)
    reason = "unknown" if not named else "confirmed" if named & set(change.card.requirements) else "other"
    return Verdict("caught", tuple(sorted(repeated)), reason)
