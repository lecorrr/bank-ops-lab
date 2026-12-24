# The desktop froze when log01 started again

2026-12-22.

| | |
|---|---|
| Environment | the whole desktop, and the lab with it |
| Noticed | at once: neither the mouse nor the keyboard did anything |
| First alert | none, since Zabbix runs on the same desktop |
| Over | 19:43, about four minutes after it began |
| Lost | every open program; the databases recovered as after a power cut |

## Timeline

- 19:39 OKD has been switched off, and log01, the largest host, starts again. It takes about 4 GiB. Soon after,
  the desktop no longer reacts.
- 19:43 Alt+PrtSc+E ends every program at once, and the desktop answers.
- 20:08 The journal has the peak memory of every service and program that ended at 19:43.
- 20:43 log01 starts only when it fits.

## Cause

`make okd-up` started OKD only when there was room. `make okd-down` did not ask the same about log01, because it
only brought back what had been running before. Meanwhile other programs had grown into that room, an editor to
12 GiB and a browser to 8. At its peak the session held 26 of the desktop's 30 GiB, and 7 of its 8 GiB of swap.
With swap nearly full the kernel can hardly move anything out, and programs wait for memory instead of running.

systemd-oomd, which is there to end one program before it comes to that, was running and had no group of
processes to watch. Ubuntu puts your session on its list at boot. The session has a systemd of its own, and on
each `systemctl --user daemon-reload` that one reports that its root slice asks for nothing. The root slice is the
same group of processes, so the session is off the list again. The lab reloads on every `make site`.

## How it was found

systemd writes the peak memory and swap of each unit into the journal when the unit ends. Alt+PrtSc+E had ended
all of them in the same second, so one second of the journal had the whole picture. Without that, a freeze
leaves nothing: the log just stops.

## Repair

Alt+PrtSc+E asks every process to end, which gave the memory back and let the file systems finish their writes.
The power button would have ended the freeze as well, and the databases with it.

## What changes

- [x] log01 starts under the same rule as OKD: its memory and 2 GiB more have to be available, and 4 GiB of
      memory and swap together have to remain. Otherwise it stays off, and the message says how much to free
      (0e834a4).
- [x] The message lists what uses the memory, each Docker project as the command that stops it (0e834a4).
- [x] `make lab` and `make up` start nothing that does not fit either (d682931).
- [x] systemd-oomd watches the programs of the session. The root slice now asks for what Ubuntu asks for, so a
      reload changes nothing (`roles/lab_prereqs`), and Oracle is the last that it would end.
