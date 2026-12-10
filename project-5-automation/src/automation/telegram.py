"""A small client for the Telegram Bot API: plain HTTPS + JSON, with httpx.

Every method is POST https://api.telegram.org/bot<TOKEN>/<method> with a JSON body; the
answer is {"ok": true, "result": ...} or {"ok": false, "error_code": 400, "description"}.
We use five methods: getUpdates (long polling: the request waits up to `timeout` seconds
for something new), sendMessage, sendChatAction, answerCallbackQuery, editMessageText.

Why not python-telegram-bot or aiogram: both are async frameworks with their own loop and
handlers; our agent is synchronous, and five methods are easy to own and to fake in tests
(httpx.MockTransport). The token is part of the URL, so URLs are never logged here, and
httpx's own request log must stay off (see bot.run).
"""

from typing import Any

import httpx
from pydantic import SecretStr

API = "https://api.telegram.org"
MAX_TEXT = 4096  # Telegram refuses longer messages
Buttons = list[list[tuple[str, str]]]  # rows of (label, callback data)


class TelegramError(Exception):
    """Telegram refused a call, or could not be reached. The message never has the token."""


class TelegramApi:
    def __init__(self, http: httpx.Client, token: SecretStr) -> None:
        self.http = http
        self._token = token

    def call(self, method: str, payload: dict[str, Any], timeout: float | None = None) -> Any:
        url = f"{API}/bot{self._token.get_secret_value()}/{method}"
        try:
            response = self.http.post(url, json=payload, timeout=timeout or self.http.timeout)
            body = response.json()
        except httpx.HTTPError as error:
            raise TelegramError(
                f"{method}: Telegram not reachable ({type(error).__name__})"
            ) from None
        except ValueError:
            raise TelegramError(f"{method}: not JSON (HTTP {response.status_code})") from None
        if not body.get("ok"):
            raise TelegramError(f"{method}: {body.get('error_code')} {body.get('description')}")
        return body["result"]

    def get_updates(self, offset: int | None, wait: int) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": wait,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset  # confirms (deletes) every update before it
        result: list[dict[str, Any]] = self.call("getUpdates", payload, timeout=wait + 10)
        return result

    def send(self, chat_id: int, text: str, buttons: Buttons | None = None) -> int:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": fit(text)}  # plain text:
        if buttons:  # no parse_mode, so a note with * or _ can never break or style a message
            payload["reply_markup"] = keyboard(buttons)
        return int(self.call("sendMessage", payload)["message_id"])

    def typing(self, chat_id: int) -> None:
        self.call("sendChatAction", {"chat_id": chat_id, "action": "typing"})

    def answer_button(self, callback_id: str, text: str = "") -> None:
        self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    def edit(self, chat_id: int, message_id: int, text: str) -> None:
        """Replace a message's text; without reply_markup its buttons disappear."""
        self.call("editMessageText", {"chat_id": chat_id, "message_id": message_id,
                                      "text": fit(text)})  # fmt: skip


def keyboard(buttons: Buttons) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": label, "callback_data": data} for label, data in row]
                                for row in buttons]}  # fmt: skip


def fit(text: str) -> str:
    text = text.strip() or "(empty answer)"
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def make_http() -> httpx.Client:
    return httpx.Client(timeout=15)
