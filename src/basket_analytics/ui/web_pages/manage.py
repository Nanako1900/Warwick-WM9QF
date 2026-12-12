"""The Manage page: add, change and delete basket records (FR-6.5; FR-3.4 to FR-3.6, FR-3.11).

One form per operation. Items are chosen from the existing items; a new item is created only
if "New item" is ticked and the creation is confirmed, because a typing mistake would
otherwise stay in the item list for good. Deleting a line or a basket and
renaming an item ask for a second confirmation that says how much is affected. The checks
and the repository calls are in :mod:`basket_analytics.ui.manage_actions`.
"""

from collections.abc import Callable, Sequence
from dataclasses import replace

import streamlit as st

from basket_analytics.config import AppConfig
from basket_analytics.models import Basket, BasketLine
from basket_analytics.ui import frames, manage_actions
from basket_analytics.ui.manage_actions import ItemInputs
from basket_analytics.ui.web_feedback import Params, Plan, confirmation, guarded, show_flash, submit
from basket_analytics.ui.web_services import current_config, repository, require_data, show_table
from basket_analytics.validation import MAX_QUANTITY

ADD = "add_line"
QUANTITY = "update_quantity"
REPLACE = "replace_line_item"
DELETE_LINE = "delete_line"
DELETE_BASKET = "delete_basket"
RENAME = "rename_item"

_BASKET_KEY = "manage_basket"
_RESET_BASKET_KEY = "manage_reset_basket"


def render() -> None:
    """Draw the Manage page."""
    config = current_config()
    st.title("Manage")
    st.caption(
        "Add, change and delete basket lines and baskets, and rename items. Every change is "
        "kept until the dataset is refreshed on the Data page, which rebuilds the database."
    )
    if not require_data(config):
        return
    item_ids = guarded(
        config, "item_list", {}, lambda: repository(config).item_ids(), on_render=True
    )
    if item_ids is None:
        return
    items = list(item_ids)
    _add_line_form(config, items)
    basket = _choose_basket(config)
    if basket is not None:
        _line_forms(config, basket, items)
    _rename_form(config, item_ids)


def _add_line_form(config: AppConfig, items: Sequence[str]) -> None:
    """Add a line for an existing or a new member (FR-3.6)."""
    st.subheader("Add a line")
    with st.form(ADD):
        member_column, date_column, quantity_column = st.columns(3)
        member = member_column.text_input("Member number", key="add_member")
        day = date_column.text_input("Date (YYYY-MM-DD)", key="add_date")
        quantity = quantity_column.number_input(
            "Quantity", min_value=1, max_value=MAX_QUANTITY, value=1, key="add_qty"
        )
        item = _item_inputs("add", items)
        submitted = st.form_submit_button("Add line", type="primary", key="add_submit")
    _after_form(
        config,
        ADD,
        {"member": member, "date": day, "item": item.new_name or item.existing},
        submitted,
        lambda: manage_actions.plan_add_line(repository(config), member, day, item, int(quantity)),
    )


def _choose_basket(config: AppConfig) -> Basket | None:
    """The basket whose lines the next forms change, chosen by its number."""
    st.subheader("Change or delete lines of a basket")
    if st.session_state.pop(_RESET_BASKET_KEY, False):
        st.session_state[_BASKET_KEY] = None
    number = st.number_input(
        "Basket number (the basket_id column on the Browse page)",
        min_value=1,
        value=None,
        step=1,
        key=_BASKET_KEY,
    )
    if number is None:
        for key in (DELETE_LINE, DELETE_BASKET):  # the outcome of a deletion that emptied it
            show_flash(key)
        st.caption("Enter a basket number to change, replace or delete its lines.")
        return None
    basket = guarded(
        config,
        "get_basket",
        {"basket": number},
        lambda: repository(config).get_basket(int(number)),
        on_render=True,
    )
    if basket is not None:
        st.caption(
            f"Basket {basket.basket_id}: member {basket.member_id}, "
            f"{basket.basket_date.isoformat()}."
        )
        show_table(frames.lines_frame(basket.lines))
    return basket


def _line_forms(config: AppConfig, basket: Basket, items: Sequence[str]) -> None:
    """Change a quantity, replace an item, delete a line, delete the basket."""
    store = repository(config)
    params = {"basket": basket.basket_id}
    quantity_column, replace_column = st.columns(2)
    with quantity_column, st.form(QUANTITY):
        st.markdown("**Change a quantity**")
        line = _line_choice(basket, QUANTITY)
        amount = st.number_input(
            "New quantity", min_value=1, max_value=MAX_QUANTITY, value=1, key="quantity_value"
        )
        submitted = st.form_submit_button("Change quantity", key="quantity_submit")
    _after_form(
        config,
        QUANTITY,
        {**params, "line": _item_of(line), "quantity": amount},
        submitted,
        lambda: manage_actions.plan_update_quantity(store, line, int(amount)),
    )
    with replace_column, st.form(REPLACE):
        st.markdown("**Replace the item in one line**")
        old_line = _line_choice(basket, REPLACE)
        item = _item_inputs("replace", items)
        replaced = st.form_submit_button("Replace item", key="replace_submit")
    _after_form(
        config,
        REPLACE,
        {**params, "line": _item_of(old_line), "item": item.new_name or item.existing},
        replaced,
        lambda: manage_actions.plan_replace_item(store, old_line, item),
    )
    _delete_forms(config, basket)


def _delete_forms(config: AppConfig, basket: Basket) -> None:
    """Delete one line or the whole basket, each after a second confirmation (FR-3.5)."""
    store = repository(config)
    params = {"basket": basket.basket_id}
    line_column, basket_column = st.columns(2)
    with line_column, st.form(DELETE_LINE):
        st.markdown("**Delete a line**")
        line = _line_choice(basket, DELETE_LINE)
        submitted = st.form_submit_button("Delete line", key="delete_line_submit")
    _after_form(
        config,
        DELETE_LINE,
        {**params, "line": _item_of(line)},
        submitted,
        _clearing_basket(
            lambda: manage_actions.plan_delete_line(store, basket, line),
            last_line=len(basket.lines) == 1,
        ),
    )
    with basket_column, st.form(DELETE_BASKET):
        st.markdown("**Delete the basket**")
        st.caption(f"Basket {basket.basket_id} with all of its lines.")
        submitted = st.form_submit_button("Delete basket", key="delete_basket_submit")
    _after_form(
        config,
        DELETE_BASKET,
        params,
        submitted,
        _clearing_basket(lambda: manage_actions.plan_delete_basket(store, basket)),
    )


def _rename_form(config: AppConfig, item_ids: dict[str, int]) -> None:
    """Rename an item in every basket, after showing how many baskets change (FR-3.11)."""
    st.subheader("Rename an item")
    with st.form(RENAME):
        old_column, new_column = st.columns(2)
        old = old_column.selectbox(
            "Item", list(item_ids), index=None, placeholder="Choose an item", key="rename_item"
        )
        new = new_column.text_input("New name", key="rename_new")
        submitted = st.form_submit_button("Rename item", key="rename_submit")
    _after_form(
        config,
        RENAME,
        {"item": old, "new_name": new},
        submitted,
        lambda: manage_actions.plan_rename_item(repository(config), item_ids, old, new),
    )


def _item_inputs(prefix: str, items: Sequence[str]) -> ItemInputs:
    """An item picker with an explicit "New item" option."""
    existing = st.selectbox(
        "Item", items, index=None, placeholder="Choose an existing item", key=f"{prefix}_item"
    )
    new_item = st.checkbox("New item (not in the list)", key=f"{prefix}_new")
    new_name = st.text_input("New item name (used only if the box is ticked)", key=f"{prefix}_name")
    return ItemInputs(existing, new_item, new_name)


def _line_choice(basket: Basket, prefix: str) -> BasketLine | None:
    """A picker for one line of ``basket``, shown as item and quantity."""
    return st.selectbox(
        "Line",
        basket.lines,
        index=None,
        placeholder="Choose a line",
        format_func=lambda line: f"{line.item_name} (quantity {line.quantity})",
        key=f"{prefix}_line_{basket.basket_id}",
    )


def _item_of(line: BasketLine | None) -> str | None:
    return None if line is None else line.item_name


def _after_form(
    config: AppConfig,
    key: str,
    params: Params,
    submitted: bool,
    prepare: Callable[[], Plan],
) -> None:
    """Below a form: its outcome, its pending question, and what a submission starts."""
    show_flash(key)
    confirmation(config, key)
    if submitted:
        submit(config, key, key, params, prepare)


def _clearing_basket(prepare: Callable[[], Plan], *, last_line: bool = True) -> Callable[[], Plan]:
    """``prepare`` whose action also empties the basket box when the basket is gone.

    Otherwise the next run would look up the deleted basket and report that it is missing.
    """

    def prepared() -> Plan:
        plan = prepare()

        def action() -> str:
            message = plan.action()
            if last_line:
                st.session_state[_RESET_BASKET_KEY] = True
            return message

        return replace(plan, action=action)

    return prepared


render()
