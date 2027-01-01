"""The two jobs of the farm: checking a catalog and measuring a suite."""
import hashlib
import json
import random
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import junit
from .model import Change, FarmError, Project, Suite
from .report import summarize, to_markdown
from .system import Running, StartFailed, checkout, shell
from .verdict import Baseline, Report, Verdict, baseline, failures, is_complete, judge

PROBE_TIMEOUT = 90

Say = Callable[[str], None]


def choose(changes: tuple[Change, ...], seed: int, count: int | None = None, kinds=(), conditions=(), ids=()) -> list[Change]:
    """Mutations in an order that depends on the seed, then harmless changes: they are always there, unless ids are given."""
    if unknown := set(ids) - {change.id for change in changes}:
        raise FarmError(f"No such changes: {', '.join(sorted(unknown))}")
    if ids:
        return [change for change in changes if change.id in ids]
    fits = [c for c in changes if not c.harmless and (not kinds or c.kind in kinds) and (not conditions or c.condition in conditions)]
    random.Random(seed).shuffle(fits)
    return fits[:count] + [change for change in changes if change.harmless]


def catalog_version(project: Project) -> str:
    digest = hashlib.sha256()
    for path in sorted(project.folder.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(str(path.relative_to(project.folder)).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:10]


def _probe(running: Running, probe: Path) -> object:
    env = {**running.visible_env(), "PYTHONPATH": str(running.project.folder / "probes"), "PYTHONDONTWRITEBYTECODE": "1"}
    with tempfile.TemporaryDirectory() as folder:
        code, output = shell(f'"{sys.executable}" "{probe}"', Path(folder), env, PROBE_TIMEOUT)
    try:
        if code == 0:
            return json.loads(output)
    except ValueError:
        pass
    raise FarmError(f"The probe of {probe.parent.name} does not work: {output[-800:] or 'timeout'}")


def verify(project: Project, changes: list[Change], say: Say) -> bool:
    """Every mutation has to start and to change the answer of its probe. A harmless change changes no answer at all."""
    probes = {change.id: change.probe for change in project.changes if change.probe}
    needed = probes if any(change.harmless for change in changes) else {change.id: change.probe for change in changes}
    with Running(project) as running:
        clean = {name: _probe(running, probe) for name, probe in needed.items()}
        if changing := [name for name, probe in needed.items() if _probe(running, probe) != clean[name]]:
            raise FarmError(f"Probes answer differently on the same version: {', '.join(changing)}")
    say(f"clean  {len(clean)} probes give the same answer twice")
    good = True
    for change in changes:
        try:
            with Running(project, change) as running:
                mine = probes if change.harmless else {change.id: change.probe}
                answers = {name: _probe(running, probe) for name, probe in mine.items()}
        except (StartFailed, FarmError) as error:
            good = False
            say(f"{change.id}  FAILED: {error}")
            continue
        differ = [name for name in answers if answers[name] != clean[name]]
        if change.harmless:
            say(f"{change.id}  " + (f"FAILED: changes the answer of {', '.join(differ)}" if differ else "ok, changes nothing"))
        else:
            say(f"{change.id}  " + (f"ok, {json.dumps(clean[change.id])} became {json.dumps(answers[change.id])}" if differ else "FAILED: changes nothing"))
        good &= bool(differ) != change.harmless
    return good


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
    target = results / f"{suite.name}-{datetime.now():%Y%m%d-%H%M%S}"
    logs = target / "logs"
    logs.mkdir(parents=True)
    head = {
        "suite": suite.name, "project": project.name, "seed": seed, "project_commit": project.commit,
        "suite_commit": suite.commit, "catalog": catalog_version(project),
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
