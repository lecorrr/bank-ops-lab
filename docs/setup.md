# Setting up the lab

Written for Ubuntu 26.04 on a desktop with 32 GB of RAM. Everything runs as your own user under
rootless Podman; nothing needs root after the packages are installed.

## 1. Prerequisites

```bash
sudo apt install podman make
podman --version                     # 5.x
podman info --format '{{.Host.Security.Rootless}} {{.Host.CgroupVersion}}'   # true v2
uv --version                         # https://docs.astral.sh/uv/ if missing
```

Building the applications yourself (`make build`, `make package`) also takes a JDK, 21 or newer. The
lab does not need it: it installs published releases.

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

When the desktop's own memory runs out, systemd-oomd ends the program that wants the most, instead of letting
everything freeze. Ubuntu has it installed, and `make lab` keeps your session on its list, which every
`systemctl --user daemon-reload` would empty otherwise. This prints one line when it watches you:

```bash
oomctl | grep "user@$(id -u)"
```

If it does not, look at `systemctl status systemd-oomd`; the package has the same name.

### Ports

The lab publishes loopback ports 1521, 2201 to 2207, 5672, 5673, 8088, 8089, 8090, 8443, 8500,
8501, 9443, 9990 to 9992, 15601, 15672, 15673, 18025, 18080, 18081 and 19200. Docker can keep
running; the first playbook stops with the port and the command to find its owner if something
already listens there.

OKD, when it runs, adds 443, 2222, 6443 and 18480 on loopback. While its VM boots, CRC opens 443
and 18480 on every interface for up to two seconds, so nothing else may listen on those two at
all; `make okd-up` names whatever does.

### Memory maps

Elasticsearch on log01 needs the kernel to allow at least 262144 memory maps per process, a
limit a container cannot change. Ubuntu has set 1048576 since 23.10; `make lab` checks it and
prints the fix if it is lower:

```bash
sysctl vm.max_map_count
```

## 2. Build and run

```bash
git clone https://github.com/lecorrr/bank-ops-lab.git
cd bank-ops-lab
make site
```

`make site` runs the six playbooks in order (`make lab`, `make middleware`, `make hosts`, `make apps`,
`make logging`, `make monitoring` run one stage each). The first run downloads about 11 GB. On a desktop
with 24 threads and a fast line it took 23 minutes. Later runs change only what changed.

Both environments start with the release of Business Online that `versions.yml` names, a signed
package from this repository's releases page. [releases.md](releases.md) says how to install the next
one, and how to go back.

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

## 3. Monitoring

mon01 runs Zabbix 7.0 LTS: the server, its PostgreSQL database and the frontend at
http://127.0.0.1:8090. Every host, mon01 included, runs Zabbix agent 2 in active mode: the agent
connects to the server over TLS with a pre-shared key and listens on no port. On first contact
it registers itself, and its host metadata (environment and roles) decides its host group and
templates, so a new host needs no work in the frontend. The Java servers, the RabbitMQ and Consul
clusters and nodes, the Oracle database and each environment's payment workflow are hosts of their
own, which Ansible creates. Each edge host also checks bo-web and the back office through its own
Nginx, as a client would. mon01's agent runs the Oracle checks, through Oracle Instant Client, and
answers its own server for them on loopback. `make monitoring` runs those checks once itself and
prints what waits at each stage of the payment flow, then waits until every host reports and every
check has a value.

Problems from Warning up go to the on-call user, by mail to Mailpit (the lab's stand-in mail
server, http://127.0.0.1:18025) and to Telegram once a bot is connected:

1. In Telegram, create a bot with @BotFather and copy the token it gives you.
2. Run `make telegram`. It asks for the token without showing it, waits for you to send the bot
   a message, answers in that chat, and saves the token and the chat id in `secrets/`.
3. Run `make monitoring` to hand both to Zabbix.

To try delivery without waiting for a real problem, open Alerts > Media types in the frontend
and use Test next to Email or Telegram.

Grafana runs on mon01 as well, at http://127.0.0.1:8090/grafana/, as `admin` with the password in
`secrets/grafana-admin`. The folder **bank-ops-lab** holds the overview dashboard: the problems
Zabbix has open, then for the environment you pick, the payment flow, the edge's requests and
latency, errors by service with the latest error records, and the log pipeline. Its data sources
and dashboards come from the repository and are read-only in Grafana; to change a dashboard, edit
a copy, export it as JSON into `infra/ansible/roles/grafana/files/dashboards` and run
`make monitoring`.

Only the lab's own checks use the bank, so the graphs are nearly empty. `make traffic` sends payments from both
clients for half an hour, and an operator who decides the large ones; `MINUTES=5` and `ENV=test` change that.

## 4. Logs

log01 runs Elasticsearch, Kibana and Logstash, and every environment host runs Filebeat, which
sends the host's logs to Logstash. The desktop's services log to your journal, and the
`filebeat-desktop` container sends their logs under the host name `desktop`. Kibana is at
http://127.0.0.1:15601, as `elastic` with the password in `secrets/elasticsearch-elastic`; in
Discover, pick the data view **bank-ops-lab prod logs** or **bank-ops-lab test logs**.

| Dataset | What | Hosts |
|---|---|---|
| `bankops.nginx` | Nginx access log | edge01, test01 |
| `bankops.traefik` | Traefik's access log and its own messages | edge01, test01 |
| `bankops.wildfly` | WildFly and bo-web | app01, app02, test01 |
| `bankops.apache` | Apache access log; `user.name` is the operator | bo01, test01 |
| `bankops.tomcat` | Tomcat and the back office | bo01, test01 |
| `bankops.consul` | the Consul agent, and the Consul servers | every environment host, desktop |
| `bankops.b2` | B2's relay and worker | desktop |
| `bankops.cbssim` | the core banking simulator | desktop |
| `bankops.rabbitmq` | the RabbitMQ nodes | desktop |

Each dataset has a data stream per environment, `logs-<dataset>-<environment>`, kept for about a
week. Nginx gives every request an ID and returns it in `X-Request-Id`; Traefik and Apache log it
too, so one query in Discover follows a request through the edge:

```bash
S=~/.local/share/bank-ops-lab
curl -s -o /dev/null -D - --cacert $S/pki/ca.crt https://bo.localhost:8443/bo-web/health/ready | grep -i x-request-id
```

```text
http.request.id : "<the ID>"
service.name : wildfly and log.level : ERROR
host.name : desktop and systemd.user_unit : b2-worker-prod.service
```

The node's API is published too, over HTTPS with the lab CA's certificate:

```bash
curl --cacert $S/pki/ca.crt -K <(echo "user = elastic:$(cat $S/secrets/elasticsearch-elastic)") \
     'https://127.0.0.1:19200/_cluster/health?pretty'
```

Zabbix raises a problem when logs stop arriving: Filebeat's problems show on the host that holds
the logs (the desktop's on the host **Desktop Filebeat**), Logstash's on log01, and each
problem's description names the log to read first.

## 5. OKD, on demand

OKD 4.22 runs as a single node in a VM that CRC 2.64.0 manages. It is not part of `make site` and
does not start at boot: the VM needs at least 10.5 GiB and keeps all of it while it runs, so it
runs while you work with it.

Once per desktop, install libvirt, QEMU and the VM's firmware, then let CRC prepare the host:

```bash
sudo apt install libvirt-daemon-system libvirt-clients qemu-system-x86 ovmf acl
make okd-setup
```

`make okd-setup` downloads CRC, writes its settings and runs `crc setup`, which asks for your
password for its own changes: your user joins the libvirt group, the crc binary may open ports
below 1024, /dev/vsock gets a udev rule and its module loads at boot, AppArmor's libvirt template
gets a line for CRC's disk images, and a setuid helper in `~/.crc/bin` keeps the cluster's names
in /etc/hosts. The first run stops and asks you to log in again: reboot instead, so that your user
services get the libvirt group as well, and run `make okd-setup` once more. That run downloads
the OKD bundle, about 5 GB, and checks its signature.

Then, whenever you need OKD:

```bash
make okd-up      # 10 minutes or more on the first start
make okd-down
```

`make okd-up` makes room first: log01, the largest lab host, stops for as long as OKD runs, and
`make okd-down` starts it again. Filebeat keeps its place in every log until then and sends the
rest afterwards. Zabbix holds its alerts about the logs, for eight hours from `make okd-up` and
for 15 minutes from `make okd-down`. `make lab`, `site`, `hosts`, `logging` and `monitoring` need
log01, so run them after `make okd-down`; `make lab` and `make site` refuse to start beside OKD.
What stops is set by `okd_stopped_hosts` in
`infra/ansible/inventories/lab/group_vars/all/okd.yml`.

OKD starts only when it fits: with log01 stopped, the VM's memory and 2 GiB more have to be
available, and 4 GiB of memory and swap together have to remain beside it. Otherwise
`make okd-up` stops and starts nothing, and lists what uses memory, each Docker project as the
command that stops it. `make okd-down` checks log01's 4 GiB the same way before it starts it. If
they do not fit, log01 stays off until you run `make okd-down` again with more room.

Once OKD runs, `make okd-up` checks that every port CRC forwards listens on loopback only and that
the console answers under a certificate that verifies. Then it puts up the two fences that keep
pods away from the desktop, an AdminNetworkPolicy and an nftables rule on the node, and checks
both from a pod. The first time, it also switches OVN-Kubernetes to local gateway mode, which
restarts its node agent: a few minutes more, once.

Last, it runs bo-web of the test environment on OKD: it builds the image in the cluster from the
same WAR the hosts run, deploys it in two pods, and checks through OKD's router that they answer
and reach Oracle. The first build pulls WildFly's image and takes a few minutes; later runs
build only when something in the image changed.

From then on the environment's own address, https://bo-test.localhost:9443, sends bo-web's requests
to the pods. test01's bo-web keeps running on the same database and takes over whenever the pods
are not ready, and when OKD stops. The first time, Traefik on test01 restarts for its new setting,
which interrupts test's edge for two or three seconds. A payment through the edge, and one through
OKD's router alone:

```bash
make smoke ENV=test
make okd-smoke
```

| Open | Log in with |
|---|---|
| https://console-openshift-console.apps-crc.testing | `kubeadmin`, password in `secrets/okd-kubeadmin` |
| `oc` on the desktop | `export KUBECONFIG=~/.crc/machines/crc/kubeconfig`, then `~/.crc/bin/oc/oc`: system:admin |
| https://bo-test.localhost/bo-web/health/ready | nobody: bo-web's readiness on OKD, under the lab CA. The API under `/bo-web/api/v1/` takes a client's token, as on the hosts |

The router's certificates come from OKD's own CA, which `make okd-up` saves; to trust it in
Chrome:

```bash
certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n okd-ingress -i ~/.local/share/bank-ops-lab/okd/ingress-ca.crt
```

## 6. Where things are

Generated once per machine, never in the repository:

| Path under `~/.local/share/bank-ops-lab` | What |
|---|---|
| `secrets/` | every password and token, one file each, mode 0600 |
| `pki/ca.crt` | the lab CA; trust it in the browser to open the edge without warnings |
| `pki/edge-<env>.crt`, `pki/log01.crt` | the edges' and log01's certificates, valid for 397 days |
| `pki/filebeat-<host>.crt` | each environment host's client certificate, which names the host to Logstash |
| `ssh/id_ed25519`, `known_hosts` | Ansible's key for the hosts and their pinned host keys |
| `downloads/` | WildFly, Tomcat, the Oracle driver, Traefik and CRC, checked against their checksums |
| `okd/` | the unpacked CRC, and OKD's router CA (`ingress-ca.crt`) |
| `bin/` | `crc`, and the lab's `okd-ports` and `okd-memory` |

| Open | Log in with |
|---|---|
| https://backoffice.localhost:8443/backoffice/ | `operator1`, password in `secrets/prod-operator1` |
| http://127.0.0.1:15672 (RabbitMQ) | `bankops-admin`, `secrets/prod-rabbitmq-admin` |
| http://127.0.0.1:8500/ui (Consul) | token in `secrets/prod-consul-management` |
| http://127.0.0.1:8088/dashboard/ (Traefik) | no login, loopback only |
| http://127.0.0.1:9990 (WildFly on app01) | `admin`, `secrets/prod-wildfly-admin` |
| http://127.0.0.1:8090 (Zabbix) | `Admin`, `secrets/zabbix-admin` |
| http://127.0.0.1:8090/grafana/ (Grafana) | `admin`, `secrets/grafana-admin` |
| http://127.0.0.1:15601 (Kibana) | `elastic`, `secrets/elasticsearch-elastic` |
| http://127.0.0.1:18025 (Mailpit, where alert mail arrives) | no login, loopback only |

The test environment uses the `test-` files and the ports in [ARCHITECTURE.md](../ARCHITECTURE.md).
To trust the CA in Chrome on Linux:

```bash
certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n bank-ops-lab -i ~/.local/share/bank-ops-lab/pki/ca.crt
```

Upload a document by hand, as client 40000001:

```bash
S=~/.local/share/bank-ops-lab
curl --cacert $S/pki/ca.crt -H @<(echo "Authorization: Bearer $(cat $S/secrets/prod-client-40000001)") \
     -H 'Content-Type: application/xml' --data-binary @payment.xml \
     https://bo.localhost:8443/bo-web/api/v1/documents
```

And download yesterday's statement of one of its accounts:

```bash
curl --cacert $S/pki/ca.crt -H @<(echo "Authorization: Bearer $(cat $S/secrets/prod-client-40000001)") \
     https://bo.localhost:8443/bo-web/api/v1/accounts/UA593999990000000002600100001/statements/$(date -d yesterday +%F)
```

## 7. Day to day

When you need the memory for something else:

```bash
make down    # everything off, OKD too, and it stays off after a reboot
make up      # everything on again, once it answers
```

`make down` stops the hosts, then the services. While a host shuts down, what it has in swap comes
back into memory. So the hosts stop together only when all of that fits, otherwise one at a time,
mon01 first so that Zabbix does not alert about the rest; a host that does not fit even alone is
killed, and the next start recovers it as after a power cut. The report at the end says how each one
ended. `make up` starts nothing unless the lab fits, and neither does `make lab`:
the 10 GiB it uses and 2 GiB more have to be available, and 4 GiB of memory and swap together have
to remain beside it. `make up` ends once bo-web and the back office answer in both environments. OKD
stays off until `make okd-up`. `make lab` and `make site` switch the lab on as well.

Both switch one systemd target, on which everything the lab runs on the desktop hangs:

```bash
systemctl --user status bank-ops-lab.target              # is the lab on, and does it start at boot
systemctl --user list-dependencies bank-ops-lab.target   # its parts and their state
```

A timer backs Oracle up once a day, 20 minutes after the lab has started or later, and another restores the
backup every week to prove it:

```bash
make backups                                  # how far back they go, and how the trial restores went
make backup                                   # one now
make copy AT='2026-12-24 14:02'               # the database as it was then, beside the lab
systemctl --user list-timers 'lab-*'
```

All of it is on the same disk as the database. Take a copy along on another one now and then. It is one file,
encrypted with a passphrase that gpg asks for, and holds everything that a new lab needs to be this one again:

```bash
make export TO=/media/$USER/disk
```

And in a new lab, after `make site`:

```bash
make restore FROM=/media/$USER/disk/bank-ops-lab-20261226-1830.tar.gpg
make middleware apps
```

Passwords and certificates are not in the file, as every lab makes its own. So the CA has to be imported into your
browser again (section 6), and Telegram's bot connected again (`make telegram`, then `make monitoring`). A new lab
starts with the release that `versions.yml` names. If the old one had a newer release, install it with
`make deploy`.

And while it runs:

```bash
systemctl --user list-units 'oracle*' 'rabbit*' 'consul*' 'cbs-sim-*' 'b2-*' mailpit
journalctl --user -u b2-worker-prod -f           # JSON log lines
podman ps --format '{{.Names}}\t{{.Status}}'
podman exec -it app01 journalctl -u wildfly -f   # a service on a host
podman exec -it edge01 tail -f /var/log/nginx/bankops_access.json
podman exec -it mon01 tail -f /var/log/zabbix/zabbix_server.log
podman exec -it log01 tail -f /var/log/elasticsearch/bankops-logs.log
podman exec -it log01 tail -f /var/log/logstash/logstash-plain.log
podman exec -it edge01 journalctl -u filebeat -n 20
```

Run a host's Java tools, such as `logstash-plugin` or `elasticsearch-keystore`, through
`systemd-run`. A process that `podman exec` starts stays in your terminal's cgroup, so the JVM
warns that the container's limits have moved, and Logstash's launcher mistakes that warning for
JVM options and fails with "Could not find or load main class". `systemd-run` starts it in the
host's own systemd:

```bash
podman exec log01 systemd-run --pipe --wait --quiet /usr/share/logstash/bin/logstash-plugin list
```

After a reboot or a power cut everything comes back by itself, unless you switched it off:
lingering keeps your user services running without a login, and `bank-ops-lab.target` starts with
them and brings the Quadlet units and `lab-hosts.service`, which starts the hosts. The hosts are up
long before Oracle has opened its databases, so for a minute or two bo-web and the back office
report not ready and Traefik keeps them out. The B2 services wait for `oracle-ready.service`, which
turns active once Oracle answers its health check; `systemctl --user status oracle-ready` shows
when that was. `make up` waits until all of it answers, and `make smoke` then tells you whether a
payment goes through.

Certificates of the lab CA renew themselves in their last 30 days, all but the CA's own, which is valid for five
years. A timer runs `make certificates` an hour after the lab starts and then every day:

```bash
systemctl --user list-timers lab-certificates.timer                          # when it runs next
journalctl --user -t lab-certificates -g 'first certificate to end' -n 3     # what each run has found
```

An ordinary shutdown would end the lab the way a power cut does: Ubuntu gives your user session 5
seconds (`/usr/lib/systemd/system/user@.service.d/timeout.conf`) and then kills what is left, the
databases among it. A small system service stops the lab first, and the shutdown waits for it:
usually about a minute, eight at most. Install it once:

```bash
sudo install -m 644 infra/systemd/bank-ops-lab-stop@.service /etc/systemd/system/
sudo systemctl enable --now bank-ops-lab-stop@$(id -u)
```

How the hosts ended is in the journal of the boot before. "stopped cleanly" names each one that did:

```bash
journalctl --user -b -1 -t lab-hosts -n 3
```

To remove it again:

```bash
sudo systemctl disable bank-ops-lab-stop@$(id -u)
sudo rm /etc/systemd/system/bank-ops-lab-stop@.service
sudo systemctl daemon-reload
```

OKD's VM does not need it: Ubuntu's `libvirt-guests.service` shuts running VMs down and gives them
two minutes.

A power cut in the middle of a run can also leave the files written in its last half minute
empty. Check the repository first, as a pull just before the cut is the likeliest victim:
`git status --short` should list no changes and `git fsck --no-dangling` should report nothing.
`git restore .` brings back emptied files; corrupt objects mean cloning again. Then run the
interrupted targets again. `make lab` reissues a certificate it cannot read, stops on an empty
secret and names it, and never replaces the CA key. A host whose creation the cut interrupted
may not start: remove it with `podman rm -f <host>` and run `make lab` again. A cut while
`make hosts` unpacks WildFly, Tomcat or Traefik can leave a partial install that later runs take
as done: remove its directory under `/opt` on that host and run `make hosts` again.

OKD:

```bash
systemctl --user status okd okd-ports
journalctl --user -u okd -u okd-ports            # crc start's progress, every port moved
~/.local/share/bank-ops-lab/bin/crc status
~/.local/share/bank-ops-lab/bin/okd-ports check  # CRC's forwards, all on loopback
~/.local/share/bank-ops-lab/bin/okd-memory report
```

bo-web on OKD:

```bash
export KUBECONFIG=~/.crc/machines/crc/kubeconfig PATH=~/.crc/bin/oc:$PATH
oc get pods,deployment,route -n bankops-test
oc logs -n bankops-test -l app.kubernetes.io/name=bo-web --prefix -f   # JSON log lines
oc rollout history deployment/bo-web -n bankops-test
oc get builds,istag -n bankops-build             # the images built so far, by content
systemctl --user status okd-router-test okd-router.socket   # test's way to OKD's router
```

Traefik's dashboard for test, http://127.0.0.1:8089/dashboard/, says who serves bo-web: while it
lists the router `bo-web-test-okd`, the pods do.

The pods run test's release. While OKD runs, `make deploy ENV=test` and `make rollback ENV=test`
replace them too; otherwise the next `make okd-up` does.

An interrupted `make okd-up` can be run again: systemd goes on starting OKD, and the second run
waits for it. After a reboot or a power cut OKD does not come back, as it never starts at boot:
run `make okd-up` again. log01 does come back, with the other hosts; `make okd-down` ends the
hold on its alerts early. test's edge goes back to test01's bo-web by itself. Until the next
`make okd-up` or `make okd-down`, Consul lists bo-web on OKD as failing, and Zabbix says so.

If the VM does not start after a power cut, delete it and let the next start create a new one:
`~/.local/share/bank-ops-lab/bin/crc delete`, then `make okd-up`.

The applications change with their releases ([releases.md](releases.md)): `make deploy` installs one,
`make rollback` goes back, and `make releases` says what each environment runs. `make apps` installs
again what differs from that. After changing the applications' own code, `make package` builds a
package that you can try in test.

A change to WildFly's configuration script restarts WildFly from a clean configuration without
bo-web, so run `make hosts apps` together.

The hosts are created once and only started afterwards, so a new port in the inventory needs the
host recreated: `podman rm -f app01`, then `make lab hosts apps`. `make lab` applies a new memory
limit in place.

## 8. Starting over

```bash
make remove
```

It asks first, then switches everything off and deletes the containers, their volumes, the images built for them, the
passwords, and the units that start the lab. Whatever is not in git goes with it, the payments and their backups
among it. To have them again later, begin with `make export` (section 7).

The images from the internet stay, several GB of them, because other projects may use them too.
`podman image prune --all` removes every image that no container needs. Your browser goes on trusting the CA of the
lab that is gone, until you remove it there as well:

```bash
certutil -d sql:$HOME/.pki/nssdb -D -n bank-ops-lab
```

The small system service that stops the lab before a shutdown may stay for the next lab. Section 7 has the commands
that remove it.

OKD's VM stays. `make okd-setup` in a new lab takes it over, and `make okd-up` gives bo-web there the new password of
the database. If the VM is to go as well, do that first, while there is still a `crc`. `crc cleanup` undoes what
`crc setup` changed, and asks for your password:

```bash
make okd-down
~/.local/share/bank-ops-lab/bin/crc delete
~/.local/share/bank-ops-lab/bin/crc cleanup
```

## Troubleshooting

- **`make okd-up` fails at "Ask for make okd-setup".** The message ends with what `crc setup`
  found missing. "logout, re-login" means the libvirt group is not active yet: reboot, then
  `make okd-setup` again.
- **`make okd-up` fails at "Report what uses the memory OKD needs".** The first line counts what
  log01 gives back already and says how much to free. Below it are the lab's containers, Docker's
  projects and your apps by memory. Each Docker project is the command that stops it, and the
  same command with `start` brings it back.
- **`make okd-up` fails at "Require the ports CRC opens to be free".** The message names the
  address; `sudo ss -ltnp 'sport = :443'` names the program.
- **`make okd-up` fails at "Report why OKD did not start".** The message ends with crc start's own
  lines. "Cannot access storage file" means libvirt-qemu cannot reach the VM's disk: compare
  `getfacl ~ ~/.crc ~/.crc/machines ~/.crc/machines/crc` with the ACLs in ARCHITECTURE.md.
- **The first `make okd-up` after the fences came in waits at "Wait until OVN-Kubernetes' node
  agent runs in local gateway mode".** Expected once: OVN-Kubernetes restarts its node agent to
  route the pods' traffic through the node, a few minutes, during which pods may lose their
  network for a moment. If it fails there, `oc get clusteroperator network` and
  `oc get pods -n openshift-ovn-kubernetes` show where the change stands.
- **`make okd-up` fails at "Require the node's fence in place".** The message quotes node-fence.sh
  from the node. `oc debug node/crc -- chroot /host systemctl status bankops-fence` shows the unit,
  and `oc debug node/crc -- chroot /host nft list table ip bankops_fence` the rule and its counter.
- **`make okd-up` fails at "Require CRC's API out of every pod's reach, from its first packet".**
  The message says which check failed, then the probe's log: a pod that reached CRC's daemon at
  192.168.127.254, a rule on the node that turned none of the probe's packets away, or a policy
  that dropped none. `oc get adminnetworkpolicy bankops-desktop -o yaml` shows the policy, and the
  commands above the node's rule. "The probe pod did not run to its end" means it never started,
  often an image pull: `oc get events -n bankops-probe`.
- **`make okd-up` fails at "Require a finished build".** The message ends with the build's own log.
  A pull that failed is the VM's way out to quay.io: run it again. A failed `jboss-cli.sh` step
  names the line of `roles/wildfly/templates/bo-server.cli.j2` or `bo-image.cli.j2` it refused.
- **`make okd-up` fails at "Stop with what they say".** bo-web's pods did not become ready in five
  minutes; the message has their state, their warnings, and the last log lines of those that are not
  ready. Pods of an earlier release keep serving meanwhile; if there are none, the next run starts
  over.
  - "database health check failed" means they do not reach Oracle, and the line before it has the
    reason. Check Oracle first (`systemctl --user status oracle oracle-ready`), then the way there:
    `oc get adminnetworkpolicy bankops-oracle -o yaml`, and the node's rule with the command above.
  - "Insufficient memory" means that other pods have reserved the VM's memory, whether they use it
    or not. `oc describe node crc` lists what each one reserved, and `okd_bo_web_memory_request` is
    bo-web's share.
- **`make okd-up` fails at "Require Consul's check to pass".** The pods answer through OKD's router,
  as an earlier step has just checked, but not on the way from test01, whose own bo-web goes on
  serving. The message has what Consul's check got. "no such host" or "connection refused" means
  the container on test's network does not run: `systemctl --user status okd-router-test`.
  "EOF" means that nothing listens behind it: `systemctl --user status okd-router.socket okd-router`,
  and `~/.local/share/bank-ops-lab/bin/okd-ports check` for the port on loopback.
- **Zabbix says "Consul keeps out of service: ...".** The instance's check has failed for five
  minutes, and the text in parentheses is what it got. Clients notice nothing while another
  instance serves. `bo-web-okd on test01` is bo-web on OKD: `make okd-down` takes it out of Consul
  if OKD no longer runs.
- **A task fails with `rc: -9`.** The kernel killed its process, because the host reached its memory
  limit and could not swap. `journalctl _TRANSPORT=kernel --since today | grep -i "out of memory"`
  names the process and its size, and `free -h` shows whether the desktop's swap is full. Close
  what uses it or reboot, and run the target again. If the host is short by itself, raise its
  `lab_memory` in `infra/ansible/inventories/lab/hosts.yml` and run `make lab`.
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
- **`make apps` or `make deploy` fails at "Check that this node answers ready with this release".**
  bo-web answers 503 while it cannot reach Oracle, so check `systemctl --user status oracle` first; WildFly's log has the rest:
  `podman exec app01 tail -n 50 /opt/wildfly/standalone/log/server.log`. For the back office:
  `podman exec bo01 journalctl -u tomcat -n 50`.
- **`make monitoring` fails at "Require a value from every probe".** The message names each host
  and Zabbix's error for it. A 401 from RabbitMQ means the `zabbix` user is missing or has
  another password: `make middleware` creates it from `secrets/<env>-rabbitmq-zabbix`. Consul's
  templates drop a failed read, so a Consul host shows no value and no error; the reason is in
  `podman exec mon01 grep ERROR /var/log/zabbix/zabbix_server.log`. An edge host whose check is
  unsupported has no check script or CA file: `make monitoring` installs them. A Filebeat or
  Logstash probe with "connection refused" means that service is down, or that Filebeat runs
  without its counters endpoint, which `make logging` turns on: run `make logging`, then
  `make monitoring` again.
- **`make monitoring` fails at "Require the database to answer the agent's Oracle plugin".** The
  message carries the plugin's error. ORA-01017 means the monitoring user is missing or has
  another password: `make middleware` sets it from `secrets/oracle-zabbix`. ORA-01045 or
  ORA-00942 from a workflow query means a pluggable database lacks the monitoring grants or the
  view, which `make middleware` also applies. A connection error means Oracle is down:
  `systemctl --user status oracle`. If an Oracle or workflow host shows no value, its ZBX icon in
  the frontend has the error of the agent connection.
- **`make monitoring` fails at "Require every data source to reach its service".** The message
  has each data source's error. For `bankops-logs`, a 401 means Elasticsearch has no user
  `grafana` with the password in `secrets/elasticsearch-grafana`: `make logging` creates it. For
  `bankops-zabbix`, a login error means the Zabbix user `grafana`, which the same run creates
  before Grafana starts, does not log in. Grafana's own log:
  `podman exec mon01 tail /var/log/grafana/grafana.log`.
- **http://127.0.0.1:8090/grafana/ answers 502.** Nginx is up but Grafana is not:
  `podman exec mon01 journalctl -u grafana-server -n 30`.
- **`make logging` fails at "Require the node to answer the elastic user".** 401 means the
  elastic user has another password than `secrets/elasticsearch-elastic`: the node takes the
  bootstrap password only on its first start, so a regenerated file does not reach it. Otherwise
  the message ends with the node's log; a node that does not start often says why in
  `podman exec log01 journalctl -u elasticsearch -n 50`.
- **`make logging` fails at "Require Kibana to report itself available".** The message ends with
  Kibana's log. Kibana needs Elasticsearch first and takes a few minutes on its first start.
- **`make logging` fails at "Check the new pipeline".** Logstash could not compile the new
  pipeline, and the output says where. The running pipeline stays in service, and every run
  checks the new one again until it passes.
- **`make logging` fails at "Check that Filebeat reaches Logstash".** The output shows the step
  that failed. A DNS or dial error means Logstash is not up:
  `podman exec log01 journalctl -u logstash -n 50`. A TLS error concerns the certificates:
  `make lab` issues each host's client certificate and `make logging` installs it.
- **`make logging` fails at "Report that the host's logs do not arrive".** Filebeat reaches
  Logstash, but nothing reaches Elasticsearch; the message ends with Logstash's log. A 401 there
  means `logstash_writer` has another password than `secrets/elasticsearch-logstash`, which
  `make logging` sets in Elasticsearch and in Logstash's environment, `/etc/sysconfig/logstash`.
- **`make logging` fails at "Report that the desktop's logs do not arrive".** The message ends
  with the shipper's own log, also in `journalctl --user -u filebeat-desktop`. A journalctl error
  about the journal's files means the image's journalctl cannot read them: compare
  `journalctl --version` with `podman run --rm --entrypoint journalctl
  docker.elastic.co/beats/filebeat:9.6.0 --version`. A TLS or connection error means it does not
  reach Logstash: `podman exec filebeat-desktop filebeat test output`.
- **A Java server has no values in Zabbix.** The Java gateway's log names the JMX error:
  `podman exec mon01 tail /var/log/zabbix/zabbix_java_gateway.log`.
- **A host does not report to Zabbix.** The agent's log says why:
  `podman exec app01 tail /var/log/zabbix/zabbix_agent2.log`. A TLS error there means its key and
  Zabbix's differ, which happens when `secrets/zabbix-psk` was regenerated while mon01 kept the
  old one; recreate mon01 with `podman rm -f mon01`, then `make lab hosts monitoring`.
