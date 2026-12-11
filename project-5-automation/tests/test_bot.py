"""The Telegram bot against a fake Telegram, a scripted model and the real Project 3 app."""

import logging
from typing import Any

import httpx
import pytest
from fake_telegram import TOKEN, FakeTelegram
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from scripted import ScriptedModel, call, tool_calls

from automation.agent import build_agent
from automation.bot import Bot, button_data, run
from automation.expense_client import ExpenseClient
from automation.telegram import MAX_TEXT, TelegramError, fit
from automation.tools import call_tool

OWNER = 7


def make_bot(
    model: ScriptedModel, api: ExpenseClient, saver: Any = None
) -> tuple[Bot, FakeTelegram]:
    telegram = FakeTelegram()
    agent = build_agent(model, api, saver or InMemorySaver())
    return Bot(telegram.api(), agent, frozenset({OWNER})), telegram


def poll(bot: Bot, telegram: FakeTelegram) -> None:
    bot.poll_once(None, wait=0)


def total(api: ExpenseClient) -> int:
    return int(call_tool(api, "find_transactions", {}).content["total"])


def add(amount: int, call_id: str = "c1") -> AIMessage:
    return tool_calls(
        call("add_transaction", call_id, kind="expense", amount=amount, category="food")
    )


def test_a_question_gets_the_answer(api: ExpenseClient) -> None:
    bot, telegram = make_bot(
        ScriptedModel(tool_calls(call("month_summary")), AIMessage("₹0 so far.")), api
    )
    telegram.message("how much this month?")
    poll(bot, telegram)
    assert telegram.texts() == ["₹0 so far."]
    assert telegram.calls("sendChatAction")[0].body == {"chat_id": OWNER, "action": "typing"}


def test_a_write_waits_for_the_button(api: ExpenseClient) -> None:
    bot, telegram = make_bot(ScriptedModel(add(250), AIMessage("Added ₹250.00 for food.")), api)
    telegram.message("add 250 lunch")
    poll(bot, telegram)
    assert telegram.texts()[-1].startswith("Shall I do this?\n\nAdd expense ₹250.00 · food")
    assert telegram.last_buttons() == [("✅ Approve", "y:c1"), ("❌ Reject", "n:c1")]
    assert total(api) == 0

    telegram.press("y:c1")
    poll(bot, telegram)
    assert total(api) == 1
    assert telegram.texts()[-1] == "Added ₹250.00 for food."
    [ack] = telegram.calls("answerCallbackQuery")
    assert ack.body["text"] == "Approved"
    [edited] = telegram.calls("editMessageText")
    assert edited.body["text"].endswith("✅ Approved") and "reply_markup" not in edited.body


def test_reject_writes_nothing(api: ExpenseClient) -> None:
    bot, telegram = make_bot(ScriptedModel(add(250), AIMessage("Okay, not added.")), api)
    telegram.message("add 250")
    telegram.press("n:c1")  # both in one batch: handled in order
    poll(bot, telegram)
    assert total(api) == 0 and telegram.texts()[-1] == "Okay, not added."
    assert telegram.calls("editMessageText")[0].body["text"].endswith("❌ Rejected")


@pytest.mark.parametrize("data", ["y:old-call", "y:c1-but-longer", "maybe:c1", "", "y"])
def test_a_stale_or_forged_button_approves_nothing(api: ExpenseClient, data: str) -> None:
    bot, telegram = make_bot(ScriptedModel(add(250)), api)
    telegram.message("add 250")
    poll(bot, telegram)
    telegram.press(data)
    poll(bot, telegram)
    assert total(api) == 0
    assert (
        telegram.calls("answerCallbackQuery")[0].body["text"]
        == "This request is no longer waiting."
    )
    assert bot.conversation(OWNER).pending() is not None  # still waiting for a real answer


def test_a_second_press_does_nothing(api: ExpenseClient) -> None:
    bot, telegram = make_bot(ScriptedModel(add(250), AIMessage("Added.")), api)
    telegram.message("add 250")
    poll(bot, telegram)
    telegram.press("y:c1")
    telegram.press("y:c1")  # a double tap
    poll(bot, telegram)
    assert total(api) == 1
    assert [a.body["text"] for a in telegram.calls("answerCallbackQuery")] == [
        "Approved", "This request is no longer waiting."]  # fmt: skip


def test_strangers_and_groups_are_refused(api: ExpenseClient) -> None:
    model = ScriptedModel()  # the model is never called
    bot, telegram = make_bot(model, api)
    telegram.message("add 1000 to my account", user=666)
    telegram.message("hello", chat_type="group")
    telegram.press("y:c1", user=666)
    poll(bot, telegram)
    assert telegram.texts()[0].startswith(
        "Sorry, this is a private bot. Your Telegram user id is 666"
    )
    assert telegram.texts()[1] == "I only work in a private chat with you."
    assert telegram.calls("answerCallbackQuery")[0].body["text"] == "Not allowed."
    assert model.seen == []


def test_a_new_message_while_waiting_resends_the_buttons(api: ExpenseClient) -> None:
    model = ScriptedModel(add(250))
    bot, telegram = make_bot(model, api)
    telegram.message("add 250")
    telegram.message("and what about yesterday?")
    poll(bot, telegram)
    assert telegram.texts()[-1].startswith("First, please approve or reject:")
    assert telegram.last_buttons() == [("✅ Approve", "y:c1"), ("❌ Reject", "n:c1")]
    assert len(model.seen) == 1  # the second message did not reach the model


def test_each_person_has_their_own_thread(api: ExpenseClient) -> None:
    telegram = FakeTelegram()
    model = ScriptedModel(AIMessage("hi seven"), AIMessage("hi eight"))
    bot = Bot(telegram.api(), build_agent(model, api, InMemorySaver()), frozenset({7, 8}))
    telegram.message("I am seven", user=7)
    telegram.message("I am eight", user=8)
    poll(bot, telegram)
    assert [m.text for m in model.seen[1][1:]] == ["I am eight"]


def test_help_and_non_text(api: ExpenseClient) -> None:
    bot, telegram = make_bot(ScriptedModel(), api)
    telegram.message("/start")
    telegram.updates.append({"update_id": 99, "message": {"message_id": 1, "from": {"id": OWNER},
                                                          "chat": {"id": OWNER, "type": "private"},
                                                          "photo": [{}]}})  # fmt: skip
    poll(bot, telegram)
    assert telegram.texts()[0].startswith("Hi! I manage your income and expenses")
    assert telegram.texts()[1] == "I can only read text messages."


def test_agent_failures_become_messages(
    api: ExpenseClient, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(messages: Any) -> AIMessage:
        raise RuntimeError("model exploded")

    bot, telegram = make_bot(ScriptedModel(broken, AIMessage("fine again")), api)
    telegram.message("one")
    telegram.message("two")
    with caplog.at_level(logging.ERROR):
        poll(bot, telegram)
    assert telegram.texts() == ["Something went wrong on my side. Please try again.", "fine again"]
    assert "model exploded" in caplog.text


def test_a_rate_limit_is_explained_and_the_thread_recovers(api: ExpenseClient) -> None:
    from langchain_core.exceptions import ModelRateLimitError

    def limited(messages: Any) -> AIMessage:
        raise ModelRateLimitError("429")

    model = ScriptedModel(limited, AIMessage("Back again."))
    bot, telegram = make_bot(model, api)
    telegram.message("first")
    telegram.message("second")
    poll(bot, telegram)
    assert telegram.texts() == ["The AI model is busy (rate limit). Please try again in a minute.",
                                "Back again."]  # fmt: skip
    # the failed turn is closed with a "not done" note; the next question works
    from automation.agent import FAILED_TURN

    assert [m.text for m in model.seen[1][1:]] == ["first", FAILED_TURN, "second"]


def test_an_overloaded_model_is_explained(api: ExpenseClient) -> None:
    from langchain_core.exceptions import ModelError

    def overloaded(messages: Any) -> AIMessage:
        raise ModelError("503 UNAVAILABLE high demand")

    bot, telegram = make_bot(ScriptedModel(overloaded), api)
    telegram.message("hi")
    poll(bot, telegram)
    assert telegram.texts() == ["The AI model is not answering right now (Google says it is "
                                "overloaded). Please try again in a minute."]  # fmt: skip


def test_poll_moves_the_offset_past_every_update(api: ExpenseClient) -> None:
    bot, telegram = make_bot(ScriptedModel(AIMessage("a")), api)
    telegram.message("one")
    offset = bot.poll_once(None, wait=0)
    assert offset == 2
    assert bot.poll_once(offset, wait=0) == 2  # nothing new
    assert telegram.offsets == [None, 2]


def test_run_backs_off_on_telegram_errors(api: ExpenseClient) -> None:
    bot, telegram = make_bot(ScriptedModel(), api)
    telegram.fail_next = [httpx.ConnectError("down"), httpx.Response(502, text="Bad Gateway"),
                          httpx.Response(200, json={"ok": False, "error_code": 409,
                                                    "description": "Conflict"})]  # fmt: skip
    pauses: list[float] = []
    rounds = iter([True, True, True, True, False])
    run(bot, 0, sleep=pauses.append, keep_going=lambda: next(rounds))
    assert pauses == [1.0, 2.0, 4.0]  # then a good round resets it


def test_errors_and_urls_never_show_the_token(api: ExpenseClient) -> None:
    telegram = FakeTelegram()
    telegram.fail_next = [httpx.ConnectError(f"cannot reach .../bot{TOKEN}/getUpdates")]
    with pytest.raises(TelegramError) as caught:
        telegram.api().get_updates(None, 0)
    assert TOKEN not in str(caught.value) and caught.value.__cause__ is None
    assert TOKEN not in repr(telegram.api())
    assert (
        telegram.urls[0] == f"https://api.telegram.org/bot{TOKEN}/getUpdates"
    )  # token only in the URL


def test_long_answers_are_cut_to_telegram_limit() -> None:
    assert len(fit("x" * 10_000)) == MAX_TEXT and fit("  ") == "(empty answer)"
    assert len(button_data(True, "z" * 100).encode()) == 64


def test_the_wait_survives_a_bot_restart(api: ExpenseClient) -> None:
    saver = InMemorySaver()  # stands in for Postgres (that case is in test_approvals.py)
    first, telegram = make_bot(ScriptedModel(add(80)), api, saver)
    telegram.message("add 80")
    poll(first, telegram)
    # the bot process restarts: new Bot, new graph, new model; same checkpointer
    second = Bot(telegram.api(), build_agent(ScriptedModel(AIMessage("Added ₹80.00.")), api, saver),
                 frozenset({OWNER}))  # fmt: skip
    telegram.press("y:c1")
    poll(second, telegram)
    assert total(api) == 1 and telegram.texts()[-1] == "Added ₹80.00."
