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

## Cards

A person manages the mutations by reading cards, not code. The cards of one set are in one Markdown file, in Russian:

```markdown
# Набор 1

- **Версия проекта:** `abc1234`
- **Заказ:** пять мутаций на границы и права доступа

## M01. Бесплатная доставка на границе

- **Статус:** включена
- **Тип:** граничные значения
- **Правило:** BR-CART-04: от 50 долларов доставка бесплатная
- **Действие:** собрать корзину ровно на 50 долларов
- **Исправное приложение:** доставка `0`
- **Сломанное приложение:** доставка `5`
- **Хороший автотест:** проверяет сумму ровно на границе
```

`farm verify` starts the project with and without the mutation and compares what it does with the lines "Исправное
приложение" and "Сломанное приложение". A card that is not true does not get into a measurement. When the card, the
patch, the probe or the way the project starts has changed, the card has to be verified again.

What the farm cannot check: that "Действие" and "Правило" describe the same thing as the probe does. Someone has to
read that.

- `Статус: выключена` takes a mutation out of the measurements.
- `Контрольная: да` makes it a control one.
- `Тип` is a name from `types.yaml`. The farm gives it no meaning, it only counts the results of each type apart. To add
  a type, add its name there.
- A harmless change has an id with `N` and other lines: `Статус`, `Где`, `Было`, `Стало`, `Почему не ошибка`, `Какой тест
  упадёт зря`, and `Надёжный тест`, which is optional.

**Sets** are numbered. To compare two versions of the tests, measure both on the same set. To look for new gaps, make a
new one: a person or an agent writes it, the farm only checks it.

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

`--root` is the folder with `types.yaml`, `projects/` and `suites/`.

```bash
.venv/bin/farm --root ../mutation-farm list expenses-tracker --set 1
```

| Command | What it does |
|---|---|
| `farm new <project> --commit … --order …` | Makes an empty set with the next number |
| `farm list <project> --set N` | Shows the cards and which of them are verified |
| `farm verify <project> --set N` | Checks that every card is true and no harmless change changes anything |
| `farm check <suite> --set N` | Runs the suite on the clean version only |
| `farm run <suite> --set N` | Measures the suite, writes `results/<suite>-<time>/report.md` and `report.json` |

`farm run` takes `--seed`, `--count`, `--type`, `--ids` and `--clean-runs`. The same seed gives the same mutations in the
same order.

## Add a project

```text
types.yaml                the types of mutations, one list for all projects
projects/<project>/
  project.yaml
  probes/                 shared code of the probes, optional
  sets/001/
    cards.md              all cards of the set and the commit of the project
    verified.json         written by farm verify
    M01/change.patch      git diff against this commit
    M01/probe.py          does what the card says and prints one line, not needed for a harmless change
```

```yaml
# project.yaml
repo: https://github.com/someone/shop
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
