#!/usr/bin/python3
"""Stops lab hosts: together when memory allows it, otherwise one after the other.

    lab-stop [--time 60] mon01 edge01 app01

While a container shuts down, what it has in swap comes back into memory. Five hosts that stopped
together on a desktop with a full swap froze it. So they stop together only when all of that fits
into the available memory with 1 GiB to spare. Otherwise they stop in the order given, and one that
does not fit even alone is killed, as in a power cut. Prints how each host ended, and exits 1 when
one still runs.

Only the standard library, as the desktop's own Python runs it.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

GIB = 2**30
# What must stay available while a host shuts down.
HEADROOM = GIB
KILLED = 128 + 9
STATE = "{{.State.Running}}\t{{.State.ExitCode}}\t{{.State.CgroupPath}}"

Run = Callable[[list[str]], tuple[int, str]]


def run(argv: list[str]) -> tuple[int, str]:
    """The exit code and stdout, or the error text when the command failed."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError as e:
        return 127, str(e)
    return done.returncode, done.stdout if done.returncode == 0 else done.stderr or done.stdout


@dataclass(frozen=True)
class State:
    running: bool
    exit_code: int
    cgroup: str


@dataclass(frozen=True)
class Desktop:
    """Where the readings come from: files under root, and podman through runner."""

    root: Path = Path("/")
    runner: Run = run

    def available(self) -> int:
        for line in (self.root / "proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
        raise RuntimeError("/proc/meminfo has no MemAvailable")

    def state(self, name: str) -> State | None:
        """The container's state, or None when podman does not know it."""
        code, out = self.runner(["podman", "container", "inspect", "--format", STATE, name])
        if code != 0:
            return None
        running, exit_code, cgroup = out.rstrip("\n").split("\t")
        return State(running == "true", int(exit_code), cgroup)

    def in_swap(self, state: State) -> int | None:
        """What the container has in swap, or None when the kernel does not say."""
        path = self.root / "sys/fs/cgroup" / state.cgroup.lstrip("/") / "memory.swap.current"
        try:
            return int(path.read_text())
        except (OSError, ValueError):
            return None

    def runs(self, name: str) -> bool:
        state = self.state(name)
        return state is not None and state.running


def stop(desktop: Desktop, names: list[str], seconds: int) -> tuple[int, list[str]]:
    """Stops the containers that run and says how each one ended."""
    swapped = {
        name: desktop.in_swap(state)
        for name in names
        if (state := desktop.state(name)) is not None and state.running
    }
    if not swapped:
        return 0, ["none of them runs"]

    errors: list[str] = []
    no_room: dict[str, str] = {}

    def podman_stop(time: int, *which: str) -> None:
        # podman reports an error for the last container on its network although it has stopped:
        # AppArmor keeps it from ending pasta. So the containers' state decides, not this code.
        code, out = desktop.runner(["podman", "stop", "--time", str(time), *which])
        if code != 0:
            errors.append(" ".join(out.split()))

    known = [size for size in swapped.values() if size is not None]
    if len(known) == len(swapped) and sum(known) + HEADROOM <= desktop.available():
        podman_stop(seconds, *swapped)
    else:
        for name, size in swapped.items():
            available = desktop.available()
            if (size or 0) + HEADROOM <= available:
                podman_stop(seconds, name)
            else:
                no_room[name] = f"{(size or 0) / GIB:.1f} GiB in swap, {available / GIB:.1f} GiB available"
                podman_stop(0, name)

    return outcome(desktop, list(swapped), no_room, seconds, errors)


def outcome(
    desktop: Desktop, stopped: list[str], no_room: dict[str, str], seconds: int, errors: list[str]
) -> tuple[int, list[str]]:
    states = {name: desktop.state(name) for name in stopped}
    left = [name for name, state in states.items() if state is not None and state.running]
    late = [
        name
        for name, state in states.items()
        if name not in left and name not in no_room and state is not None and state.exit_code == KILLED
    ]
    clean = [name for name in stopped if name not in left and name not in late and name not in no_room]
    lines = []
    if clean:
        lines.append(f"stopped cleanly: {', '.join(clean)}")
    if late:
        lines.append(f"killed after {seconds} s without an end: {', '.join(late)}")
    lines += [
        f"killed for lack of memory: {name} ({why})" for name, why in no_room.items() if name not in left
    ]
    if left:
        lines.append(f"still running: {', '.join(left)}: {' / '.join(errors) or 'podman gave no reason'}")
    return 1 if left else 0, lines


def main(argv: list[str] | None = None, desktop: Desktop | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lab-stop", description=__doc__.splitlines()[0])
    parser.add_argument("--time", type=int, default=60, metavar="SECONDS", help="how long each may take")
    parser.add_argument("containers", nargs="+", metavar="HOST", help="the hosts, in the order they stop")
    args = parser.parse_args(argv)
    if args.time <= 0:
        parser.error("--time must be positive")
    code, lines = stop(desktop or Desktop(), args.containers, args.time)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
