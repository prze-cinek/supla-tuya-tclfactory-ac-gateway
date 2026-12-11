"""Measure memory and CPU of the core process in the image (NFR2.10, PD-U4-4).

Starts ``gateway:<tag>`` with 8 devices on ``FakeTuyaTransport``
(``GATEWAY_TRANSPORT=fake``, ``poll_interval_s`` 60, no SUPLA Cloud), waits
the warm-up, then samples ``VmRSS`` (``/proc/<pid>/status``) and the CPU time
(``utime`` + ``stime`` of ``/proc/<pid>/stat``) of the Python process
``gateway run`` every 5 s. The sampling loop runs inside the container in one
``docker exec``, so the measurement itself adds no process per sample.

The result goes to ``build/resources.json`` and one summary line. The budget
is 150 MB RSS and 2% of one core on average; the step only reports (Q1 of NFR
Requirements): exit code 0 also over budget, 2 when the measurement failed.

Usage::

    python tools/measure_resources.py --quick    # 60 s warm-up, 60 s (make check)
    python tools/measure_resources.py            # 60 s warm-up, 300 s (make resources)
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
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
EXIT_MEASUREMENT_FAILED = 2

SAMPLER = """
import json, os, sys, time

def gateway_pid():
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            argv = open(f'/proc/{pid}/cmdline', 'rb').read().split(b'\\0')
        except OSError:
            continue
        names = [item.decode(errors='replace') for item in argv]
        for index, name in enumerate(names[:-1]):
            if name.endswith('/gateway') and names[index + 1] == 'run':
                return int(pid)
    return None

def sample(pid):
    status = open(f'/proc/{pid}/status').read()
    rss_kb = next(int(line.split()[1]) for line in status.splitlines()
                  if line.startswith('VmRSS:'))
    stat = open(f'/proc/{pid}/stat').read()
    fields = stat.rsplit(')', 1)[1].split()
    ticks = int(fields[11]) + int(fields[12])
    return {'monotonic': time.monotonic(), 'rss_kb': rss_kb, 'cpu_ticks': ticks}

pid = gateway_pid()
if pid is None:
    print(json.dumps({'error': 'gateway run process not found'}))
    sys.exit(0)
count = int(sys.argv[1])
interval = float(sys.argv[2])
samples = []
for index in range(count):
    samples.append(sample(pid))
    if index + 1 < count:
        time.sleep(interval)
print(json.dumps({'pid': pid, 'clock_ticks': os.sysconf('SC_CLK_TCK'), 'samples': samples}))
"""


def device_config(count: int = DEVICE_COUNT) -> str:
    """``gateway.yaml`` with ``count`` simulated devices and no SUPLA server."""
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


@dataclass(frozen=True)
class Summary:
    samples: int
    rss_mb_max: float
    rss_mb_avg: float
    cpu_percent_avg: float

    @property
    def within_budget(self) -> bool:
        return self.rss_mb_max <= BUDGET_RSS_MB and self.cpu_percent_avg <= BUDGET_CPU_PERCENT


def summarize(samples: Sequence[dict[str, Any]], clock_ticks: int) -> Summary:
    """Maximum and average RSS, and the average CPU share of one core over the window."""
    if len(samples) < 2:
        raise ValueError("at least two samples are needed")
    rss = [float(item["rss_kb"]) / 1024 for item in samples]
    elapsed = float(samples[-1]["monotonic"]) - float(samples[0]["monotonic"])
    if elapsed <= 0:
        raise ValueError("samples do not span any time")
    cpu_s = (int(samples[-1]["cpu_ticks"]) - int(samples[0]["cpu_ticks"])) / clock_ticks
    return Summary(
        samples=len(samples),
        rss_mb_max=round(max(rss), 1),
        rss_mb_avg=round(sum(rss) / len(rss), 1),
        cpu_percent_avg=round(100 * cpu_s / elapsed, 2),
    )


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


def _data_helper(image: str, data_dir: Path, command: str) -> None:
    docker(
        "run", "--rm", "--user", "0", "--entrypoint", "/bin/sh",
        "-v", f"{data_dir}:/data", image, "-c", command,
    )  # fmt: skip


def measure(image: str, warmup_s: float, duration_s: float) -> dict[str, Any]:
    """Run the container, sample it and return the result document."""
    config_dir = WORK_DIR / "config"
    data_dir = WORK_DIR / "data"
    config_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "gateway.yaml").write_text(device_config(), encoding="utf-8")
    _data_helper(image, data_dir, "rm -rf /data/* ; chown 10001:10001 /data && chmod 0700 /data")
    name = f"gateway-resources-{secrets.token_hex(4)}"
    environment = {"GATEWAY_TRANSPORT": "fake", **device_environment()}
    options = [item for key, value in environment.items() for item in ("-e", f"{key}={value}")]
    try:
        docker(
            "run", "-d", "--name", name, *options,
            "-v", f"{data_dir}:/data",
            "-v", f"{config_dir / 'gateway.yaml'}:/config/gateway.yaml:ro",
            "--tmpfs", "/run/gateway:mode=0700,uid=10001,gid=10001",
            image,
        )  # fmt: skip
        time.sleep(warmup_s)
        count = int(duration_s // SAMPLE_INTERVAL_S) + 1
        output = docker(
            "exec", "-i", name, "python", "-", str(count), str(SAMPLE_INTERVAL_S),
            stdin=SAMPLER, timeout=duration_s + 60,
        )  # fmt: skip
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
        _data_helper(image, data_dir, "rm -rf /data/*")
    raw = json.loads(output)
    if "error" in raw:
        raise RuntimeError(str(raw["error"]))
    summary = summarize(raw["samples"], int(raw["clock_ticks"]))
    return {
        "image": image,
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "devices": DEVICE_COUNT,
        "transport": "fake",
        "warmup_s": warmup_s,
        "duration_s": duration_s,
        "sample_interval_s": SAMPLE_INTERVAL_S,
        "samples": summary.samples,
        "rss_mb_max": summary.rss_mb_max,
        "rss_mb_avg": summary.rss_mb_avg,
        "cpu_percent_avg": summary.cpu_percent_avg,
        "budget": {"rss_mb": BUDGET_RSS_MB, "cpu_percent": BUDGET_CPU_PERCENT},
        "within_budget": summary.within_budget,
    }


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
    parser.add_argument("--quick", action="store_true", help="60 s window (make check)")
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
    print(report_line(result))
    print(f"resources: wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
