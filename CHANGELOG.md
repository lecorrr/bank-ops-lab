# Changelog

## 1.0.0 - 2026-12-26

The lab was deleted and came back from this repository and a backup, and a tour shows it at work.

- The rebuild took 27 minutes, and every row is there again. The README has the time of each step. It brought the
  next five faults to light: a first attempt had failed
  ([postmortem](docs/postmortems/2026-12-25-no-new-lab.md)), and two of them showed only the day after
  ([postmortem](docs/postmortems/2026-12-26-no-statements.md)).
- Fixed: 0.7.0 could not be installed on a new desktop. Where logrotate had never run, its missing state file
  passed for a mistake in the new rule, and `make site` ended there.
- Fixed: on a new lab `make logging` looked for Kibana's indices with a replica while Kibana was still creating
  them, so it could fail, or leave the cluster yellow until its next run.
- Fixed: for the first hour of a new lab Grafana showed no payments and no problems, even when there were some. It
  had asked Zabbix for its hosts before there were any, and kept the answer that long.
- Fixed: after `make restore` in a new lab Oracle had temporary files that it could not use. Payments went on, and a
  long statement failed. The restore gives every database new ones and tries them, and so does the pipeline.
- Fixed: `make okd-up` failed in a new lab when OKD's VM came from the old one. bo-web's pods there tried the old
  password until Oracle locked the account. They are replaced first now, and the account is unlocked.
- A warning comes when Zabbix cannot read some checks of a service. Such a check raises no alert, whatever happens,
  and only Zabbix's own log said so.
- [A tour in eight pictures](docs/tour.md): a payment on its way through the bank, and what the people who run it
  see. `make screenshots` takes them from the running lab.
- `make traffic` sends the payments of an ordinary day from both clients, and an operator decides the large ones.
  Without it the dashboards are nearly empty.
- mon01 alone watches the memory, the swap, the processors and the disks, for the desktop that every host runs on.
  One shortage there was seven alerts.
- Zabbix made a second host out of every Consul node, with a check that fails for good, and told nobody. The
  lab's own hosts watch the nodes already. An alert about a node's health score ends now when the node is well
  again: Consul had forgotten the score before Zabbix read it often enough.
- In Kibana, the line of a request to Nginx, Traefik or Apache is its method, path and status, no longer JSON.
- The pipeline checks the scripts of `tools/` with ruff, mypy and shellcheck as well.
- A new lab starts with Business Online 1.0.1, which goes on with the other statements when one has to wait
  ([apps/CHANGELOG.md](apps/CHANGELOG.md)).

## 0.7.0 - 2026-12-25

Daily statements, backups that have been restored, and what the postmortems still asked for.

- Oracle is backed up once a day, with every change in between, and one backup a week is restored into a container
  of its own and compared with the running database, table by table. `make copy` restores the database as it was at
  any moment of the last week beside the lab, `make copy-rows` brings lost rows back from there, `make restore`
  replaces the whole database, and `make export` writes an encrypted copy for another disk. Alerts say when a
  backup or a trial is missing or has failed. Oracle runs from its larger image for this, which has RMAN.
- The pipeline does the same to a real Oracle on every push: it restores a copy, brings lost rows back, replaces
  the database after its files are gone, and moves it into a new lab.
- A new drill, `history-gone`, for which only the backup helps.
- Business Online 1.0.0 gives every account a statement of each day
  ([apps/CHANGELOG.md](apps/CHANGELOG.md)). The core banking simulator keeps the entries for it, and answers
  for any day that is over.
- `make sql` opens the database as `bo_support`, who can look at everything but the clients' tokens and change
  nothing. What that user copies lies in a tablespace of its own that ends at 1 GB. The repairs of the runbooks
  take `make dba`.
- The pipeline looks for secrets in every commit, and for dangerous settings and known vulnerabilities in what
  the lab is built from, on every push and once a week. `make scan` does the same here. Its first find was pip
  in the images of B2 and of the core banking simulator, with old copies of other libraries. It is gone.
- New alerts, each with its runbook: Oracle had not been shut down and had to recover, and statements have been
  missing for half an hour.
- systemd-oomd ends one program when the desktop runs out of memory, instead of a freeze. Ubuntu sets it up, and
  every `systemctl --user daemon-reload` took the session off its list again. The lab puts a stop to that.
- When no node is ready, the edge's 503 tells a client when to ask again (`Retry-After`).
- The two access logs on the hosts that only grew are rotated, and the last week stays.
- `make remove` deletes the lab from the desktop, after a question. It was a page of commands to copy. The drills of
  the next lab go on with the numbers of the incidents that have a postmortem.
- `make screenshots` takes pictures of the lab's consoles for the documentation.

## 0.6.0 - 2026-12-24

What the postmortems ask for: a small cause stops less, an alert names the cause, and certificates and lost
messages take care of themselves.

- Business Online 0.3.0 keeps outages small ([apps/CHANGELOG.md](apps/CHANGELOG.md)): a lock in the
  database stops the uploads and nothing else, and a message that gets lost is sent again. The same lock
  [before](docs/postmortems/2026-12-24-uploads-hang.md) and
  [after](docs/postmortems/2026-12-24-uploads-hang-2.md).
- A client gets 503 while no node of bo-web or of the back office is ready, and no longer 404, which
  says that there is no such payment.
- The lab's certificates renew themselves: a timer runs the new `make certificates` every day, which
  issues what is in its last 30 days, installs it, and requires both edges to serve theirs. Zabbix warns
  21 days before the end, when the renewal has failed for more than a week.
- Oracle gets four redo log groups of 100 MB instead of the two of 10 MB that its image has, while it
  runs. With two, a busy moment left none to switch to, and every incident came with that alert.
- `make smoke` sends its file a second time and wants the same payments back, so a deployment does too.
- Four of the five drills are different, and worth another try. In `uploads-hang` bo-web stays up, and only
  uploads fail. `payments-wait` comes in place of `payment-stuck`, whose cause is gone. The bad release has
  another fault, `list-fails`. `no-connection` leaves one thing more to repair.
- Alerts name the cause. "bo-web does not answer through the edge" ends with the reason that a client's
  program shows, such as certificate has expired. "Oracle: Tables of Business Online are locked" names the
  session that holds the lock, what it runs and what it holds, within a minute instead of five.
- New alerts for what only a client noticed before: a share of requests that end with an error, a data
  file of the application that may not grow any more, and the first message in `b2.dead-letter`.

## 0.5.0 - 2026-12-24

Incidents: the lab can be broken on purpose. A drill leaves a client's complaint, a runbook leads from
there to the cause and the repair, and a postmortem says what has to change.

- `make drill` causes one of five incidents in the running lab, in the database, RabbitMQ, the edge or
  a release, and prints what a client reports, with their payment file if it is about one.
  `make drill-check` asks as that client whether it is over, and then drafts the postmortem with the
  timeline and Zabbix's alerts. `make drill-end` puts everything back, also after a power cut in the
  middle of a drill, and names the cause. `make drills` lists the incidents by what they look like
  ([docs/drills.md](docs/drills.md)).
- `make sql ENV=test` opens SQL*Plus in the database of an environment. The queries of the runbooks
  print in rows there, and the prompt names the database.
- The pipeline tries what a drill does against a real Oracle and a real RabbitMQ, and runs the queries
  of the runbooks.
- [Runbooks](docs/runbooks) for what a client reports and for the alerts that need a person. Those alerts
  carry the address of their runbook, in the mail and in Telegram.
- Zabbix reports a session that waits for a lock in Oracle within minutes: one that has waited for a
  minute counts. The defaults of its template are four sessions and ten minutes.
- [Postmortems](docs/postmortems) of the drills and of two real incidents: the desktop that froze when
  log01 started again, and the shutdowns that ended every database like a power cut.
- `make rollback` right after another rollback does not go back further. One more step back needs the
  name of the release, so that repeating the command by mistake takes no good release away.
- b2-relay and b2-worker close their connection to RabbitMQ when they cannot start because an exchange
  is missing. What the open one left behind made a test in the pipeline fail now and then.
- The examples with `curl` in the setup guide keep tokens and passwords off the command line.

## 0.4.0 - 2026-12-24

Releases: Business Online comes as signed packages. One command installs one in test and then in prod,
with its database migration, and takes it back when a step fails.

- A system service, installed once with sudo, stops the lab before the desktop shuts down. Ubuntu
  gives a user session 5 seconds to end and then kills what is left, so every ordinary shutdown
  ended Oracle, PostgreSQL and Elasticsearch the way a power cut does.
- The hosts stop together when what they have in swap fits back into memory, and one at a time
  otherwise. `make down` and the shutdown use the same script for it, lab-stop, and `make down`
  says how each host ended.
- Business Online has releases of its own. A tag `bo-v<version>` makes the pipeline build one package
  with the WARs, the B2 image, the migrations and the release notes, sign it as the workflow it is,
  and publish it on the releases page. `make package` builds the same package without a signature,
  and `make fetch` downloads a published one and checks its signature, its commit and every file.
- The lab installs releases instead of building the applications itself. `make deploy` puts one into
  test and then into prod, which takes only a published package that passed on test. A deployment
  exports the schema before it changes it, replaces the applications node by node, and ends with a
  payment through the environment; when a step fails, the release before comes back by itself.
  `make rollback` goes back later, and `make releases` shows what runs where and every deployment.
- A node leaves the load balancer for a deployment only after the one before is back in it. Consul
  takes up to ten seconds to see a node ready again, and until now the next one did not wait for
  that. The smoke test allows for the same delay.
- `make site` and `make apps` no longer need a JDK: they install the release that each environment
  has. An existing lab gets 0.1.0 as a package with its next `make lab`, and `make apps` installs it.
- The core banking simulator stands for a system of the bank, so it is no part of a release and comes
  up with the middleware.
- Business Online 0.2.0 brings urgent payments ([apps/CHANGELOG.md](apps/CHANGELOG.md)).
- The smoke test names the version of both applications, and marks its routine payment as urgent.

## 0.3.0 - 2026-12-23

OKD: a single-node OKD 4.22 runs beside the lab on demand, with test's bo-web on it behind the
same edge, and the whole lab switches off and on with one command.

- OKD 4.22 on a single node through CRC 2.64.0, started on demand: `make okd-setup` once, then
  `make okd-up` and `make okd-down`. CRC is checked against a SHA-256 pinned in the repository,
  and its settings come from Ansible, with the kubeadmin and developer passwords generated per
  machine.
- `make okd-up` starts OKD only when it fits: the VM's memory and 2 GiB more are available, and
  4 GiB of memory and swap together would remain. Otherwise it lists what uses memory: the lab's
  containers, Docker's projects, each as the command that stops it, and the desktop's apps.
- log01 makes room for OKD: `make okd-up` stops it, and `make okd-down` starts it again when it
  fits by the same rule, or `make okd-up` itself when OKD does not start. Zabbix holds its alerts
  about the log store and the log shippers meanwhile, through maintenance windows that end by
  themselves.
- okd-ports, a user service that starts with CRC's daemon, moves every port CRC forwards from
  beyond loopback to 127.0.0.1 within two seconds; `make okd-up` checks the daemon's forwards and
  the kernel's sockets. It asks the daemon only when the desktop's listening sockets change, since
  the daemon logs every request.
- Two fences keep every pod away from the address through which the VM reaches the desktop,
  where CRC's daemon serves an unauthenticated port-forwarding API. An AdminNetworkPolicy drops a
  pod's packets once OVN-Kubernetes has applied it to the pod, which took up to a second; an
  nftables rule on the node turns them away from the first one. For the rule to see the pods'
  traffic, OVN-Kubernetes runs in local gateway mode. `make okd-up` checks both fences on every
  run from a probe pod held to the restricted profile, and reads the probe's output once it has
  finished rather than attaching to it, which lost what a fast pod printed first.
- bo-web of the test environment runs on OKD too, in two pods behind OKD's router, on the same
  database as the one on test01. `make okd-up` builds its image in the cluster from the WAR the
  hosts run, with WildFly configured by the same script, and names it after its content, so
  nothing is built twice. The pods run under the restricted-v2 SCC with a read-only root file
  system, NetworkPolicies let them talk to the router and to Oracle only, and a release replaces
  them one by one, each new pod ready before an old one goes. `make okd-smoke` sends a payment
  through them.
- While the pods are ready, test's edge sends bo-web's requests to them, and to test01's own bo-web
  otherwise. `make okd-up` registers them with Consul as a second instance of bo-web, whose Traefik
  route comes first. Consul's check decides: when the pods fail or OKD crashes, test01 serves again
  within ten seconds, and after a power cut from the start. `make okd-down` moves the traffic
  before OKD stops. The edge reaches OKD's router, which listens on the desktop's loopback only,
  through a unix socket and a container on test's network, and verifies its certificate.
- Zabbix warns when Consul has kept an instance of any service out of service for five minutes, with
  what its check got. The edge hides that from clients as long as another instance serves.
- The fences around the desktop have one gap, Oracle's port, which an AdminNetworkPolicy keeps to
  bo-web's pods; the probe pod of `make okd-up` checks that no other pod gets through.
- Everything the lab runs on the desktop hangs on one systemd target, `bank-ops-lab.target`, which
  decides whether it starts at boot. The hosts have a unit of their own there: podman's
  podman-restart.service started them at every boot, stopped or not. An existing lab needs
  `make site` once, which moves its units.
- `make down` switches the whole lab off, OKD included, and gives its 10 GiB of memory back; it
  stays off after a reboot. `make up` starts it again and waits until bo-web and the back office
  answer. Like `make lab`, it starts nothing that does not fit into the desktop's memory.
- `make down` stops the hosts one at a time, and kills one when what it has in swap would not fit
  back into memory: five hosts that stopped together on a full desktop froze it. Oracle gets a
  minute for a clean shutdown instead of podman's 10 seconds.
- Ansible asks rpm whether a package is installed and runs dnf only for a missing one. dnf loads the
  package lists of every repository first, hundreds of megabytes on every host at once, and a host
  at its memory limit kills it. Its refresh of those lists in the background is off, and the hosts
  with a Java server may use 1.5 GB instead of 1.
- libvirt's QEMU user may pass through your home and CRC's directories, search only, by ACL;
  Ubuntu's 0750 home directories otherwise keep the VM from its disk. The search permission that
  CRC gives every local account on them when it creates the VM is taken back.
- `make check` and CI run the OKD helpers' checks, among them the port watcher against a fake
  CRC daemon. CI also builds bo-web's image for OKD and starts it as OKD would, without a cluster
  (`make okd-image`).

## 0.2.0 - 2026-12-18

Monitoring and logs: Zabbix and Grafana watch every host, service and the payment flow, and
Elasticsearch keeps the logs of both environments and of the desktop's services.

- mon01: Zabbix 7.0 LTS server and frontend on PostgreSQL 16, installed from the Zabbix
  repository and configured through its API.
- Zabbix agent 2 on every host: active only, TLS with a pre-shared key, autoregistration by host
  metadata (environment and roles).
- Alerts from Warning up to an on-call user, by mail to Mailpit and to Telegram after
  `make telegram`.
- `make monitoring` starts the agents one host at a time and waits until every host reports.
- Nginx on the edge hosts and Apache on the back office hosts, through lab templates that wrap
  Zabbix's own; Nginx serves its status page on 127.0.0.1:81.
- Tomcat over JMX through the Zabbix Java gateway on mon01, as a read-only user whose password is
  a secret macro.
- WildFly over JMX on its management port, each server a Zabbix host of its own. WildFly runs
  role-based access control, with the Zabbix user in the read-only Monitor role, and no longer
  carries the stock H2 datasource.
- RabbitMQ: each cluster and each node is a Zabbix host, read over the management API by a
  monitoring user that has no rights in the vhost. A queue that holds messages for five minutes
  raises a warning.
- Consul: each cluster and each server is a Zabbix host, read with a token that can only read
  agents, nodes and services. The servers keep a minute of metrics in Prometheus format.
- Each edge host checks bo-web and the back office through its own Nginx under the public names,
  verifying the certificate, and reports the days left on the edge certificate. Three failed
  checks in a row raise a problem; a certificate in its last 30 days raises a warning.
- `make lab` issues a new edge certificate in the last 30 days of the old one.
- Oracle: one Zabbix host for the database, read by mon01's agent 2 through Oracle Instant Client
  and a named session, as `C##ZABBIX_MON`, a common read-only user that `make middleware`
  creates. mon01's agent answers its own server's passive checks on loopback. `make monitoring`
  checks that the plugin reaches the database and sees the tablespaces of every pluggable
  database; CI creates the user twice and reads them as it.
- The bank's own checks: each environment's payment workflow is a Zabbix host, fed by a
  `workflow_backlog` view (migration V4) with the count and the oldest age of documents waiting
  for B2's rules, for review and for core banking, and of outbox events waiting for the relay.
  Five minutes stuck in B2 or in the outbox raises High, an hour in review a Warning; the
  monitoring user reads that view and no payment.
- log01, a sixth lab host, with Elasticsearch 9.6 (one node, HTTPS with a certificate from the lab
  CA, every caller logged in) and Kibana 9.6, from Elastic's packages; `make logging` installs
  them. The lab, not the package's automatic setup, provides the certificates and the elastic
  password, and Kibana keeps its password and encryption keys in its keystore. Zabbix watches
  the cluster as a user that may only monitor it, and Kibana's status page.
- `make lab` checks vm.max_map_count, which Elasticsearch needs at 262144 or more, and the lab CA
  issues log01's certificate with the edges'.
- Logstash on log01 and Filebeat on every environment host bring the lab's logs into
  Elasticsearch: the Nginx and Apache access logs, and from the journal Traefik, WildFly, Tomcat
  with the back office, and the Consul agents. Filebeat proves its host with a client
  certificate from the lab CA; Logstash takes the host's name from it and the environment from
  the inventory, maps each source to ECS fields and writes the data streams
  `logs-bankops.<service>-<environment>` as a user that may only add documents. A lifecycle
  policy keeps them for about a week, and Kibana has a data view per environment.
- Traefik's access log keeps the request ID Nginx sets, so one search follows a request through
  the edge.
- Zabbix watches log delivery through counters that Filebeat and Logstash keep on loopback. A
  problem is raised for a host whose logs Logstash has not acknowledged for ten minutes, a
  Logstash that takes logs and delivers none for ten minutes or receives none for fifteen, any
  document Elasticsearch refuses, and a Filebeat or Logstash that stops answering. A host in
  several inventory groups now gets the lab template of each, with a probe per template.
- The desktop services' logs reach Elasticsearch too: a Filebeat container, `filebeat-desktop`,
  reads what B2, the simulator, RabbitMQ and the Consul servers write to your journal and ships
  it under the host name `desktop`, naming each service's environment, which Logstash checks.
  Zabbix reads its counters over the lab networks. `make lab` issues its client certificate.
- Grafana 13.4 on mon01, served by the Zabbix frontend's Nginx at `/grafana/`, with the Zabbix
  plugin and the lab's logs as data sources, each read as a user `grafana` that may only read.
  An overview dashboard shows the open problems and, per environment, the payment flow, the
  edge's requests and latency, errors by service and the log pipeline. Data sources, plugin and
  dashboards are provisioned from the repository; Zabbix watches Grafana's health.
- After a power cut: `make lab` writes new secrets, keys and certificates to disk at once, stops
  on an empty secret and names it, reissues a server certificate it cannot read, and never
  replaces the CA key. `make telegram` writes its two files to disk before it reports success.
- Fixed: the DBA scripts exited with Oracle's error number, which the shell cuts to 0 to 255, so
  an error numbered a multiple of 256 (ORA-01536, for one) exited 0. They exit 1 on any error.
- Fixed: Elasticsearch was yellow from the start, which Zabbix reported, because three empty
  indices that Kibana creates for threat intelligence ask for a replica one node cannot hold.
  `make logging` now gives every such index a replica only once a second node can hold it, and
  requires a green cluster.
- The overview dashboard no longer draws Zabbix's lines across a time the lab was off: points
  more than 90 minutes apart are not joined, so a power cut shows as a gap instead of a slope.
- Fixed: Logstash filed the B2 services' logs under `bankops.unknown`, because its check of
  dataset names allowed letters only. The lab's datasets are now one list (`log_datasets`) that
  the pipeline checks against and every shipper's role requires, and `make logging` checks that
  the desktop's logs reach each data stream it feeds, not just any. Records filed under
  `bankops.unknown` before the fix go when their week is up.
- The desktop's shipper selects records by container name, so podman's own lines in a unit
  (container ids, events) no longer reach the services' datasets.
- Fixed: at one boot podman's ready signal for Oracle never reached systemd, although the database
  answered within a minute, so systemd held the B2 services back for 20 minutes and then stopped
  and restarted Oracle at its start timeout. Oracle's unit no longer waits for its health check;
  `oracle-ready.service`, a oneshot that runs the check, is what the B2 services and Ansible wait
  for, and its timeout leaves Oracle running.
- Fixed: `make apps` deployed only when the release file on a node changed, so a server that had
  lost its application (a rebuilt WildFly configuration, a disabled deployment) stayed down
  while the run reported ok. It now deploys whatever the server is not running, and ends by
  checking that every node answers ready.

## 0.1.0 - 2026-12-16

First version: the system, two environments and the automation that builds them.

- bo-web: pain.001.001.09 upload with per-client idempotency, payer ownership checks, document
  queries; token authentication; health endpoints.
- Back office: review queue, approve and reject with CSRF protection, document history.
- Oracle schema with Flyway migrations, PL/SQL workflow packages and one least-privilege user
  per application.
- B2 relay (transactional outbox to RabbitMQ with publisher confirms) and worker (rules from
  Consul KV, postings to the core banking simulator with idempotency keys, retries in place,
  dead-lettering).
- cbs-sim: idempotent postings, account refusals and fault injection.
- Ansible: Oracle Linux 9 hosts as systemd containers; WildFly 42, Tomcat 10.1, Apache, Nginx,
  Traefik and Consul agents on them; Oracle Database Free, a 3-node RabbitMQ cluster and Consul
  servers with ACLs as Quadlet units; a lab CA; per-machine secrets; rolling deploys with
  Consul maintenance mode.
- `tools/smoke.py`: one payment end to end through the edge, including back office approval.
- CI: Maven build with an Oracle integration test, Python suites against real RabbitMQ and
  Oracle, ansible-lint.
