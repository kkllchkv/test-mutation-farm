"""The two jobs of the farm: checking the cards of a set and measuring a suite."""
import fcntl
import json
import random
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import cards, junit
from .cards import same_text
from .model import Change, FarmError, Project, Suite
from .report import summarize, to_markdown
from .system import Running, StartFailed, checkout, shell
from .verdict import Baseline, Report, Verdict, baseline, failures, is_complete, judge

PROBE_TIMEOUT = 90

Say = Callable[[str], None]


def choose(changes: tuple[Change, ...], seed: int, count: int | None = None, types=(), ids=()) -> list[Change]:
    """Mutations in an order that depends on the seed, then harmless changes: they are always there, unless ids are given."""
    if unknown := set(ids) - {change.id for change in changes}:
        raise FarmError(f"No such changes: {', '.join(sorted(unknown))}")
    if unknown := set(types) - {change.type for change in changes}:
        raise FarmError(f"No mutations of the type: {', '.join(sorted(unknown))}")
    if ids:
        return [change for change in changes if change.id in ids]
    fits = [change for change in changes if not change.harmless and (not types or change.type in types)]
    random.Random(seed).shuffle(fits)
    return fits[:count] + [change for change in changes if change.harmless]


def read_proofs(project: Project) -> dict[str, str]:
    path = project.set_folder / "verified.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def _write_proof(project: Project, change: Change, proven: bool) -> None:
    # Several verifies can work on different changes of one set at the same time.
    with (project.set_folder / "cards.md").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        proofs = read_proofs(project)
        proofs.pop(change.id, None)
        if proven:
            proofs[change.id] = project.fingerprint(change)
        (project.set_folder / "verified.json").write_text(json.dumps(proofs, indent=2, sort_keys=True) + "\n")


def split_ready(project: Project) -> tuple[tuple[Change, ...], list[str]]:
    """What may be measured, and why the others may not."""
    proofs = read_proofs(project)
    ready, left_out = [], []
    for change in project.changes:
        if not change.card.enabled:
            left_out.append(f"{change.id} is switched off")
        elif proofs.get(change.id) != project.fingerprint(change):
            left_out.append(f"{change.id} is not verified, or has changed since")
        else:
            ready.append(change)
    return tuple(ready), left_out


def _probe(running: Running, probe: Path) -> str:
    """What the application does, in the words of the card."""
    shared = str(running.project.folder / "probes")
    env = {**running.visible_env(), "PYTHONPATH": shared, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    with tempfile.TemporaryDirectory() as folder:
        code, output = shell(f'"{sys.executable}" "{probe}"', Path(folder), env, PROBE_TIMEOUT)
    if code != 0 or not output.strip():
        raise FarmError(f"The probe of {probe.parent.name} does not work: {output[-800:] or 'no answer'}")
    return " ".join(output.split())


def _try(running: Running, probe: Path) -> str:
    try:
        return _probe(running, probe)
    except FarmError as error:
        return f"({error})"


def _problem(change: Change, clean: dict[str, str], now: dict[str, str]) -> str:
    """Why the card is not true. Empty when it is."""
    if change.harmless:
        differ = [name for name in now if now[name] != clean[name]]
        return f"changes the answer of {', '.join(differ)}" if differ else ""
    for name, seen in ((cards.CLEAN, clean[change.id]), (cards.BROKEN, now[change.id])):
        if not same_text(change.card.fields[name], seen):
            return f"{name}\n    card: {change.card.fields[name]}\n    real: {seen}"
    return ""


def verify(project: Project, changes: list[Change], say: Say) -> bool:
    """Starts the project with and without every change and compares what it does with the card.

    A change that passes is written into verified.json, only such ones are measured.
    """
    probes = {change.id: change.probe for change in project.changes if change.probe}
    needed = probes if any(change.harmless for change in changes) else {change.id: change.probe for change in changes}
    with Running(project) as running:
        clean = {name: _try(running, probe) for name, probe in needed.items()}
        shaky = {name for name, probe in needed.items() if _try(running, probe) != clean[name]}
    failed = []
    for change in changes:
        if change.id in shaky:
            problem = "the probe answers differently on the same version"
        else:
            mine = {name: probe for name, probe in probes.items() if name not in shaky} if change.harmless else {change.id: change.probe}
            try:
                with Running(project, change) as running:
                    now = {name: _try(running, probe) for name, probe in mine.items()}
                problem = _problem(change, clean, now)
            except (StartFailed, FarmError) as error:
                problem = str(error)
        if problem:
            failed.append(change.id)
        _write_proof(project, change, proven=not problem)
        say(f"{change.id}  " + (f"FAILED: {problem}" if problem else "ok, the card is true"))
    return not failed


class Tests:
    """A copy of the suite and its runs."""

    def __init__(self, suite: Suite, folder: Path, logs: Path):
        self.suite = suite
        self.folder = folder / "tests"
        self.report = folder / "report.xml"
        self.logs = logs
        if suite.path:
            if not suite.path.is_dir():
                raise FarmError(f"No such folder: {suite.path}")
            shutil.copytree(suite.path, self.folder, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", ".pytest_cache"))
        else:
            self.folder.mkdir()
            checkout(suite.repo, suite.commit, self.folder)

    def prepare(self, env: dict[str, str]) -> None:
        if self.suite.setup:
            code, output = shell(self.suite.setup, self.folder, env, 900)
            if code != 0:
                raise FarmError(f"The setup of the tests failed: {output[-2000:]}")

    def run(self, project: Project, change: Change | None, label: str) -> Report | None:
        """None when the tests broke off or left no report."""
        self.report.unlink(missing_ok=True)
        with Running(project, change) as running:
            code, output = shell(self.suite.run, self.folder, {**running.visible_env(), "FARM_REPORT": str(self.report)}, self.suite.timeout)
        (self.logs / f"{label}.log").write_text(output)
        if self.report.exists():
            shutil.copy(self.report, self.logs / f"{label}.xml")
        return None if code is None else junit.read(self.report)


def _clean_runs(tests: Tests, project: Project, runs: int, say: Say) -> Baseline:
    reports = []
    for number in range(1, runs + 1):
        try:
            report = tests.run(project, None, f"clean-{number}")
        except StartFailed as error:
            raise FarmError(f"The clean version does not start: {error}") from error
        if report is None:
            raise FarmError(f"The tests left no report on the clean version, see {tests.logs}/clean-{number}.log")
        say(f"clean {number}/{runs}  {sum(r.status == 'passed' for r in report.values())} of {len(report)} passed")
        reports.append(report)
    base = baseline(reports)
    for title, names in (("unstable", base.unstable), ("fails every time", base.broken)):
        for name in sorted(names):
            say(f"{title}: {name}")
    if not base.stable:
        raise FarmError("No test passes on the clean version every time, there is nothing to measure")
    return base


def _measure_one(tests: Tests, project: Project, base: Baseline, change: Change) -> Verdict:
    reports: list[Report] = []
    for number in (1, 2):
        try:
            report = tests.run(project, change, f"{change.id}-{number}")
        except StartFailed as error:
            return Verdict("start_failed", details=str(error))
        if not is_complete(base, report):
            return Verdict("tests_failed", details=f"See {change.id}-{number}.log")
        reports.append(report)
        if not failures(base, report):
            break
    return judge(change, base, reports[0], reports[1] if len(reports) > 1 else None)


def measure(project: Project, suite: Suite, changes: list[Change], seed: int, clean_runs: int, results: Path, say: Say) -> Path:
    target = results / f"{suite.name}-{datetime.now():%Y%m%d-%H%M%S-%f}"
    logs = target / "logs"
    logs.mkdir(parents=True)
    head = {
        "suite": suite.name, "project": project.name, "set": int(project.set), "set_version": project.version(), "seed": seed,
        "project_commit": project.commit, "suite_commit": suite.commit,
    }
    with tempfile.TemporaryDirectory(prefix="farm-tests-") as folder:
        tests = Tests(suite, Path(folder), logs)
        tests.prepare(Running(project).visible_env())
        base = _clean_runs(tests, project, clean_runs, say)
        done: list[tuple[Change, Verdict]] = []
        for number, change in enumerate(changes, 1):
            verdict = _measure_one(tests, project, base, change)
            done.append((change, verdict))
            say(f"{number}/{len(changes)}  " + ("control" if change.control else f"{change.id}  {verdict.outcome}"))
            # Written after every change, so that an interrupted run keeps what it has.
            data = summarize(head, {name: sorted(value) for name, value in asdict(base).items()}, done)
            (target / "report.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            (target / "report.md").write_text(to_markdown(data))
    return target
