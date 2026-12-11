"""The Telegram bot: the agent in a private chat, with Approve / Reject buttons.

    a message        -> Conversation.ask(text)  -> the answer, or an approval request
    a button press   -> Conversation.decide(yes/no) -> the answer, or the next request

Who may use it: only user ids in TELEGRAM_ALLOWED_USER_IDS, only in a private chat (in a
group, anyone in it could press the buttons). A stranger is told their id, nothing else.

One thread per person (`telegram-<user id>`), saved by the Postgres checkpointer: the bot
can restart while an approval waits; the button still works afterwards.

Buttons carry the call id they approve ("y:<call id>" / "n:<call id>"). A press is used
only if exactly that call is waiting now: an old button, or a second press, can never
approve something else.

Updates are handled one at a time, in order: one person's turns never run in parallel,
so two resumes of the same thread cannot race. (For a personal bot that is plenty.)
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.exceptions import ModelError, ModelRateLimitError

from automation.agent import Agent, Approval, Conversation, PendingApproval, Turn
from automation.expense_client import ApiLoginFailed, ApiUnavailable
from automation.telegram import TelegramApi, TelegramError

log = logging.getLogger("automation.bot")
CALLBACK_DATA_MAX = 64  # bytes Telegram keeps per button

HELP = """Hi! I manage your income and expenses (the Expense API).
Ask things like:
• How much did I spend on food this month?
• Add 250 for lunch today
• Am I over any budget?
Every change waits for your ✅ Approve."""


@dataclass(frozen=True)
class Reply:
    """What the bot sends for one update; `buttons_for` adds Approve / Reject."""

    text: str
    buttons_for: Approval | None = None


def button_data(answer: bool, call_id: str) -> str:
    data = f"{'y' if answer else 'n'}:{call_id}"
    return data[:CALLBACK_DATA_MAX]  # Gemini call ids are short; cut just in case


class Bot:
    def __init__(self, telegram: TelegramApi, agent: Agent, allowed: frozenset[int]) -> None:
        self.telegram = telegram
        self.agent = agent
        self.allowed = allowed

    def conversation(self, user_id: int) -> Conversation:
        return Conversation(self.agent, f"telegram-{user_id}")

    # ---------- one update ----------

    def handle(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            self.on_button(update["callback_query"])
        elif "message" in update:
            self.on_message(update["message"])

    def on_message(self, message: dict[str, Any]) -> None:
        chat_id, user_id = message["chat"]["id"], message.get("from", {}).get("id")
        refusal = self.refusal(user_id, message["chat"].get("type"))
        if refusal is not None:
            log.info("refused a message from user %s", user_id)
            self.telegram.send(chat_id, refusal)
            return
        text = (message.get("text") or "").strip()
        if not text:
            self.telegram.send(chat_id, "I can only read text messages.")
            return
        if text in ("/start", "/help"):
            self.telegram.send(chat_id, HELP)
            return
        chat = self.conversation(user_id)
        waiting = chat.pending()
        if waiting is not None:  # answer that first: re-send it with fresh buttons
            self.post(chat_id, Reply(f"First, please approve or reject:\n\n{waiting.preview}",
                                     waiting))  # fmt: skip
            return
        self.telegram.typing(chat_id)
        self.post(chat_id, self.safely(lambda: chat.ask(text)))

    def on_button(self, query: dict[str, Any]) -> None:
        user_id = query["from"]["id"]
        message = query.get("message") or {}
        chat_id, message_id = message.get("chat", {}).get("id"), message.get("message_id")
        if user_id not in self.allowed:
            self.telegram.answer_button(query["id"], "Not allowed.")
            return
        answer, _, call_id = str(query.get("data", "")).partition(":")
        chat = self.conversation(user_id)
        waiting = chat.pending()
        if (
            waiting is None
            or answer not in ("y", "n")
            or (button_data(answer == "y", waiting.call_id) != query.get("data"))
        ):
            self.telegram.answer_button(query["id"], "This request is no longer waiting.")
            if chat_id is not None and message_id is not None:
                self.telegram.edit(chat_id, message_id, f"{message.get('text', '')}\n\n(expired)")
            return
        approve = answer == "y"
        self.telegram.answer_button(query["id"], "Approved" if approve else "Rejected")
        if chat_id is not None and message_id is not None:  # the buttons go away
            mark = "✅ Approved" if approve else "❌ Rejected"
            self.telegram.edit(chat_id, message_id, f"{waiting.preview}\n\n{mark}")
        target = chat_id if chat_id is not None else user_id  # private chat: the same id
        self.telegram.typing(target)
        self.post(target, self.safely(lambda: chat.decide(approve)))

    def refusal(self, user_id: int | None, chat_type: str | None) -> str | None:
        if user_id is None or user_id not in self.allowed:
            return (f"Sorry, this is a private bot. Your Telegram user id is {user_id}; "
                    "the owner can add it to TELEGRAM_ALLOWED_USER_IDS.")  # fmt: skip
        if chat_type != "private":
            return "I only work in a private chat with you."
        return None

    def safely(self, run: Callable[[], Turn]) -> Reply:
        """Run one agent turn; turn failures into a message instead of a dead bot."""
        try:
            turn = run()
        except PendingApproval as error:
            return Reply(str(error))
        except ApiUnavailable:
            return Reply("The Expense API is not reachable right now. Try again later.")
        except ApiLoginFailed:
            return Reply("I cannot log in to the Expense API. The owner has to check it.")
        except ModelRateLimitError:
            return Reply("The AI model is busy (rate limit). Please try again in a minute.")
        except ModelError as error:  # e.g. 503 "high demand" after the SDK's own retries
            log.warning("the model failed: %s", type(error).__name__)
            return Reply("The AI model is not answering right now (Google says it is "
                         "overloaded). Please try again in a minute.")  # fmt: skip
        except Exception:
            log.exception("the agent failed")
            return Reply("Something went wrong on my side. Please try again.")
        if turn.pending is not None:
            return Reply(f"Shall I do this?\n\n{turn.pending.preview}", turn.pending)
        return Reply(turn.answer)

    def post(self, chat_id: int, reply: Reply) -> None:
        buttons = None
        if reply.buttons_for is not None:
            call_id = reply.buttons_for.call_id
            buttons = [[("✅ Approve", button_data(True, call_id)),
                        ("❌ Reject", button_data(False, call_id))]]  # fmt: skip
        self.telegram.send(chat_id, reply.text, buttons)

    # ---------- the loop ----------

    def poll_once(self, offset: int | None, wait: int) -> int | None:
        """Fetch and handle one batch; returns the next offset. An update that fails is
        logged and skipped (the offset moves on), so one bad update cannot block the bot."""
        for update in self.telegram.get_updates(offset, wait):
            offset = int(update["update_id"]) + 1
            try:
                self.handle(update)
            except TelegramError as error:
                log.warning("update %s: %s", update["update_id"], error)
            except Exception:
                log.exception("update %s failed", update["update_id"])
        return offset


def run(bot: Bot, wait: int, sleep: Callable[[float], None] = time.sleep,
        keep_going: Callable[[], bool] = lambda: True) -> None:  # fmt: skip
    """Long-poll forever. Telegram errors (network, 5xx, 429) back off up to a minute."""
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines contain the token
    offset: int | None = None
    pause = 1.0
    while keep_going():
        try:
            offset = bot.poll_once(offset, wait)
            pause = 1.0
        except TelegramError as error:
            log.warning("%s; retrying in %.0fs", error, pause)
            sleep(pause)
            pause = min(pause * 2, 60)
