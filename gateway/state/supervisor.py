"""Per-device supervisor: one thread, one queue, one transport (RD-U4-2, PD-U4-1; BR4.5, BR4.9).

Every device has its own supervisor. The supervisor's scheduling (queue,
rate limit, polling, reconnect timing) runs as a task in the asyncio loop
with the injected clock; every transport call runs on the supervisor's own
thread (``CallThread``) with its own transport instance, so the loop never
runs a transport call and one hanging device never takes a thread from
another one. Only that thread calls the transport, one call at a time.

Queue order (highest first): write of a closed batch, confirming read,
admin primitive, periodic read; two periodic reads are merged into one. A job
whose future was cancelled while it waited (a stale write) is skipped.
Before every call the supervisor waits until ``min_interval_ms`` has passed
since the previous call ended. After a successful connection it reads the
full state, starts monitoring and reads the whole state every
``poll_interval_s``, the first time after a random fraction of the period.

``on_change`` from the transport's monitoring thread goes to the loop with
``call_soon_threadsafe`` and carries the supervisor generation; StateSync
drops reports of an older generation. A failed call or connection attempt
goes to ``ConnectionTracker``; the supervisor waits the returned delay and
connects again. The transport also reports a connection that went away by
itself (``on_lost``): the supervisor connects again without waiting for the
next command or periodic read. A connection that keeps dropping within
``STEADY_LINK_S`` is renewed with a growing pause, unless a job needs it. A
write that found the connection already gone (``TransportNotSentError``)
never reached the device and is sent once more after the reconnect; no other
failed write is repeated. The hang watchdog abandons a supervisor whose call runs
longer than 2 x ``transport_call_s`` (``abandon``, which also calls the
lock-free ``transport.abandon()``).
"""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import itertools
import logging
import queue
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Protocol

from gateway.clock import Clock, RandomSource
from gateway.state.model import ConnectionState, DeviceOfflineError, ErrorKind, JobKind
from gateway.state.tracker import ConnectionTracker
from gateway.transport.base import (
    Dps,
    TransportAuthError,
    TransportError,
    TransportNotSentError,
    TransportTimeoutError,
    TuyaTransport,
)

LOG = logging.getLogger("gateway.state.supervisor")

CALL_SAMPLES = 100

TransportCall = Callable[[TuyaTransport], Any]
STOP_WAIT_S = 5.0
STEADY_LINK_S = 30.0


class SupervisorHost(Protocol):
    """What a supervisor reports to StateSync; every call runs in the loop."""

    def supervisor_connected(
        self, device_id: str, generation: int, dps: Dps, protocol_version: str | None
    ) -> None: ...

    def supervisor_read(self, device_id: str, generation: int, dps: Dps) -> None: ...

    def supervisor_push(self, device_id: str, generation: int, dps: Dps) -> None: ...

    def supervisor_connection(self, device_id: str, generation: int) -> None: ...

    def supervisor_thread_exited(self, device_id: str, ident: int) -> None: ...


@dataclass
class CallStats:
    """Transport calls of one device across supervisors (the panel's connection quality).

    ``durations_ms`` holds the last ``CALL_SAMPLES`` successful calls;
    ``failures`` counts failed calls by error kind; ``connects`` counts
    (re)connections since the gateway started.
    """

    durations_ms: deque[float] = field(default_factory=lambda: deque(maxlen=CALL_SAMPLES))
    calls: int = 0
    failures: dict[str, int] = field(default_factory=dict)
    connects: int = 0

    def call(self, duration_ms: float, ok: bool) -> None:
        self.calls += 1
        if ok:
            self.durations_ms.append(duration_ms)

    def failed(self, kind: str) -> None:
        self.failures[kind] = self.failures.get(kind, 0) + 1

    def to_dict(self) -> dict[str, Any]:
        ordered = sorted(self.durations_ms)
        return {
            "calls": self.calls,
            "connects": self.connects,
            "failures": dict(sorted(self.failures.items())),
            "last_ms": round(self.durations_ms[-1]) if ordered else None,
            "median_ms": round(ordered[len(ordered) // 2]) if ordered else None,
            "max_ms": round(ordered[-1]) if ordered else None,
            "samples": len(ordered),
        }


@dataclass(frozen=True)
class SupervisorSettings:
    min_interval_s: float = 0.5
    poll_interval_s: float = 60.0


def error_kind(error: BaseException) -> ErrorKind:
    if isinstance(error, TransportAuthError):
        return ErrorKind.AUTH
    if isinstance(error, TransportTimeoutError):
        return ErrorKind.TIMEOUT
    if isinstance(error, TransportError):
        return ErrorKind.NETWORK
    return ErrorKind.INTERNAL


def _consume(future: asyncio.Future[Any]) -> None:
    """Mark a job's exception as retrieved; whoever awaits the job still gets it."""
    if not future.cancelled():
        future.exception()


def _resolve(future: asyncio.Future[Any], result: Any, error: BaseException | None) -> None:
    if future.done():  # cancelled, or an abandoned generation: the result is ignored
        return
    if error is not None:
        future.set_exception(error)
    else:
        future.set_result(result)


class CallThread(threading.Thread):
    """The only thread that calls one transport instance."""

    def __init__(
        self,
        name: str,
        transport: TuyaTransport,
        loop: asyncio.AbstractEventLoop,
        on_exit: Callable[[int], None],
    ) -> None:
        super().__init__(name=name, daemon=True)
        self.transport = transport
        self.loop = loop
        self.on_exit = on_exit
        self.calls: queue.Queue[tuple[TransportCall, asyncio.Future[Any]] | None] = queue.Queue()

    def submit(self, call: TransportCall) -> asyncio.Future[Any]:
        future: asyncio.Future[Any] = self.loop.create_future()
        future.add_done_callback(_consume)
        self.calls.put((call, future))
        return future

    def finish(self) -> None:
        """Ask the thread to end after the call in progress and the calls already queued."""
        self.calls.put(None)

    def run(self) -> None:
        try:
            while (item := self.calls.get()) is not None:
                call, future = item
                try:
                    result = call(self.transport)
                except Exception as error:  # every error goes back to the loop
                    self._post(_resolve, future, None, error)
                else:
                    self._post(_resolve, future, result, None)
        finally:
            ident = threading.get_ident()
            self._post(self.on_exit, ident)

    def _post(self, callback: Callable[..., None], *args: Any) -> None:
        with contextlib.suppress(RuntimeError):  # the loop is closed at shutdown
            self.loop.call_soon_threadsafe(callback, *args)


@dataclass(order=True)
class _Job:
    priority: int
    sequence: int
    kind: JobKind = field(compare=False)
    call: TransportCall = field(compare=False)
    future: asyncio.Future[Any] = field(compare=False)
    reads: bool = field(compare=False, default=False)
    resent: bool = field(compare=False, default=False)


def _read(transport: TuyaTransport) -> Dps:
    return transport.read_status()


class DeviceSupervisor:
    """Queue, rate limit, polling and reconnects of one device; one generation."""

    def __init__(
        self,
        device_id: str,
        generation: int,
        transport: TuyaTransport,
        host: SupervisorHost,
        tracker: ConnectionTracker,
        settings: SupervisorSettings,
        clock: Clock,
        random: RandomSource,
    ) -> None:
        self.device_id = device_id
        self.generation = generation
        self.transport = transport
        self.host = host
        self.tracker = tracker
        self.settings = settings
        self.clock = clock
        self.random = random
        self.loop = asyncio.get_running_loop()
        self.thread = CallThread(
            f"supervisor-{device_id}-g{generation}", transport, self.loop, self._thread_exited
        )
        self.thread_ident: int | None = None
        self.connected = False
        self.call_started_at: float | None = None
        self.abandoned = False
        self.calls = 0
        self.stats: CallStats | None = None
        """Set by StateSync: the device's call statistics, kept across generations."""
        self._jobs: list[_Job] = []
        self._sequence = itertools.count()
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._last_call_end: float | None = None
        self._next_poll_at: float | None = None
        self._link = 0
        self._link_since = 0.0
        self._link_lost = False
        self._short_links = 0
        self._reconnect_at = 0.0
        self._exited: asyncio.Future[None] = self.loop.create_future()

    # --- lifecycle -----------------------------------------------------------------

    def start(self) -> None:
        self.thread.start()
        self.thread_ident = self.thread.ident
        self._task = self.loop.create_task(self._run(), name=f"supervisor-{self.device_id}")
        self._task.add_done_callback(self._ended)

    async def stop(self, wait_s: float = STOP_WAIT_S) -> None:
        """Stop the task, close the transport on the thread and wait for the thread."""
        self._cancel_task()
        self._fail_jobs()
        if not self.abandoned:
            self.thread.submit(_close_transport)
            self.thread.finish()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._exited), wait_s)

    def abandon(self) -> int | None:
        """Give up this generation (hung call): ignore its results, let the thread end alone.

        ``transport.abandon()`` (lock-free) closes the connection, so a call
        hung on the socket ends soon instead of holding its thread.
        """
        self.abandoned = True
        self._cancel_task()
        self._fail_jobs()
        self.thread.finish()
        try:
            self.transport.abandon()
        except Exception:  # C1 says abandon never raises; a broken one must not stop StateSync
            LOG.exception("transport abandon failed device=%s", self.device_id)
        return self.thread_ident

    def _cancel_task(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()

    def _ended(self, task: asyncio.Task[None]) -> None:
        """The loop ends only by cancellation; anything else must not pass unnoticed."""
        if not task.cancelled() and task.exception() is not None:
            LOG.critical(
                "supervisor ended, the device is not served device=%s",
                self.device_id,
                exc_info=task.exception(),
                extra={"error_kind": "internal", "error_scope": self.device_id},
            )

    def _thread_exited(self, ident: int) -> None:
        if not self._exited.done():
            self._exited.set_result(None)
        self.host.supervisor_thread_exited(self.device_id, ident)

    # --- jobs ------------------------------------------------------------------------

    def submit(
        self, kind: JobKind, call: TransportCall, *, reads: bool = False
    ) -> asyncio.Future[Any]:
        """Queue one transport call; the future gets its result or error."""
        if kind is JobKind.POLL:
            for job in self._jobs:
                if job.kind is JobKind.POLL:
                    return job.future
        future: asyncio.Future[Any] = self.loop.create_future()
        future.add_done_callback(_consume)
        heapq.heappush(self._jobs, _Job(int(kind), next(self._sequence), kind, call, future, reads))
        self._wake.set()
        return future

    def read(self, kind: JobKind) -> asyncio.Future[Any]:
        return self.submit(kind, _read, reads=True)

    def queued(self) -> list[JobKind]:
        return [job.kind for job in sorted(self._jobs)]

    def _fail_jobs(self) -> None:
        jobs, self._jobs = self._jobs, []
        for job in jobs:
            if not job.future.done():
                job.future.set_exception(DeviceOfflineError(f"device {self.device_id} is offline"))

    # --- the loop ----------------------------------------------------------------------

    async def _run(self) -> None:
        await self._wait_until(self.tracker.next_retry_at)
        while True:
            try:
                if not self.connected:
                    await self._connect()
                    continue
                job = await self._next_job()
                if job is None:
                    await self._failed(TransportError("connection lost"))
                    continue
                await self._execute(job)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # a bug in the supervisor: log, back off, go on
                LOG.error("supervisor failed device=%s", self.device_id, exc_info=True)
                await self._failed(error)

    async def _connect(self) -> None:
        self._link += 1
        self._link_lost = False
        self._link_since = self.clock.monotonic()
        on_lost = partial(self._on_lost, self._link)
        try:
            await self._call(_connect)
            dps = await self._call(_read)
            await self._call(
                lambda transport: transport.start_monitoring(self._on_change, on_lost),
                rate_limited=False,
            )
            health = await self._call(_health, rate_limited=False)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            await self._failed(error)
            return
        self.connected = True
        self.tracker.succeeded()
        now = self.clock.monotonic()
        self._next_poll_at = now + self.settings.poll_interval_s * self.random.uniform(0.0, 1.0)
        self.host.supervisor_connected(self.device_id, self.generation, dps, health)

    def _on_change(self, dps: Dps) -> None:
        """Runs on the monitoring thread: hand over to the loop, never block or raise."""
        with contextlib.suppress(RuntimeError):
            self.loop.call_soon_threadsafe(
                self.host.supervisor_push, self.device_id, self.generation, dict(dps)
            )

    def _on_lost(self, link: int) -> None:
        """Runs on the monitoring thread, like ``_on_change``."""
        with contextlib.suppress(RuntimeError):
            self.loop.call_soon_threadsafe(self._connection_lost, link)

    def _connection_lost(self, link: int) -> None:
        if link != self._link or self._link_lost:  # a report of an earlier connection
            return
        self._link_lost = True
        now = self.clock.monotonic()
        steady = now - self._link_since >= STEADY_LINK_S
        self._short_links = 0 if steady else self._short_links + 1
        pause = 0.0
        if self._short_links > 1:
            pause = min(self.tracker.delay(self._short_links), self.settings.poll_interval_s)
        self._reconnect_at = now + pause
        self._wake.set()

    async def _next_job(self) -> _Job | None:
        """The next call, or ``None`` when the lost connection must be renewed first."""
        while True:
            now = self.clock.monotonic()
            if self._link_lost:
                if self._jobs or self._reconnect_at <= now:
                    return None
                due = self._reconnect_at
            elif self._jobs:
                return heapq.heappop(self._jobs)
            else:
                due = self._next_poll_at if self._next_poll_at is not None else now
                if due <= now:
                    self.read(JobKind.POLL)
                    continue
            self._wake.clear()
            await self._wait_wake(due - now)

    async def _wait_wake(self, timeout: float) -> None:
        waiter = asyncio.ensure_future(self._wake.wait())
        sleeper = asyncio.ensure_future(self.clock.sleep(timeout))
        try:
            await asyncio.wait({waiter, sleeper}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            waiter.cancel()
            sleeper.cancel()

    async def _execute(self, job: _Job) -> None:
        if job.future.done():  # cancelled by StateSync while queued: never call the device
            return
        if job.kind is JobKind.POLL:
            self._next_poll_at = self.clock.monotonic() + self.settings.poll_interval_s
        try:
            result = await self._call(job.call)
        except asyncio.CancelledError:
            if not job.future.done():
                job.future.cancel()
            raise
        except Exception as error:
            unsent = isinstance(error, TransportNotSentError)
            if unsent and job.kind is JobKind.WRITE and not job.resent:
                job.resent = True  # StateSync cancels it at the command deadline
                heapq.heappush(self._jobs, job)
            elif not job.future.done():
                job.future.set_exception(error)
            await self._failed(error)
            return
        if job.reads:
            self.host.supervisor_read(self.device_id, self.generation, result)
        if not job.future.done():
            job.future.set_result(result)

    async def _call(self, call: TransportCall, *, rate_limited: bool = True) -> Any:
        if rate_limited:
            await self._rate_limit()
        started = self.call_started_at = self.clock.monotonic()
        self.calls += 1
        ok = False
        try:
            result = await self.thread.submit(call)
            ok = True
            return result
        finally:
            self.call_started_at = None
            if self.stats is not None:
                self.stats.call((self.clock.monotonic() - started) * 1000, ok)
            if rate_limited:
                self._last_call_end = self.clock.monotonic()

    async def _rate_limit(self) -> None:
        if self._last_call_end is None:
            return
        wait = self._last_call_end + self.settings.min_interval_s - self.clock.monotonic()
        if wait > 0:
            await self.clock.sleep(wait)

    # --- failures ------------------------------------------------------------------------

    async def _failed(self, error: BaseException) -> None:
        kind = error_kind(error)
        if self.stats is not None:
            self.stats.failed(kind.value)
        before = self.tracker.state
        now = self.clock.monotonic()
        delay = self.tracker.failed(now, kind)
        if kind is ErrorKind.INTERNAL:
            LOG.error(
                "supervisor call failed unexpectedly device=%s error=%s retry_in_s=%.1f",
                self.device_id,
                type(error).__name__,
                delay,
                exc_info=(type(error), error, error.__traceback__),
                extra={"error_kind": "internal", "error_scope": self.device_id},
            )
        else:
            LOG.info(
                "device call failed device=%s error_kind=%s error=%s retry_in_s=%.1f",
                self.device_id,
                kind.value,
                type(error).__name__,
                delay,
            )
        if self.connected:
            self.connected = False
        self.thread.submit(_close_transport)
        self._state_maybe_changed(before, always_report=True)
        await self._wait_until(self.tracker.next_retry_at)

    async def _wait_until(self, moment: float | None) -> None:
        """Wait for the next attempt; apply the 30 s offline threshold meanwhile."""
        while moment is not None:
            now = self.clock.monotonic()
            before = self.tracker.state
            self.tracker.check_time(now)
            self._state_maybe_changed(before)
            if now >= moment:
                return
            deadline = self.tracker.offline_deadline()
            target = moment if deadline is None or deadline <= now else min(moment, deadline)
            await self.clock.sleep(target - now)

    def _state_maybe_changed(self, before: ConnectionState, *, always_report: bool = False) -> None:
        """Tell StateSync about a new state; ``always_report`` also refreshes retry and error."""
        changed = self.tracker.state is not before
        if not (changed or always_report):
            return
        if changed and self.tracker.state in (ConnectionState.OFFLINE, ConnectionState.AUTH_ERROR):
            self._fail_jobs()
        self.host.supervisor_connection(self.device_id, self.generation)


def _connect(transport: TuyaTransport) -> None:
    transport.connect()


def _health(transport: TuyaTransport) -> str | None:
    return transport.health_check().protocol_version


def _close_transport(transport: TuyaTransport) -> None:
    transport.stop_monitoring()
    transport.disconnect()
