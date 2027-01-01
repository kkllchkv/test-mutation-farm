"""What a project, a set of changes and a suite are, and how they are read."""
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import cards
from .cards import Card


class FarmError(Exception):
    """The measurement cannot go on. The message is for the person."""


@dataclass(frozen=True)
class Change:
    card: Card
    patch: Path
    # None for a harmless change: every probe of the set has to answer the same.
    probe: Path | None = None

    @property
    def id(self) -> str:
        return self.card.id

    @property
    def harmless(self) -> bool:
        return self.card.harmless

    @property
    def control(self) -> bool:
        """Reported only as a part of one number, so that nobody fits the tests to it."""
        return self.card.control

    @property
    def type(self) -> str:
        return self.card.fields.get(cards.TYPE, "")


@dataclass(frozen=True)
class Project:
    """A project at the commit of one set, with the changes of this set."""

    name: str
    folder: Path
    repo: str
    commit: str
    start: str
    stop: str
    urls: dict[str, str]
    ready: str
    set: str = ""
    prepare: tuple[str, ...] = ()
    test_env: dict[str, str] = field(default_factory=dict)
    timeout: int = 300
    changes: tuple[Change, ...] = ()

    @property
    def set_folder(self) -> Path:
        return self.folder / "sets" / self.set

    def _shared(self) -> bytes:
        """Everything the changes depend on: how the project starts and what the probes share."""
        digest = hashlib.sha256(self.commit.encode())
        for path in sorted(self.folder.rglob("*")):
            inside = path.relative_to(self.folder)
            if path.is_file() and inside.parts[0] != "sets" and "__pycache__" not in inside.parts:
                digest.update(str(inside).encode() + b"\0" + path.read_bytes() + b"\0")
        return digest.digest()

    def fingerprint(self, change: Change) -> str:
        """Becomes another one when the check of the change has to be repeated. Switching a card on and off is not a reason."""
        ignored = (cards.STATUS, cards.CONTROL, cards.TYPE)
        text = {name: value for name, value in change.card.fields.items() if name not in ignored}
        probes = [change.probe] if change.probe else [other.probe for other in self.changes if other.probe]
        digest = hashlib.sha256(self._shared() + json.dumps(text, sort_keys=True).encode())
        for path in (change.patch, *probes):
            digest.update(path.read_bytes())
        return digest.hexdigest()[:16]

    def version(self) -> str:
        """Of what can be measured. Two reports are comparable when it is the same."""
        active = sorted(f"{change.id} {change.control} {self.fingerprint(change)}" for change in self.changes if change.card.enabled)
        return hashlib.sha256("\n".join(active).encode()).hexdigest()[:10]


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


def load_types(root: Path) -> set[str]:
    path = root / "types.yaml"
    if not path.is_file():
        raise FarmError(f"No such file: {path}")
    return set(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def _load_change(folder: Path, card: Card) -> Change:
    patch, probe = folder / card.id / "change.patch", folder / card.id / "probe.py"
    for path in (patch,) if card.harmless else (patch, probe):
        if not path.is_file():
            raise FarmError(f"No such file: {path}")
    return Change(card, patch, None if card.harmless else probe)


def load_project(root: Path, name: str, number: int) -> Project:
    folder = (root / "projects" / name).resolve()
    data = _read(folder / "project.yaml", {"repo", "start", "stop", "urls", "ready"}, {"prepare", "test_env", "timeout"})
    chosen = folder / "sets" / f"{number:03}"
    if not (chosen / "cards.md").is_file():
        there = ", ".join(str(int(path.parent.name)) for path in sorted(folder.glob("sets/*/cards.md")))
        raise FarmError(f"{name} has no set {number}. It has: {there or 'none'}")
    try:
        head, found = cards.read(chosen / "cards.md", load_types(root))
    except cards.CardError as error:
        raise FarmError(str(error)) from error
    return Project(
        name=name,
        folder=folder,
        repo=expand(data["repo"]),
        commit=head[cards.COMMIT].strip("`"),
        start=data["start"],
        stop=data["stop"],
        urls={name: expand(url) for name, url in data["urls"].items()},
        ready=expand(data["ready"]),
        set=chosen.name,
        prepare=tuple(data.get("prepare", ())),
        test_env={name: str(value) for name, value in data.get("test_env", {}).items()},
        timeout=data.get("timeout", 300),
        changes=tuple(_load_change(chosen, card) for card in found),
    )


def new_set(root: Path, name: str, commit: str, order: str) -> Path:
    """An empty set with the next number."""
    folder = root / "projects" / name
    if not (folder / "project.yaml").is_file():
        raise FarmError(f"No such project: {name}")
    number = max((int(path.name) for path in folder.glob("sets/[0-9]*")), default=0) + 1
    target = folder / "sets" / f"{number:03}"
    target.mkdir(parents=True)
    path = target / "cards.md"
    path.write_text(f"# Набор {number}\n\n- **{cards.COMMIT}:** `{commit}`\n- **{cards.ORDER}:** {' '.join(order.split())}\n", encoding="utf-8")
    return path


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
