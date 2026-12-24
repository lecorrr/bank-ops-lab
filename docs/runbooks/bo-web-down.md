# bo-web does not answer through the edge

Zabbix asks each edge once a minute for the readiness of bo-web and of the back office, under the public
name and with the certificate verified, as a client would. After three answers other than 200 it alerts,
and the alert ends with the last status.

## What the status says

| Status | Where to look |
|---|---|
| 0 | no connection, or no answer within five seconds: Nginx is down, or its certificate does not verify |
| 404, 503 | Nginx and Traefik work, and Traefik has no node that is ready |
| 502, 504 | a node counts as ready and does not answer: look at its WildFly |

A client can get two more. 429 means more than 20 requests a second from one address, and 504 for an upload
means that it waited longer than 30 seconds, most likely for a lock in the database.

## Status 0

```bash
curl -v --cacert ~/.local/share/bank-ops-lab/pki/ca.crt https://bo.localhost:8443/bo-web/health/ready
podman exec edge01 systemctl status nginx
```

A certificate that does not verify: [edge-certificate.md](edge-certificate.md). An Nginx that does not
start says why in `podman exec edge01 nginx -t`.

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

  If it is not, `journalctl --user -u oracle` says why. If it is, every connection of the pool is in use. The
  pool has 20 per node, and a request that waits for a lock keeps its connection:
  [database-locks.md](database-locks.md). Both nodes at once points to the database, not to WildFly, and
  restarting WildFly will not help.
- **No answer**: `podman exec app01 systemctl status wildfly`, then its journal.
- **`"status":"UP"`**, and Traefik still has no node: a deployment that was interrupted has left the node
  drained. Run it again, or `make rollback ENV=prod`; both bring drained nodes back. Traefik's own view is
  on http://127.0.0.1:8088/dashboard/.

## Check

`make smoke ENV=prod`. After a repair Consul needs up to ten seconds to see a node as ready again, and
Traefik a few more.
