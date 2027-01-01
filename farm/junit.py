"""Reading JUnit XML. Requirement ids come from <property name="req" value="...">."""
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Result:
    # "passed", "failed" or "skipped".
    status: str
    requirements: frozenset[str] = frozenset()


_WORST = {"skipped": 0, "passed": 1, "failed": 2}


def read(path: Path) -> dict[str, Result] | None:
    """Results by the name of a test. None when there is no usable report."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    results: dict[str, Result] = {}
    for case in root.iter("testcase"):
        name = f"{case.get('classname', '')}::{case.get('name', '')}"
        if case.find("failure") is not None or case.find("error") is not None:
            status = "failed"
        else:
            status = "skipped" if case.find("skipped") is not None else "passed"
        requirements = frozenset(p.get("value", "") for p in case.iter("property") if p.get("name") == "req")
        # A failed teardown is a second testcase with the same name.
        if (known := results.get(name)):
            status = max(known.status, status, key=_WORST.__getitem__)
            requirements |= known.requirements
        results[name] = Result(status, requirements)
    return results or None
