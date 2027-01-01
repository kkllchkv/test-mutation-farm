import pytest

from farm.cards import CardError, read

CARD = """# Набор 1

- **Версия проекта:** `abc`
- **Заказ:** одна
  граничная

## M01. Бесплатная доставка на границе

- **Статус:** включена
- **Тип:** граница
- **Правило:** BR-CART-04, TR-7: от 50 долларов доставка бесплатная
- **Действие:** собрать корзину
  ровно на 50 долларов
- **Исправное приложение:** доставка `0`
- **Сломанное приложение:** доставка `5`
- **Хороший автотест:** проверяет ровно 50 долларов
"""


@pytest.fixture
def parse(tmp_path):
    def parse(text):
        (tmp_path / "cards.md").write_text(text)
        return read(tmp_path / "cards.md", {"граница", "состояния"})

    return parse


def test_reads_a_card(parse):
    head, [card] = parse(CARD)
    assert head["Заказ"] == "одна граничная"
    assert (card.id, card.title, card.harmless, card.enabled, card.control) == ("M01", "Бесплатная доставка на границе", False, True, False)
    assert card.requirements == ("BR-CART-04", "TR-7")
    assert card.fields["Действие"] == "собрать корзину ровно на 50 долларов"


def test_switches(parse):
    [card] = parse(CARD.replace("включена", "Выключена\n- **Контрольная:** да"))[1]
    assert not card.enabled and card.control


@pytest.mark.parametrize(
    "old, new, message",
    [
        ("включена", "вкл", "Статус может быть: включена, выключена"),
        ("**Тип:** граница", "**Тип:** границы", "нет типа «границы»"),
        ("BR-CART-04, TR-7: от", "от", "номеров и двоеточия"),
        ("доставка `5`", "доставка  `0`.", "одинаково"),
        ("- **Хороший автотест:** проверяет ровно 50 долларов\n", "", "нет строк: Хороший автотест"),
        ("**Действие:**", "**Дейстие:**", "нет строк: Действие"),
        ("- **Тип:** граница", "- Тип: граница", "строка 10"),
        ("## M01. ", "## M01 ", "заголовок карточки"),
        ("- **Версия проекта:** `abc`\n", "", "Версия проекта"),
    ],
)
def test_says_what_is_wrong(parse, old, new, message):
    assert old in CARD
    with pytest.raises(CardError, match=message):
        parse(CARD.replace(old, new))


def test_an_id_is_used_once(parse):
    with pytest.raises(CardError, match="M01 уже есть"):
        parse(CARD + CARD[CARD.index("## M01") :])
