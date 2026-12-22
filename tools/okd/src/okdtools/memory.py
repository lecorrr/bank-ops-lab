#!/usr/bin/python3
"""Where the desktop's memory goes, and whether there is room for the OKD VM.

    okd-memory report     memory per lab container, Docker container and desktop app, and swap
    okd-memory guard --need-mib 10752 --headroom-mib 2048 [--stopping log01]
                          exit 1 with the report when less than the VM's memory and the headroom
                          is available, counting what the containers named with --stopping use

Read-only, and only the standard library, as the desktop's own Python runs it. Your own
processes count their proportional share of shared memory; other users' processes (root's, for
example) count their whole resident size, which overstates them.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

GIB = 2**30
MIB = 2**20
UNITS = {
    "b": 1,
    "kb": 1e3,
    "mb": 1e6,
    "gb": 1e9,
    "tb": 1e12,
    "kib": 2**10,
    "mib": 2**20,
    "gib": 2**30,
    "tib": 2**40,
}
# Processes in these cgroups belong to a container or a VM, which podman and docker count.
CONTAINER_MARKERS = ("libpod", "docker-", "machine.slice")
LARGEST = 10

Run = Callable[[list[str]], tuple[int, str]]


def run(argv: list[str]) -> tuple[int, str]:
    """The exit code and stdout, or the error text when the command failed."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)
    return done.returncode, done.stdout if done.returncode == 0 else done.stderr or done.stdout


@dataclass(frozen=True)
class Desktop:
    """Where the readings come from: /proc under root, and commands through runner."""

    root: Path = Path("/")
    runner: Run = run

    def meminfo(self) -> dict[str, int]:
        values = {}
        for line in (self.root / "proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            if rest.strip().endswith("kB"):
                values[key] = int(rest.split()[0]) * 1024
        return values


def to_bytes(text: str) -> float:
    """'1.024GB' or '512MiB' to bytes; a value that cannot be read counts as 0."""
    match = re.fullmatch(r"\s*([\d.]+)\s*([kKmMgGtT]?i?[bB])\s*", text)
    if not match:
        return 0.0
    return float(match.group(1)) * UNITS[match.group(2).lower()]


def containers(desktop: Desktop, tool: str) -> tuple[list[tuple[str, float]], str]:
    """Each container's memory in bytes, largest first, or why the tool did not answer."""
    code, out = desktop.runner([tool, "stats", "--no-stream", "--format", "{{.Name}}\t{{.MemUsage}}"])
    if code != 0:
        return [], (out.strip().splitlines() or ["no answer"])[-1]
    rows = []
    for row in out.splitlines():
        name, _, usage = row.partition("\t")
        if usage:
            rows.append((name, to_bytes(usage.split("/")[0])))
    return sorted(rows, key=lambda row: -row[1]), ""


def app_name(cgroup: str, comm: str) -> str:
    """A readable name for the systemd unit a process runs in, such as google-chrome."""
    leaf = cgroup.rstrip("/").rsplit("/", 1)[-1].replace("\\x2d", "-")
    for suffix in (".scope", ".service", ".slice"):
        leaf = leaf.removesuffix(suffix)
    if leaf.startswith(("vte-spawn-", "ptyxis-spawn-")):
        return "terminal sessions"
    if leaf.startswith("org.gnome.Shell") and comm != "gnome-shell":
        return comm  # an app the Shell started without a unit of its own
    if re.fullmatch(r"session-\d+", leaf):
        return "login session"
    if leaf.startswith("snap."):
        return leaf.split(".")[1] + " (snap)"
    leaf = re.sub(r"^app-(gnome-|flatpak-|kde-)?", "", leaf)
    leaf = re.sub(r"@.*$", "", leaf)
    leaf = re.sub(r"-([0-9a-f]{32}|[0-9a-f-]{36}|\d+)$", "", leaf)
    return leaf if leaf and leaf not in ("init", "user") else comm


def process_memory(pid_dir: Path) -> int | None:
    """Proportional set size for your own processes, resident size for the others."""
    try:
        match = re.search(r"^Pss:\s+(\d+) kB", (pid_dir / "smaps_rollup").read_text(), re.M)
        if match:
            return int(match.group(1)) * 1024
    except OSError:
        pass
    try:
        match = re.search(r"^VmRSS:\s+(\d+) kB", (pid_dir / "status").read_text(), re.M)
    except OSError:
        return None
    return int(match.group(1)) * 1024 if match else None


def desktop_apps(desktop: Desktop, lab_units: set[str]) -> dict[str, tuple[int, str]]:
    """Memory per app outside the containers, with the name of its largest process."""
    totals: dict[str, int] = defaultdict(int)
    largest: dict[str, tuple[int, str]] = {}
    for pid_dir in (desktop.root / "proc").glob("[0-9]*"):
        try:
            cgroup = (pid_dir / "cgroup").read_text().strip().split("::", 1)[-1]
            comm = (pid_dir / "comm").read_text().strip()
        except OSError:
            continue  # the process ended while we looked
        if any(marker in cgroup for marker in CONTAINER_MARKERS):
            continue
        size = process_memory(pid_dir)
        if not size:
            continue  # kernel threads have no memory of their own
        name = app_name(cgroup, comm)
        if name in lab_units or "podman" in cgroup:
            name = "podman (conmon, pasta and the lab's units)"
        totals[name] += size
        if size > largest.get(name, (0, ""))[0]:
            largest[name] = (size, comm)
    return {name: (total, largest[name][1]) for name, total in totals.items()}


def report(desktop: Desktop) -> list[str]:
    lines = []
    mem = desktop.meminfo()
    total, available = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
    used = total - available
    lines.append(
        f"memory   {total / GIB:.1f} GiB in all, {available / GIB:.1f} available, {used / GIB:.1f} in use"
    )

    swaps = (desktop.root / "proc/swaps").read_text().splitlines()[1:]
    for row in swaps:
        device, kind, size_kb, used_kb = row.split()[:4]
        kind = "zram" if "zram" in device else kind
        lines.append(
            f"swap     {device} ({kind}) {int(size_kb) / 2**20:.1f} GiB, {int(used_kb) / 2**20:.1f} used"
        )
    if not swaps:
        lines.append("swap     none")

    counted = 0.0
    lab_units: set[str] = set()
    for tool, title in (("podman", "lab"), ("docker", "docker")):
        rows, error = containers(desktop, tool)
        if error:
            lines.append(f"{title:8} {tool} did not answer: {error}")
            continue
        subtotal = sum(size for _, size in rows)
        counted += subtotal
        lines.append(f"{title:8} {subtotal / GIB:.1f} GiB in {len(rows)} containers")
        lines.extend(f"         {size / GIB:5.2f}  {name}" for name, size in rows[:LARGEST])
        if tool == "podman":
            lab_units = {name for name, _ in rows}

    apps = desktop_apps(desktop, lab_units)
    subtotal = sum(size for size, _ in apps.values())
    counted += subtotal
    lines.append(f"apps     {subtotal / GIB:.1f} GiB outside the containers; the largest:")
    for name, (size, comm) in sorted(apps.items(), key=lambda item: -item[1][0])[:LARGEST]:
        lines.append(f"         {size / GIB:5.2f}  {name}" + ("" if comm in name else f" ({comm})"))
    lines.append(
        f"rest     {max(used - counted, 0) / GIB:.1f} GiB: the kernel, caches it cannot drop, shared memory"
    )
    return lines


def guard(
    desktop: Desktop, need_mib: int, headroom_mib: int, stopping: Collection[str] = ()
) -> tuple[int, list[str]]:
    """Whether the VM fits beside what runs now, with headroom left for everything else.

    The containers in stopping stop before the VM starts, so what they use counts as available.
    """
    available: float = desktop.meminfo().get("MemAvailable", 0)
    once = ""
    if stopping:
        freed = {name: size for name, size in containers(desktop, "podman")[0] if name in stopping}
        available += sum(freed.values())
        if freed:
            verb = "stops" if len(freed) == 1 else "stop"
            once = f" once {' and '.join(freed)} {verb} ({sum(freed.values()) / GIB:.1f} GiB)"
    need, headroom = need_mib * MIB, headroom_mib * MIB
    if available >= need + headroom:
        return 0, [
            f"{available / GIB:.1f} GiB available{once}: the OKD VM takes {need / GIB:.1f} and"
            f" {(available - need) / GIB:.1f} stays free"
        ]
    short = need + headroom - available
    return 1, [
        f"Only {available / GIB:.1f} GiB is available{once}. The OKD VM needs {need / GIB:.1f} GiB and"
        f" {headroom / GIB:.1f} GiB should stay free beside it, so free {short / GIB:.1f} GiB"
        " first. What uses memory now:",
        *report(desktop),
    ]


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="okd-memory", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("report", help="memory per container and app, and swap")
    guard_parser = commands.add_parser("guard", help="exit 1 when the VM does not fit")
    guard_parser.add_argument("--need-mib", type=int, required=True, help="the VM's memory")
    guard_parser.add_argument("--headroom-mib", type=int, required=True, help="what must stay free beside it")
    guard_parser.add_argument(
        "--stopping",
        action="append",
        default=[],
        metavar="CONTAINER",
        help="a container that stops before the VM starts; may repeat",
    )
    args = parser.parse_args(argv)
    if args.command == "guard" and (args.need_mib <= 0 or args.headroom_mib < 0):
        parser.error("--need-mib must be positive and --headroom-mib not negative")
    return args


def main(argv: list[str] | None = None, desktop: Desktop | None = None) -> int:
    args = parse_args(argv)
    desktop = desktop or Desktop()
    if args.command == "report":
        print("\n".join(report(desktop)))
        return 0
    code, lines = guard(desktop, args.need_mib, args.headroom_mib, args.stopping)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
