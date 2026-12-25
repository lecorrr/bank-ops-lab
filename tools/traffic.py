# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx==0.29.0", "pyyaml==6.0.3"]
# ///
"""An ordinary day at the bank in some minutes: clients send payments, an operator decides the large ones.

    uv run tools/traffic.py --env prod --minutes 30

Both clients of the lab send files of one to four payments, for a while many and then fewer, and ask what
has become of them. Most payments go from one client to the other, so neither runs out of money. Some are
above the limit of the automatic rules and wait for the operator, a few go to the blocked payee, and now and
then a file is damaged and the bank refuses it. Who gets a 503 or no answer sends the same again, as the API
asks for.

After the minutes, or after Ctrl-C, no new files are sent, and it ends once every payment has been decided.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import math
import random
import signal
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from typing import Any

import httpx
import yaml

import smoke

FILE_EVERY_S = 14  # per client, on average over a wave of busier and quieter minutes
WAVE_S = 11 * 60
ONE_FILE_IN_IS_DAMAGED = 30
OPERATOR_TAKES_S = (15, 100)
AGAIN_AFTER_S = 5
FINISHED_WITHIN_S = 180
PURPOSES = (
    "Оплата за товар, рахунок {}",
    "Доставка, накладна {}",
    "Послуги зв'язку, договір {}",
    "Ремонт обладнання, акт {}",
    "Оренда складу, договір {}",
)


@dataclass
class Client:
    name: str
    env: smoke.Environment
    api: httpx.Client
    # In large payments to the other client, less what has come back that way.
    lent: Decimal = Decimal(0)

    @property
    def as_payee(self) -> dict[str, str]:
        return {"name": self.name, "iban": self.env.payer_iban, "tax_id": self.env.client_code}


class Day:
    def __init__(self, env: smoke.Environment) -> None:
        self._env = env
        self._ca = smoke.lab_ca()
        data = yaml.safe_load(smoke.LAB_DATA.read_text(encoding="utf-8"))
        self._clients = [self._client(client) for client in data["clients"]]
        operator = ("operator1", smoke.read_secret(f"{env.name}-operator1"))
        self._office = httpx.Client(base_url=env.backoffice, verify=self._ca, timeout=15, auth=operator)
        self._numbers = itertools.count(1)
        self._closing = asyncio.Event()
        self.requests = 0
        self.payments = 0
        self.refused = 0
        self.ended: Counter[str] = Counter()
        self.troubles: Counter[str] = Counter()

    def _client(self, client: dict[str, Any]) -> Client:
        code = client["code"]
        token = smoke.read_secret(f"{self._env.name}-client-{code}")
        return Client(
            name=client["name"],
            env=replace(self._env, client_code=code, payer_iban=client["accounts"][0]["iban"]),
            api=httpx.Client(
                base_url=self._env.web,
                verify=self._ca,
                timeout=15,
                headers={"Authorization": f"Bearer {token}"},
            ),
        )

    @property
    def open(self) -> int:
        return self.payments - self.ended.total()

    async def run(self, minutes: float) -> None:
        loop = asyncio.get_running_loop()

        def close() -> None:
            self._closing.set()
            limit.reschedule(loop.time() + FINISHED_WITHIN_S)

        loop.add_signal_handler(signal.SIGINT, close)
        loop.call_later(minutes * 60, close)
        try:
            async with asyncio.timeout(None) as limit, asyncio.TaskGroup() as work:
                for client in self._clients:
                    work.create_task(self._sends(client, work))
                    work.create_task(self._looks_around(client))
                work.create_task(self._reports())
        except ExceptionGroup as group:
            raise group.exceptions[0] from group

    async def _until_closing(self, seconds: float) -> bool:
        """Waits, and says whether the day goes on."""
        try:
            async with asyncio.timeout(seconds):
                await self._closing.wait()
        except TimeoutError:
            return True
        return False

    async def _sends(self, client: Client, work: asyncio.TaskGroup) -> None:
        now = asyncio.get_running_loop().time
        started = now()
        while True:
            busy = 1 + 0.8 * math.sin(2 * math.pi * (now() - started) / WAVE_S)
            if not await self._until_closing(random.expovariate(busy / FILE_EVERY_S)):
                return
            work.create_task(self._file(client, work))

    async def _file(self, client: Client, work: asyncio.TaskGroup) -> None:
        file_id = f"DAY-{datetime.now(tz=UTC):%Y%m%d%H%M%S}-{next(self._numbers)}"
        count = random.choices((1, 2, 3, 4), weights=(5, 3, 1, 1))[0]
        transfers = [self._transfer(client, f"{file_id}-{number}") for number in range(1, count + 1)]
        content = smoke.pain001(client.env, file_id, client.name, transfers)
        if random.randrange(ONE_FILE_IN_IS_DAMAGED) == 0:
            content = content[: len(content) // 2]
        headers = {"Content-Type": "application/xml"}
        upload = partial(client.api.post, "/bo-web/api/v1/documents", content=content, headers=headers)
        answer = await self._ask(upload)
        if answer.status_code not in (200, 201):
            self.refused += 1
            return
        for document in answer.json()["documents"]:
            self.payments += 1
            work.create_task(self._payment(client, document["id"]))

    def _transfer(self, client: Client, end_to_end_id: str) -> smoke.Transfer:
        (other,) = [known for known in self._clients if known is not client]
        amount = Decimal(10 ** random.uniform(1.5, 3.4)).quantize(Decimal("0.01"))
        payees = (other.as_payee, self._env.payee, self._env.blocked_payee)
        payee = random.choices(payees, weights=(75, 22, 3))[0]
        if random.random() < 0.12 and client.lent <= 0:
            amount, payee = Decimal(random.randrange(100_500, 320_000, 500)), other.as_payee
            client.lent += amount
            other.lent -= amount
        purpose = random.choice(PURPOSES).format(random.randrange(100, 2000))
        return smoke.Transfer(end_to_end_id, f"{amount:.2f}", payee, purpose, urgent=random.random() < 0.1)

    async def _payment(self, client: Client, number: int) -> None:
        """Until it is decided. The client asks less and less often, and the operator decides what the rules
        leave open."""
        pause = 1
        while True:
            await asyncio.sleep(pause)
            answer = await self._ask(partial(client.api.get, f"/bo-web/api/v1/documents/{number}"))
            status = str(smoke.expect(answer, 200, "read document").json()["status"])
            if status in smoke.TERMINAL:
                self.ended[status] += 1
                return
            if status == "MANUAL":
                await self._until_closing(random.uniform(*OPERATOR_TAKES_S))
                await self._decide(number)
                pause = 1
            pause = min(pause * 2, 15)

    async def _decide(self, number: int) -> None:
        address = f"/backoffice/documents/{number}"
        page = await self._ask(partial(self._office.get, address))
        form = smoke.CSRF_FIELD.search(page.text)
        if form is None:
            return  # somebody else was faster
        decision, reason = ("approve", "") if random.randrange(6) else ("reject", "Немає договору")
        data = {"csrf": form[1], "reason": reason}
        await self._ask(partial(self._office.post, f"{address}/{decision}", data=data))

    async def _looks_around(self, client: Client) -> None:
        pages = ("documents?limit=20", "accounts", f"accounts/{client.env.payer_iban}/statements")
        while await self._until_closing(random.uniform(10, 40)):
            await self._ask(partial(client.api.get, f"/bo-web/api/v1/{random.choice(pages)}"))

    async def _ask(self, send: Callable[[], httpx.Response]) -> httpx.Response:
        """Sends a request, and again for as long as the answer is a 5xx or none."""
        while True:
            pause = AGAIN_AFTER_S
            self.requests += 1
            try:
                answer = await asyncio.to_thread(send)
            except httpx.TransportError as e:
                self.troubles[type(e).__name__] += 1
            else:
                if answer.status_code < 500:
                    return answer
                self.troubles[f"HTTP {answer.status_code}"] += 1
                pause = int(answer.headers.get("Retry-After", AGAIN_AFTER_S))
            await asyncio.sleep(pause)

    async def _reports(self) -> None:
        while await self._until_closing(60):
            print(f"{_now()}  {self.payments} payments, {self.open} under way")
        print(f"{_now()}  no new files, {self.open} payments are still under way")


def _now() -> str:
    return f"{datetime.now().astimezone():%H:%M}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Payments for some minutes, from both clients of the lab.")
    parser.add_argument("--env", default="prod", help="lab environment (default: prod)")
    parser.add_argument("--minutes", type=float, default=30, help="how long new files are sent (default: 30)")
    args = parser.parse_args(argv)

    try:
        day = Day(smoke.load_environment(args.env))
        asyncio.run(day.run(args.minutes))
    except TimeoutError:
        print(f"{day.open} payments have not come to an end.", file=sys.stderr)
    except smoke.SmokeError as e:
        print(f"FAIL [{args.env}] {e}", file=sys.stderr)
        return 1
    ended = ", ".join(f"{count} {status}" for status, count in day.ended.most_common())
    print(f"{day.payments} payments: {ended}. {day.requests} requests, {day.refused} with a damaged file.")
    if day.troubles:
        troubles = ", ".join(f"{count} x {what}" for what, count in day.troubles.items())
        print(f"Answers that made a client ask again: {troubles}")
    return int(day.open > 0)


if __name__ == "__main__":
    sys.exit(main())
