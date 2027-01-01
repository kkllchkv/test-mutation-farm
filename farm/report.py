"""Numbers and the text of a report."""
from math import sqrt

from .model import CONDITIONS, Change
from .verdict import Verdict


def interval(caught: int, total: int) -> tuple[int, int]:
    """Where the real share lies with 95% probability, in percent (Wilson)."""
    z = 1.96
    share = caught / total
    middle = share + z * z / (2 * total)
    spread = z * sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return round(100 * max((middle - spread) / scale, 0)), round(100 * min((middle + spread) / scale, 1))


def _share(results: list[tuple[Change, Verdict]]) -> dict:
    counted = [verdict.outcome for _, verdict in results if verdict.outcome in ("caught", "missed")]
    return {"caught": counted.count("caught"), "total": len(counted)}


def summarize(head: dict, base: dict, results: list[tuple[Change, Verdict]]) -> dict:
    mutations = [pair for pair in results if not pair[0].harmless]
    harmless = [pair for pair in results if pair[0].harmless]
    opened = [pair for pair in mutations if not pair[0].control]
    return {
        **head,
        "baseline": base,
        "mutations": _share(mutations),
        "open": _share(opened),
        "control": _share([pair for pair in mutations if pair[0].control]),
        # Without the control ones: a small group would name them.
        "by_kind": {kind: _share([p for p in opened if p[0].kind == kind]) for kind in sorted({c.kind for c, _ in opened})},
        "by_condition": {name: _share([p for p in opened if p[0].condition == name]) for name in CONDITIONS if any(c.condition == name for c, _ in opened)},
        "harmless": {
            "false_alarms": sum(v.outcome == "false_alarm" for _, v in harmless),
            "total": sum(v.outcome in ("false_alarm", "quiet") for _, v in harmless),
        },
        # Neither caught nor missed. For the control ones only the number.
        "not_counted": {"control": sum(c.control and v.outcome not in ("caught", "missed") for c, v in mutations)},
        "unprotected": sorted({req for c, v in opened if v.outcome == "missed" for req in c.requirements}),
        "changes": [
            {
                "id": change.id, "title": change.title, "harmless": change.harmless, "kind": change.kind, "condition": change.condition,
                "requirements": list(change.requirements), "outcome": verdict.outcome, "reason": verdict.reason,
                "failed": list(verdict.failed), "details": verdict.details,
            }
            for change, verdict in results
            if not change.control
        ],
    }


_OUTCOMES = {
    "caught": "caught", "missed": "**missed**", "quiet": "quiet", "false_alarm": "**false alarm**",
    "unconfirmed": "failed once, not repeated", "start_failed": "did not start", "tests_failed": "tests broke off",
}
_REASONS = {"": "", "confirmed": "a test of this requirement", "other": "only tests of other requirements", "unknown": "not checked, no ids in the tests"}


def _ratio(share: dict) -> str:
    return f"{share['caught']} of {share['total']}"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def to_markdown(data: dict) -> str:
    base, harmless = data["baseline"], data["harmless"]
    lines = [f"# {data['suite']} on {data['project']}", ""]
    if data["mutations"]["total"]:
        low, high = interval(**data["mutations"])
        lines += [f"Caught **{_ratio(data['mutations'])}** mutations. With 95% probability the real share is between {low}% and {high}%.", ""]
    lines += [f"- False alarms: {harmless['false_alarms']} of {harmless['total']} harmless changes."]
    lines += [f"- Stable tests: {len(base['stable'])}. Unstable: {len(base['unstable'])}. Failing on the clean version: {len(base['broken'])}."]
    if data["control"]["total"]:
        lines += [f"- Control mutations, not listed below: {_ratio(data['control'])}."]
    if data["not_counted"]["control"]:
        lines += [f"- Control mutations without a result: {data['not_counted']['control']}."]
    for title, key in (("What it takes to notice", "by_condition"), ("Kind", "by_kind")):
        if data[key]:
            lines += ["", f"| {title} | Caught |", "| --- | --- |"]
            lines += [f"| {name} | {_ratio(share)} |" for name, share in data[key].items()]
    if mutations := [item for item in data["changes"] if not item["harmless"]]:
        lines += ["", "## Mutations", "", "| Id | What breaks | Requirements | Result | Why it was caught |", "| --- | --- | --- | --- | --- |"]
        lines += [f"| {m['id']} | {_cell(m['title'])} | {', '.join(m['requirements'])} | {_OUTCOMES[m['outcome']]} | {_REASONS[m['reason']]} |" for m in mutations]
    if quiet := [item for item in data["changes"] if item["harmless"]]:
        lines += ["", "## Harmless changes", "", "| Id | What changes | Result | Failed tests |", "| --- | --- | --- | --- |"]
        lines += [f"| {h['id']} | {_cell(h['title'])} | {_OUTCOMES[h['outcome']]} | {_cell(', '.join(h['failed']))} |" for h in quiet]
    for title, names in (("Unstable tests", base["unstable"]), ("Tests that fail on the clean version", base["broken"])):
        if names:
            lines += ["", f"## {title}", "", *(f"- `{name}`" for name in names)]
    lines += ["", f"Seed {data['seed']}, project {data['project_commit']}, tests {data['suite_commit'] or 'from a local folder'}, catalog {data['catalog']}.", ""]
    return "\n".join(lines)
