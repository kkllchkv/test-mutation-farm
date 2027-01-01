"""Commands, copies of repositories and a running copy of a project."""
import hashlib
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from .model import Change, FarmError, Project

CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "mutation-farm"


class StartFailed(Exception):
    """This version of the project does not build or does not start."""


def shell(command: str, cwd: Path, env: dict[str, str], timeout: float) -> tuple[int | None, str]:
    """Returns the exit code, None after a timeout, and the output. Nothing of the command stays running after a timeout."""
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(command, shell=True, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout)
        except BaseException as error:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            if not isinstance(error, subprocess.TimeoutExpired):
                raise
            code = None
        output.seek(0)
        return code, output.read().decode(errors="replace")


def _git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True)


def checkout(repo: str, commit: str, target: Path) -> None:
    """Puts the files of a commit into an empty folder, without .git: the history tells what was fixed."""
    mirror = CACHE / hashlib.sha256(repo.encode()).hexdigest()[:16]
    if not mirror.exists():
        mirror.parent.mkdir(parents=True, exist_ok=True)
        # Cloned aside first, so that an interrupted clone is not taken for a complete one.
        with tempfile.TemporaryDirectory(dir=mirror.parent) as aside:
            cloned = _git("clone", "--quiet", "--mirror", repo, f"{aside}/mirror")
            if cloned.returncode:
                raise FarmError(f"Cannot clone {repo}: {cloned.stderr.decode().strip()}")
            try:
                os.rename(f"{aside}/mirror", mirror)
            except OSError:
                if not mirror.exists():
                    raise
    if _git("cat-file", "-e", f"{commit}^{{commit}}", cwd=mirror).returncode:
        _git("fetch", "--quiet", "origin", cwd=mirror)
    archive = _git("archive", commit, cwd=mirror)
    if archive.returncode:
        raise FarmError(f"No commit {commit} in {repo}")
    subprocess.run(["tar", "x", "-C", str(target)], input=archive.stdout, check=True)


def _answers(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            return response.status < 400
    except (OSError, urllib.error.URLError):
        return False


def _is_taken(url: str) -> bool:
    parts = urlsplit(url)
    try:
        socket.create_connection((parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)), timeout=2).close()
        return True
    except OSError:
        return False


class Running:
    """A fresh copy of the project with one change or without any, started on entering and removed on leaving."""

    def __init__(self, project: Project, change: Change | None = None):
        self.project = project
        self.change = change
        # Says nothing about the change: the tests could see it in the names of containers.
        self.id = f"farm-{uuid.uuid4().hex[:10]}"

    def __enter__(self) -> "Running":
        self.folder = Path(tempfile.mkdtemp(prefix="farm-"))
        source = self.folder / "source"
        source.mkdir()
        self.env = {**os.environ, "FARM_RUN_ID": self.id, "FARM_SOURCE": str(source), "FARM_PROJECT": str(self.project.folder)}
        started = False
        try:
            checkout(self.project.repo, self.project.commit, source)
            if self.change:
                self._apply(source)
            # Otherwise the tests would check some other application.
            if taken := [url for url in self.project.urls.values() if _is_taken(url)]:
                raise FarmError(f"Something already answers at {', '.join(taken)}. Stop it or choose another port")
            started = True
            deadline = time.monotonic() + self.project.timeout
            for command in (*self.project.prepare, self.project.start):
                code, output = shell(command, source, self.env, max(deadline - time.monotonic(), 1))
                if code != 0:
                    raise StartFailed(f"{command}\n{'timeout' if code is None else f'exit code {code}'}\n{output[-3000:]}")
            while not _answers(self.project.ready):
                if time.monotonic() > deadline:
                    raise StartFailed(f"{self.project.ready} does not answer")
                time.sleep(0.3)
        except BaseException:
            self._leave(stop=started)
            raise
        return self

    def __exit__(self, *_) -> None:
        self._leave(stop=True)

    def _apply(self, source: Path) -> None:
        env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(self.folder)}
        applied = subprocess.run(["git", "apply", str(self.change.patch)], cwd=source, env=env, capture_output=True, text=True)
        if applied.returncode:
            raise FarmError(f"{self.change.id} does not fit the commit {self.project.commit}: {applied.stderr.strip()}")

    def _leave(self, stop: bool) -> None:
        try:
            if stop:
                code, output = shell(self.project.stop, self.folder / "source", self.env, 120)
                if code != 0:
                    raise FarmError(f"Cannot stop the project: {output[-1000:]}")
                deadline = time.monotonic() + 15
                while any(_is_taken(url) for url in self.project.urls.values()):
                    if time.monotonic() > deadline:
                        raise FarmError("The project still answers after the stop command")
                    time.sleep(0.2)
        finally:
            shutil.rmtree(self.folder, ignore_errors=True)

    def visible_env(self) -> dict[str, str]:
        """The environment for tests and probes: addresses, but nothing about the farm."""
        clean = {name: value for name, value in os.environ.items() if not name.startswith("FARM_")}
        return {**clean, **self.project.urls, **self.project.test_env}
