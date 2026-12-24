# bo-web does not answer through the edge

Zabbix asks each edge once a minute for the readiness of bo-web and of the back office, under the public
name and with the certificate verified, as a client would. After three answers other than 200 it alerts,
and the alert ends with the reason.

## What the reason says

| Reason | Where to look |
|---|---|
| certificate has expired, or anything else about a certificate | [edge-certificate.md](edge-certificate.md) |
| Connection refused, no answer within 5 seconds | Nginx is down or hangs |
| HTTP status 503 | Nginx and Traefik work, and Traefik has no node that is ready |
| HTTP status 502 or 504 | a node counts as ready and does not answer: look at its WildFly |

A client can get one more: 429 means more than 20 requests a second from one address.

## Nginx does not answer

```bash
curl -v --cacert ~/.local/share/bank-ops-lab/pki/ca.crt https://bo.localhost:8443/bo-web/health/ready
podman exec edge01 systemctl status nginx
```

An Nginx that does not start says why in `podman exec edge01 nginx -t`.

## No node is ready

Ask the nodes themselves:

```bash
podman exec app01 curl -s http://127.0.0.1:8080/bo-web/health/ready
podman exec app02 curl -s http://127.0.0.1:8080/bo-web/health/ready
```

- **`"database":"DOWN"`**: WildFly runs and gets no connection, in its log IJ000453. Is Oracle there?

  ```bash
  systemctl --user is-active oracle oracle-ready
  ```

  If it is not, `journalctl --user -u oracle` says why. If it is, every connection of the node's pool is in use.
  That should not last, because a statement gives up after five seconds, and uploads get 12 of the 20 connections.
  Both nodes at once points to the database, not to WildFly, and restarting WildFly will not help: look at what
  [the sessions wait for](database-locks.md).
- **No answer**: `podman exec app01 systemctl status wildfly`, then its journal.
- **`"status":"UP"`**, and Traefik still has no node: a deployment that was interrupted has left the node
  drained. Run it again, or `make rollback ENV=prod`; both bring drained nodes back. Traefik's own view is
  on http://127.0.0.1:8088/dashboard/.

## Check

`make smoke ENV=prod`. After a repair Consul needs up to ten seconds to see a node as ready again, and
Traefik a few more.
