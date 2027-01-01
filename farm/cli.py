"""farm list | verify | check | run"""
import argparse
import sys
from pathlib import Path

from .measure import choose, measure, verify
from .model import CONDITIONS, FarmError, load_project, load_suite


def say(text: str) -> None:
    print(text, flush=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="farm", description="Changes a copy of a project, runs its autotests and measures what they catch")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="folder with projects/ and suites/")
    commands = parser.add_subparsers(dest="command", required=True)

    show = commands.add_parser("list", help="show the catalog of a project")
    show.add_argument("project")

    check = commands.add_parser("verify", help="check that every mutation changes the project and every harmless change does not")
    check.add_argument("project")
    check.add_argument("--ids", nargs="+", default=[])

    clean = commands.add_parser("check", help="run a suite on the clean version only")
    clean.add_argument("suite")
    clean.add_argument("--clean-runs", type=int, default=3)

    run = commands.add_parser("run", help="measure a suite")
    run.add_argument("suite")
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--count", type=int, help="how many mutations, all by default")
    run.add_argument("--kind", nargs="+", default=[])
    run.add_argument("--condition", nargs="+", default=[], choices=CONDITIONS)
    run.add_argument("--ids", nargs="+", default=[], help="exactly these changes")
    run.add_argument("--clean-runs", type=int, default=3)
    return parser


def _work(args: argparse.Namespace) -> int:
    projects, suites = args.root / "projects", args.root / "suites"
    if args.command in ("list", "verify"):
        project = load_project(projects / args.project)
        if args.command == "list":
            for change in project.changes:
                about = "harmless" if change.harmless else f"{change.kind}, {change.condition}, {' '.join(change.requirements)}"
                say(f"{change.id}  {change.title} ({about}{', control' if change.control else ''})")
            return 0
        return 0 if verify(project, choose(project.changes, 0, ids=args.ids), say) else 1

    suite = load_suite(suites / f"{args.suite}.yaml")
    project = load_project(projects / suite.project)
    if args.clean_runs < 1:
        raise FarmError("--clean-runs is at least 1")
    if args.command == "check":
        changes, seed = [], 0
    else:
        changes, seed = choose(project.changes, args.seed, args.count, args.kind, args.condition, args.ids), args.seed
        if not changes:
            raise FarmError("Nothing in the catalog fits")
    target = measure(project, suite, changes, seed, args.clean_runs, args.root / "results", say)
    say(f"Logs: {target / 'logs'}" if args.command == "check" else f"Report: {target / 'report.md'}")
    return 0


def main() -> None:
    args = _parser().parse_args()
    try:
        sys.exit(_work(args))
    except FarmError as error:
        sys.exit(f"farm: {error}")
    except KeyboardInterrupt:
        sys.exit(130)
