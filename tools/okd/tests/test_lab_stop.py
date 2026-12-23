"""lab-stop against a fake /proc and cgroup tree and a fake podman."""

from __future__ import annotations

from pathlib import Path

import pytest

from okdtools import lab_stop
from okdtools.lab_stop import GIB, Desktop


class FakePodman:
    """Containers that stop, or do not, and give their memory back when they have stopped."""

    def __init__(self, root: Path, available: float, swapped: dict[str, float | None]) -> None:
        self.root = root
        self.available = available
        self.swapped = swapped
        self.exit_codes = dict.fromkeys(swapped, 0)
        self.running = set(swapped)
        self.stuck: set[str] = set()
        self.slow: set[str] = set()
        self.error = ""
        self.stops: list[tuple[int, tuple[str, ...]]] = []
        for name, size in swapped.items():
            cgroup = root / "sys/fs/cgroup/user.slice" / f"{name}.scope"
            cgroup.mkdir(parents=True)
            if size is not None:
                (cgroup / "memory.swap.current").write_text(f"{int(size * GIB)}\n")
        (root / "proc").mkdir()
        self.write_meminfo()

    def write_meminfo(self) -> None:
        available = int(self.available * 2**20)
        (self.root / "proc/meminfo").write_text(
            f"MemTotal:       31457280 kB\nMemAvailable:   {available} kB\n"
        )

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        if argv[:3] == ["podman", "container", "inspect"]:
            name = argv[-1]
            if name not in self.swapped:
                return 125, f"Error: no such container {name}\n"
            running = name in self.running
            return 0, f"{str(running).lower()}\t{self.exit_codes[name]}\t/user.slice/{name}.scope\n"
        assert argv[:3] == ["podman", "stop", "--time"]
        seconds, names = int(argv[3]), tuple(argv[4:])
        self.stops.append((seconds, names))
        for name in names:
            if name in self.stuck:
                continue
            self.running.discard(name)
            if seconds == 0 or name in self.slow:
                self.exit_codes[name] = 137
            self.available += 1.0
        self.write_meminfo()
        return (125, self.error) if self.error else (0, "\n".join(names))


def stop(fake: FakePodman, *names: str) -> tuple[int, list[str]]:
    return lab_stop.stop(Desktop(fake.root, fake), list(names), 60)


def test_the_hosts_stop_together_when_their_swap_fits_into_memory(tmp_path: Path) -> None:
    fake = FakePodman(tmp_path, 5.0, {"mon01": 1.5, "app01": 1.5, "log01": 1.0})

    code, lines = stop(fake, "mon01", "app01", "log01")

    assert (code, lines) == (0, ["stopped cleanly: mon01, app01, log01"])
    assert fake.stops == [(60, ("mon01", "app01", "log01"))]


def test_otherwise_they_stop_one_at_a_time_in_the_order_given(tmp_path: Path) -> None:
    fake = FakePodman(tmp_path, 5.0, {"mon01": 1.5, "app01": 1.6, "log01": 1.0})

    code, lines = stop(fake, "mon01", "app01", "log01")

    assert (code, lines) == (0, ["stopped cleanly: mon01, app01, log01"])
    assert fake.stops == [(60, ("mon01",)), (60, ("app01",)), (60, ("log01",))]


def test_a_host_whose_swap_does_not_fit_back_is_killed_and_named(tmp_path: Path) -> None:
    fake = FakePodman(tmp_path, 2.0, {"mon01": 0.5, "log01": 2.5, "app01": 0.5})

    code, lines = stop(fake, "mon01", "log01", "app01")

    assert code == 0
    assert lines == [
        "stopped cleanly: mon01, app01",
        "killed for lack of memory: log01 (2.5 GiB in swap, 3.0 GiB available)",
    ]
    assert fake.stops == [(60, ("mon01",)), (0, ("log01",)), (60, ("app01",))]


def test_an_unknown_amount_of_swap_keeps_them_from_stopping_together(tmp_path: Path) -> None:
    fake = FakePodman(tmp_path, 9.0, {"mon01": 0.1, "app01": None})

    assert stop(fake, "mon01", "app01") == (0, ["stopped cleanly: mon01, app01"])
    assert fake.stops == [(60, ("mon01",)), (60, ("app01",))]


def test_a_host_that_does_not_end_in_time_is_named(tmp_path: Path) -> None:
    fake = FakePodman(tmp_path, 9.0, {"mon01": 0.0, "app01": 0.0})
    fake.slow = {"app01"}

    code, lines = stop(fake, "mon01", "app01")

    assert (code, lines) == (0, ["stopped cleanly: mon01", "killed after 60 s without an end: app01"])


def test_podmans_error_alone_is_no_failure_but_a_host_that_still_runs_is(tmp_path: Path) -> None:
    fake = FakePodman(tmp_path, 9.0, {"mon01": 0.0, "app01": 0.0})
    fake.error = (
        "Error: removing container network: 1 error occurred:\n\t* kill network process: permission denied"
    )
    assert stop(fake, "mon01", "app01") == (0, ["stopped cleanly: mon01, app01"])

    fake.running, fake.stuck = {"mon01", "app01"}, {"app01"}
    code, lines = stop(fake, "mon01", "app01")
    assert code == 1
    assert lines == [
        "stopped cleanly: mon01",
        "still running: app01: Error: removing container network: 1 error occurred:"
        " * kill network process: permission denied",
    ]


def test_hosts_that_do_not_run_or_do_not_exist_are_left_alone(tmp_path: Path) -> None:
    fake = FakePodman(tmp_path, 9.0, {"mon01": 0.0, "app01": 0.0})
    fake.running = {"app01"}
    assert stop(fake, "mon01", "app01", "gone") == (0, ["stopped cleanly: app01"])
    assert stop(fake, "mon01", "app01", "gone") == (0, ["none of them runs"])
    assert fake.stops == [(60, ("app01",))]


def test_main_passes_the_time_on_and_returns_the_outcome(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakePodman(tmp_path, 9.0, {"mon01": 0.0})
    desktop = Desktop(tmp_path, fake)
    assert lab_stop.main(["--time", "5", "mon01"], desktop) == 0
    assert capsys.readouterr().out == "stopped cleanly: mon01\n"
    assert fake.stops == [(5, ("mon01",))]

    fake.running, fake.stuck = {"mon01"}, {"mon01"}
    assert lab_stop.main(["mon01"], desktop) == 1
    assert capsys.readouterr().out == "still running: mon01: podman gave no reason\n"


@pytest.mark.parametrize("args", [[], ["--time", "0", "mon01"], ["--time", "soon", "mon01"]])
def test_main_refuses_nonsense(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        lab_stop.main(args)
    assert stopped.value.code == 2
    assert "usage: lab-stop" in capsys.readouterr().err


def test_a_desktop_without_the_reading_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc/meminfo").write_text("MemTotal: 1 kB\n")
    with pytest.raises(RuntimeError, match="MemAvailable"):
        Desktop(tmp_path).available()


def test_commands_that_cannot_run_report_why() -> None:
    code, error = lab_stop.run(["/nonexistent/podman"])
    assert code == 127
    assert "No such file" in error
    assert lab_stop.run(["sh", "-c", "echo out; exit 0"]) == (0, "out\n")
    assert lab_stop.run(["sh", "-c", "echo why >&2; exit 3"]) == (3, "why\n")
