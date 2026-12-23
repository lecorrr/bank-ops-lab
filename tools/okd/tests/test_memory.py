"""okd-memory against a fake /proc tree and fake podman and docker."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

import pytest

from okdtools import memory
from okdtools.memory import GIB, Desktop, Starting

USER = "/user.slice/user-1000.slice/user@1000.service"
# pid: (cgroup, comm, proportional set size in kB, resident size in kB)
PROCESSES: dict[int, tuple[str, str, int | None, int | None]] = {
    100: (f"{USER}/app.slice/app-gnome-google\\x2dchrome-4321.scope", "chrome", 2_000_000, None),
    101: (f"{USER}/app.slice/app-gnome-google\\x2dchrome-4321.scope", "chrome", None, 500_000),
    200: (f"{USER}/app.slice/oracle.service/libpod-payload-abc", "oracle", None, 900_000),
    201: (f"{USER}/app.slice/oracle.service", "conmon", None, 2_000),
    300: ("/system.slice/docker-abc.scope", "postgres", None, 300_000),
    301: ("/system.slice/docker.service", "dockerd", None, 100_000),
    400: (
        f"{USER}/app.slice/app-org.gnome.Terminal.slice/vte-spawn-0123abcd-1111-2222-3333-444455556666.scope",
        "java",
        800_000,
        None,
    ),
    500: ("/init.scope", "systemd", None, 12_000),
    2: ("/", "kthreadd", None, None),
    600: (
        f"{USER}/app.slice/snap.firefox.firefox-0a1b2c3d-1111-2222-3333-444455556666.scope",
        "firefox",
        700_000,
        None,
    ),
    700: (f"{USER}/session.slice/org.gnome.Shell@wayland.service", "gnome-shell", 400_000, None),
    800: ("/user.slice/user-1000.slice/session-2.scope", "sshd", None, 5_000),
    900: (f"{USER}/user.slice/podman-pause-1234.scope", "catatonit", 1_000, None),
}


def fake_desktop(
    tmp_path: Path,
    docker_answers: bool = True,
    available_kb: int = 11_114_905,
    swap_free_kb: int = 7_864_316,
) -> Desktop:
    proc = tmp_path / "proc"
    proc.mkdir(parents=True)
    (proc / "meminfo").write_text(
        f"MemTotal:       31457280 kB\nMemAvailable:   {available_kb} kB\n"
        f"SwapTotal:       8388604 kB\nSwapFree:        {swap_free_kb} kB\n"
    )
    (proc / "swaps").write_text(
        "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
        "/swap.img                               file\t\t8388604\t\t524288\t\t-2\n"
    )
    for pid, (cgroup, comm, pss, rss) in PROCESSES.items():
        directory = proc / str(pid)
        directory.mkdir()
        (directory / "cgroup").write_text(f"0::{cgroup}\n")
        (directory / "comm").write_text(f"{comm}\n")
        (directory / "status").write_text(f"Name:\t{comm}\n" + (f"VmRSS:\t{rss} kB\n" if rss else ""))
        if pss:
            (directory / "smaps_rollup").write_text(f"Rss:  {pss * 2} kB\nPss:  {pss} kB\n")

    def runner(argv: list[str]) -> tuple[int, str]:
        if argv[0] == "podman":
            return 0, "oracle\t2.4GB / 3.2GB\nlog01\t3.1GB / 5.369GB\nrabbit1\t150.2MB / 536.9MB\n"
        if not docker_answers:
            return 1, "permission denied while trying to connect to the docker API at unix:///x.sock\n"
        if argv[1] == "ps":
            return 0, "registry\t\nhotel-db-1\thotel\nhotel-web-1\thotel\nshop-traefik-1\tshop\n"
        return 0, (
            "shop-traefik-1\t45.5MiB / 29.97GiB\nhotel-db-1\t1.25GiB / 29.97GiB\n"
            "registry\t96MiB / 29.97GiB\nhotel-web-1\t512MiB / 29.97GiB\n"
        )

    return Desktop(tmp_path, runner)


def okd(need: float = 10.5, stopping: Collection[str] = (), running: Collection[str] = ()) -> Starting:
    return Starting("the OKD VM", int(need * GIB), 2 * GIB, stopping, running)


@pytest.mark.parametrize(
    ("cgroup", "comm", "name"),
    [
        (f"{USER}/app.slice/app-gnome-google\\x2dchrome-4321.scope", "chrome", "google-chrome"),
        (f"{USER}/app.slice/app-gnome-code-12.scope", "code", "code"),
        (f"{USER}/app.slice/app-flatpak-com.spotify.Client-99.scope", "spotify", "com.spotify.Client"),
        (f"{USER}/session.slice/org.gnome.Shell@wayland.service", "gnome-shell", "org.gnome.Shell"),
        # An app the Shell starts without a unit of its own.
        (f"{USER}/session.slice/org.gnome.Shell@wayland.service", "brave", "brave"),
        (
            f"{USER}/app.slice/ptyxis-spawn-0123abcd-1111-2222-3333-444455556666.scope",
            "vim",
            "terminal sessions",
        ),
        (
            f"{USER}/app.slice/snap.firefox.firefox-0a1b2c3d-1111-2222-3333-444455556666.scope",
            "firefox",
            "firefox (snap)",
        ),
        ("/init.scope", "systemd", "systemd"),
        ("/", "bash", "bash"),
        ("/system.slice/docker.service", "dockerd", "docker"),
    ],
)
def test_processes_are_named_after_their_app(cgroup: str, comm: str, name: str) -> None:
    assert memory.app_name(cgroup, comm) == name


def test_the_report_counts_containers_and_apps_apart(tmp_path: Path) -> None:
    lines = memory.report(fake_desktop(tmp_path))
    text = "\n".join(lines)

    assert lines[0] == "memory   30.0 GiB in all, 10.6 available, 19.4 in use"
    assert "swap     /swap.img (file) 8.0 GiB, 0.5 used" in lines
    assert "lab      5.3 GiB in 3 containers" in lines
    assert "          2.38  google-chrome" in lines  # PSS of one process, RSS of the other
    assert "terminal sessions (java)" in text
    assert "          0.10  docker (dockerd)" in lines
    assert "podman (conmon, pasta and the lab's units)" in text
    assert "postgres" not in text  # inside a Docker container, counted by docker
    assert "kthreadd" not in text
    assert lines[-1].startswith("rest     ")


def test_the_report_names_what_stops_each_docker_project(tmp_path: Path) -> None:
    lines = memory.report(fake_desktop(tmp_path))
    docker = lines.index("docker   1.9 GiB in 4 containers; what stops them, by project:")
    assert lines[docker + 1 : docker + 4] == [
        "          1.75  docker compose -p hotel stop",
        "          0.09  docker stop registry",  # started without Compose
        "          0.04  docker compose -p shop stop",
    ]


def test_the_report_says_which_tool_did_not_answer(tmp_path: Path) -> None:
    desktop = fake_desktop(tmp_path, docker_answers=False)
    (tmp_path / "proc/swaps").write_text("Filename Type Size Used Priority\n")

    lines = memory.report(desktop)

    assert "swap     none" in lines
    assert any(line.startswith("docker   docker did not answer: permission denied") for line in lines)

    without_podman = Desktop(tmp_path, lambda argv: (127, "No such file or directory: 'podman'\n"))
    assert "lab      podman did not answer: No such file or directory: 'podman'" in memory.report(
        without_podman
    )


def test_zram_is_named_as_such(tmp_path: Path) -> None:
    desktop = fake_desktop(tmp_path)
    (tmp_path / "proc/swaps").write_text(
        "Filename Type Size Used Priority\n/dev/zram0 partition 15728636 0 100\n"
    )
    assert "swap     /dev/zram0 (zram) 15.0 GiB, 0.0 used" in memory.report(desktop)


def test_the_guard_lets_the_vm_start_with_room_to_spare(tmp_path: Path) -> None:
    code, lines = memory.guard(fake_desktop(tmp_path, available_kb=14 * 2**20), okd())
    assert code == 0
    assert lines == ["14.0 GiB available: the OKD VM takes 10.5 GiB and 3.5 GiB stays free"]


def test_the_guard_refuses_and_shows_what_uses_memory(tmp_path: Path) -> None:
    code, lines = memory.guard(fake_desktop(tmp_path), okd())
    assert code == 1
    assert lines[0] == (
        "Only 10.6 GiB is available. The OKD VM needs 10.5 GiB, and 2.0 GiB should stay free beside it,"
        " so free 2.0 GiB first. What uses memory now:"
    )
    assert "lab      5.3 GiB in 3 containers" in lines
    assert "          1.75  docker compose -p hotel stop" in lines


def test_freeing_what_the_guard_asks_for_is_enough(tmp_path: Path) -> None:
    # 10 MiB short, which would round to 0.0.
    short = fake_desktop(tmp_path / "short", available_kb=12_790 * 2**10)
    assert "so free 0.1 GiB first" in memory.guard(short, okd())[1][0]
    freed = fake_desktop(tmp_path / "freed", available_kb=12_800 * 2**10)
    assert memory.guard(freed, okd())[0] == 0


def test_a_nearly_full_swap_asks_for_more_room(tmp_path: Path) -> None:
    # 13 GiB available would do, but only 0.5 GiB of swap is left to fall back on.
    short = fake_desktop(tmp_path / "short", available_kb=13 * 2**20, swap_free_kb=2**19)
    code, lines = memory.guard(short, okd())
    assert code == 1
    assert lines[0] == (
        "Only 13.0 GiB is available, and swap has 0.5 GiB left. The OKD VM needs 10.5 GiB, and 4.0 GiB of"
        " memory and swap together should stay free beside it, so free 1.0 GiB first. What uses memory now:"
    )

    enough = fake_desktop(tmp_path / "enough", available_kb=14 * 2**20, swap_free_kb=2**19)
    assert memory.guard(enough, okd())[0] == 0


def test_a_container_that_stops_first_gives_its_memory_to_the_vm(tmp_path: Path) -> None:
    desktop = fake_desktop(tmp_path)

    code, lines = memory.guard(desktop, okd(stopping=["log01"]))
    assert code == 0
    assert lines == [
        "13.5 GiB available once log01 stops (2.9 GiB): the OKD VM takes 10.5 GiB and 3.0 GiB stays free"
    ]

    code, lines = memory.guard(desktop, okd(12, stopping=["log01", "rabbit1"]))
    assert code == 1
    assert lines[0].startswith("Only 13.6 GiB is available once log01 and rabbit1 stop (3.0 GiB). The OKD VM")
    assert "so free 0.4 GiB first" in lines[0]


def test_a_container_that_does_not_run_gives_nothing(tmp_path: Path) -> None:
    code, lines = memory.guard(fake_desktop(tmp_path), okd(stopping=["mon01"]))
    assert code == 1
    assert lines[0].startswith("Only 10.6 GiB is available. The OKD VM")


def test_what_runs_already_is_not_asked_for_again(tmp_path: Path) -> None:
    # 5.3 of the lab's 10 GiB are in use: oracle, log01 and rabbit1 run, mon01 does not.
    lab = ["oracle", "log01", "rabbit1", "mon01"]

    def start(headroom: int) -> Starting:
        return Starting("the lab", 10 * GIB, headroom * GIB, running=lab)

    desktop = fake_desktop(tmp_path, available_kb=7 * 2**20)
    assert memory.guard(desktop, start(2)) == (
        0,
        ["7.0 GiB available: the lab takes 4.7 GiB more and 2.3 GiB stays free"],
    )
    code, lines = memory.guard(desktop, start(3))
    assert code == 1
    assert lines[0].startswith(
        "Only 7.0 GiB is available. The lab needs 4.7 GiB more, and 3.0 GiB should stay free beside it"
    )


def test_a_part_of_the_lab_that_uses_more_than_expected_needs_nothing_more(tmp_path: Path) -> None:
    desktop = fake_desktop(tmp_path, available_kb=3 * 2**20)
    start = Starting("the lab", 2 * GIB, 2 * GIB, running=["log01"])
    assert memory.guard(desktop, start) == (
        0,
        ["3.0 GiB available: the lab takes 0.0 GiB more and 3.0 GiB stays free"],
    )


def with_swapped(desktop: Desktop, swapped: str | None) -> Desktop:
    """The desktop with log01 in a cgroup that has this much in swap."""
    scope = f"{USER}/user.slice/libpod-0a1b.scope"
    cgroup = desktop.root / "sys/fs/cgroup" / scope.lstrip("/")
    cgroup.mkdir(parents=True)
    if swapped is not None:
        (cgroup / "memory.swap.current").write_text(swapped)

    def runner(argv: list[str]) -> tuple[int, str]:
        assert argv[:3] == ["podman", "container", "inspect"]
        return (0, f"{scope}\n") if argv[-1] == "log01" else (125, "no such container")

    return Desktop(desktop.root, runner)


@pytest.mark.parametrize(
    ("available_gib", "swapped_gib", "code"),
    [(5.0, 0.0, 0), (5.0, 3.9, 0), (5.0, 4.1, 1), (0.9, 0.0, 1), (1.0, 0.0, 0)],
)
def test_a_container_stops_cleanly_only_with_room_for_what_it_has_in_swap(
    tmp_path: Path, available_gib: float, swapped_gib: float, code: int
) -> None:
    desktop = fake_desktop(tmp_path, available_kb=int(available_gib * 2**20))
    desktop = with_swapped(desktop, f"{int(swapped_gib * GIB)}\n")

    got, lines = memory.stoppable(desktop, "log01")

    room = "too little" if code else "room"
    assert got == code
    assert lines == [
        f"log01 has {swapped_gib:.1f} GiB in swap, and {available_gib:.1f} GiB of memory is available:"
        f" {room} for a clean stop"
    ]


@pytest.mark.parametrize(("container", "swapped"), [("log01", None), ("log01", "max\n"), ("gone", "0\n")])
def test_swap_that_cannot_be_read_is_named_as_unknown(
    tmp_path: Path, container: str, swapped: str | None
) -> None:
    desktop = with_swapped(fake_desktop(tmp_path), swapped)

    code, lines = memory.stoppable(desktop, container)

    assert code == 0
    assert lines[0].startswith(f"{container} has an unknown amount in swap, and 10.6 GiB of memory")


def test_main_prints_what_each_command_finds(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    desktop = fake_desktop(tmp_path)
    assert memory.main(["report"], desktop) == 0
    assert capsys.readouterr().out.startswith("memory   30.0 GiB in all")
    assert memory.main(["guard", "--need-mib", "10752", "--headroom-mib", "2048"], desktop) == 1
    assert memory.main(["guard", "--need-mib", "1024", "--headroom-mib", "0"], desktop) == 0
    sizes = ["--need-mib", "10752", "--headroom-mib", "2048"]
    assert memory.main(["guard", *sizes, "--stopping", "log01"], desktop) == 0
    capsys.readouterr()
    assert memory.main(["guard", "--for", "log01", "--need-mib", "4096", "--headroom-mib", "0"], desktop) == 0
    assert capsys.readouterr().out == "10.6 GiB available: log01 takes 4.0 GiB and 6.6 GiB stays free\n"
    assert memory.main(["guard", *sizes, "--running", "log01", "--running", "oracle"], desktop) == 0
    assert "the OKD VM takes 5.4 GiB more" in capsys.readouterr().out
    assert memory.main(["stoppable", "log01"], with_swapped(desktop, "0\n")) == 0
    assert capsys.readouterr().out.endswith("room for a clean stop\n")


@pytest.mark.parametrize(
    "args",
    [
        ["--need-mib", "0", "--headroom-mib", "2048"],
        ["--need-mib", "10752", "--headroom-mib", "-1"],
        ["--need-mib", "10752", "--headroom-mib", "2048", "--for", ""],
    ],
)
def test_main_refuses_nonsense(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        memory.main(["guard", *args])
    assert "--need-mib must be positive" in capsys.readouterr().err


def test_commands_that_cannot_run_report_why() -> None:
    code, text = memory.run(["/nonexistent/podman", "stats"])
    assert code == 127
    assert "No such file" in text
    assert memory.run(["sh", "-c", "echo out; echo err >&2; exit 3"]) == (3, "err\n")
    assert memory.run(["sh", "-c", "echo fine"]) == (0, "fine\n")
