"""Thread pools of the panel: ``scrypt-pool`` (2 threads) and ``panel-io`` (1 thread) (M5).

The panel shares the asyncio loop with the core, so every file operation
and every scrypt run goes to its own pool: a flood of logins never takes
the default pool that the core uses for ``asyncio.to_thread`` (NFR2.12).
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")

SCRYPT_THREADS = 2
IO_THREADS = 1


class PanelExecutors:
    """The two pools; ``shutdown`` cancels queued work and does not wait."""

    def __init__(self) -> None:
        self.scrypt = ThreadPoolExecutor(SCRYPT_THREADS, thread_name_prefix="panel-scrypt")
        self.io = ThreadPoolExecutor(IO_THREADS, thread_name_prefix="panel-io")

    async def run_io(self, function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.io, functools.partial(function, *args, **kwargs))

    async def run_scrypt(self, function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.scrypt, functools.partial(function, *args, **kwargs))

    def shutdown(self) -> None:
        self.scrypt.shutdown(wait=False, cancel_futures=True)
        self.io.shutdown(wait=False, cancel_futures=True)
