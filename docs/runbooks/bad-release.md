# Something fails since a deployment

A release passes when both applications answer, a payment goes through, and its file, sent a second time, brings
the same payment back. Everything else in it can still be broken, and then a client finds out first.

Zabbix: "Clients get errors" counts the answers of 500 and above at the edge, and comes when they are more than 5%
of the last five minutes while bo-web and the back office are ready. It can have other reasons than a release, and
the log of the application has the right one.

## Is it the release

```bash
make releases
```

Compare the time of the last deployment with the first error. What does the release say that it changes?

```bash
cat ~/.local/share/bank-ops-lab/releases/test/RELEASE_NOTES.md
```

Grafana marks deployments in its graphs, and Kibana has the errors with their stack traces, in the data view of
the environment:

```text
service.name : wildfly and log.level : ERROR
```

bo-web answers 503 for every error of the database, so what the client got does not say much. The log does
([how to read it](README.md#ways-in)):

- An SQL statement that Oracle does not accept (ORA-00904, ORA-00942, ORA-00933), a `NullPointerException`: a
  mistake in the application. Nothing in the lab repairs it. Go back.
- ORA-12541, ORA-01017, a pool without connections, ORA-01653: the database or the way to it. The release may
  have nothing to do with it: [bo-web-down.md](bo-web-down.md), [tablespace-full.md](tablespace-full.md).

Do the same request again yourself before and after going back, so that you know it was the release.

## Go back

```bash
make rollback ENV=test
```

It takes about two minutes, installs the release before and sends a payment through it. The database keeps the
newer schema, which the older release works with ([releases.md](../releases.md)). Read the release notes first:
if clients already use something new, going back takes it away from them, and waiting for a corrected release
may be the smaller harm.

## Then

- Report it to the vendor with the version, the time, the request that fails, and the error from the log.
- Prod does not take a release that was taken back on test, and needs none of this. If it is in prod already,
  go back there as well.
- Ask what would have caught it. A request that the smoke test does not send is one that it could.

## Check

The request that failed works again, and `make releases` shows the old release.
