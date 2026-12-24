# Oracle had to recover

"Oracle: It had not been shut down and had to recover", in the first hour after a start. A power cut, a crash or a
kill had ended it. Oracle brings back by itself what was committed and rolls back the rest, so no payment that a
client has had confirmed is lost. The alert does not know what it was, and that is what there is to find out.

## What ended it

Did the desktop go down as well? The last lines before its last start:

```bash
journalctl -b -1 -n 3 --no-pager
```

- **They break off in the middle of something, a few minutes before the lab started again.** A power cut, or a
  desktop that froze. Every other database has recovered as well, and there is nothing to repair.
- **They end with "Journal stopped".** An ordinary shutdown that did not wait for the lab. The service that makes it
  wait is missing or ran out of time ([setup.md](../setup.md), section 7):

  ```bash
  journalctl -b -1 -u "bank-ops-lab-stop@$(id -u)" --no-pager
  ```

- **The desktop was on all the time.** Then Oracle alone has ended, and its unit says how:

  ```bash
  journalctl --user -u oracle --since '-2 h' --no-pager | grep -E 'exited|killed|oom|Stopp|Start'
  ```

  `status=9/KILL` is somebody's kill, or podman's when a stop took over a minute. `oom` means that Oracle had
  reached the 3 GB that its container may use. Anything else is an error of the database itself, and its alert log
  has it:

  ```bash
  podman exec oracle sh -c 'tail -n 200 /opt/oracle/diag/rdbms/free/FREE/trace/alert_FREE.log' | grep -E -A 3 'ORA-|Errors in'
  ```

## Is everything back

```bash
make smoke ENV=prod
make smoke ENV=test
```

Payments that were on their way go on by themselves, because Oracle keeps the event of each one until its payment
has moved ([a payment that does not](stuck-payment.md)).

If it happens again without a power cut, write it up: something ends the database, and one day it will be at a bad
moment.
