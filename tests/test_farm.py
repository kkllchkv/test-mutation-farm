"""The whole farm on a tiny application without Docker: the core needs only commands and addresses."""
import json
import socket
import subprocess
import sys

import pytest

from farm import system
from farm.measure import choose, measure, split_ready, verify
from farm.model import FarmError, load_project, load_suite, new_set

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
print("статус", json.load(urllib.request.urlopen(os.environ["BASE_URL"] + "/50"))["status"])
'''

MUTATION = '''
## {id}. {id}

- **Статус:** включена
- **Тип:** граница
- **Правило:** BR-1: на границе статус full
- **Действие:** спросить про 50
- **Исправное приложение:** статус full
- **Сломанное приложение:** {broken}
- **Хороший автотест:** проверяет ровно 50
'''

HARMLESS = '''
## {id}. {id}

- **Статус:** включена
- **Где:** ответ
- **Было:** одно
- **Стало:** другое
- **Почему не ошибка:** правила прежние
- **Какой тест упадёт зря:** никакой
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
        "repo": str(source), "timeout": 10,
        "start": f'"{sys.executable}" app.py {port} > log 2>&1 & echo $! > pid',
        "stop": 'kill "$(cat pid)" 2>/dev/null || true',
        "urls": {"BASE_URL": f"http://127.0.0.1:{port}"}, "ready": f"http://127.0.0.1:{port}/0",
    }))

    (tmp_path / "types.yaml").write_text("граница: {}\n")
    cards = new_set(tmp_path, "tiny", commit, "для проверки")

    def add(id, old, new, broken=None):
        folder = cards.parent / id
        folder.mkdir()
        (source / "app.py").write_text(APP.replace(old, new))
        (folder / "change.patch").write_text(git(source, "diff"))
        git(source, "checkout", "-q", ".")
        with cards.open("a") as text:
            text.write((MUTATION if broken else HARMLESS).format(id=id, broken=broken))
        if broken:
            (folder / "probe.py").write_text(PROBE)

    add("M01", "used >= LIMIT", "used > LIMIT", "статус ok")
    add("M02", "LIMIT = 50", "LIMIT = 49", "статус ok")
    add("M03", "LIMIT = 50", "LIMIT = ", "статус ok")
    add("M04", "used >= LIMIT", "used > LIMIT + 1", "статус empty")
    add("N01", '"fine"', '"good"')
    add("N02", "LIMIT = 50", "LIMIT = 51")
    add("N03", "LIMIT = 50", "LIMIT = 5 * 10")

    suite = tmp_path / "tests"
    suite.mkdir()
    (suite / "test_app.py").write_text(TESTS)
    (suite / "conftest.py").write_text(CONFTEST)
    (tmp_path / "suites").mkdir()
    (tmp_path / "suites" / "tiny-a.yaml").write_text(json.dumps({
        "project": "tiny", "path": "../tests", "run": f'"{sys.executable}" -m pytest -q -p no:cacheprovider --junitxml="$FARM_REPORT"',
    }))
    return tmp_path


def test_verify_finds_cards_that_are_not_true(root):
    project = load_project(root, "tiny", 1)
    lines = []
    assert not verify(project, list(project.changes), lines.append)
    passed = [line[:3] for line in lines if "ok, the card is true" in line]
    assert passed == ["M01", "N01", "N03"]
    # M02 changes nothing that the card speaks of, M04 does something else than the card says.
    assert "real: статус full" in lines[1] and "real: статус ok" in lines[3]
    ready, left_out = split_ready(project)
    assert [change.id for change in ready] == passed and len(left_out) == 4


def test_a_changed_card_is_verified_again_and_a_switched_one_is_not(root):
    project = load_project(root, "tiny", 1)
    verify(project, choose(project.changes, 1, ids=["M01"]), print)
    path = project.set_folder / "cards.md"
    text = path.read_text()

    def ready(changed):
        path.write_text(changed)
        return [change.id for change in split_ready(load_project(root, "tiny", 1))[0]]

    assert ready(text) == ["M01"]
    assert ready(text.replace("спросить про 50", "спросить про 51")) == []
    assert ready(text.replace("**Статус:** включена", "**Статус:** выключена", 1)) == []
    assert ready(text.replace("**Статус:** включена", "**Статус:** включена\n- **Контрольная:** да", 1)) == ["M01"]


def test_measures_a_suite(root):
    project = load_project(root, "tiny", 1)
    suite = load_suite(root / "suites" / "tiny-a.yaml")
    chosen = choose(project.changes, 1, ids=["M01", "M02", "M03", "N01", "N03"])
    target = measure(project, suite, chosen, 1, 3, root / "results", print)
    data = json.loads((target / "report.json").read_text())
    assert {c["id"]: (c["outcome"], c["reason"]) for c in data["changes"]} == {
        "M01": ("caught", "confirmed"), "M02": ("missed", ""), "M03": ("start_failed", ""), "N01": ("false_alarm", ""), "N03": ("quiet", ""),
    }
    assert data["mutations"] == {"caught": 1, "total": 2}
    assert data["baseline"]["unstable"] == ["test_app::test_shaky"]
    assert "**пропущена**" in (target / "report.md").read_text()
    # The suite itself is not touched.
    assert sorted(path.name for path in (root / "tests").iterdir()) == ["conftest.py", "test_app.py"]


def test_sets_are_numbered(root):
    assert new_set(root, "tiny", "abc", "ещё").parent.name == "002"
    assert load_project(root, "tiny", 2).commit == "abc"
    with pytest.raises(FarmError, match="It has: 1, 2"):
        load_project(root, "tiny", 3)


def test_does_not_measure_another_application(root):
    project = load_project(root, "tiny", 1)
    port = int(project.urls["BASE_URL"].rsplit(":", 1)[1])
    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", port))
        other.listen()
        with pytest.raises(FarmError, match="already answers"):
            verify(project, choose(project.changes, 1, ids=["M01"]), print)
