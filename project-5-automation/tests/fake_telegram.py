"""A fake Telegram Bot API server: an httpx.MockTransport that answers like Telegram.

Tests queue updates (messages, button presses) and read what the bot sent."""

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import SecretStr

from automation.telegram import TelegramApi

TOKEN = "123456:TEST-token-not-real"


@dataclass
class Sent:
    method: str
    body: dict[str, Any]

    @property
    def text(self) -> str:
        return str(self.body.get("text", ""))

    @property
    def buttons(self) -> list[tuple[str, str]]:
        rows = self.body.get("reply_markup", {}).get("inline_keyboard", [])
        return [(b["text"], b["callback_data"]) for row in rows for b in row]


@dataclass
class FakeTelegram:
    updates: list[dict[str, Any]] = field(default_factory=list)
    sent: list[Sent] = field(default_factory=list)
    fail_next: list[httpx.Response | Exception] = field(default_factory=list)
    next_update_id: int = 1
    next_message_id: int = 100
    offsets: list[int | None] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)

    def api(self) -> TelegramApi:
        http = httpx.Client(transport=httpx.MockTransport(self.respond), timeout=5)
        return TelegramApi(http, SecretStr(TOKEN))

    # ---------- what a person does ----------

    def message(self, text: str, user: int = 7, chat_type: str = "private") -> None:
        chat = {"id": user, "type": chat_type}
        message = {
            "message_id": self._message_id(),
            "text": text,
            "from": {"id": user},
            "chat": chat,
        }
        self._queue({"message": message})

    def press(self, data: str, user: int = 7, message_id: int | None = None) -> None:
        """Press a button on the last message that had buttons."""
        shown = next((s for s in reversed(self.sent) if s.buttons), None)
        message = {
            "message_id": message_id or (shown.body["_id"] if shown else 1),
            "text": shown.text if shown else "",
            "chat": {"id": user, "type": "private"},
        }
        query = {
            "id": f"cb{self.next_update_id}",
            "data": data,
            "from": {"id": user},
            "message": message,
        }
        self._queue({"callback_query": query})

    # ---------- what the bot did ----------

    def texts(self) -> list[str]:
        return [s.text for s in self.sent if s.method == "sendMessage"]

    def last_buttons(self) -> list[tuple[str, str]]:
        return next(s.buttons for s in reversed(self.sent) if s.method == "sendMessage")

    def calls(self, method: str) -> list[Sent]:
        return [s for s in self.sent if s.method == method]

    # ---------- the server ----------

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        if self.fail_next:
            failure = self.fail_next.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return failure
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        if method == "getUpdates":
            self.offsets.append(body.get("offset"))
            batch, self.updates = self.updates, []
            return httpx.Response(200, json={"ok": True, "result": batch})
        if method == "sendMessage":
            body["_id"] = self._message_id()
            self.sent.append(Sent(method, body))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": body["_id"]}})
        self.sent.append(Sent(method, body))
        return httpx.Response(200, json={"ok": True, "result": True})

    def _queue(self, update: dict[str, Any]) -> None:
        self.updates.append({"update_id": self.next_update_id, **update})
        self.next_update_id += 1

    def _message_id(self) -> int:
        self.next_message_id += 1
        return self.next_message_id
