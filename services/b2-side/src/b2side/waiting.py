"""Waiting that ends early when the service is told to stop."""

from __future__ import annotations

import asyncio


async def sleep_or_stop(stop: asyncio.Event, delay_s: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), delay_s)
    except TimeoutError:
        return
