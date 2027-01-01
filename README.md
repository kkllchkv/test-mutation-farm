# Mutation farm

Measures how good autotests are. The farm takes a copy of a project, puts one bug into it, runs the tests
and looks at what they caught. Then it does the same with the next bug.

It is mutation testing of a whole product: a mutation breaks a requirement ("delivery is free from exactly
50 dollars"), not a random line, and the tests work with the running application.

The farm knows nothing about the tests and how they were written. It gets a command and reads a JUnit XML report,
so it can compare suites made by different people, agents or prompts.

```text
farm/      the core, the same for every project
tests/     tests of the core, they need no Docker
```

Projects, their mutations and the list of suites are in another, closed repository. Whoever writes the tests must not
see the mutations.

## How a suite is measured

1. The suite runs on the clean version 3 times. Only the tests that always pass take part in the measurement.
2. For every change: a fresh copy of the project, the patch, a start with an empty database, the tests, a stop.
3. When a test fails, the change is run once more. A failure that does not repeat is not counted.

| Result | Meaning |
|---|---|
| caught | A stable test failed twice |
| missed | All stable tests passed |
| false alarm | A test failed twice on a harmless change, for example another text of an error |
| failed once, not repeated | Not counted |
| did not start, tests broke off | Not counted: the tests said nothing about the change |

**Harmless changes** keep every requirement. Without them a suite that fails at any change would look perfect.

**Control mutations** are in the report as one number, without names. When the tests are improved after a report, this
number shows whether they became better or were fitted to the known mutations.

**What it takes to notice** a mutation is a part of its description:

| Value | The test has to |
|---|---|
| `ordinary` | Do what the requirement says with any usual data |
| `special-value` | Use one certain value: a border, a moment of time, a wrong input |
| `preparation` | Make a special state first or go through several steps |

When more than one fits, the last one is taken.

## Install

Python 3.11 or newer and git. Projects may need more, for example Docker.

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -e '.[dev,probes]'
```

For probes that open a browser:

```bash
.venv/bin/playwright install chromium
```

## Use

`--root` is the folder with `projects/` and `suites/`.

```bash
.venv/bin/farm --root ../mutation-farm list expenses-tracker
```

| Command | What it does |
|---|---|
| `farm list <project>` | Shows the catalog |
| `farm verify <project>` | Checks that every mutation changes the project and no harmless change does |
| `farm check <suite>` | Runs the suite on the clean version only |
| `farm run <suite>` | Measures the suite, writes `results/<suite>-<time>/report.md` and `report.json` |

`farm run` takes `--seed`, `--count`, `--kind`, `--condition`, `--ids` and `--clean-runs`. The same seed gives the same
mutations in the same order.

## Add a project

```text
projects/<project>/
  project.yaml
  probes/                 shared code of the probes, optional
  changes/<id>/
    change.yaml           what it is
    change.patch          git diff against the commit of project.yaml
    probe.py              prints JSON that is different with the mutation, not needed for a harmless change
```

```yaml
# project.yaml
repo: https://github.com/someone/shop
commit: abc1234
prepare: []               # commands before the start, for example to make keys
start: docker compose -p "$FARM_RUN_ID" up -d --build --wait
stop: docker compose -p "$FARM_RUN_ID" down -v --rmi local
urls:                     # given to the tests as variables, all of them have to be free before the start
  BASE_URL: http://localhost:${FARM_PORT:-18080}
ready: http://localhost:${FARM_PORT:-18080}/health
test_env: {}              # other variables for the tests
timeout: 600              # seconds for the preparation and the start
```

Commands run in the copy of the project with `FARM_RUN_ID`, `FARM_SOURCE` (the copy) and `FARM_PROJECT` (this folder).
Always use `-p "$FARM_RUN_ID"`: without it `down -v` can delete the data of the project you work on.

```yaml
# change.yaml of a mutation
title: Exactly 100 items are refused
harmless: false
kind: logic               # any word, the report counts each one apart
condition: special-value
requirements: [BR-CART-04]
control: false
```

A harmless change has only `title` and `harmless: true`.

## Add a suite

```yaml
# suites/<suite>.yaml
project: shop
repo: https://github.com/someone/autotests
commit: def5678           # or "path: ../folder" instead of repo and commit
setup: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
run: .venv/bin/pytest tests/shop --junitxml="$FARM_REPORT"
```

The tests take addresses from the variables of `urls` and write the report to `$FARM_REPORT`.

To let the farm check that the right test failed, name the requirement in the test:

```python
@pytest.mark.req("BR-CART-04")
def test_100_items(): ...
```

and pass it to the report in `conftest.py`:

```python
def pytest_configure(config):
    config.addinivalue_line("markers", "req(*ids): requirements the test checks")


def pytest_collection_modifyitems(items):
    for item in items:
        for mark in item.iter_markers("req"):
            for req in mark.args:
                item.user_properties.append(("req", req))
```

Without ids the farm works too, the report says "not checked".

## Limits

- One measurement at a time on one port. To run several, give each its own `FARM_PORT`.
- A project that fixes its ports and public addresses cannot be measured in parallel.
- A few mutations show gaps, not exact percents: the report gives the 95% interval.

## Tests

```bash
.venv/bin/pytest
```
