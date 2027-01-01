"""The whole farm on a tiny application without Docker: the core needs only commands and addresses."""
import json
import socket
import subprocess
import sys

import pytest

from farm import system
from farm.measure import choose, measure, verify
from farm.model import FarmError, load_project, load_suite

APP = '''import http.server, json, sys

LIMIT = 50


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        used = int(self.path.rsplit("/", 1)[1] or 0)
        body = json.dumps({"status": "full" if used >= LIMIT else "ok", "text": "fine"}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
'''

TESTS = '''import json, os, pathlib, urllib.request, pytest

def get(used):
    return json.load(urllib.request.urlopen(f"{os.environ['BASE_URL']}/{used}"))

@pytest.mark.req("BR-1")
def test_border():
    assert get(50)["status"] == "full"

def test_text():
    assert get(1)["text"] == "fine"

def test_farm_is_not_seen():
    assert not [name for name in os.environ if name.startswith("FARM_") and name != "FARM_REPORT"]

def test_shaky():
    runs = pathlib.Path("runs")
    runs.write_text(runs.read_text() + "x" if runs.exists() else "x")
    assert len(runs.read_text()) != 2
'''

CONFTEST = '''def pytest_configure(config):
    config.addinivalue_line("markers", "req(*ids)")

def pytest_collection_modifyitems(items):
    for item in items:
        for mark in item.iter_markers("req"):
            item.user_properties += [("req", req) for req in mark.args]
'''

PROBE = '''import json, os, urllib.request
print(json.dumps(json.load(urllib.request.urlopen(os.environ["BASE_URL"] + "/50"))["status"]))
'''


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args], cwd=folder, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(system, "CACHE", tmp_path / "cache")
    source = tmp_path / "app"
    source.mkdir()
    (source / "app.py").write_text(APP)
    git(source, "init", "-q")
    git(source, "add", ".")
    git(source, "commit", "-qm", "app")
    commit = git(source, "rev-parse", "HEAD").strip()
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]

    project = tmp_path / "projects" / "tiny"
    project.mkdir(parents=True)
    (project / "project.yaml").write_text(json.dumps({
        "repo": str(source), "commit": commit, "timeout": 10,
        "start": f'"{sys.executable}" app.py {port} > log 2>&1 & echo $! > pid',
        "stop": 'kill "$(cat pid)" 2>/dev/null || true',
        "urls": {"BASE_URL": f"http://127.0.0.1:{port}"}, "ready": f"http://127.0.0.1:{port}/0",
    }))

    def add(id, old, new, **about):
        folder = project / "changes" / id
        folder.mkdir(parents=True)
        (source / "app.py").write_text(APP.replace(old, new))
        (folder / "change.patch").write_text(git(source, "diff"))
        git(source, "checkout", "-q", ".")
        (folder / "change.yaml").write_text(json.dumps({"title": id, "harmless": not about, **about}))
        if about:
            (folder / "probe.py").write_text(PROBE)

    about = {"requirements": ["BR-1"], "kind": "logic", "condition": "special-value"}
    add("M1", "used >= LIMIT", "used > LIMIT", **about)
    add("M2", "LIMIT = 50", "LIMIT = 40", **about)
    add("M3", "LIMIT = 50", "LIMIT = ", **about)
    add("N1", '"fine"', '"good"')
    add("N2", "LIMIT = 50", "LIMIT = 5 * 10")

    suite = tmp_path / "tests"
    suite.mkdir()
    (suite / "test_app.py").write_text(TESTS)
    (suite / "conftest.py").write_text(CONFTEST)
    (tmp_path / "suites").mkdir()
    (tmp_path / "suites" / "tiny-a.yaml").write_text(json.dumps({
        "project": "tiny", "path": "../tests", "run": f'"{sys.executable}" -m pytest -q -p no:cacheprovider --junitxml="$FARM_REPORT"',
    }))
    return tmp_path


def test_measures_a_suite(root):
    project = load_project(root / "projects" / "tiny")
    suite = load_suite(root / "suites" / "tiny-a.yaml")
    target = measure(project, suite, choose(project.changes, 1), 1, 3, root / "results", print)
    data = json.loads((target / "report.json").read_text())
    assert {c["id"]: (c["outcome"], c["reason"]) for c in data["changes"]} == {
        "M1": ("caught", "confirmed"), "M2": ("missed", ""), "M3": ("start_failed", ""), "N1": ("false_alarm", ""), "N2": ("quiet", ""),
    }
    assert data["mutations"] == {"caught": 1, "total": 2}
    assert data["baseline"]["unstable"] == ["test_app::test_shaky"]
    assert "**missed**" in (target / "report.md").read_text()
    # The suite itself is not touched.
    assert sorted(path.name for path in (root / "tests").iterdir()) == ["conftest.py", "test_app.py"]


def test_verify_finds_mutations_that_change_nothing(root):
    project = load_project(root / "projects" / "tiny")
    lines = []
    assert not verify(project, choose(project.changes, 1, ids=["M1", "M2", "N1"]), lines.append)
    assert [line.split("  ")[1].split(",")[0].split(":")[0] for line in lines[1:]] == ["ok", "FAILED", "ok"]
    assert verify(project, choose(project.changes, 1, ids=["M1"]), lines.append)


def test_does_not_measure_another_application(root):
    project = load_project(root / "projects" / "tiny")
    port = int(project.urls["BASE_URL"].rsplit(":", 1)[1])
    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", port))
        other.listen()
        with pytest.raises(FarmError, match="already answers"):
            verify(project, choose(project.changes, 1, ids=["M1"]), print)
