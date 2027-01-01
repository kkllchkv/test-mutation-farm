"""Cards: what a change does, in words. A person manages the mutations here and does not read the code.

The labels are Russian, because the cards are. A card is "## M01. Title" and lines "- **Label:** text".
An id starts with M for a mutation and with N for a harmless change.
"""
import re
from dataclasses import dataclass
from pathlib import Path

STATUS, CONTROL, TYPE, RULE = "Статус", "Контрольная", "Тип", "Правило"
CLEAN, BROKEN, GOOD_TEST = "Исправное приложение", "Сломанное приложение", "Хороший автотест"
COMMIT, ORDER = "Версия проекта", "Заказ"

MUTATION = (STATUS, TYPE, RULE, "Действие", CLEAN, BROKEN, GOOD_TEST)
HARMLESS = (STATUS, "Где", "Было", "Стало", "Почему не ошибка", "Какой тест упадёт зря")
OPTIONAL = {"M": (CONTROL,), "N": ("Надёжный тест",)}

_WORDS = {STATUS: {"включена": True, "выключена": False}, CONTROL: {"да": True, "нет": False}}
_HEADING = re.compile(r"## ([MN]\d{2,})\. (.+)")
_FIELD = re.compile(r"- \*\*(.+?):\*\* ?(.*)")
_REQUIREMENT = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+")


class CardError(Exception):
    """A card cannot be read. The message names the line."""


@dataclass(frozen=True)
class Card:
    id: str
    title: str
    fields: dict[str, str]

    @property
    def harmless(self) -> bool:
        return self.id.startswith("N")

    @property
    def enabled(self) -> bool:
        return _WORDS[STATUS][self.fields[STATUS].lower()]

    @property
    def control(self) -> bool:
        return _WORDS[CONTROL][self.fields.get(CONTROL, "нет").lower()]

    @property
    def requirements(self) -> tuple[str, ...]:
        """The ids before the colon of "BR-1, TR-2: what the rule says"."""
        ids = self.fields.get(RULE, "").partition(":")[0].split(",")
        return tuple(id.strip() for id in ids if id.strip())


def same_text(one: str, other: str) -> bool:
    """Spaces and the last period do not matter."""
    return " ".join(one.split()).rstrip(".") == " ".join(other.split()).rstrip(".")


def _check(card: Card, types: set[str], place: str) -> None:
    required = HARMLESS if card.harmless else MUTATION
    known = {*required, *OPTIONAL[card.id[0]]}
    if missing := [name for name in required if not card.fields.get(name)]:
        raise CardError(f"{place}: нет строк: {', '.join(missing)}")
    if unknown := card.fields.keys() - known:
        raise CardError(f"{place}: неизвестные строки: {', '.join(sorted(unknown))}")
    for name, words in _WORDS.items():
        if name in card.fields and card.fields[name].lower() not in words:
            raise CardError(f"{place}: {name} может быть: {', '.join(words)}")
    if card.harmless:
        return
    if card.fields[TYPE] not in types:
        raise CardError(f"{place}: нет типа «{card.fields[TYPE]}» в types.yaml. Есть: {', '.join(sorted(types))}")
    if ":" not in card.fields[RULE] or not all(_REQUIREMENT.fullmatch(id) for id in card.requirements) or not card.requirements:
        raise CardError(f"{place}: {RULE} начинается с номеров и двоеточия, например «BR-1, TR-2: что требуется»")
    if same_text(card.fields[CLEAN], card.fields[BROKEN]):
        raise CardError(f"{place}: исправное и сломанное приложение ведут себя одинаково")


def read(path: Path, types: set[str]) -> tuple[dict[str, str], list[Card]]:
    """The fields of the set itself and its cards."""
    head: dict[str, str] = {}
    cards: list[Card] = []
    fields, label = head, None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        place = f"{path}, строка {number}"
        if heading := _HEADING.fullmatch(line.strip()):
            fields, label = {}, None
            if any(card.id == heading[1] for card in cards):
                raise CardError(f"{place}: {heading[1]} уже есть")
            cards.append(Card(heading[1], heading[2], fields))
        elif field := _FIELD.fullmatch(line.strip()):
            label = field[1]
            if label in fields:
                raise CardError(f"{place}: «{label}» уже есть в этой карточке")
            fields[label] = field[2].strip()
        elif line.startswith("## "):
            raise CardError(f"{place}: заголовок карточки выглядит так: «## M01. Название»")
        elif line.startswith("  ") and label and line.strip():
            fields[label] += " " + line.strip()
        else:
            label = None
            # Notes between the cards are fine, a lost line of a card is not.
            if cards and line.startswith("- "):
                raise CardError(f"{place}: строка карточки выглядит так: «- **Статус:** включена»")
    for card in cards:
        _check(card, types, f"{path}, {card.id}")
    if not head.get(COMMIT):
        raise CardError(f"{path}: нет строки «{COMMIT}»")
    return head, cards
