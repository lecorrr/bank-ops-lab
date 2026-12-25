#!/bin/bash
# Deletes the lab from this desktop: its containers and images, every payment and backup, every password, and
# the services that start it. What is in git stays, and so does the VM of OKD. make export keeps the data for
# later (docs/setup.md, section 7).
#   tools/remove.sh          asks first
#   tools/remove.sh --yes
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

state=$HOME/.local/share/bank-ops-lab
files=("$HOME/.config/containers/systemd" "$HOME/.config/systemd/user")
hosts=(edge01 app01 app02 bo01 test01 mon01 log01)

case "${1:-}" in
  --yes) ;;
  '')
    echo "This deletes the lab: prod and test with every payment, their backups, the logs and all passwords."
    [ -d "$HOME/.crc/machines/crc" ] &&
      echo "OKD's VM stays in ~/.crc. If it is to go as well, that comes first: docs/setup.md, section 8."
    read -rp "Type remove to go on: " answer
    [ "$answer" = remove ] || { echo "Nothing has changed."; exit 1; }
    ;;
  *)
    echo "usage: $0 [--yes]" >&2
    exit 2
    ;;
esac

each() { # COMMAND...: with the names on stdin, all at once and only if there are any
  xargs --no-run-if-empty "$@"
}

# When a run has broken off, the next one takes away what is left. The lab is off by then.
if systemctl --user cat bank-ops-lab.target > /dev/null 2>&1; then make down; fi
podman rm --force --ignore "${hosts[@]}" oracle-restored > /dev/null

# Every file that Ansible has put there for the lab says so, and other projects have theirs beside them.
for directory in "${files[@]}"; do
  [ -d "$directory" ] || continue
  { grep --recursive --files-with-matches --null --fixed-strings bank-ops-lab "$directory" || [ $? -eq 1 ]; } |
    each --null rm --
  # The links to units that have just gone, and the directories that were there for them.
  find "$directory" -xtype l \( -name 'lab-*' -o -name 'okd*' -o -name 'bank-ops-lab.target' \
    -o -path '*/bank-ops-lab.target.wants/*' \) -delete
  for made in bank-ops-lab.target.wants crc-daemon.service.wants -.slice.d; do
    [ ! -d "$directory/$made" ] || rmdir --ignore-fail-on-non-empty "$directory/$made"
  done
done
systemctl --user daemon-reload

podman volume ls --quiet | grep '^bankops-' | each podman volume rm > /dev/null || true
podman secret ls --format '{{.Name}}' | grep '^bankops-' | each podman secret rm > /dev/null || true
podman network ls --format '{{.Name}}' | grep '^bankops-' | each podman network rm > /dev/null || true
podman images --format '{{.Repository}}:{{.Tag}}' | grep '^localhost/bankops/' | each podman rmi --force > /dev/null || true
rm -rf "$state"

left=$({
  podman ps --all --format '{{.Names}}' | grep -xF -f <(printf '%s\n' "${hosts[@]}")
  podman volume ls --quiet | grep '^bankops-'
  grep --recursive --files-with-matches --fixed-strings bank-ops-lab "${files[@]}"
} 2> /dev/null || true)
[ -z "$left" ] || { printf 'These are still there:\n%s\n' "$left" >&2; exit 1; }
echo "The lab is gone. make site builds a new one."
