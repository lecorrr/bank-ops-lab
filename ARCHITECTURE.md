# Architecture

## Components and flow

```
 client (API token)            operator (basic auth)
        |                              |
        v  https://bo.localhost:8443   v  https://backoffice.localhost:8443
 +------------------------------ edge host ------------------------------+
 | Nginx: TLS, HSTS, rate limit on /bo-web/api/  ->  Traefik :8000       |
 | Traefik routes from the Consul catalog, only to instances passing     |
 | their health check                                                    |
 +-----------------------------------------------------------------------+
        |                                    |
        v                                    v
 WildFly (app01, app02)               Apache httpd (bo01) --AJP + secret--> Tomcat
 bo-web: parse pain.001,              back office: review queue,
 store documents + outbox event       approve or reject (CSRF-protected)
        |                                    |
        +---------------> Oracle <-----------+
                    (bo_owner schema, PL/SQL workflow)
                           ^
                           |  outbox rows, decisions, postings
 b2-relay --publish--> RabbitMQ bo.documents --> b2.submitted / b2.accepted
                                                      |
                                                  b2-worker --rules from Consul KV
                                                      |
                                                      v
                                                   cbs-sim (core banking)
```

A document's life:

1. bo-web parses the upload, checks that every payer account belongs to the client, and in one
   transaction writes the submission, its documents (`SUBMITTED`) and a `document.submitted`
   outbox row. The pain.001 MsgId is the idempotency key: a retried upload returns the first
   result.
2. b2-relay claims outbox rows with `SKIP LOCKED`, publishes them with publisher confirms and
   marks them published only after the broker confirmed. When a document has not moved three minutes
   later, its event got lost behind the broker: the relay publishes it again, and then after twice as
   long each time. The worker skips what is decided or posted already, so an event too many does no harm.
3. b2-worker applies the rule set: `ACCEPT`, `MANUAL` (review) or `REJECT`. The decision goes
   through the `bo_processing` package, which moves the status and queues `document.accepted`.
4. Operators decide `MANUAL` documents in the back office through `bo_review`.
5. For an accepted document the worker posts to cbs-sim with `Idempotency-Key:
   bo-<env>-<document id>` and records `POSTED` with the reference, or `FAILED` with the reason.

Transient failures (database, broker, simulator unavailable) are retried in place with
backoff. Malformed or permanently failing messages are rejected; after five deliveries RabbitMQ
dead-letters them to `b2.dead-letter`. A field that the worker does not know is logged and passed over,
so that a sender one version ahead of it holds up no payment.

Statements come the other way. Once one of the bank's days is over, at midnight in Kyiv, b2-worker asks
cbs-sim what it has booked on each account that day, and stores it as a camt.053 document, which the client
downloads from bo-web. It comes from core banking because the payments here are not the whole story: others
pay to the account as well. The view `missing_statements` has every day that is over and has no statement
yet, so the days on which the lab was off follow later, and a day that two workers have fetched is stored
once.

## Monitoring

```
 every host: Zabbix agent 2 --TLS, PSK, port 10051--> mon01: Zabbix server --> PostgreSQL 16
                                                         |  frontend (Nginx, PHP-FPM) on :80
                                                         +--> Java gateway --JMX--> Tomcat, WildFly
                                                         +--HTTP--> RabbitMQ and Consul APIs (desktop)
                                                         +--loopback, PSK--> its own agent 2 --> Oracle
                                                         +--SMTP--> Mailpit (desktop)
                                                         +--HTTPS--> Telegram Bot API
 mon01: Grafana (behind the frontend's Nginx, /grafana/) --> Zabbix API, Elasticsearch on log01
```

mon01 belongs to neither environment: it sits on both networks and watches both. Agents run in
active mode only. On first contact an agent sends its host metadata, for example
`bankops env=prod role:wildfly`, and autoregistration actions match on it to put the host in
`bankops/prod`, `bankops/test` or `bankops/monitoring` and link its templates. Problems from
Warning up are sent to the on-call user and stay quiet while a host is in maintenance.

Each inventory group with a service of its own has a lab template: `bank-ops-lab edge` wraps
Zabbix's Nginx template and `bank-ops-lab back office` its Apache and Tomcat templates, holding
the lab's values for their macros. Zabbix's templates stay untouched and upgrade cleanly. Ansible
links the lab templates after registration, because autoregistration knows a host's environment
and the inventory knows its roles.

The hosts are containers, so all of them see the processors, the memory, the swap and the disks of the
desktop, and each would warn about the same shortage. mon01 does that for all, as it runs whenever the lab
does. It keeps the thresholds of Zabbix's Linux template except for the swap, which a desktop may use up to
nine tenths. On the other hosts these checks are switched off, by host macros that no value can reach.

The Java servers are read over JMX by the Zabbix Java gateway on mon01. Tomcat answers on port
9010 to a read-only user; Ansible gives each back office host its JMX interface and the password
as a secret host macro before it changes the lab templates, since Zabbix refuses JMX items on a
host without a JMX interface. WildFly answers on its management port, over its own remoting
protocol, which the gateway speaks through WildFly's client jar. Each WildFly server is a Zabbix
host of its own (`app01 WildFly`), because a Zabbix host has one JMX endpoint and test01 already
uses its own for Tomcat.

RabbitMQ runs on the desktop, and the Zabbix server reads each node's management API over the
lab networks as `zabbix`, a user tagged monitoring. RabbitMQ shows a user only the queues of the
vhosts it has permissions in, so `zabbix` has the vhost with empty patterns: it reads the API and
cannot declare, publish or consume. Each cluster is a Zabbix host (`RabbitMQ prod`), read through
its first node because the lab has no load balancer in front of the API, and so is each node
(`rabbit1`). Zabbix's node template watches a queue on the node that leads it, so a queue's items
move when its leader does. The lab sets the threshold for messages in a queue to 0: B2 drains its
queues within seconds, so a queue that holds messages for five minutes means B2 is stuck. For the
dead-letter queue the lab has a check of its own, on the cluster's host. It raises a problem with the
first message, since nothing takes one out again but a person. RabbitMQ 4 removed classic queue
mirroring and its health check; the template still asks for that check and shows Error for it, which
raises nothing.

Consul's servers are read the same way, with a token whose policy reads agents, nodes and
services and nothing else. The catalog leaves out what a token may not read instead of refusing,
so `make middleware` checks that the token sees every server and the consul service. The servers
keep ten minutes of metrics in Prometheus format for Zabbix's node template: Consul writes the
health score of a node only when it changes, and an alert about it ends only after Zabbix has read
three good values, one a minute. A cluster host
(`Consul prod`) sees every agent through its Serf health check, so a lab host whose agent stops
shows there as well; the agents on the lab hosts listen on loopback only and have no Zabbix host
of their own. The cluster template would make one for every node that it finds, so the lab's value
for its filter lets it find none. Zabbix's Consul templates drop a failed read instead of marking the item
unsupported, so an unreachable server or a refused token shows as the warning "Failed to get
local services" on the node, and the Zabbix server's log has the reason.

Those templates count the agents' health only, not the services' own checks. A template of the
lab's adds them: an instance that Consul has kept out of service for five minutes, because its
check fails or somebody left it in maintenance, raises a warning with what its check got. Clients
would never tell, as Traefik sends their requests to the instance that is left.

Oracle is read by agent 2's Oracle plugin, which needs Oracle's client library, so mon01's agent
runs these checks for the server (`roles/oracle_checks`). A named session in its configuration
holds the user and the password; the item keys carry only the session's name. Zabbix's Oracle
template polls the agent, so mon01's agent also takes passive checks, on loopback, from its own
server and with the pre-shared key. The database is one Zabbix host, `Oracle Database`, in both
environments' groups. Zabbix reads it as `C##ZABBIX_MON`, a common user with the grants from
Zabbix's README; its CONTAINER_DATA attribute lets it see the rows of every pluggable database,
which the tablespace discovery needs. `make monitoring` runs the template's version and
tablespace checks through the agent, and fails unless every pluggable database's tablespaces come
back. Two thresholds differ from the template: the datafiles grow on their own, so used against
allocated space does not alert, and the redo log warning waits until no group is free to switch into.
Some of the template's queries read the active session history, part of the Diagnostics Pack: included
in Oracle Database Free, licensed separately on Enterprise Edition.

Three queries of the lab's own answer what the template leaves open. `held_locks` finds locks on the
application's tables that are older than a second, so the alert names the session that holds one and what
it runs, instead of counting those who wait. The age of the lock is what counts: an upload gives up after
five seconds, so between two of them nobody waits, and the lock is still there. `fixed_data_files` finds
data files of the application that may not grow any more, long before their room is used up. `recovery`
tells a start after a crash from any other: Oracle brings the data back by itself and mentions it in its
alert log only, so after a power cut or a kill nobody would know. It reads that log in the first hour after
a start, and the warning ends with the hour.

The bank's own checks come through the same agent. Each pluggable database has a view,
`workflow_backlog`, with a row per stage: documents waiting for B2's rules (SUBMITTED), for an operator
(MANUAL) and for core banking (ACCEPTED), outbox events waiting for the relay, and days without a
statement (STATEMENT), each with a count and the age of the oldest. There the monitoring user may read
this view and nothing else (`bo_monitor_role`). Each environment is a Zabbix host, `Payment workflow
prod`, fed by one query. A payment or an event that waits five minutes raises a High problem, since B2
moves both on within seconds; a payment that waits an hour for review raises a Warning, and statements
that are missing for half an hour an Average problem. A stuck relay also holds payments in SUBMITTED, so
those triggers depend on the outbox one and only the cause is reported. If the query returns nothing for
ten minutes, an Average problem says so, as the other triggers cannot fire without it.

Each edge host's agent asks its own Nginx for the readiness of bo-web and of the back office, under
the public names and verifying the certificate against the lab CA, as a client would
(`roles/edge_checks`). The Zabbix server cannot do this itself: it would have to resolve the public
names to the edge, and the edge refuses a TLS handshake for any other name. Three failed checks in a
row raise a problem, High for bo-web and Average for the back office, which ends with the reason
that a client's program would show: certificate has expired, Connection refused, HTTP status 503. An
application can answer that it is ready and still fail its clients, so the agent also reads
Traefik's count of requests: when more than 5% of the last five minutes ended with a 5xx, and at
least five did, that is a problem of its own. The days that are left on the edge certificate are an
item as well, with a warning in the last 21. The lab renews its certificates in their last 30, so by
then the renewal has failed for more than a week.

A check that fails turns "not supported" in Zabbix: none of its triggers fires any more, and only the
server's log says so. So every service host counts such checks of its own (`bank-ops-lab unread checks`),
and a warning comes when there have been some for half an hour.

An alert that has a [runbook](docs/runbooks) carries its address, in the mail and in Telegram. It is
the URL of the trigger, which Zabbix puts under every message. The lab's own templates hold it, and
Zabbix's get it on the lab template that links them, so they too stay as Zabbix ships them.

Grafana on mon01 draws the dashboards: the payment flow, the edge's traffic and latency, errors
by service and the log pipeline of either environment, under the problems Zabbix has open. It
reads Zabbix through its API with the Zabbix plugin and the lab's logs from Elasticsearch, each
as a user named grafana that may only read: in Zabbix a member of a group without frontend
access, in Elasticsearch a role that searches `logs-bankops.*-*`. Grafana listens on loopback,
and the frontend's Nginx serves it under `/grafana/`, so it needs no port of its own. Its data
sources, the plugin and the dashboards are provisioned from the repository and read-only in its
UI; its update checks, usage reports, news feed and automatic plugin installs are off. Zabbix
watches Grafana's health through mon01's agent (`bank-ops-lab Grafana`).

The playbook starts the agents one host at a time, each once the host before it has
registered. On a new database, six agents registering in the same second made two Zabbix
trappers insert the same first row into its id table; PostgreSQL aborted the loser's
transaction, and Zabbix retried that host only two minutes later.

## Logs

log01 holds the logs: one Elasticsearch node, Kibana and Logstash, from Elastic's packages. The
node's API is HTTPS with a certificate from the lab CA, and every caller logs in. The package
would generate its own certificates and a random password for the superuser, elastic, unless
security is configured already, so the lab marks it configured before installing and gives
elastic its password through the keystore's bootstrap setting. Kibana logs in as kibana_system,
with its password and encryption keys in Kibana's keystore. Nothing on log01 calls the internet:
no GeoIP downloads, telemetry or news feed. Zabbix reads the cluster's health and statistics as
zabbix, a user that may only monitor the cluster, and Kibana's status page, which without
credentials shows only whether Kibana's core works.

Filebeat on every environment host ships what the services write: the Nginx and Apache access logs,
one JSON object per request, and from the journal Traefik (its access log and its own messages),
WildFly, Tomcat with the back office, and the Consul agent. On the hosts themselves logrotate keeps
the last week of the two access logs, whose names the packages' own rules do not cover. Filebeat
connects to Logstash over mutual TLS with a client certificate from the lab CA. Logstash takes the
host's name from that certificate and its environment from the inventory, so a host cannot log under
another name or into the other environment. It maps each source to ECS fields, makes a request's
message its method, path and status (the line itself stays in `event.original`), and writes the result
as logstash_writer, a user that may only add documents, to the data streams
`logs-bankops.<service>-<environment>`. A persistent queue keeps what Elasticsearch has not taken
yet across restarts, and a changed pipeline goes into service only after Logstash has compiled it.

The services on the desktop write to your journal, where podman puts what each Quadlet container
prints: B2's relays and workers, RabbitMQ and the Consul servers one JSON object per record, the
simulator plain lines. A Filebeat container, `filebeat-desktop`, ships them. It sits on both
environment networks like log01, as only containers there reach Logstash, and runs as your own
user with the journal mounted read-only, so it reads only what you may read. It selects records
by container name, so podman's own lines in a unit (container ids, events) stay out. Each of its
inputs covers one service of one environment and names that environment, since the desktop runs
both. Logstash accepts the name only from the client whose certificate says desktop, and only if
it is one of the lab's environments. The datasets are one list in the inventory
(`log_datasets`): Logstash files any other name under `bankops.unknown`, and the shippers' roles
refuse a dataset that is not on it.

Elasticsearch's own template for `logs-*-*` reads the component template `logs@custom`, which
the lab uses for its lifecycle policy: a new backing index each day or at 1 GB, deleted a week
after it rolled over, and no replica until a second node could hold one. Kibana creates a few
indices of its own that ask for a replica all the same, a while after its first start, so
`make logging` ends with giving every index whose replica has no node the same rule and requires
a green cluster. Nginx gives every request an ID, which Traefik and Apache log as well, so one
search in Kibana follows a request through the edge and into the back office; bo-web does not log
it yet.

A log that never arrives raises nothing in Kibana, so Zabbix watches the delivery itself.
Filebeat and Logstash keep counters on loopback, which each host's agent reads
(`bank-ops-lab Filebeat` and `bank-ops-lab Logstash`); the Zabbix server reads the desktop
shipper's over the lab networks (`bank-ops-lab desktop Filebeat`). A problem is raised when a
host holds logs that Logstash has not acknowledged for ten minutes, when Logstash takes logs
but has delivered none for ten minutes, when it has received nothing for fifteen (the edge
checks alone add access log lines every minute), when Elasticsearch refuses a document, which
Logstash then drops, and when Filebeat or Logstash stops answering. While Elasticsearch is away,
the logs wait in Logstash's persistent queue, whose size Zabbix records as well.

## Backups

```
 Oracle --redo, at least every 15 min--> archived logs --+
    |                                                    +--> volume bankops-oracle-backup
    +--RMAN, once a day--> full backup + control file ---+         |  read only
                                                                   v
 cbs-sim --once a day--> its ledger, on the desktop        oracle-restored, once a week, by itself:
                                                           restore, recover, compare, throw away
```

Oracle archives its logs into a volume of their own and backs itself up into it once a day: a full backup with RMAN,
which also looks at the contents of every block. A full one takes a minute or two for this database, and a restore
then needs one backup and the logs since, so there are no incremental ones to keep track of. RMAN keeps what it
takes to go back to any moment of the last week, and Oracle takes the room of the rest once the volume has 20 GB.
Core banking's ledger is not in Oracle, so it is copied beside that.

Once a week the backup has to prove itself. bo-backup starts a second Oracle in a container that can only read the
backup volume and is alone in a network that leads nowhere. RMAN builds the database from nothing but that, up to a
moment that has just passed, and then every table of Business Online has to have as many rows as the running database had at that moment,
with the same hash over all of them. The time it takes is what a real restore would take. Both jobs look every hour
whether they are due, because the desktop is not on at any fixed time, and the restore waits until 4 GiB of memory
are free.

| What is lost | What comes back |
|---|---|
| Rows, or a table | Everything, out of a copy that is restored as of a minute before ([runbook](docs/runbooks/lost-data.md)) |
| The database's files | Everything, as Oracle's last logs are read too; without them up to 15 minutes are missing |
| The disk, or the desktop | What the last `make export` took along: one encrypted file, for you to keep somewhere else |

The last of these has been tried as well: the lab was deleted, and came back from this repository and such a file in 27
minutes. The [README](README.md#built-again-from-nothing) has the time of each step.

Zabbix asks Oracle for the age of the last backup, the room in the volume and the state of the archiver. bo-backup
sends it how the last trial went, and an alert says when a trial failed or none has succeeded for nine days.

## OKD

OKD 4.22 runs as a single node in a VM that CRC 2.64.0 manages, the last CRC release whose OKD
bundle is 4.x. It runs on demand: the VM needs at least 10.5 GiB and keeps all of it while it runs,
more than the desktop can spare for good beside the lab and everything else on it. `make okd-up`
stops log01 to make room and starts OKD once it fits: the VM's memory and 2 GiB more are
available, and 4 GiB of memory and swap together would remain. When it does not fit, it lists what
uses memory. `make okd-down` stops OKD and starts log01 again under the same rule, since starting
log01 on a full desktop has frozen it. Filebeat keeps its place in every log meanwhile, and two
maintenance windows in Zabbix hold the alerts: one over log01, Elasticsearch and Kibana, and one
over the hosts that ship logs, for the problems of their shippers only. The windows end by
themselves, so a power cut in the middle of a session cannot leave them open for good.

```
 desktop                                         CRC's VM (192.168.127.2)
 crc daemon (user service) --forwards--------->  API 6443, SSH 22, router 443 and 80
   127.0.0.1:6443, :2222, :443, :18480           pods --egress--> 192.168.127.254 = desktop loopback
 okd-ports: moves every forward to loopback         (denied: node's nftables rule, then policy)
```

CRC networks the VM in user mode: its daemon, a user service, runs the VM's network in userspace
and forwards ports from the desktop into it. It forwards the API and SSH on loopback, but the
router's ports on every interface of the desktop, before it boots the VM. okd-ports, a user
service that starts whenever the daemon does, moves each forward that listens beyond loopback to
127.0.0.1 on the same port within two seconds, before anything in the VM answers behind it. The
daemon logs every request, so okd-ports asks it only when a TCP listener has come or gone on the
desktop, which the kernel's own list shows, and every five minutes for anything else. The
desktop's port 80 is taken, so the router's HTTP port is 18480; the HTTPS one stays 443, where
the console and OAuth expect it. `make okd-up` checks the result in the daemon's list of
forwards and in the kernel's listening sockets. crc start maps the cluster's names to 127.0.0.1
in /etc/hosts.

With host access on, which is how bo-web on OKD reaches Oracle, the VM reaches the desktop's
loopback at 192.168.127.254 (host.crc.testing). At the same address CRC's daemon serves its
port-forwarding API to the VM, without authentication: whatever reaches it can open ports on the
desktop's interfaces, close the loopback ones, or replace a file in your home with a socket. Two
fences keep pods away from that address, and one gap in them leads bo-web to Oracle:

- An AdminNetworkPolicy, which takes precedence over every namespace's own policies, denies all
  pods the address. OVN-Kubernetes applies it to a new pod only once it has added the pod to the
  policy: in three runs on this desktop, a new pod reached the API for its first 0.26 to 1.03 s.
- An nftables rule on the node closes that window. OVN-Kubernetes runs in local gateway mode
  (`routingViaHost: true`): it routes the pods' traffic for outside the cluster through the
  node's kernel, where shared gateway mode would send it straight out of Open vSwitch, past
  netfilter. The rule turns away every packet the node forwards to 192.168.127.254, a pod's
  first among them. bankops-fence.service loads it before CRI-O and the kubelet start.
  `make okd-up` writes both onto the node through a privileged pod, the way `oc debug node`
  works, since a MachineConfig would reboot the single node; a new VM gets them on its first
  `make okd-up`.
- The gap is Oracle's port, 1521. The rule on the node lets it through, as it cannot tell pods
  apart, and a second AdminNetworkPolicy, which comes before the first, hands bo-web's packets
  to that port on to its namespace's own policy. For every other pod the first policy still
  denies it, once it covers the pod: until then, for up to a second, a new pod can reach
  Oracle's listener, where it would still need a database user and its password.

The node's own processes and host-network pods pass neither fence: the policy does not apply to
them, and the node's own packets do not take the forward hook.

Every `make okd-up` checks both fences with a probe pod, as unprivileged as the restricted profile
allows. It tries the API as its first act, checks its own network against the cluster's API, and
keeps trying until the policy drops it. The run fails unless no try got through, the rule's
counter on the node grew (the node turned the first packets away), and the policy dropped the
later ones, those to Oracle's port among them. On the first start a probe runs before the fences
go up as well, to show what they close.

CRC's daemon also answers at the gateway, 192.168.127.1:80, but only to callers that send its
token, which CRC keeps in a Secret in openshift-ingress for its routes-controller. That controller
also asks the API at 192.168.127.254 to forward every NodePort to the desktop, and the fences
refuse it as they refuse any pod: NodePorts stay inside the VM, and routes or `oc port-forward`
reach the services instead.

libvirt runs the VM as libvirt-qemu, which must reach its disk under `~/.crc`, and Ubuntu creates
home directories 0750. The lab gives libvirt-qemu search permission on your home and on CRC's
directories through ACLs: it can pass through to a path it knows, never list or read them. CRC
would create the VM's own directory 0700, which no ACL gets through, so the lab creates it first.
When crc start creates the VM, CRC's libvirt driver gives every local account that same search
permission on each of these directories, your home included; `make okd-up` takes it back.

CRC's settings are a file the lab writes (`~/.crc/crc.json`), so they come from the repository:
the OKD preset, 6 CPUs, 10.5 GiB, user-mode networking with host access, no home directory shared
into the VM, no telemetry, and the kubeadmin and developer passwords generated per machine
(CRC's default developer password is `developer`). Ansible works on the cluster as system:admin
through CRC's kubeconfig, which authenticates with a client certificate.

### bo-web on OKD

`make okd-up` also runs bo-web of the test environment on OKD: the same WAR and the same database
as on test01. While the pods are ready, the environment's edge sends bo-web's requests to them,
and to test01's own bo-web otherwise.

```
 https://bo-test.localhost:9443/bo-web/
        |
        v
 test01: Nginx --> Traefik --(while the pods are not ready)--> test01's own bo-web
        |
        |  while they are
        v
 okd-router:8443, a container on test's network --> unix socket --> 127.0.0.1:443 on the desktop
        |
        |  CRC forwards the port into its VM
        v
 OKD's router: TLS with a lab CA certificate, read from the Secret bo-web-tls
        |
        v
 Service bo-web --> 2 pods in bankops-test --1521--> 192.168.127.254 = Oracle on the desktop
        ^
        |  pulls by digest
 image stream bo-web in bankops-build <--builds-- the release's WAR, uploaded by make okd-up
```

The image is built in the cluster, by a BuildConfig that takes a directory `make okd-up` uploads:
the WAR, the JDBC driver, and WildFly's configuration script, which shares everything bo-web needs
of its server with the hosts' script. It starts from WildFly's own image of the version the hosts
run. Its tag is the release and a hash of what went in, so the same content is built once, and the
deployment names the image by digest. Builds have a namespace of their own, because build pods run
privileged; the environment's accounts may pull from it and nothing else.

A pod gets a UID of its namespace's range, no capabilities, no token for the cluster's API and a
read-only root file system, with scratch space where WildFly writes. Its database's address and
password come from its environment, the password from a Secret. Its namespace denies all traffic
by default: bo-web takes requests from the router and talks to Oracle, nothing else, not even
DNS. Like Consul's check of the hosts, readiness asks the database, and liveness does not, so a
lost database takes the pods out of the service without restarting them. A release replaces the
two pods one by one: a new pod has to be ready before an old one goes, the old one leaves the
service five seconds before it is told to stop, and WildFly then finishes the requests it has.

Consul decides who serves, as it does for the hosts. `make okd-up` registers the pods with test01's
Consul agent as a second instance of bo-web, whose tags give it a route that Traefik takes before
test01's own. Every five seconds the agent asks the pods' readiness, over the way Traefik takes and
verifying the certificate as Traefik does. When it is not 200, the route goes and test01's bo-web
serves again, within about five seconds of the pods saying no and ten of no answer at all. That
covers a crash and a power cut, with nobody at the keyboard. `make okd-down` takes the
registration back before it stops OKD, so no request meets a stopped cluster.

CRC forwards OKD's router to the desktop's loopback only, where no container gets. systemd on the
desktop listens on a unix socket and passes its connections on to 127.0.0.1:443, and a container
named okd-router on test's network passes its port 8443 on to that socket. Both are
systemd-socket-proxyd, start and stop with OKD, and leave TLS alone: Traefik and Consul verify the
router's certificate under the public name, end to end.

## Environments and ports

prod and test share one Oracle instance (one PDB each) and nothing else. Every port is
published on the desktop's loopback only.

| What | prod | test |
|---|---|---|
| Edge, HTTPS | 8443 (bo.localhost, backoffice.localhost) | 9443 (bo-test.localhost, backoffice-test.localhost) |
| Traefik dashboard | 8088 | 8089 |
| WildFly management | 9990 (app01), 9991 (app02) | 9992 |
| RabbitMQ AMQP, management | 5672, 15672 | 5673, 15673 |
| Consul HTTP API and UI | 8500 | 8501 |
| cbs-sim, fault injection | 18080 | 18081 |
| Oracle listener | 1521 (both PDBs) | |
| SSH to the hosts | 2201 to 2204 | 2205 |
| Zabbix frontend on mon01 (Grafana under /grafana/), SSH to mon01 | 8090, 2206 (both environments) | |
| Kibana, Elasticsearch API and SSH on log01 | 15601, 19200, 2207 (both environments) | |
| Logstash's Beats input on log01 | 5044, on both environment networks, not published | |
| Counters of the desktop's Filebeat | 5066, on both environment networks, not published | |
| Mailpit web inbox | 18025 (both environments) | |
| OKD's router (bo-test.localhost, console, OAuth), HTTPS and HTTP | | 443, 18480 |
| OKD's API, SSH to its VM | | 6443, 2222 |

## Who may call whom

| Caller | May call |
|---|---|
| Nginx | Traefik on the same host |
| Traefik | the local Consul agent (catalog read), bo-web and the back office by their catalog address; on test01 also OKD's router, as okd-router:8443 |
| bo-web | Oracle as `bo_web` |
| Apache | Tomcat over AJP on 127.0.0.1 |
| back office | Oracle as `bo_backoffice` |
| b2-relay, b2-worker | Oracle as `bo_b2`, RabbitMQ as `b2`, Consul KV (one key), cbs-sim |
| Zabbix agent 2 (every host) | the Zabbix server on mon01, TLS with the pre-shared key; the local Nginx and Apache status pages; Filebeat's counters on 127.0.0.1:5066; on an edge host, its own Nginx on 127.0.0.1:443 under the public names; on mon01, Oracle as `C##ZABBIX_MON`: the container database, and `workflow_backlog` in each PDB; on log01, Logstash's API on 127.0.0.1:9600 |
| Zabbix server | its PostgreSQL on mon01, Mailpit over SMTP, the Telegram Bot API, the RabbitMQ management API of every node as `zabbix` (monitoring tag, no rights in the vhost), the HTTP API of every Consul server with a read-only token, mon01's own agent on 127.0.0.1:10050 with the pre-shared key, Elasticsearch's API on log01 as zabbix (cluster monitor only), Kibana's status page, the desktop shipper's counters |
| Zabbix frontend | its PostgreSQL on mon01 |
| Grafana (mon01) | the Zabbix API on mon01 as `grafana` (reads the lab's host groups, no frontend), Elasticsearch on log01 as `grafana` (searches `logs-bankops.*-*`), verifying its certificate against the lab CA |
| Kibana (log01) | Elasticsearch on the same host as kibana_system, verifying its certificate against the lab CA |
| Filebeat (every environment host, and the desktop's shipper) | Logstash's Beats input on log01, with its client certificate |
| Logstash (log01) | Elasticsearch on the same host as logstash_writer, which may only add documents to `logs-bankops.*-*` |
| Zabbix Java gateway (mon01) | Tomcat's JMX port 9010 on bo01 and test01, as the read-only `zabbix` user; WildFly's management port 9990 on app01, app02 and test01, as `zabbix` in WildFly's Monitor role |
| Any container on test's network | OKD's router through okd-router:8443, with every route it serves, the console among them; OKD asks for its own login |
| OKD's router | bo-web's pods on 8080 |
| bo-web's pods on OKD | Oracle as `bo_web`, at 192.168.127.254:1521 |
| other pods in OKD | not the desktop: the node's nftables rule and an AdminNetworkPolicy deny them 192.168.127.254 |
| You, with `make sql` | Oracle as `bo_support`; `make dba` opens it as SYSDBA |
| Ansible | everything, through SSH, the management APIs and `podman exec`; OKD as system:admin |

The database grants mirror this: `bo_web` reads clients, accounts and statements and inserts
submissions, `bo_backoffice` reads documents and executes `bo_review`, `bo_b2` executes `bo_processing`
and `bo_statements` and may only set `published_at` on outbox rows, and `bo_monitor_role` reads
`workflow_backlog` only. `bo_support` reads everything but the clients' tokens and changes nothing.
Workflow rules live in PL/SQL with definer rights, so no application can write a status the workflow
does not allow.

## Decisions

- **Templates with the lab's own checks are Zabbix exports.** A lab template that only links
  Zabbix's templates and sets macros is a few lines of Ansible. One with items and triggers is
  edited in the frontend and kept as its YAML export in `roles/zabbix_config/files/templates`;
  the module imports a file only when it differs from what Zabbix has.
- **Hosts are long-lived systemd containers, middleware is Quadlet.** The hosts stand in for
  VMs: Ansible installs packages and services over SSH and the result survives restarts. Oracle,
  RabbitMQ, Consul and the Python services are what a team would run from images, so they are
  Quadlet units with their state in named volumes. RabbitMQ, cbs-sim, Mailpit and B2 report
  ready when their health check passes (`Notify=healthy`). Oracle does not: when podman's ready
  signal goes missing, systemd stops the unit at its start timeout, and Oracle's must cover
  creating the databases, so one boot lost 20 minutes and ended with a healthy database stopped.
  Its readiness is `oracle-ready.service`, a oneshot that runs the health check: the B2 services
  start after it, Ansible waits for it, and its timeout leaves Oracle running.
- **One systemd target switches the lab.** Everything it runs on the desktop hangs on
  `bank-ops-lab.target`, so whether the lab starts at boot is one setting, which `make down` and
  `make up` change. The hosts have a unit for that, `lab-hosts.service`, and the restart policy
  `unless-stopped`: podman's own podman-restart.service starts every container with the policy
  `always` at each boot, also one that was stopped on purpose.
- **A system service ends the lab at a shutdown.** Everything runs in the user's session, and Ubuntu
  kills a session 5 seconds after a shutdown begins. Raising that limit is not enough: systemd
  stops the containers' scopes and podman's network at the same time as their units, and podman
  then waits for processes that are gone. So `bank-ops-lab-stop@.service` stops the target while the
  session is still whole. It is the lab's one unit outside the session, so you install it yourself.
- **The applications are released apart from the lab.** A tag `bo-v<version>` makes the pipeline build
  one package with everything a release installs, and sign it. The signature needs no key: Sigstore
  certifies which workflow of which repository ran for which tag, so there is nothing to store, leak
  or rotate. The job that builds has no right to sign or publish, since a build downloads and runs
  other people's code. How it works: [docs/releases.md](docs/releases.md).
- **Ops owns the messaging topology.** Exchanges, quorum queues, bindings and the
  delivery-limit policy are declared by Ansible through the management API. The services only
  check that they exist, and their RabbitMQ user cannot declare anything.
- **Rules are configuration, not code.** The rule sets are JSON in `config/rules`, validated by
  the worker's own parser before Ansible publishes them to Consul KV with check-and-set. The
  workers watch the key and switch without a restart; an invalid version is refused and the last
  good one stays. A worker does not start without a rule set, so a deploy publishes the rules
  before it starts the workers.
- **WildFly is configured from a full CLI script.** Ansible restores the pristine
  `standalone.xml` and applies the script offline whenever it changes, so the script is the whole
  configuration and never a diff. The script also removes the stock H2 datasource and switches
  on role-based access control: admin and the CLI on the host keep every right, the Zabbix user
  gets the read-only Monitor role. WildFly comes back from a changed script with no
  deployments, and the next `make apps` puts bo-web back.
- **Which release runs is decided per environment, not by what is checked out.** A link in
  `~/.local/share/bank-ops-lab/releases` names each environment's package. `make deploy` and
  `make rollback` move it, after the checks and with the proof that [docs/releases.md](docs/releases.md)
  describes; every other playbook only installs what it names. So no pull and no `make site` can
  put a release into prod, or take one out.
- **Going back never touches the database.** Migrations only add, so the release before works on the
  newer schema and a rollback is the same quick step as a deployment. Undoing a migration would lose
  what clients have sent since. The export before each migration is for the case that the schema
  itself is damaged.
- **Deploys drain first.** bo-web rolls one node at a time: Consul maintenance mode, deploy,
  readiness, back into the pool. The back office has one node, so its deploy is a short planned
  outage.
- **Deploys follow what runs, not what was copied.** A node is deployed when its release changed
  or when the server is not running it: WildFly does not report bo-web enabled and OK, or the WAR
  Tomcat serves differs from the release. Every run ends by checking that each node answers
  ready with the release's version, so `make apps` cannot report ok while an application is down.
- **A drill breaks the running lab and asks as a client.** Whatever a drill does is something that
  people do to such systems: a report that locks a table, a certificate that nobody renewed, a
  release with a typo. Whether it is over is decided by sending what the client sends, not by looking
  for a certain repair, so every repair that works counts. What a drill is about to change is on the
  disk first, because a power cut may come in the middle of one ([docs/drills.md](docs/drills.md)).
- **Certificates renew themselves.** A timer runs `make certificates` an hour after the lab starts and
  then every day: the same tasks that issue and install a certificate in `make site`, for those in their
  last 30 days. It ends by comparing what each edge serves with what the lab has for it. A host that is
  off gets its certificate from the first run that finds it on, and OKD's route from the next
  `make okd-up`. Zabbix watches the days that are left and not the timer, because an expired certificate
  is what clients run into, whatever the reason.
- **Waiting ends before the connections do.** Oracle lets an insert wait for a locked table as long as it
  takes, and each one that waits keeps a connection. So an upload first asks for the locks that its
  inserts need, with `LOCK TABLE ... WAIT 5`, and a node of bo-web has at most 12 uploads at the database,
  out of a pool of 20. A lock then stops the uploads, and the node still serves everybody who asks for a
  payment. A query timeout of JDBC looked simpler and did nothing: it sends a break, and Oracle's image
  is set up so that the server does not notice one while it waits for a lock (`DISABLE_OOB` and
  `BREAK_POLL_SKIP` in its sqlnet.ora).
- **A backup counts once it has been restored.** That RMAN has written its files without an error says little about
  whether a database comes out of them. So a restore is part of the routine and not of an emergency, it uses only
  what would be left, and it compares contents and not only that Oracle opens.
- **Lost rows come from a copy, not from a database set back.** `make copy` restores the database as of any moment
  beside the running one, and `make copy-rows` brings what is missing. There is no command that sets the running
  database back in time: every payment since then would be gone, core banking has booked them, and it would refuse
  the next ones, whose numbers it has seen before.
- **Looking is not repairing.** `make sql` opens the database as `bo_support`, who can change no payment and lock
  no table. What it copies lies in a tablespace of its own that ends at 1 GB, because a copy beside the
  payments has already taken their room once. The repairs of the runbooks need `make dba`, and with that a
  decision.
- **A route stays when its last instance goes.** The catalog drops the route of a service that has no
  instance ready, and Traefik then says 404: there is no such thing. A client that asks for a payment
  must not hear that. So the edge has the same routes once more, in a file, with the lowest priority
  and nobody behind them, and answers 503 with a `Retry-After`.
- **Agents only connect out.** Zabbix agent 2 runs with an empty `Server`, so no host opens a
  port for monitoring, and every agent connection is TLS with a pre-shared key. A new host needs
  no work in Zabbix: autoregistration places it by its metadata. The exception is mon01's agent,
  which takes the Oracle template's passive checks from its own server, on loopback only.
- **Zabbix is configured through its API.** Host groups, actions, media types and users come
  from the zabbix_config role, so a rebuilt mon01 comes back the same. Mailpit stands in for
  the bank's mail relay, the way cbs-sim stands in for core banking.
- **Dashboards are files.** Grafana's data sources and dashboards are provisioned from the
  repository and cannot be changed in its UI, like the Zabbix templates that are exports. A
  dashboard is edited in Grafana, exported as JSON and committed.
- **Logs are parsed in one place.** Filebeat only reads and ships; Logstash on log01 knows each
  source's format and maps it to ECS. A changed log format is one change to the pipeline, and
  a shipper on a host needs nothing but its inputs and its certificate.
- **The desktop's logs stay in the journal.** The services keep podman's journal logging, so
  `journalctl --user` shows them as before, and the shipper reads the same journal instead of
  each service writing a file for it.
- **OKD runs on demand.** The VM keeps all of its 10.5 GiB while it runs, which the desktop
  cannot spare for good beside the lab, so `make okd-up` starts it when there is room and
  `make okd-down` gives the memory back. It never starts at boot.
- **log01 stops while OKD runs.** The two together leave the desktop too little, and the logs are
  what the lab can best do without for a while: they wait on their hosts and arrive later. A
  smaller heap for Elasticsearch would free hundreds of megabytes where OKD needs gigabytes.
- **bo-web's image for OKD is built in the cluster, from the release.** The hosts and OKD run one
  WAR and one server configuration, and the desktop needs no registry credentials. WildFly's S2I
  images would build from source instead, a second build beside the one that is tested.
- **Consul's check moves test's traffic to OKD and back, not a playbook.** The playbooks only
  register the pods and take them back; who serves depends on who answers. A switch thrown by
  `make okd-up` would still point at OKD after a power cut.
- **A unix socket carries OKD's router into test's network.** Podman could map the desktop's
  loopback into its containers, but all of it: Oracle, Consul and every other lab port for every
  container. The socket carries one port, to one network.
- **Pods reach Oracle by address, through CRC's host access.** The alternative, a listener on an
  address the VM can route to, would open Oracle beyond loopback. Host access opens the whole
  loopback, hence the two fences and their one gap.
- **Nothing CRC forwards listens beyond loopback.** CRC has no setting for it, so a user service
  moves the router's ports as soon as CRC opens them, and `make okd-up` checks the daemon's list
  and the kernel's sockets. A firewall rule would have done it too, next to Docker's rules in the
  same tables.
- **Secrets are generated per machine.** The lab_secrets role writes them to
  `~/.local/share/bank-ops-lab/secrets` (mode 0600) and nothing secret enters the repository or
  a command line: passwords reach Oracle on stdin, containers get Podman secrets, files on the
  hosts are 0600 or 0640.

## Threat model

**What are we working on?** A client API that moves money, an operator UI that approves
payments, and the services between them.

**What can go wrong, and what we do about it:**

| Threat | Control |
|---|---|
| A client pays from an account that is not theirs | Token identifies the client; payer accounts are checked in the transaction and by a composite foreign key |
| A client reads another client's documents or statements | Every query is scoped to the authenticated client; what belongs to others answers 404 |
| A retried upload pays twice | MsgId unique per client; the CBS posting carries an idempotency key |
| An operator is tricked into approving | Basic auth at Apache, CSRF token on every decision, operator name recorded in the history |
| A compromised service writes arbitrary statuses | Separate database users; status changes only through PL/SQL packages |
| A service floods or poisons the queues | Least-privilege RabbitMQ user; delivery limit and dead-lettering |
| A forged rule set | Only the rules token may write the key; the worker validates every version |
| Somebody deletes payments, by mistake or on purpose | Applications cannot delete any (`bo_owner` is for migrations only); every moment of the last week can be restored |
| A backup in the wrong hands | The volume lies in your home like the database itself; the file for another disk is encrypted with a passphrase that the lab never stores |
| Secrets leak through the repository or logs | Generated per machine, never committed; `no_log` on every task that handles them; the pipeline looks for secrets in every commit |
| A library or a base image has a known vulnerability | The pipeline checks the lock files, the POMs and the images on every push and once a week; a serious one that has a fix fails it, until it is updated or has an exception with a last day |
| A rogue agent registers a host or sends false data | Agents need the pre-shared key; autoregistration accepts PSK connections only |
| Monitoring opens a way into the hosts | Agents listen on no port, mon01's only on its own loopback, and agent 2 refuses `system.run` by default; the JMX user is read-only in Tomcat and in WildFly's Monitor role; RabbitMQ's monitoring user cannot declare, publish or consume; Zabbix's Consul token only reads; Oracle's monitoring user reads the catalog, the performance views and the workflow's counts and ages, never a payment; the edge checks are fixed commands that take nothing from the server; Filebeat's and Logstash's counters are on loopback only, except the desktop shipper's, which only report |
| Monitoring credentials leak from Zabbix | Passwords are secret macros, which the API and the frontend never show; Oracle's monitoring password is only in mon01's agent configuration (mode 0640, group zabbix) |
| Grafana leaks or changes monitoring data | Its admin password and encryption key are generated per machine and reach it as files (mode 0640, group grafana); its Zabbix and Elasticsearch users may only read; sign-up and anonymous access are off; it listens on loopback and is published through mon01's Nginx on the desktop's loopback |
| Someone reads or changes the logs | Every Elasticsearch caller logs in over TLS; Kibana and the API are published on loopback only; Zabbix's user may only monitor the cluster, Logstash's only add documents to the lab's data streams; the superuser's password is only in the secrets directory and the node's keystore |
| A host sends logs under another host's name, or into the other environment | Logstash accepts only clients with a certificate from the lab CA, takes the host's name from the certificate and its environment from the inventory, and tags events whose reported name differed; only the desktop's shipper names the environment, and only the lab's are accepted |
| OKD is reachable from the home network | okd-ports moves every port CRC forwards to 127.0.0.1 within two seconds, before the VM answers; `make okd-up` checks the daemon's forwards and the kernel's sockets |
| A pod reaches the desktop | Two fences deny every pod 192.168.127.254, where CRC's daemon serves its API and the desktop's loopback: an nftables rule on the node from a pod's first packet, and an AdminNetworkPolicy once it covers the pod; only bo-web gets through, to Oracle's port; `make okd-up` checks both from a pod |
| A compromised bo-web pod | It runs as an unprivileged UID on a read-only root file system, holds no token for the cluster's API, reaches Oracle as `bo_web` and nothing else, and its namespace admits only pods as restricted as it is |
| A release is replaced on its way, or built from something else | A package is accepted only with the signature of this repository's release workflow for that version's tag, from the commit its manifest names, and with every file as the manifest describes it |
| The VM reads your files | No directory is shared into the VM; libvirt's QEMU user may only pass through your home and CRC's directories |

**Known gaps, accepted for a lab:** hops inside the Podman networks are plain HTTP, AMQP and Oracle
Net (Consul gossip is encrypted); the Traefik dashboard has no login, so it is published on loopback
only; downloads are checked against their publishers' SHA-256 files over TLS, not against
signatures; the Podman secret driver stores secrets unencrypted under the user's home; the lab CA
key lives on the desktop; the Zabbix frontend is plain HTTP, published on loopback only, and all
agents share one pre-shared key; JMX is authenticated but not encrypted; the Oracle monitoring user
has SELECT_CATALOG_ROLE, which reads the whole data dictionary, as Zabbix's template needs; Kibana
is plain HTTP, published on loopback only, and Zabbix does not verify Elasticsearch's certificate;
Grafana is plain HTTP like the Zabbix frontend it shares a port with; Kibana's keystore and the file
that gives Logstash its password are protected by file permissions only; the desktop's shipper could
read all of your journal, not only the lab's services; Oracle's alert log stays in its container and
Mailpit's log in the journal, unshipped. For OKD: crc setup leaves a setuid-root helper in
`~/.crc/bin` that edits /etc/hosts, and the capability to open ports below 1024 on the crc binary;
the router's ports listen on every interface for up to two seconds while the VM boots; the node
itself and host-network pods can still reach CRC's daemon API; a new pod can reach Oracle's listener
until the policy covers it, for up to a second; WildFly's image is pulled by tag, not by digest, and
its signature is not checked; Secrets are stored unencrypted in the VM; the CRC download is checked
against a SHA-256 pinned in the repository, and the OKD bundle against its signature by CRC itself.

**Did we do a good job?** The Oracle integration test checks the grants (`ORA-41900`, a missing
privilege, for what a user must not do, and that the attempt changed nothing; the monitoring role reads
the backlog and cannot see a document, the support reads documents and cannot see a token), the API
tests cover 401, 403 and 404 for foreign documents, accounts and statements, and `make smoke` exercises
the whole path. A review by someone else is still owed.

## Resource budget

Memory limits per container, in MB: Oracle 3072, and the same again for its restored copy while there is one; RabbitMQ 4 x 512; Consul servers 4 x 256;
edge01 768, app01, app02 and bo01 1536 each (dnf needs a part of it when it installs something),
test01 3072 (both application servers); B2 relays and workers 4 x 256; cbs-sim 2 x 192; mon01
2048 (PostgreSQL, the Zabbix server and its Java gateway, PHP-FPM, Nginx and Grafana); log01
5120 (Elasticsearch with a 1 GB heap, Kibana with 1 GB, Logstash with 512 MB); Mailpit 128; the
desktop's Filebeat 256. About 23.5 GB of limits. Before monitoring the lab used 8 to 9 GB; with
Zabbix running, mon01 uses about 470 MB and Mailpit 15 MB; with the logs, the lab's containers
use 9.5 to 10.5 GiB, up to 4 GiB of it log01. OKD's VM takes 10.5 GiB while it runs, which is why
it runs on demand and log01 stops for it. bo-web's two pods run inside the VM, each limited to
1 GiB; one used about 480 MB after its start. They reserve only 160 MiB each, because Kubernetes
places pods by what is reserved, not by what is used: of the VM's 10.2 GiB, OKD's own pods reserve
about 9 and use less than 6. What they leave has to hold a third pod during a release.
