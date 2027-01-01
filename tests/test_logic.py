import pytest

from farm import junit
from farm.junit import Result
from farm.measure import choose
from farm.cards import Card
from farm.model import Change, FarmError, expand
from farm.report import interval, summarize, to_markdown
from farm.verdict import Verdict, baseline, failures, is_complete, judge


def change(id="M1", type="logic", rule="BR-1: text", control="нет"):
    fields = {} if id.startswith("N") else {"Тип": type, "Правило": rule, "Контрольная": control, "Хороший автотест": f"good {id}"}
    return Change(Card(id, id, fields), patch=None)


def report(**statuses):
    return {name: Result(status, frozenset({"BR-1"}) if name == "budget" else frozenset()) for name, status in statuses.items()}


def test_baseline_keeps_only_tests_that_always_pass():
    base = baseline([report(a="passed", b="passed", c="failed", d="skipped"), report(a="passed", b="failed", c="failed", d="skipped")])
    assert (base.stable, base.unstable, base.broken) == ({"a"}, {"b"}, {"c"})


def test_a_test_missing_from_one_run_is_unstable():
    assert baseline([report(a="passed", b="passed"), report(a="passed")]).unstable == {"b"}


BASE = baseline([report(a="passed", budget="passed", shaky="passed"), report(a="passed", budget="passed", shaky="failed")])


@pytest.mark.parametrize(
    "first, second, outcome, reason",
    [
        (report(a="passed", budget="passed", shaky="failed"), None, "missed", ""),
        (report(a="passed", budget="failed"), report(a="passed", budget="failed"), "caught", "confirmed"),
        (report(a="failed", budget="passed"), report(a="failed", budget="passed"), "caught", "unknown"),
        (report(a="failed", budget="passed"), report(a="passed", budget="passed"), "unconfirmed", ""),
        (report(a="failed", budget="passed"), report(a="passed", budget="failed"), "unconfirmed", ""),
    ],
)
def test_verdict_of_a_mutation(first, second, outcome, reason):
    verdict = judge(change(), BASE, first, second)
    assert (verdict.outcome, verdict.reason) == (outcome, reason)


def test_a_test_of_another_requirement_is_named_so():
    failed = report(a="passed", budget="failed")
    assert judge(change(rule="BR-2: text"), BASE, failed, failed).reason == "other"


def test_verdict_of_a_harmless_change():
    failed = report(a="failed", budget="passed")
    assert judge(change("N1"), BASE, failed, failed).outcome == "false_alarm"
    assert judge(change("N1"), BASE, report(a="passed", budget="passed"), None).outcome == "quiet"


def test_a_run_without_a_stable_test_is_not_complete():
    assert not is_complete(BASE, report(a="passed"))
    assert not is_complete(BASE, None)
    assert is_complete(BASE, report(a="passed", budget="failed"))
    assert failures(BASE, report(a="passed", budget="failed")) == {"budget"}


def test_junit(tmp_path):
    path = tmp_path / "r.xml"
    path.write_text(
        """<testsuites><testsuite>
        <testcase classname="t" name="ok"><properties><property name="req" value="BR-1"/></properties></testcase>
        <testcase classname="t" name="bad"><failure/></testcase>
        <testcase classname="t" name="off"><skipped/></testcase>
        <testcase classname="t" name="teardown"/><testcase classname="t" name="teardown"><error/></testcase>
        </testsuite></testsuites>"""
    )
    results = junit.read(path)
    assert {name: r.status for name, r in results.items()} == {"t::ok": "passed", "t::bad": "failed", "t::off": "skipped", "t::teardown": "failed"}
    assert results["t::ok"].requirements == {"BR-1"}


@pytest.mark.parametrize("text", ["", "<testsuites><testsuite", "<testsuites/>"])
def test_a_broken_report_is_no_report(tmp_path, text):
    (tmp_path / "r.xml").write_text(text)
    assert junit.read(tmp_path / "r.xml") is None
    assert junit.read(tmp_path / "missing.xml") is None


CATALOG = (*(change(f"M{i}") for i in range(8)), change("K1", type="ui"), change("N1"))


def test_choice_repeats_with_the_seed_and_keeps_harmless_changes():
    picked = [c.id for c in choose(CATALOG, 7, 3)]
    assert picked == [c.id for c in choose(CATALOG, 7, 3)]
    assert len(picked) == 4 and picked[-1] == "N1"
    assert any(picked != [c.id for c in choose(CATALOG, seed, 3)] for seed in range(5))


def test_choice_by_type_and_id():
    assert [c.id for c in choose(CATALOG, 1, types=["ui"])] == ["K1", "N1"]
    with pytest.raises(FarmError, match="other"):
        choose(CATALOG, 1, types=["other"])
    assert [c.id for c in choose(CATALOG, 1, ids=["M2"])] == ["M2"]
    with pytest.raises(FarmError, match="M99"):
        choose(CATALOG, 1, ids=["M99"])


def test_interval():
    assert interval(12, 15) == (55, 93)
    assert interval(0, 5)[0] == 0 and interval(5, 5)[1] == 100


HEAD = {"suite": "s", "project": "p", "seed": 1, "project_commit": "c", "suite_commit": "", "set": 1, "set_version": "x"}
TESTS = {"stable": ["a"], "unstable": [], "broken": [], "requirements": []}


def test_report_counts_only_what_has_a_result_and_hides_control_mutations():
    data = summarize(HEAD, TESTS, [
        (change("M1"), Verdict("caught", ("a",), "confirmed")),
        (change("M2", rule="BR-2: text"), Verdict("missed")),
        (change("M3"), Verdict("start_failed")),
        (change("SECRET", rule="BR-9: text", type="hidden", control="да"), Verdict("missed")),
        (change("N1"), Verdict("false_alarm", ("a",))),
    ])
    assert data["mutations"] == {"caught": 1, "total": 3}
    assert data["control"] == {"caught": 0, "total": 1}
    assert data["by_type"] == {"logic": {"caught": 1, "total": 2}}
    assert data["unprotected"] == ["BR-2"]
    assert data["harmless"] == {"false_alarms": 1, "total": 1}
    text = to_markdown(data)
    for hidden in ("SECRET", "BR-9", "hidden"):
        assert hidden not in text and hidden not in str(data)
    # The advice is only about what was missed.
    assert "good M2" in text and "good M1" not in text


def test_expand(monkeypatch):
    monkeypatch.setenv("FARM_PORT", "9")
    assert expand("x:${FARM_PORT:-8}") == "x:9"
    monkeypatch.delenv("FARM_PORT")
    assert expand("x:${FARM_PORT:-8}") == "x:8"
    with pytest.raises(FarmError, match="FARM_PORT"):
        expand("${FARM_PORT}")
