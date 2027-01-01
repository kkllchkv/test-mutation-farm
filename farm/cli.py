"""farm new | list | verify | check | run"""
import argparse
import sys
from pathlib import Path

from .measure import choose, measure, read_proofs, split_ready, verify
from .model import FarmError, load_project, load_suite, new_set


def say(text: str) -> None:
    print(text, flush=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="farm", description="Changes a copy of a project, runs its autotests and measures what they catch")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="folder with types.yaml, projects/ and suites/")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, subject: str, help: str, of_set: bool = True) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help)
        sub.add_argument(subject)
        if of_set:
            sub.add_argument("--set", type=int, required=True, help="number of the set of changes")
        return sub

    new = command("new", "project", "make an empty set with the next number", of_set=False)
    new.add_argument("--commit", required=True, help="version of the project the set is for")
    new.add_argument("--order", required=True, help="what the set was asked to be, in words")

    command("list", "project", "show the cards of a set")
    check = command("verify", "project", "check that every card is true")
    check.add_argument("--ids", nargs="+", default=[])

    clean = command("check", "suite", "run a suite on the clean version only")
    clean.add_argument("--clean-runs", type=int, default=3)

    run = command("run", "suite", "measure a suite")
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--count", type=int, help="how many mutations, all by default")
    run.add_argument("--type", nargs="+", default=[], help="only mutations of these types")
    run.add_argument("--ids", nargs="+", default=[], help="exactly these changes")
    run.add_argument("--clean-runs", type=int, default=3)
    return parser


def _work(args: argparse.Namespace) -> int:
    if args.command == "new":
        say(str(new_set(args.root, args.project, args.commit, args.order)))
        return 0
    if args.command in ("list", "verify"):
        project = load_project(args.root, args.project, args.set)
        if args.command == "verify":
            return 0 if verify(project, choose(project.changes, 0, ids=args.ids), say) else 1
        proofs = read_proofs(project)
        for change in project.changes:
            marks = [change.type or "harmless", "on" if change.card.enabled else "off", "verified" if proofs.get(change.id) == project.fingerprint(change) else "NOT VERIFIED"]
            say(f"{change.id}  {change.card.title} ({', '.join(marks + ['control'] * change.control)})")
        return 0

    suite = load_suite(args.root / "suites" / f"{args.suite}.yaml")
    project = load_project(args.root, suite.project, args.set)
    if args.clean_runs < 1:
        raise FarmError("--clean-runs is at least 1")
    if args.command == "check":
        changes, seed = [], 0
    else:
        ready, left_out = split_ready(project)
        for reason in left_out:
            say(f"Left out: {reason}")
        changes, seed = choose(ready, args.seed, args.count, args.type, args.ids), args.seed
        if not changes:
            raise FarmError("Nothing in the set can be measured")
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
