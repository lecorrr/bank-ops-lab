# Drills

`make drill` breaks something in the running lab and prints what a client of the bank or an operator reports, and
no more.
Finding the cause and repairing it is the exercise. The lab checks the repair the way the client would, and
then writes the facts into the draft of a postmortem.

```bash
make drill          # causes one of the incidents and prints its ticket, after up to three minutes
make drill-check    # is the client served again? If so, the drill is over
make drill-end      # stops the drill: puts everything back and says what it was
make drills         # the incidents by what they look like, and how the last drill of each went
```

`make drill` picks an incident that you have not resolved yet, and once you have resolved them all, the one
that was longest ago. `make drill DRILL=uploads-hang` takes that one.

## What to expect

- The incident is real. Alerts go out by mail and Telegram, and until it is over a part of prod or of test does
  not work. The payments that a drill sends go to the payee on the block list wherever they can, so they wait
  for no operator and move no money.
- There is one drill at a time, and none on an environment that does not serve its clients when it starts.
- The ticket has the client's words, and their payment file if it is about one. The [runbooks](runbooks) say
  where to begin, and every alert that has a runbook links to it.
- There is more than one good repair. The check asks what the client gets, not which command you have used. What
  the drill had changed and your repair did not need to touch is put back at the end, and named.
- `make drill-check` before the repair is complete tells what the client still runs into, and costs nothing.

## Afterwards

The draft lies in [postmortems](postmortems), named by the day and the incident. It has the ticket, the timeline
with Zabbix's alerts, and the cause. How it was found, what was done and why, and above all what changes, is for
the one who did it. The last part is the reason to do drills at all: an alert that came late, a check that would
have caught it, a step in the runbook that was wrong.

A drill that you have stopped has nothing to write up. `make drill-end` names the cause, the runbook that leads
to it, and the command that causes the same incident again.

## If a drill is interrupted

What a drill changes is written down before it is changed, in `~/.local/share/bank-ops-lab/drills`. After a power
cut, while a drill is open or in the middle of its start, `make drill-end` puts everything back once the lab is
up again. An open drill can also go on: the ticket is still the same.

## Adding one

An incident is a class in `tools/drill/src/bodrill/incidents.py`: how to cause it, what remains of it for a
client, how to put it back, and the words for the ticket and the postmortem. The tests run every incident on a
lab that only pretends: it has to show, to be over after the repair, and to leave nothing behind. What a drill
does to Oracle and to RabbitMQ is tested against real ones in the pipeline, as are the queries in the runbooks.
