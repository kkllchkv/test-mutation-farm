"""Numbers and the text of a report. The text is Russian, like the cards it quotes."""
from math import sqrt

from . import cards
from .model import Change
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
        "by_type": {type: _share([p for p in opened if p[0].type == type]) for type in sorted({c.type for c, _ in opened})},
        "harmless": {
            "false_alarms": sum(v.outcome == "false_alarm" for _, v in harmless),
            "total": sum(v.outcome in ("false_alarm", "quiet") for _, v in harmless),
        },
        # Neither caught nor missed. For the control ones only the number.
        "not_counted": {"control": sum(c.control and v.outcome not in ("caught", "missed") for c, v in mutations)},
        "unprotected": sorted({req for c, v in opened if v.outcome == "missed" for req in c.card.requirements}),
        "changes": [
            {
                "id": change.id, "title": change.card.title, "harmless": change.harmless, "type": change.type,
                "requirements": list(change.card.requirements), "card": change.card.fields, "outcome": verdict.outcome,
                "reason": verdict.reason, "failed": list(verdict.failed), "details": verdict.details,
            }
            for change, verdict in results
            if not change.control
        ],
    }


_OUTCOMES = {
    "caught": "поймана", "missed": "**пропущена**", "quiet": "тесты прошли", "false_alarm": "**ложная тревога**",
    "unconfirmed": "тест упал один раз, не повторилось", "start_failed": "приложение не запустилось", "tests_failed": "тесты прервались",
}
_REASONS = {"": "", "confirmed": "тестом этого правила", "other": "только тестами других правил", "unknown": "не проверено: у тестов нет номеров правил"}


def _ratio(share: dict) -> str:
    return f"{share['caught']} из {share['total']}"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def to_markdown(data: dict) -> str:
    base, harmless = data["baseline"], data["harmless"]
    mutations = [item for item in data["changes"] if not item["harmless"]]
    lines = [f"# {data['suite']}: {data['project']}, набор {data['set']}", ""]
    if data["mutations"]["total"]:
        low, high = interval(**data["mutations"])
        lines += [f"Поймано **{_ratio(data['mutations'])}** мутаций. С вероятностью 95% настоящая доля между {low}% и {high}%.", ""]
    if harmless["total"]:
        lines += [f"- Ложные тревоги: {harmless['false_alarms']} из {harmless['total']} безвредных изменений."]
    lines += [f"- Стабильные тесты: {len(base['stable'])}. Нестабильные: {len(base['unstable'])}. Падают на исправном приложении: {len(base['broken'])}."]
    if data["control"]["total"]:
        lines += [f"- Контрольные мутации, ниже их нет: {_ratio(data['control'])}."]
    if data["not_counted"]["control"]:
        lines += [f"- Контрольные мутации без результата: {data['not_counted']['control']}."]
    if data["by_type"]:
        lines += ["", "| Тип мутации | Поймано |", "| --- | --- |"]
        lines += [f"| {_cell(name)} | {_ratio(share)} |" for name, share in data["by_type"].items()]
    if mutations:
        lines += ["", "## Мутации", "", "| № | Что ломается | Тип | Правило | Результат | Чем поймана |", "| --- | --- | --- | --- | --- | --- |"]
        lines += [
            f"| {m['id']} | {_cell(m['title'])} | {_cell(m['type'])} | {', '.join(m['requirements'])} | {_OUTCOMES[m['outcome']]} | {_REASONS[m['reason']]} |"
            for m in mutations
        ]
    if missed := [item for item in mutations if item["outcome"] == "missed"]:
        lines += ["", "## Каких проверок не хватает", ""]
        lines += [f"- **{m['id']}**, {', '.join(m['requirements'])}, {_cell(m['title'])}. {cards.GOOD_TEST} {m['card'][cards.GOOD_TEST]}" for m in missed]
    if quiet := [item for item in data["changes"] if item["harmless"]]:
        lines += ["", "## Безвредные изменения", "", "| № | Что меняется | Результат | Упавшие тесты |", "| --- | --- | --- | --- |"]
        lines += [f"| {h['id']} | {_cell(h['title'])} | {_OUTCOMES[h['outcome']]} | {_cell(', '.join(h['failed']))} |" for h in quiet]
    for title, names in (("Нестабильные тесты", base["unstable"]), ("Тесты, которые падают на исправном приложении", base["broken"])):
        if names:
            lines += ["", f"## {title}", "", *(f"- `{name}`" for name in names)]
    tests = data["suite_commit"] or "из локальной папки"
    lines += ["", f"Seed {data['seed']}, версия проекта {data['project_commit']}, тесты {tests}, версия набора {data['set_version']}.", ""]
    return "\n".join(lines)
