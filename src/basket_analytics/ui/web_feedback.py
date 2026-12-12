"""Error messages, results and two-step confirmations on the dashboard.

Every page reaches the services through two functions here, which form the page boundary for
errors: a :class:`BasketSystemError` is caught, recorded in the activity log (EXT-3; with its
traceback if it is a failure of the system) and shown as one readable line; no traceback
reaches the user (NFR-3).

- :func:`guarded` runs a read or a preparation step and shows its error in place. Every
  failure of a step the user started is recorded; a read the page makes whenever it is drawn
  (``on_render=True``) is recorded once while it keeps failing the same way, because pages
  rerun on every click.
- :func:`perform` runs an operation that changes or writes something and records its outcome,
  success or failure, in the activity log; the page shows it with :func:`flash` after a rerun,
  so tables above the form already show the change.

A form cannot show "this affects N baskets, confirm?" before it is submitted, because
``st.form`` does not rerun until then. Operations that need a second look are therefore parked
as a :class:`PendingAction` in the session state and shown by :func:`confirmation` with Confirm
and Cancel buttons.
"""

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TypeVar, cast

import streamlit as st

from basket_analytics.activity_log import ActivityLogger
from basket_analytics.config import AppConfig
from basket_analytics.exceptions import BasketSystemError, ConfigError
from basket_analytics.ui.cli_common import message_of, run_recorded

Params = Mapping[str, object]
"""The inputs of an operation, as recorded in the activity log."""

CANCELLED = "Cancelled: nothing was changed."
WORKING = "Working on it..."

_PENDING_PREFIX = "pending_"
_FLASH_PREFIX = "flash_"
_LOGGED_FAILURES = "logged_failures"
"""Session key of the last failure recorded for each read :func:`guarded` runs on render."""

_Result = TypeVar("_Result")


class OutcomeKind(StrEnum):
    """How an outcome is shown."""

    SUCCESS = "success"
    FAILURE = "failure"
    NOTICE = "notice"
    """Nothing happened, for example after Cancel."""


@dataclass(frozen=True)
class Outcome:
    """How an operation ended, in a sentence for the user."""

    kind: OutcomeKind
    message: str


@dataclass(frozen=True)
class PendingAction:
    """An operation waiting for its second confirmation.

    Attributes:
        operation: Name recorded in the activity log.
        question: What will happen, including how much is affected.
        confirm_label: Text of the Confirm button.
        action: Does the work and returns the sentence shown on success.
        params: The inputs recorded in the activity log.
    """

    operation: str
    question: str
    confirm_label: str
    action: Callable[[], str]
    params: Params = field(default_factory=dict[str, object])


def guarded(
    config: AppConfig,
    operation: str,
    params: Params,
    step: Callable[[], _Result],
    *,
    on_render: bool = False,
) -> _Result | None:
    """Run ``step``; on a domain error record it, show it and return ``None``.

    A success is not recorded: most steps are reads, repeated on every rerun of a page, and a
    preparation step is followed by the action it prepares, which records its own outcome.

    Args:
        config: Supplies the location of the activity log.
        operation: Name recorded in the activity log.
        params: The inputs recorded in the activity log.
        step: The read or preparation step.
        on_render: ``True`` for a read the page makes whenever it is drawn rather than one a
            user's action started. A failure that repeats unchanged, such as every read while
            another program holds a lock on the database, is then recorded once and only
            shown afterwards, until the same read (operation and inputs) succeeds or fails
            differently. A failure of any other step is recorded every time.
    """
    try:
        result = step()
    except BasketSystemError as error:
        if on_render:
            _show_render_failure(config, operation, params, error)
        else:
            show_error(config, operation, params, error)
        return None
    _logged_failures().pop(_request(operation, params), None)
    return result


def _request(operation: str, params: Params) -> str:
    return f"{operation} {dict(params)!r}"


def _logged_failures() -> dict[str, str]:
    """The last failure recorded for each read on render (operation and inputs) in this session."""
    logged = st.session_state.setdefault(_LOGGED_FAILURES, {})
    return cast("dict[str, str]", logged)


def _show_render_failure(
    config: AppConfig, operation: str, params: Params, error: BasketSystemError
) -> None:
    """Show a failed read on render; record it unless it is the failure recorded last time."""
    request, failure = _request(operation, params), f"{type(error).__name__}: {error}"
    logged = _logged_failures()
    if logged.get(request) == failure:
        st.error(message_of(error))
    elif show_error(config, operation, params, error):
        logged[request] = failure


def perform(
    config: AppConfig, operation: str, params: Params, action: Callable[[], str]
) -> Outcome:
    """Run ``action`` and record its outcome in the activity log; never raises a domain error."""
    try:
        message = run_recorded(config, operation, params, action, lambda done: done)
    except BasketSystemError as error:
        return Outcome(OutcomeKind.FAILURE, message_of(error))
    return Outcome(OutcomeKind.SUCCESS, message)


def recorded(
    config: AppConfig,
    operation: str,
    params: Params,
    step: Callable[[], _Result],
    describe: Callable[[_Result], str],
) -> _Result | None:
    """Run a user's request whose result the page shows at once, recording how it ended.

    Unlike :func:`guarded`, a success is recorded too, summarised by ``describe``. On a domain
    error the message is shown and ``None`` returned.
    """
    try:
        return run_recorded(config, operation, params, step, describe)
    except BasketSystemError as error:
        st.error(message_of(error))
        return None


def show_error(config: AppConfig, operation: str, params: Params, error: BasketSystemError) -> bool:
    """Show ``error`` as one line and record it in the activity log.

    Returns:
        Whether it was recorded; if the log cannot be opened, the page says so instead.
    """
    st.error(message_of(error))
    try:
        with closing(ActivityLogger(config.paths.log_file)) as activity:
            activity.record_failure(operation, error, params)
    except ConfigError as log_error:
        st.warning(f"The activity log could not record this: {message_of(log_error)}")
        return False
    return True


def flash(key: str, outcome: Outcome) -> None:
    """Keep ``outcome`` to be shown once by :func:`show_flash` on the next run."""
    st.session_state[_FLASH_PREFIX + key] = outcome


def show_flash(key: str) -> None:
    """Show the outcome kept under ``key``, if any, once."""
    outcome = st.session_state.pop(_FLASH_PREFIX + key, None)
    if not isinstance(outcome, Outcome):
        return
    if outcome.kind is OutcomeKind.SUCCESS:
        st.success(outcome.message)
    elif outcome.kind is OutcomeKind.FAILURE:
        st.error(outcome.message)
    else:
        st.info(outcome.message)


def run_and_rerun(
    config: AppConfig, key: str, operation: str, params: Params, action: Callable[[], str]
) -> None:
    """Perform ``action`` now, keep its outcome for :func:`show_flash` and rerun the page."""
    with st.spinner(WORKING):
        flash(key, perform(config, operation, params, action))
    st.rerun()


@dataclass(frozen=True)
class Plan:
    """A checked request, ready to run, and the question to ask first if it needs one.

    Attributes:
        action: Does the work and returns the sentence shown on success.
        question: What will happen and how much it affects; ``None`` to run at once.
        confirm_label: Text of the Confirm button when there is a question.
    """

    action: Callable[[], str]
    question: str | None = None
    confirm_label: str = "Confirm"


def submit(
    config: AppConfig, key: str, operation: str, params: Params, prepare: Callable[[], Plan]
) -> None:
    """Check a submitted form with ``prepare``, then ask first or run its action at once.

    An input problem found by ``prepare`` is shown below the form and recorded; nothing runs.
    """
    plan = guarded(config, operation, params, prepare)
    if plan is None:
        return
    if plan.question is not None:
        pending = PendingAction(operation, plan.question, plan.confirm_label, plan.action, params)
        ask_to_confirm(key, pending)
    run_and_rerun(config, key, operation, params, plan.action)


def ask_to_confirm(key: str, pending: PendingAction) -> None:
    """Park ``pending`` until the user confirms or cancels it, and rerun to show the question."""
    st.session_state[_PENDING_PREFIX + key] = pending
    st.rerun()


def confirmation(config: AppConfig, key: str) -> None:
    """Show the question parked under ``key`` with Confirm and Cancel; act on the answer."""
    pending = st.session_state.get(_PENDING_PREFIX + key)
    if not isinstance(pending, PendingAction):
        return
    with st.container(border=True):
        st.warning(pending.question)
        buttons = st.container(horizontal=True)
        confirmed = buttons.button(pending.confirm_label, key=f"{key}_confirm", type="primary")
        cancelled = buttons.button("Cancel", key=f"{key}_cancel")
    if not (confirmed or cancelled):
        return
    del st.session_state[_PENDING_PREFIX + key]
    if confirmed:
        run_and_rerun(config, key, pending.operation, pending.params, pending.action)
    flash(key, Outcome(OutcomeKind.NOTICE, CANCELLED))
    st.rerun()


def is_pending(key: str) -> bool:
    """Whether a question is parked under ``key``."""
    return isinstance(st.session_state.get(_PENDING_PREFIX + key), PendingAction)
