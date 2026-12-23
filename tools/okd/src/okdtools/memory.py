#!/usr/bin/python3
"""Where the desktop's memory goes, and whether there is room to start or stop a part of the lab.

    okd-memory report     memory per lab container, Docker project and desktop app, and swap
    okd-memory guard --need-mib 10752 --headroom-mib 2048 [--for log01] [--stopping log01]
                          exit 1 with the report when what is about to start does not fit: its
                          memory and the headroom have to be available, and 4 GiB of memory and
                          swap together have to remain beside it
    okd-memory stoppable log01
                          exit 1 when there is no room for a clean stop of the container: what it
                          has in swap comes back into memory while it shuts down

Read-only, and only the standard library, as the desktop's own Python runs it. Your own
processes count their proportional share of shared memory; other users' processes (root's, for
example) count their whole resident size, which overstates them.
"""

from __future__ import annotations

import argparse
import math
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

GIB = 2**30
MIB = 2**20
# Memory and free swap together that must remain once something has started. With less, whatever
# grows next leaves the kernel nothing to move out of the way, and the desktop stops answering.
RESERVE = 4 * GIB
# What must stay available while a container shuts down.
STOP_HEADROOM = GIB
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


def docker_projects(desktop: Desktop, rows: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """The containers' memory per Compose project, largest first, each as the command that stops it."""
    code, out = desktop.runner(
        ["docker", "ps", "--format", '{{.Names}}\t{{.Label "com.docker.compose.project"}}']
    )
    project_of = dict(row.split("\t", 1) for row in out.splitlines() if "\t" in row) if code == 0 else {}
    totals: dict[str, float] = defaultdict(float)
    for name, size in rows:
        project = project_of.get(name)
        totals[f"docker compose -p {project} stop" if project else f"docker stop {name}"] += size
    return sorted(totals.items(), key=lambda row: -row[1])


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


def section(title: str, scope: str, rows: Sequence[tuple[str, float]]) -> list[str]:
    """A line with the total of the rows, then the largest of them."""
    total = sum(size for _, size in rows)
    return [
        f"{title:8} {total / GIB:.1f} GiB {scope}",
        *(f"         {size / GIB:5.2f}  {name}" for name, size in rows[:LARGEST]),
    ]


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

    lab, error = containers(desktop, "podman")
    if error:
        lines.append(f"lab      podman did not answer: {error}")
    else:
        lines += section("lab", f"in {len(lab)} containers", lab)
    docker, error = containers(desktop, "docker")
    if error:
        lines.append(f"docker   docker did not answer: {error}")
    else:
        scope = f"in {len(docker)} containers; what stops them, by project:"
        lines += section("docker", scope, docker_projects(desktop, docker))

    apps = desktop_apps(desktop, {name for name, _ in lab})
    rows = [
        (name if comm in name else f"{name} ({comm})", size)
        for name, (size, comm) in sorted(apps.items(), key=lambda item: -item[1][0])
    ]
    lines += section("apps", "outside the containers; the largest:", rows)
    counted = sum(size for _, size in [*lab, *docker, *rows])
    lines.append(
        f"rest     {max(used - counted, 0) / GIB:.1f} GiB: the kernel, caches it cannot drop, shared memory"
    )
    return lines


@dataclass(frozen=True)
class Starting:
    """What is about to start. Sizes are in bytes."""

    name: str
    need: int  # what it uses once it has settled
    headroom: int  # what has to stay available beside it
    stopping: Collection[str] = ()  # containers that stop first, so what they use is free by then
    running: Collection[str] = ()  # containers of its own that run already and use a part of need


def guard(desktop: Desktop, start: Starting) -> tuple[int, list[str]]:
    """Whether it fits beside what runs now, with room left for everything else."""
    used = dict(containers(desktop, "podman")[0]) if start.stopping or start.running else {}
    freed = {name: size for name, size in used.items() if name in start.stopping}
    settled = sum(size for name, size in used.items() if name in start.running)
    meminfo = desktop.meminfo()
    available = meminfo.get("MemAvailable", 0) + sum(freed.values())
    swap = meminfo.get("SwapFree", 0)
    need = max(start.need - settled, 0)

    once = ""
    if freed:
        verb = "stops" if len(freed) == 1 else "stop"
        once = f" once {' and '.join(freed)} {verb} ({sum(freed.values()) / GIB:.1f} GiB)"
    amount = f"{need / GIB:.1f} GiB more" if settled else f"{need / GIB:.1f} GiB"
    short = need + start.headroom - available
    short_with_swap = need + RESERVE - available - swap
    if short <= 0 and short_with_swap <= 0:
        return 0, [
            f"{available / GIB:.1f} GiB available{once}: {start.name} takes {amount}"
            f" and {(available - need) / GIB:.1f} GiB stays free"
        ]

    name = start.name[0].upper() + start.name[1:] if start.name.startswith("the ") else start.name
    if short >= short_with_swap:
        why = (
            f"Only {available / GIB:.1f} GiB is available{once}. {name} needs {amount},"
            f" and {start.headroom / GIB:.1f} GiB should stay free beside it"
        )
    else:
        why = (
            f"Only {available / GIB:.1f} GiB is available{once}, and swap has {swap / GIB:.1f} GiB left."
            f" {name} needs {amount}, and {RESERVE / GIB:.1f} GiB of memory and swap together should"
            " stay free beside it"
        )
    # Rounded up, so that freeing exactly this much is enough.
    free = math.ceil(max(short, short_with_swap) / GIB * 10) / 10
    return 1, [f"{why}, so free {free:.1f} GiB first. What uses memory now:", *report(desktop)]


def in_swap(desktop: Desktop, container: str) -> int | None:
    """What the container has in swap, or None when it does not run or the kernel does not say."""
    code, out = desktop.runner(
        ["podman", "container", "inspect", "--format", "{{.State.CgroupPath}}", container]
    )
    cgroup = out.strip().lstrip("/")
    if code != 0 or not cgroup:
        return None
    try:
        return int((desktop.root / "sys/fs/cgroup" / cgroup / "memory.swap.current").read_text())
    except (OSError, ValueError):
        return None


def stoppable(desktop: Desktop, container: str) -> tuple[int, list[str]]:
    """Whether the container can shut down without taking the last of the memory."""
    swapped = in_swap(desktop, container)
    available = desktop.meminfo().get("MemAvailable", 0)
    has = "an unknown amount" if swapped is None else f"{swapped / GIB:.1f} GiB"
    fits = available - (swapped or 0) >= STOP_HEADROOM
    return 0 if fits else 1, [
        f"{container} has {has} in swap, and {available / GIB:.1f} GiB of memory is available:"
        f" {'room' if fits else 'too little'} for a clean stop"
    ]


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="okd-memory", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("report", help="memory per container, Docker project and app, and swap")
    guard_parser = commands.add_parser("guard", help="exit 1 when what is about to start does not fit")
    guard_parser.add_argument("--for", dest="name", default="the OKD VM", help="what is about to start")
    guard_parser.add_argument("--need-mib", type=int, required=True, help="the memory it takes")
    guard_parser.add_argument("--headroom-mib", type=int, required=True, help="what must stay free beside it")
    guard_parser.add_argument(
        "--stopping",
        action="append",
        default=[],
        metavar="CONTAINER",
        help="a container that stops before it starts; may repeat",
    )
    guard_parser.add_argument(
        "--running",
        action="append",
        default=[],
        metavar="CONTAINER",
        help="a container of its own that may run already, in part of --need-mib; may repeat",
    )
    stoppable_parser = commands.add_parser("stoppable", help="exit 1 when a clean stop has no room")
    stoppable_parser.add_argument("container", help="the container that is about to stop")
    args = parser.parse_args(argv)
    if args.command == "guard" and (args.need_mib <= 0 or args.headroom_mib < 0 or not args.name):
        parser.error("--need-mib must be positive, --headroom-mib not negative and --for not empty")
    return args


def main(argv: list[str] | None = None, desktop: Desktop | None = None) -> int:
    args = parse_args(argv)
    desktop = desktop or Desktop()
    if args.command == "report":
        print("\n".join(report(desktop)))
        return 0
    if args.command == "stoppable":
        code, lines = stoppable(desktop, args.container)
        print("\n".join(lines))
        return code
    start = Starting(args.name, args.need_mib * MIB, args.headroom_mib * MIB, args.stopping, args.running)
    code, lines = guard(desktop, start)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
