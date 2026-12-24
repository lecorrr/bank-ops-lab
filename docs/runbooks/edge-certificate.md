# The edge certificate

Clients cannot connect, and their programs say "certificate has expired". bo-web and the back office have one
certificate per environment, so operators have the same trouble.

A timer on the desktop renews every certificate of the lab in its last 30 days. If one has expired all the same,
the timer has failed for a month, so there are two things to repair. Zabbix warns 21 days before the end.

## Is it the certificate

What the edge serves, and what the lab has for it:

```bash
openssl s_client -connect 127.0.0.1:8443 -servername bo.localhost < /dev/null 2> /dev/null | openssl x509 -noout -enddate
openssl x509 -noout -subject -enddate -in ~/.local/share/bank-ops-lab/pki/edge-prod.crt
```

- Both are over: nothing has renewed it.
- Only the first is over: it was renewed and never installed.
- Neither is over, and clients still complain: they do not trust the lab CA, or their clock is wrong.

Test's edge is on port 9443 and is called `bo-test.localhost`.

## Repair

```bash
make certificates
```

It issues a new certificate for every one that has less than 30 days left, installs them on the hosts, and
requires both edges to serve theirs. Nginx reloads without breaking open connections. If the edge keeps the old
one, `podman exec edge01 nginx -t` says what Nginx has against the new one.

## Why the timer did not do it

```bash
systemctl --user list-timers lab-certificates.timer
journalctl --user -t lab-certificates -n 60 --no-pager
```

- The list is empty: the timer is off. `systemctl --user start lab-certificates.timer` starts it again, and
  `make lab` installs it where it is missing.
- It runs, and the journal ends with an error: that is the output of `make certificates`, which the timer calls.
- It has not run for days: it starts an hour after the lab does, and the lab was never on for that long.

## Check

The first command shows the new date, `make smoke ENV=prod` passes, which verifies the certificate as a client
does, and the list of timers has a time for the next run.
