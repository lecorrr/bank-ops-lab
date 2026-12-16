# Setting up the lab

Written for Ubuntu 26.04 on a desktop with 32 GB of RAM. Everything runs as your own user under
rootless Podman; nothing needs root after the packages are installed.

## 1. Prerequisites

```bash
sudo apt install podman make
podman --version                     # 5.x
podman info --format '{{.Host.Security.Rootless}} {{.Host.CgroupVersion}}'   # true v2
java -version                        # 21 or newer, for the Maven build
uv --version                         # https://docs.astral.sh/uv/ if missing
```

### Memory limits

The containers have memory limits, which needs systemd to delegate the memory controller to
your user session. Check:

```bash
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers
```

If `memory` is missing, add the drop-in, then log out and back in:

```bash
sudo mkdir -p /etc/systemd/system/user@.service.d
printf '[Service]\nDelegate=cpu cpuset io memory pids\n' | sudo tee /etc/systemd/system/user@.service.d/delegate.conf
sudo systemctl daemon-reload
```

### Ports

The lab publishes loopback ports 1521, 2201 to 2205, 5672, 5673, 8088, 8089, 8443, 8500, 8501,
9443, 9990 to 9992, 15672, 15673, 18080 and 18081. Docker can keep running; the first playbook
stops with the port and the command to find its owner if something already listens there.

## 2. Build and run

```bash
cd ~/projects/bank-ops-lab
make site
```

`make site` builds the WARs and runs the four playbooks in order (`make lab`, `make middleware`,
`make hosts`, `make apps` run one stage each). The first run downloads about 4 GB and takes 20
to 40 minutes, most of it Oracle creating its two pluggable databases and dnf on the hosts. Later
runs change only what changed.

Then check both environments end to end:

```bash
make smoke ENV=prod
make smoke ENV=test
```

A passing run in prod:

```text
ok   [prod] bo-web and the back office answer through Nginx and Traefik
ok   [prod] uploaded SMOKE-20261216043732: documents [1, 2]
ok   [prod] blocked payee: REJECTED by rule:blocked-payees
ok   [prod] routine payment: MANUAL (Submitted outside business hours), approved as operator1
ok   [prod] routine payment: POSTED in the core banking simulator as CBS-00000001
```

Prod holds payments submitted outside 08:00 to 20:00 Kyiv time for review, so outside those
hours the smoke test approves the routine payment as `operator1`. Test has no such rule, and
there the payment goes straight to POSTED.

## 3. Where things are

Generated once per machine, never in the repository:

| Path under `~/.local/share/bank-ops-lab` | What |
|---|---|
| `secrets/` | every password and token, one file each, mode 0600 |
| `pki/ca.crt` | the lab CA; trust it in the browser to open the edge without warnings |
| `ssh/id_ed25519`, `known_hosts` | Ansible's key for the hosts and their pinned host keys |
| `downloads/` | WildFly, Tomcat, the Oracle driver and Traefik, checked against their checksums |

| Open | Log in with |
|---|---|
| https://backoffice.localhost:8443/backoffice/ | `operator1`, password in `secrets/prod-operator1` |
| http://127.0.0.1:15672 (RabbitMQ) | `bankops-admin`, `secrets/prod-rabbitmq-admin` |
| http://127.0.0.1:8500/ui (Consul) | token in `secrets/prod-consul-management` |
| http://127.0.0.1:8088/dashboard/ (Traefik) | no login, loopback only |
| http://127.0.0.1:9990 (WildFly on app01) | `admin`, `secrets/prod-wildfly-admin` |

The test environment uses the `test-` files and the ports in [ARCHITECTURE.md](../ARCHITECTURE.md).
To trust the CA in Chrome on Linux:

```bash
certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n bank-ops-lab -i ~/.local/share/bank-ops-lab/pki/ca.crt
```

Upload a document by hand, as client 40000001:

```bash
S=~/.local/share/bank-ops-lab
curl --cacert $S/pki/ca.crt -H "Authorization: Bearer $(cat $S/secrets/prod-client-40000001)" \
     -H 'Content-Type: application/xml' --data-binary @payment.xml \
     https://bo.localhost:8443/bo-web/api/v1/documents
```

## 4. Day to day

```bash
systemctl --user list-units 'oracle*' 'rabbit*' 'consul*' 'cbs-sim-*' 'b2-*'
journalctl --user -u b2-worker-prod -f           # JSON log lines
podman ps --format '{{.Names}}\t{{.Status}}'
podman exec -it app01 journalctl -u wildfly -f   # a service on a host
podman exec -it edge01 tail -f /var/log/nginx/bankops_access.json
```

After a reboot or a power cut everything comes back by itself: lingering keeps your user
services running without a login, Quadlet units start with the user session, and
`podman-restart.service` starts the hosts. The hosts are up long before Oracle has opened its
databases, so for a minute or two bo-web and the back office report not ready and Traefik keeps
them out. `make smoke` then tells you whether it all works again.

After changing code, `make apps` rebuilds and redeploys: bo-web one node at a time, the B2
images only if they changed.

The hosts are created once and only started afterwards, so a new port or memory limit in the
inventory needs the host recreated: `podman rm -f app01`, then `make lab hosts apps`.

## 5. Starting over

```bash
systemctl --user stop 'b2-*' 'cbs-sim-*' 'rabbit*' 'consul*' oracle
podman rm -f edge01 app01 app02 bo01 test01
rm ~/.config/containers/systemd/{oracle,rabbit*,consul*,cbs-sim-*,b2-*}.container
systemctl --user daemon-reload
podman volume ls -q | grep '^bankops-' | xargs -r podman volume rm
podman secret ls --format '{{.Name}}' | grep '^bankops-' | xargs -r podman secret rm
podman network rm bankops-prod bankops-test
rm -rf ~/.local/share/bank-ops-lab
```

## Troubleshooting

- **The middleware playbook waits on Oracle for minutes.** Expected on the first start; follow
  it with `journalctl --user -u oracle -f`.
- **A RabbitMQ node does not join.** `podman exec rabbit1 rabbitmq-diagnostics cluster_status`.
  The nodes start together on purpose; a node started alone waits for its peers.
- **Consul shows no services.** `podman exec app01 consul members` needs a token:
  `podman exec -e CONSUL_HTTP_TOKEN=$(cat ~/.local/share/bank-ops-lab/secrets/prod-consul-management) app01 consul members`.
- **AppArmor denials for `unix-chkpwd` or `rsyslogd` in `journalctl -k`.** Ubuntu applies some of
  its AppArmor profiles to binaries inside rootless containers by their path. The host image
  accounts for both (see the note in `infra/images/ol9-host/Containerfile`); hosts created from an
  older image need `podman rm -f` and a new run.
- **A host's SSH key changed.** The host was recreated; the lab playbook pins the new key. If
  you recreated it by hand, run `make lab` again.
