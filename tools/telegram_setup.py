# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx==0.29.0"]
# ///
"""Connect the lab's Zabbix alerts to a Telegram bot.

Asks for the bot token from @BotFather without echoing it, checks it with Telegram, waits for a
message to the bot to learn your chat id, sends a test message there, and saves the token and
the chat id in the lab's secrets directory. `make monitoring` then turns on the Telegram media
type for the on-call user.

    uv run tools/telegram_setup.py
"""

# ruff: noqa: T201 (a command-line tool: printing is its output)
from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx

SECRETS_DIR = Path.home() / ".local/share/bank-ops-lab/secrets"
TOKEN_FILE = "telegram-bot-token"  # noqa: S105 (a file name, not a token)
CHAT_FILE = "telegram-chat-id"
TOKEN_FORMAT = re.compile(r"[0-9]+:[A-Za-z0-9_-]{30,}")
WAIT_FOR_MESSAGE_S = 120
LONG_POLL_S = 25


class SetupError(Exception):
    """A step failed. The message names the step and never contains the token."""


class TelegramBot:
    """The Bot API calls this script needs. The token is part of every request URL, so errors
    are reported by method name and Telegram's description, never with the request."""

    def __init__(self, api: str, token: str) -> None:
        self._client = httpx.Client(base_url=f"{api}/bot{token}", timeout=LONG_POLL_S + 15)

    def call(self, method: str, **params: str | int) -> Any:
        try:
            response = self._client.post(f"/{method}", data=params)
        except httpx.HTTPError as e:
            raise SetupError(f"{method}: cannot reach Telegram ({type(e).__name__})") from None
        try:
            body = response.json()
        except ValueError:
            raise SetupError(f"{method}: HTTP {response.status_code} without a JSON body") from None
        if not body.get("ok"):
            reason = body.get("description", "no reason given")
            raise SetupError(f"{method}: Telegram says {reason}")
        return body["result"]


def read_token() -> str:
    token = getpass.getpass("Bot token from @BotFather (input is hidden): ").strip()
    if not TOKEN_FORMAT.fullmatch(token):
        raise SetupError(
            "that is not a bot token: digits, a colon, then 30 or more letters, digits, - or _"
        )
    return token


def wait_for_chat(bot: TelegramBot) -> tuple[int, str]:
    """The chat of the newest message sent to the bot, waiting for one if there is none yet."""
    deadline = time.monotonic() + WAIT_FOR_MESSAGE_S
    offset = 0
    while time.monotonic() < deadline:
        updates = bot.call("getUpdates", timeout=LONG_POLL_S, offset=offset)
        chats = [update["message"]["chat"] for update in updates if "message" in update]
        if chats:
            chat = chats[-1]
            return int(chat["id"]), str(chat.get("first_name") or chat.get("title") or "")
        # Confirm what was read, or the next call returns the same updates at once.
        offset = max([offset - 1, *(update["update_id"] for update in updates)]) + 1
    raise SetupError(
        f"no message reached the bot within {WAIT_FOR_MESSAGE_S} s; send one and run this again"
    )


def write_secret(path: Path, value: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as file:
        file.write(value)
        file.flush()
        os.fsync(file.fileno())  # a power cut soon after would otherwise leave the file empty
    path.chmod(0o600)  # an existing file keeps its old mode through os.open


def set_up(api: str) -> str:
    if not SECRETS_DIR.is_dir():
        raise SetupError(f"{SECRETS_DIR} does not exist; run make lab first")
    token = read_token()
    bot = TelegramBot(api, token)
    username = bot.call("getMe")["username"]
    print(f"Token accepted for @{username}. Send the bot a message in Telegram; /start will do.")
    chat_id, name = wait_for_chat(bot)
    bot.call("sendMessage", chat_id=chat_id, text="bank-ops-lab will send its Zabbix alerts here.")
    write_secret(SECRETS_DIR / TOKEN_FILE, token)
    write_secret(SECRETS_DIR / CHAT_FILE, str(chat_id))
    return (
        f"Saved the token and chat {chat_id} ({name}). "
        "Run make monitoring to turn on Telegram alerts."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Connect the lab's Zabbix alerts to Telegram.")
    # The Bot API's address; tests point it at a fake.
    parser.add_argument("--api", default="https://api.telegram.org", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        print(set_up(args.api))
    except SetupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
