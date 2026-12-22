"""okd-memory against a fake /proc tree and fake podman and docker."""

from __future__ import annotations

from pathlib import Path

import pytest

from okdtools import memory
from okdtools.memory import Desktop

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


def fake_desktop(tmp_path: Path, docker_answers: bool = True, available_kb: int = 11_114_905) -> Desktop:
    proc = tmp_path / "proc"
    proc.mkdir(parents=True)
    (proc / "meminfo").write_text(f"MemTotal:       31457280 kB\nMemAvailable:   {available_kb} kB\n")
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
        if docker_answers:
            return 0, "comeby-traefik\t45.5MiB / 29.97GiB\nsiesta-db\t1.25GiB / 29.97GiB\n"
        return (
            1,
            "permission denied while trying to connect to the docker API at unix:///var/run/docker.sock\n",
        )

    return Desktop(tmp_path, runner)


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
    assert "docker   1.3 GiB in 2 containers" in lines
    assert "          2.38  google-chrome" in lines  # PSS of one process, RSS of the other
    assert "terminal sessions (java)" in text
    assert "          0.10  docker (dockerd)" in lines
    assert "podman (conmon, pasta and the lab's units)" in text
    assert "postgres" not in text  # inside a Docker container, counted by docker
    assert "kthreadd" not in text
    assert lines[-1].startswith("rest     ")


def test_the_report_says_why_docker_is_missing(tmp_path: Path) -> None:
    desktop = fake_desktop(tmp_path, docker_answers=False)
    (tmp_path / "proc/swaps").write_text("Filename Type Size Used Priority\n")

    lines = memory.report(desktop)

    assert "swap     none" in lines
    assert any(line.startswith("docker   docker did not answer: permission denied") for line in lines)


def test_zram_is_named_as_such(tmp_path: Path) -> None:
    desktop = fake_desktop(tmp_path)
    (tmp_path / "proc/swaps").write_text(
        "Filename Type Size Used Priority\n/dev/zram0 partition 15728636 0 100\n"
    )
    assert "swap     /dev/zram0 (zram) 15.0 GiB, 0.0 used" in memory.report(desktop)


def test_the_guard_lets_the_vm_start_with_room_to_spare(tmp_path: Path) -> None:
    code, lines = memory.guard(fake_desktop(tmp_path, available_kb=14 * 2**20), 10752, 2048)
    assert code == 0
    assert lines == ["14.0 GiB available: the OKD VM takes 10.5 and 3.5 stays free"]


def test_the_guard_refuses_and_shows_what_uses_memory(tmp_path: Path) -> None:
    code, lines = memory.guard(fake_desktop(tmp_path), 10752, 2048)
    assert code == 1
    assert lines[0].startswith(
        "Only 10.6 GiB is available. The OKD VM needs 10.5 GiB and 2.0 GiB should stay"
    )
    assert "so free 1.9 GiB first" in lines[0]
    assert "lab      5.3 GiB in 3 containers" in lines


def test_a_container_that_stops_first_gives_its_memory_to_the_vm(tmp_path: Path) -> None:
    desktop = fake_desktop(tmp_path)

    code, lines = memory.guard(desktop, 10752, 2048, ["log01"])
    assert code == 0
    assert lines == [
        "13.5 GiB available once log01 stops (2.9 GiB): the OKD VM takes 10.5 and 3.0 stays free"
    ]

    code, lines = memory.guard(desktop, 12288, 2048, ["log01", "rabbit1"])
    assert code == 1
    assert lines[0].startswith("Only 13.6 GiB is available once log01 and rabbit1 stop (3.0 GiB). The OKD VM")
    assert "so free 0.4 GiB first" in lines[0]


def test_a_container_that_does_not_run_gives_nothing(tmp_path: Path) -> None:
    code, lines = memory.guard(fake_desktop(tmp_path), 10752, 2048, ["mon01"])
    assert code == 1
    assert lines[0].startswith("Only 10.6 GiB is available. The OKD VM")


def test_main_prints_the_report_and_the_guard(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    desktop = fake_desktop(tmp_path)
    assert memory.main(["report"], desktop) == 0
    assert capsys.readouterr().out.startswith("memory   30.0 GiB in all")
    assert memory.main(["guard", "--need-mib", "10752", "--headroom-mib", "2048"], desktop) == 1
    assert memory.main(["guard", "--need-mib", "1024", "--headroom-mib", "0"], desktop) == 0
    sizes = ["--need-mib", "10752", "--headroom-mib", "2048"]
    assert memory.main(["guard", *sizes, "--stopping", "log01"], desktop) == 0


@pytest.mark.parametrize(
    "args", [["--need-mib", "0", "--headroom-mib", "2048"], ["--need-mib", "10752", "--headroom-mib", "-1"]]
)
def test_main_refuses_nonsense_sizes(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        memory.main(["guard", *args])
    assert "--need-mib must be positive" in capsys.readouterr().err


def test_commands_that_cannot_run_report_why() -> None:
    code, text = memory.run(["/nonexistent/podman", "stats"])
    assert code == 127
    assert "No such file" in text
    assert memory.run(["sh", "-c", "echo out; echo err >&2; exit 3"]) == (3, "err\n")
    assert memory.run(["sh", "-c", "echo fine"]) == (0, "fine\n")
