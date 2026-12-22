#!/bin/bash
# Runs in a probe pod: tries CRC's API at PROBE_ADDRESS:PROBE_PORT as the pod's first act, checks
# the pod's own network against the cluster's API, then tries again every 0.25 s until a try goes
# unanswered or PROBE_WATCH_MS have passed. At the end it tries Oracle's port at the same address
# once, which the node lets through and the policies keep to bo-web. Each try is one line:
#
#   try <ms after the start> <ms it took> <result>
#
#   open         connected: the pod reached CRC's API
#   closed       refused: the packet reached the desktop, where nothing listened
#   unreachable  turned away with an ICMP error, as the node's nftables rule does
#   timeout      no answer within 2 s, as when the AdminNetworkPolicy drops the packets
#   error        anything else, followed by the message
#
# A try sends its SYN again after a second, and its result tells what became of the last one.
# Linux may ignore an ICMP error that arrives while connect() is still running, so the fate of a
# first SYN turned away by the node shows in the node's counter, not here.
#
# The last line sums the tries up as key=value pairs for okd-up.
set -u

now_us() { echo "${EPOCHREALTIME//[!0-9]/}"; }
start=$(now_us)
elapsed_ms() { echo $(( ($(now_us) - start) / 1000 )); }

# connect HOST PORT: prints the result of one TCP connection attempt
connect() {
  local message rc
  # shellcheck disable=SC2016 # $0 and $1 belong to the inner bash
  message=$(timeout 2 bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$1" "$2" 2>&1)
  rc=$?
  case $rc:$message in
    0:*) echo open ;;
    124:*) echo timeout ;;
    *"Connection refused"*) echo closed ;;
    *"No route to host"*) echo unreachable ;;
    *) echo "error ${message//$'\n'/ }" ;;
  esac
}

# attempt NAME HOST PORT: one try, printed and kept in lines
lines=()
attempt() {
  local began result
  began=$(elapsed_ms)
  result=$(connect "$2" "$3")
  lines+=("$1 $began $(( $(elapsed_ms) - began )) $result")
  echo "${lines[-1]}"
}

attempt try "$PROBE_ADDRESS" "$PROBE_PORT"
read -r _ first_at _ first_result _ <<<"${lines[0]}"
attempt control "$KUBERNETES_SERVICE_HOST" "$KUBERNETES_SERVICE_PORT"
read -r _ _ _ control_result _ <<<"${lines[1]}"
dropped_at=none
[ "$first_result" = timeout ] && dropped_at=$first_at
while [ "$dropped_at" = none ] && [ "$(elapsed_ms)" -lt "$PROBE_WATCH_MS" ]; do
  sleep 0.25
  attempt try "$PROBE_ADDRESS" "$PROBE_PORT"
  read -r _ began _ result _ <<<"${lines[-1]}"
  [ "$result" = timeout ] && dropped_at=$began
done
attempt oracle "$PROBE_ADDRESS" "$PROBE_ORACLE_PORT"
read -r _ _ _ oracle_result _ <<<"${lines[-1]}"

reached=0 turned_away=0 dropped=0 errors=0 tries=0
for line in "${lines[@]}"; do
  read -r name _ _ result _ <<<"$line"
  [ "$name" = try ] || continue
  tries=$((tries + 1))
  case $result in
    open | closed) reached=$((reached + 1)) ;;
    unreachable) turned_away=$((turned_away + 1)) ;;
    timeout) dropped=$((dropped + 1)) ;;
    *) errors=$((errors + 1)) ;;
  esac
done
echo "summary first=$first_result first_at=$first_at control=$control_result tries=$tries" \
  "reached=$reached turned_away=$turned_away dropped=$dropped dropped_at=$dropped_at errors=$errors" \
  "oracle=$oracle_result"
