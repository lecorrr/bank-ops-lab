# A tour in eight pictures

What happens to a payment, and what the people who run the bank see of it. `make screenshots` takes the pictures
from the running lab. The clients, the accounts and the amounts are made up.

## The bank at a glance

![Grafana's overview of prod: open problems, payments that wait, requests and response times at the edge](images/overview.png)

Zabbix measures, Filebeat ships the logs, and Grafana shows both on one page: what is wrong, how many payments wait
and how long, and what the edge answers. A switch at the top changes from prod to test.

Both problems were real on the morning of this picture. The desktop was short of memory, and two accounts had not got
their statement of the day before ([postmortem](postmortems/2026-12-26-no-statements.md)).

## Payments that wait for a person

![The review queue of the back office with three payments](images/review-queue.png)

A client has uploaded a file of payment orders (ISO 20022 pain.001). The bank's rules, which live in Consul, let
small payments through and leave the large ones to an operator. The urgent one is on top.

## One payment and its history

![A payment in the back office: its data, and every change of its status](images/payment.png)

The operator has approved it, and core banking has booked it. Each step is written in the same transaction as the
change itself, so the history has no gaps, and each has its time and its author.

## The same payment in the logs

![Kibana: eight lines that Nginx, WildFly, Traefik, the worker and Apache have written about one payment](images/trace.png)

Nginx gives every request a number, and each service writes it down, or the number of the payment, as JSON. One
query then shows the whole way: through the edge to WildFly, the rule that sends the payment to an operator, the
approval in the back office, and the booking in core banking.

## Two nodes behind one address

![Traefik with both nodes of bo-web, up](images/nodes.png)

bo-web runs on two WildFly nodes that report to Consul, and Traefik takes its routes from there. A new release goes
to one node at a time, and the clients notice nothing.

## The queues between the services

![RabbitMQ's quorum queues](images/queues.png)

Three nodes keep a copy of every message, and one of them may fail. What nobody can process ends in
`b2.dead-letter`, and the first message there raises an alert.

## When something breaks

![A problem in Zabbix, with the menu that leads to its runbook](images/problem.png)

`make drill` has broken this on purpose: a monthly report keeps the payments table locked, and clients get errors.
The alert names the session that holds the lock, and its menu leads to the runbook. What came out of the
[drills](drills.md) is in the [postmortems](postmortems), with what has changed since.

## The same application on OKD

![The deployment of bo-web in OKD's console, with its two pods](images/okd.png)

`make okd-up` starts OKD in a VM, builds the image there and lets two pods serve test's clients in place of its
WildFly host. The edge switches by itself, there and back.
