"""The requests of the Manage page, checked and turned into plans (FR-6.5, docs/02 §5.1).

Each function takes the raw values of one form, checks them with
:class:`~basket_analytics.validation.InputValidator`, and returns a :class:`Plan`: the
repository call to make and, for anything destructive, wide-reaching or creating a new item,
the question to ask first with the number of lines or baskets affected. The page only
collects the inputs and hands the plan to :func:`~basket_analytics.ui.web_feedback.submit`.
The module does not import Streamlit, so every rule here is tested directly.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from functools import partial

from basket_analytics.models import Basket, BasketLine
from basket_analytics.storage.repository import BasketRepository
from basket_analytics.ui import wording
from basket_analytics.ui.form_inputs import chosen_item, required
from basket_analytics.ui.web_feedback import Plan
from basket_analytics.validation import InputValidator

CHOOSE_LINE = "Choose a line of the basket."
CHOOSE_ITEM = "Choose the item to rename."


@dataclass(frozen=True)
class ItemInputs:
    """An item as a form collects it: picked from the list, or typed as a new item."""

    existing: str | None
    new_item: bool
    new_name: str


def plan_add_line(
    store: BasketRepository,
    member: str,
    day: str,
    item: ItemInputs,
    quantity: int,
) -> Plan:
    """Add a line to a member's basket for a day; a new item needs confirmation (FR-3.6)."""
    validator = InputValidator()
    member_id = validator.validate_member_id(member)
    basket_date = validator.validate_date(day)
    name = chosen_item(item.existing, item.new_item, item.new_name, validator)
    amount = validator.validate_quantity(quantity)
    action = partial(_add_line, store, member_id, basket_date, name, amount)
    if _is_new(store, name):
        return Plan(action, wording.new_item_question(name), "Create the item and add the line")
    return Plan(action)


def plan_update_quantity(store: BasketRepository, line: BasketLine | None, quantity: int) -> Plan:
    """Set the quantity of one line (FR-3.4); quantities start at 1."""
    chosen = required(line, CHOOSE_LINE)
    amount = InputValidator().validate_quantity(quantity)
    return Plan(partial(_update_quantity, store, chosen, amount))


def plan_replace_item(store: BasketRepository, line: BasketLine | None, item: ItemInputs) -> Plan:
    """Change the item of one line only (FR-3.11); a new item needs confirmation."""
    chosen = required(line, CHOOSE_LINE)
    name = chosen_item(item.existing, item.new_item, item.new_name, InputValidator())
    action = partial(_replace_item, store, chosen, name)
    if _is_new(store, name):
        return Plan(action, wording.new_item_question(name), "Create the item and replace")
    return Plan(action)


def plan_rename_item(
    store: BasketRepository, item_ids: Mapping[str, int], old_name: str | None, new_name: str
) -> Plan:
    """Rename an item everywhere, after showing how many baskets change (FR-3.11)."""
    old = required(old_name, CHOOSE_ITEM)
    new = InputValidator().validate_item_name(new_name)
    item_id = item_ids[old]
    baskets = store.count_baskets_with_item(item_id)
    action = partial(_rename_item, store, item_id, old, new)
    return Plan(action, wording.rename_question(old, new, baskets), f"Rename to '{new}'")


def plan_delete_line(store: BasketRepository, basket: Basket, line: BasketLine | None) -> Plan:
    """Delete one line, after saying whether its basket goes too (FR-3.5)."""
    chosen = required(line, CHOOSE_LINE)
    question = wording.delete_line_question(basket, chosen.item_name)
    return Plan(partial(_delete_line, store, chosen), question, "Delete the line")


def plan_delete_basket(store: BasketRepository, basket: Basket) -> Plan:
    """Delete a whole basket, after saying how many lines it holds (FR-3.5)."""
    question = wording.delete_basket_question(basket)
    return Plan(partial(_delete_basket, store, basket), question, "Delete the basket")


def _is_new(store: BasketRepository, name: str) -> bool:
    return name not in store.item_ids()


def _add_line(store: BasketRepository, member: int, day: date, name: str, quantity: int) -> str:
    line = store.add_line(member, day, name, quantity)
    return (
        f"Added {wording.count_of(quantity, 'unit')} of '{line.item_name}' to basket "
        f"{line.basket_id} (member {line.member_id}, {line.basket_date.isoformat()}); the line "
        f"now has quantity {line.quantity:,}."
    )


def _update_quantity(store: BasketRepository, line: BasketLine, quantity: int) -> str:
    store.update_quantity(line.basket_id, line.item_id, quantity)
    return (
        f"Set the quantity of '{line.item_name}' in basket {line.basket_id} to {quantity:,} "
        f"(it was {line.quantity:,})."
    )


def _replace_item(store: BasketRepository, line: BasketLine, name: str) -> str:
    new_line = store.replace_line_item(line.basket_id, line.item_id, name)
    return (
        f"Basket {line.basket_id} now has '{new_line.item_name}' instead of '{line.item_name}' "
        f"(quantity {new_line.quantity:,})."
    )


def _rename_item(store: BasketRepository, item_id: int, old_name: str, new_name: str) -> str:
    stored = store.rename_item(item_id, new_name)
    return f"Renamed '{old_name}' to '{stored}' in every basket."


def _delete_line(store: BasketRepository, line: BasketLine) -> str:
    emptied = store.delete_line(line.basket_id, line.item_id)
    also = " It was the basket's last line, so the basket was deleted too." if emptied else ""
    return f"Deleted '{line.item_name}' from basket {line.basket_id}.{also}"


def _delete_basket(store: BasketRepository, basket: Basket) -> str:
    store.delete_basket(basket.basket_id)
    lines = wording.count_of(len(basket.lines), "line")
    return f"Deleted basket {basket.basket_id} and its {lines}."
