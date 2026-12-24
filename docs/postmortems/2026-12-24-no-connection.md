# The certificate of the edge had expired

INC-0002, 2026-12-24. A [drill](../drills.md): the lab caused the incident itself, and the rest is what
happened then.

| | |
|---|---|
| Environment | prod, Business Online 0.2.0 |
| Reported | 03:27, by a client |
| First alert | none |
| Over | 03:29, 2 minutes after it began |

## What the client saw

> Our accounting program does not connect to the bank any more. It says: certificate has expired. Nothing has
> changed on our side.

## Timeline

- 03:27 The edge begins to serve an expired certificate.
- 03:27 The client reports it (INC-0002).
- 03:27 `openssl s_client` shows what the edge serves: a certificate that ended at 00:27. The lab's own store
  has the same one, so nobody has renewed it.
- 03:28 `make lab` issues a new certificate for edge-prod, and for nothing else: all others have more than 30
  days left.
- 03:29 `make hosts` installs it on edge01 and reloads Nginx.
- 03:29 The client is served again.

## Cause

Nginx on the edge served a certificate that had expired. bo-web and the back office share it, so neither the
clients nor the operators could connect.

## How it was found

The client's words named the reason, so the first look went to the certificate. The end date was the same at the
edge and in the lab's store. That ruled out a certificate that had been renewed and never installed, for which
`make hosts` alone would have been enough.

Zabbix had not alerted yet. It waits for three failed checks, a minute apart.

## Repair

A new certificate from the lab's CA, issued by `make lab` and installed by `make hosts`. One signed by hand
would have served the client as well, but the playbooks know the names, the key and the lifetime, and the next
one would again depend on somebody's memory. Nginx reloaded and did not restart, so open connections stayed.

## What changes

- [ ] The alert says why the edge does not answer. The check sees "certificate has expired" and passes on status
      0, the same as for a refused connection or a timeout.
- [x] Certificates renew from a timer. Zabbix warned 30 days before the end, and then somebody had to read it and
      run two commands. Now it warns when the timer has not done it.
