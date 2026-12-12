"""Measure memory and CPU of both processes in the image (NFR2.10, PD-U4-4; U6 PD-U6-9).

Starts ``gateway:<tag>`` with 8 devices on ``FakeTuyaTransport``
(``GATEWAY_TRANSPORT=fake``, ``poll_interval_s`` 60), a random test
``SUPLA_EMAIL``, ``SUPLA_SERVER=127.0.0.1`` (the SUPLA process creates its
channels and stays ``connecting``, no SUPLA Cloud) and ``TZ=Europe/Warsaw``
(the same process environment as on the NAS). After the warm-up it measures
two windows one after the other:

- **idle**: no state change (targets: ``supla-gateway`` CPU <= 0.5 %,
  RSS growth <= 2 MB, no file write, no INFO line of the SUPLA process);
- **load**: one state change per device every 2 s through the fake control
  socket from the same ``docker exec`` (target: ``supla-gateway`` CPU <= 1 %).

In each window the sampler inside the container reads ``VmRSS`` and the CPU
time (``utime`` + ``stime``) of ``gateway run`` and of ``supla-gateway``
(last part of ``argv[0]``) every 5 s, and checks that neither PID changed; a
window with a changed PID is measured again once, then the measurement fails.
It also records ``mtime`` and inode of ``/data/supla/config.json`` at the
start and the end (``channels-registered.json`` is ``absent`` without a
registration). The lines of the SUPLA process in the window come from
``docker logs --since/--until``: lines whose second field is ``supla`` are
counted per level, lines of neither format as ``unattributed_log_lines``.

The result goes to ``build/resources.json`` and one summary line per window.
Budgets: container 150 MB RSS and 2 % of one core; ``supla-gateway`` 40 MB,
0.5 % idle and 1 % under load. The step only reports: exit code 0 also over
budget, 2 when the measurement failed.

Usage::

    python tools/measure_resources.py --quick    # 60 s warm-up, 60 s per window (make check)
    python tools/measure_resources.py            # 60 s warm-up, 300 s per window
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "build" / "resources.json"
WORK_DIR = REPO_ROOT / "build" / "resources"
DEVICE_COUNT = 8
RANGE_SIZE = 16
SAMPLE_INTERVAL_S = 5.0
WARMUP_S = 60.0
FULL_DURATION_S = 300.0
QUICK_DURATION_S = 60.0
BUDGET_RSS_MB = 150.0
BUDGET_CPU_PERCENT = 2.0
SUPLA_BUDGET_RSS_MB = 40.0
SUPLA_BUDGET_RSS_GROWTH_MB = 2.0
SUPLA_BUDGET_CPU_PERCENT = {"idle": 0.5, "load": 1.0}
TIME_ZONE = "Europe/Warsaw"
PROCESSES = ("gateway", "supla_gateway")
WINDOWS = (("idle", False), ("load", True))
WATCHED_FILES = ("config.json", "channels-registered.json")
EXIT_MEASUREMENT_FAILED = 2
MINUTE_S = 60.0

SAMPLER = """
import json, os, socket, sys, threading, time

def argv_of(pid):
    try:
        raw = open(f'/proc/{pid}/cmdline', 'rb').read().split(b'\\0')
    except OSError:
        return None
    return [item.decode(errors='replace') for item in raw if item]

def is_gateway(names):
    return any(name.endswith('/gateway') and names[i + 1:i + 2] == ['run']
               for i, name in enumerate(names))

def is_supla(names):
    return bool(names) and names[0].rsplit('/', 1)[-1] == 'supla-gateway'

MATCH = {'gateway': is_gateway, 'supla_gateway': is_supla}

def find(match):
    for pid in os.listdir('/proc'):
        if pid.isdigit():
            names = argv_of(pid)
            if names and match(names):
                return int(pid)
    return None

def sample(pid, match):
    names = argv_of(pid)
    if not names or not match(names):
        return None
    try:
        status = open(f'/proc/{pid}/status').read()
        stat = open(f'/proc/{pid}/stat').read()
    except OSError:
        return None
    rss_kb = next(int(line.split()[1]) for line in status.splitlines()
                  if line.startswith('VmRSS:'))
    fields = stat.rsplit(')', 1)[1].split()
    ticks = int(fields[11]) + int(fields[12])
    return {'monotonic': time.monotonic(), 'rss_kb': rss_kb, 'cpu_ticks': ticks}

def file_state(path):
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return 'absent'
    except OSError as error:
        return f'error {error.errno}'
    return {'mtime_ns': info.st_mtime_ns, 'inode': info.st_ino}

def files():
    return {name: file_state('/data/supla/' + name) for name in __FILES__}

def load(devices, stop):
    value = 0
    while not stop.wait(2.0):
        value = 1 - value
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(2)
                sock.connect('/run/gateway/fake-control.sock')
                stream = sock.makefile('rwb')
                for device in devices:
                    change = {'device_id': device, 'action': 'inject_external_change',
                              'dps': {'3': 22 + value}}
                    stream.write((json.dumps(change) + '\\n').encode())
                    stream.flush()
                    stream.readline()
        except OSError:
            pass

count, interval, with_load = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3] == '1'
devices = sys.argv[4:]
pids = {name: find(match) for name, match in MATCH.items()}
missing = [name for name, pid in pids.items() if pid is None]
if missing:
    print(json.dumps({'error': 'process not found: ' + ', '.join(missing)}))
    sys.exit(0)
stop = threading.Event()
worker = threading.Thread(target=load, args=(devices, stop), daemon=True)
started_at = time.time()
files_start = files()
if with_load:
    worker.start()
samples = {name: [] for name in pids}
changed = False
for index in range(count):
    for name, pid in pids.items():
        value = sample(pid, MATCH[name])
        if value is None:
            changed = True
        else:
            samples[name].append(value)
    if changed:
        break
    if index + 1 < count:
        time.sleep(interval)
stop.set()
print(json.dumps({'pids': pids, 'pid_changed': changed, 'clock_ticks': os.sysconf('SC_CLK_TCK'),
                  'samples': samples, 'files_start': files_start, 'files_end': files(),
                  'started_at': started_at, 'ended_at': time.time()}))
""".replace("__FILES__", repr(WATCHED_FILES))


def device_config(count: int = DEVICE_COUNT) -> str:
    """``gateway.yaml`` with ``count`` simulated devices and the SUPLA server from the env."""
    lines = [
        "gateway:",
        "  id: resources-gateway",
        "  name: Resource measurement",
        "  supla_server: ${SUPLA_SERVER}",
        "  channels:",
        f"    range_size: {RANGE_SIZE}",
        "  timeouts:",
        "    poll_interval_s: 60",
        "devices:",
    ]
    for number in range(1, count + 1):
        lines += [
            f"  - id: sim-{number}",
            f"    name: Simulated device {number}",
            "    profile: test-sim-ac",
            "    connection:",
            f"      address: 192.0.2.{10 + number}",
            f"      device_id_env: SIM_{number}_DEVICE_ID",
            f"      local_key_env: SIM_{number}_LOCAL_KEY",
        ]
    return "\n".join(lines) + "\n"


def device_environment(count: int = DEVICE_COUNT) -> dict[str, str]:
    """Random test secrets for every simulated device (never real values)."""
    environment = {}
    for number in range(1, count + 1):
        environment[f"SIM_{number}_DEVICE_ID"] = "res" + secrets.token_hex(9)
        environment[f"SIM_{number}_LOCAL_KEY"] = secrets.token_hex(8)
    return environment


def container_environment(count: int = DEVICE_COUNT) -> dict[str, str]:
    """The whole environment of the measured container; the e-mail is a random test value."""
    return {
        "GATEWAY_TRANSPORT": "fake",
        "SUPLA_EMAIL": f"resources-{secrets.token_hex(6)}@example.invalid",
        "SUPLA_SERVER": "127.0.0.1",
        "TZ": TIME_ZONE,
        **device_environment(count),
    }


@dataclass(frozen=True)
class Summary:
    samples: int
    rss_mb_max: float
    rss_mb_avg: float
    cpu_percent_avg: float
    rss_mb_growth: float = 0.0
    """Average of the last minute minus the average of the first minute."""

    @property
    def within_budget(self) -> bool:
        return self.rss_mb_max <= BUDGET_RSS_MB and self.cpu_percent_avg <= BUDGET_CPU_PERCENT


def _minute_average(rss: Sequence[float], times: Sequence[float], last: bool) -> float:
    edge = times[-1] - MINUTE_S if last else times[0] + MINUTE_S
    chosen = [r for r, t in zip(rss, times, strict=True) if (t >= edge if last else t <= edge)]
    return sum(chosen) / len(chosen)


def summarize(samples: Sequence[dict[str, Any]], clock_ticks: int) -> Summary:
    """Maximum and average RSS, the RSS growth and the average CPU share of one core."""
    if len(samples) < 2:
        raise ValueError("at least two samples are needed")
    rss = [float(item["rss_kb"]) / 1024 for item in samples]
    times = [float(item["monotonic"]) for item in samples]
    elapsed = times[-1] - times[0]
    if elapsed <= 0:
        raise ValueError("samples do not span any time")
    cpu_s = (int(samples[-1]["cpu_ticks"]) - int(samples[0]["cpu_ticks"])) / clock_ticks
    if elapsed >= 2 * MINUTE_S:
        growth = _minute_average(rss, times, last=True) - _minute_average(rss, times, last=False)
    else:  # a short window (resources-quick): last sample minus first sample
        growth = rss[-1] - rss[0]
    return Summary(
        samples=len(samples),
        rss_mb_max=round(max(rss), 1),
        rss_mb_avg=round(sum(rss) / len(rss), 1),
        cpu_percent_avg=round(100 * cpu_s / elapsed, 2),
        rss_mb_growth=round(growth, 1),
    )


def combined(samples: Mapping[str, Sequence[dict[str, Any]]]) -> list[dict[str, Any]]:
    """The container as one process: RSS and CPU ticks of both summed per sample."""
    first, second = (samples[name] for name in PROCESSES)
    return [
        {
            "monotonic": a["monotonic"],
            "rss_kb": int(a["rss_kb"]) + int(b["rss_kb"]),
            "cpu_ticks": int(a["cpu_ticks"]) + int(b["cpu_ticks"]),
        }
        for a, b in zip(first, second, strict=False)
    ]


def count_log_lines(text: str) -> tuple[dict[str, int], int]:
    """Lines of the SUPLA process per level and lines of neither process format."""
    levels: dict[str, int] = {}
    unattributed = 0
    for line in text.splitlines():
        fields = line.split(" ", 3)
        if len(fields) >= 3 and fields[1] == "supla":
            levels[fields[2]] = levels.get(fields[2], 0) + 1
        elif (len(fields) < 3 or fields[1] != "core") and line.strip():
            unattributed += 1
    return levels, unattributed


def file_changes(start: Mapping[str, Any], end: Mapping[str, Any]) -> dict[str, Any]:
    """Per watched file: ``absent`` or start, end and whether it was written in the window."""
    report: dict[str, Any] = {}
    for name in WATCHED_FILES:
        before, after = start.get(name, "absent"), end.get(name, "absent")
        if before == "absent" and after == "absent":
            report[name] = "absent"
        else:
            report[name] = {"start": before, "end": after, "written": before != after}
    return report


def window_result(
    name: str, raw: Mapping[str, Any], log_text: str, duration_s: float
) -> dict[str, Any]:
    """One window of ``build/resources.json`` with budgets and the verdict."""
    ticks = int(raw["clock_ticks"])
    processes = {key: summarize(raw["samples"][key], ticks) for key in PROCESSES}
    total = summarize(combined(raw["samples"]), ticks)
    levels, unattributed = count_log_lines(log_text)
    supla = processes["supla_gateway"]
    budget = {
        "supla_gateway": {
            "rss_mb": SUPLA_BUDGET_RSS_MB,
            "cpu_percent": SUPLA_BUDGET_CPU_PERCENT[name],
            "rss_mb_growth": SUPLA_BUDGET_RSS_GROWTH_MB,
        },
        "total": {"rss_mb": BUDGET_RSS_MB, "cpu_percent": BUDGET_CPU_PERCENT},
    }
    within = (
        supla.rss_mb_max <= SUPLA_BUDGET_RSS_MB
        and supla.cpu_percent_avg <= SUPLA_BUDGET_CPU_PERCENT[name]
        and total.within_budget
    )
    if name == "idle":
        within = within and supla.rss_mb_growth <= SUPLA_BUDGET_RSS_GROWTH_MB
    return {
        "duration_s": duration_s,
        "load": name == "load",
        "processes": {key: asdict(value) for key, value in processes.items()},
        "total": asdict(total),
        "files": file_changes(raw["files_start"], raw["files_end"]),
        "supla_log_lines": levels,
        "unattributed_log_lines": unattributed,
        "budget": budget,
        "within_budget": within,
    }


def docker(*args: str, stdin: str | None = None, timeout: float = 120) -> str:
    result = subprocess.run(
        ["docker", *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError(f"docker {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def container_logs(name: str, started_at: float, ended_at: float) -> str:
    """Both output streams of the container in the window."""
    result = subprocess.run(
        ["docker", "logs", "--since", _rfc3339(started_at), "--until", _rfc3339(ended_at), name],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(f"docker logs failed: {result.stderr.strip()}")
    return result.stdout + result.stderr


def _rfc3339(moment: float) -> str:
    return (
        datetime.fromtimestamp(moment, UTC)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


Sampler = Callable[[bool], dict[str, Any]]


def sample_window(sampler: Sampler, load: bool) -> dict[str, Any]:
    """Run one window; a PID change repeats it once, a second one fails the measurement."""
    for _ in range(2):
        raw = sampler(load)
        if "error" in raw:
            raise RuntimeError(str(raw["error"]))
        if not raw.get("pid_changed"):
            return raw
    raise RuntimeError("a process restarted during the window twice")


def _data_helper(image: str, data_dir: Path, command: str) -> None:
    docker(
        "run", "--rm", "--user", "0", "--entrypoint", "/bin/sh",
        "-v", f"{data_dir}:/data", image, "-c", command,
    )  # fmt: skip


def measure(image: str, warmup_s: float, duration_s: float) -> dict[str, Any]:
    """Run the container, measure both windows and return the result document."""
    config_dir = WORK_DIR / "config"
    data_dir = WORK_DIR / "data"
    config_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "gateway.yaml").write_text(device_config(), encoding="utf-8")
    _data_helper(image, data_dir, "rm -rf /data/* ; chown 10001:10001 /data && chmod 0700 /data")
    name = f"gateway-resources-{secrets.token_hex(4)}"
    options = [
        item for key, value in container_environment().items() for item in ("-e", f"{key}={value}")
    ]
    devices = [f"sim-{number}" for number in range(1, DEVICE_COUNT + 1)]
    count = int(duration_s // SAMPLE_INTERVAL_S) + 1

    def sampler(load: bool) -> dict[str, Any]:
        output = docker(
            "exec", "-i", name, "python", "-", str(count), str(SAMPLE_INTERVAL_S),
            "1" if load else "0", *devices,
            stdin=SAMPLER, timeout=duration_s + 60,
        )  # fmt: skip
        result: dict[str, Any] = json.loads(output)
        return result

    windows: dict[str, Any] = {}
    try:
        docker(
            "run", "-d", "--name", name, *options,
            "-v", f"{data_dir}:/data",
            "-v", f"{config_dir / 'gateway.yaml'}:/config/gateway.yaml:ro",
            "--tmpfs", "/run/gateway:mode=0700,uid=10001,gid=10001",
            image,
        )  # fmt: skip
        time.sleep(warmup_s)
        for window, load in WINDOWS:
            raw = sample_window(sampler, load)
            logs = container_logs(name, float(raw["started_at"]), float(raw["ended_at"]))
            windows[window] = window_result(window, raw, logs, duration_s)
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
        _data_helper(image, data_dir, "rm -rf /data/*")
    idle_total = windows["idle"]["total"]
    return {
        "image": image,
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "devices": DEVICE_COUNT,
        "transport": "fake",
        "time_zone": TIME_ZONE,
        "warmup_s": warmup_s,
        "duration_s": duration_s,
        "sample_interval_s": SAMPLE_INTERVAL_S,
        "windows": windows,
        "rss_mb_max": max(window["total"]["rss_mb_max"] for window in windows.values()),
        "rss_mb_avg": idle_total["rss_mb_avg"],
        "cpu_percent_avg": idle_total["cpu_percent_avg"],
        "budget": {"rss_mb": BUDGET_RSS_MB, "cpu_percent": BUDGET_CPU_PERCENT},
        "within_budget": all(window["within_budget"] for window in windows.values()),
    }


def window_lines(result: Mapping[str, Any]) -> list[str]:
    """One line per window and process, e.g. ``idle: supla-gateway RSS max 31.2 MB ...``."""
    lines = []
    for name, window in result.get("windows", {}).items():
        supla = window["processes"]["supla_gateway"]
        total = window["total"]
        lines.append(
            f"{name}: supla-gateway RSS max {supla['rss_mb_max']} MB "
            f"(budget {SUPLA_BUDGET_RSS_MB:g}), CPU {supla['cpu_percent_avg']}% "
            f"(budget {SUPLA_BUDGET_CPU_PERCENT[name]:g}); container RSS max "
            f"{total['rss_mb_max']} MB (budget {BUDGET_RSS_MB:g}), CPU "
            f"{total['cpu_percent_avg']}% (budget {BUDGET_CPU_PERCENT:g}); supla log lines "
            f"{sum(window['supla_log_lines'].values())}"
        )
    return lines


def report_line(result: dict[str, Any]) -> str:
    verdict = "within budget" if result["within_budget"] else "OVER BUDGET (report only)"
    return (
        f"resources: {result['devices']} devices, {result['duration_s']:g}s: "
        f"RSS max {result['rss_mb_max']} MB (budget {BUDGET_RSS_MB:g}), "
        f"CPU avg {result['cpu_percent_avg']}% (budget {BUDGET_CPU_PERCENT:g}%): {verdict}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", default="gateway:dev")
    parser.add_argument("--quick", action="store_true", help="60 s windows (make check)")
    parser.add_argument("--warmup", type=float, default=WARMUP_S)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    duration = QUICK_DURATION_S if args.quick else FULL_DURATION_S
    try:
        result = measure(args.image, args.warmup, duration)
    except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f"resources: measurement failed: {error}", file=sys.stderr)
        return EXIT_MEASUREMENT_FAILED
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for line in window_lines(result):
        print(f"resources: {line}")
    print(report_line(result))
    print(f"resources: wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
