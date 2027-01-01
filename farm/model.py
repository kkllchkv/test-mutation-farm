"""What a project, a change and a suite are, and how they are read from YAML."""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONDITIONS = ("ordinary", "special-value", "preparation")


class FarmError(Exception):
    """The measurement cannot go on. The message is for the person."""


@dataclass(frozen=True)
class Change:
    id: str
    title: str
    harmless: bool
    patch: Path
    requirements: tuple[str, ...] = ()
    kind: str = ""
    condition: str = ""
    # Reported only as a part of one number, so that nobody fits the tests to it.
    control: bool = False
    # None for a harmless change: every probe of the project has to stay the same.
    probe: Path | None = None


@dataclass(frozen=True)
class Project:
    name: str
    folder: Path
    repo: str
    commit: str
    start: str
    stop: str
    urls: dict[str, str]
    ready: str
    prepare: tuple[str, ...] = ()
    test_env: dict[str, str] = field(default_factory=dict)
    timeout: int = 300
    changes: tuple[Change, ...] = ()


@dataclass(frozen=True)
class Suite:
    name: str
    project: str
    run: str
    repo: str = ""
    commit: str = ""
    path: Path | None = None
    setup: str = ""
    timeout: int = 1800


_VARIABLE = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


def expand(text: str) -> str:
    """Replaces ${NAME} and ${NAME:-default} with variables of the environment."""

    def value(match: re.Match) -> str:
        found = os.environ.get(match[1]) or match[2]
        if found is None:
            raise FarmError(f"The variable {match[1]} is not set")
        return found

    return _VARIABLE.sub(value, text)


def _read(path: Path, required: set[str], optional: set[str]) -> dict:
    if not path.is_file():
        raise FarmError(f"No such file: {path}")
    data = yaml.safe_load(path.read_text()) or {}
    if missing := required - data.keys():
        raise FarmError(f"{path}: missing {', '.join(sorted(missing))}")
    if unknown := data.keys() - required - optional:
        raise FarmError(f"{path}: unknown {', '.join(sorted(unknown))}")
    return data


def _load_change(folder: Path) -> Change:
    path = folder / "change.yaml"
    data = _read(path, {"title", "harmless"}, {"requirements", "kind", "condition", "control", "why"})
    patch, probe = folder / "change.patch", folder / "probe.py"
    if not patch.is_file():
        raise FarmError(f"{folder}: no change.patch")
    if not data["harmless"]:
        if not (data.get("requirements") and data.get("kind") and probe.is_file()):
            raise FarmError(f"{folder}: a mutation needs requirements, a kind and probe.py")
        if data.get("condition") not in CONDITIONS:
            raise FarmError(f"{path}: condition is one of {', '.join(CONDITIONS)}")
    return Change(
        id=folder.name,
        title=data["title"],
        harmless=data["harmless"],
        patch=patch,
        requirements=tuple(data.get("requirements", ())),
        kind=data.get("kind", ""),
        condition=data.get("condition", ""),
        control=data.get("control", False),
        probe=None if data["harmless"] else probe,
    )


def load_project(folder: Path) -> Project:
    folder = folder.resolve()
    data = _read(folder / "project.yaml", {"repo", "commit", "start", "stop", "urls", "ready"}, {"prepare", "test_env", "timeout"})
    return Project(
        name=folder.name,
        folder=folder,
        repo=expand(data["repo"]),
        commit=str(data["commit"]),
        start=data["start"],
        stop=data["stop"],
        urls={name: expand(url) for name, url in data["urls"].items()},
        ready=expand(data["ready"]),
        prepare=tuple(data.get("prepare", ())),
        test_env={name: str(value) for name, value in data.get("test_env", {}).items()},
        timeout=data.get("timeout", 300),
        changes=tuple(_load_change(path.parent) for path in sorted(folder.glob("changes/*/change.yaml"))),
    )


def load_suite(path: Path) -> Suite:
    data = _read(path, {"project", "run"}, {"repo", "commit", "path", "setup", "timeout"})
    if ("path" in data) == ("repo" in data):
        raise FarmError(f"{path}: give either repo with commit, or path")
    if "repo" in data and "commit" not in data:
        raise FarmError(f"{path}: a commit is needed, so that the result names the version of the tests")
    return Suite(
        name=path.stem,
        project=data["project"],
        run=data["run"],
        repo=expand(data.get("repo", "")),
        commit=str(data.get("commit", "")),
        path=(path.parent / data["path"]).resolve() if "path" in data else None,
        setup=data.get("setup", ""),
        timeout=data.get("timeout", 1800),
    )
