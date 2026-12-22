#!/bin/bash
# Runs on CRC's node as root, from a privileged pod in the node's namespaces: chroot /host bash -c.
#
# FENCE_MODE=install puts the node's fence in place: the nftables rules FENCE_RULES in
# /etc/bankops/fence.nft, and the unit FENCE_UNIT, which loads them before CRI-O and the kubelet
# start. It changes only what differs, and says "fence changed: <what it did>" or
# "fence unchanged". FENCE_MODE=status changes nothing.
#
# Both then print the unit's state and the loaded table, whose counter says how many packets the
# rule has turned away, and fail unless the table turns away packets for FENCE_ADDRESS.
set -euo pipefail

nft=/usr/sbin/nft
rules=/etc/bankops/fence.nft
unit=bankops-fence.service
unit_file=/etc/systemd/system/$unit
table=(ip bankops_fence)

if [ ! -x "$nft" ]; then
  echo "fence-error $nft is missing"
  exit 1
fi

# stage PATH CONTENT: writes CONTENT to PATH.new, unless PATH holds it already (then returns 1)
stage() {
  printf '%s\n' "$2" >"$1.new"
  if cmp -s "$1.new" "$1"; then
    rm -f "$1.new"
    return 1
  fi
}

# loaded: whether the kernel holds the table, with its rule for the desktop's address
loaded() {
  grep -q "ip daddr $FENCE_ADDRESS .*reject" <<<"$("$nft" list table "${table[@]}" 2>/dev/null)"
}

install() {
  local did=() rules_changed=no
  mkdir -p "${rules%/*}"
  if stage "$rules" "$FENCE_RULES"; then
    "$nft" --check --file "$rules.new"
    mv "$rules.new" "$rules"
    rules_changed=yes
    did+=("wrote $rules")
  fi
  if stage "$unit_file" "$FENCE_UNIT"; then
    mv "$unit_file.new" "$unit_file"
    systemctl daemon-reload
    # Its [Install] section may have changed, and with it where the unit is enabled.
    systemctl reenable "$unit"
    did+=("wrote $unit_file")
  fi
  if [ "$(systemctl is-enabled "$unit" 2>/dev/null)" != enabled ]; then
    systemctl enable "$unit"
    did+=("enabled $unit")
  fi
  if ! systemctl is-active --quiet "$unit"; then
    systemctl start "$unit"
    did+=("started $unit")
  elif [ "$rules_changed" = yes ] || ! loaded; then
    systemctl reload "$unit"
    did+=("reloaded the rules")
  fi
  if [ ${#did[@]} -eq 0 ]; then
    echo "fence unchanged"
  else
    list=$(printf '%s, ' "${did[@]}")
    echo "fence changed: ${list%, }"
  fi
}

case $FENCE_MODE in
  install) install ;;
  status) ;;
  *)
    echo "fence-error unknown FENCE_MODE: $FENCE_MODE"
    exit 1
    ;;
esac

echo "unit $(systemctl is-enabled "$unit" 2>/dev/null || true) $(systemctl is-active "$unit" 2>/dev/null || true)"
if ! loaded; then
  echo "fence-error no rule turns packets for $FENCE_ADDRESS away"
  exit 1
fi
"$nft" list table "${table[@]}"
