#!/bin/bash
# SQL*Plus in the database of one environment, as bo_support, who reads the tables of Business Online and the
# dictionary and changes nothing. --dba opens it as SYSDBA instead, for the repairs that a runbook gives, and
# --copy the same in the copy that make copy has restored, which nobody else uses.
set -euo pipefail

case "${1:-} ${2:-}" in
  'prod ' | 'test ' | 'prod --dba' | 'test --dba' | 'prod --copy' | 'test --copy') ;;
  *)
    echo "usage: $0 prod|test [--dba|--copy]" >&2
    exit 2
    ;;
esac
pdb=BO${1^^}
oracle=oracle
[ "${2:-}" = --copy ] && oracle="oracle-restored"
secret=${XDG_DATA_HOME:-$HOME/.local/share}/bank-ops-lab/secrets/$1-db-support
exec=(podman exec -i)
[ -t 0 ] && exec+=(-t)

podman exec -i "$oracle" sh -c 'cat > /tmp/console.sql' < "$(dirname "${BASH_SOURCE[0]}")/../db/admin/console.sql"
if [ -n "${2:-}" ]; then
  exec "${exec[@]}" -e ORACLE_PDB_SID="$pdb" "$oracle" sqlplus / as sysdba @/tmp/console.sql
fi
if [ ! -r "$secret" ]; then
  echo "bo_support has no password yet, make site gives it one ($secret)" >&2
  exit 1
fi

# SQL*Plus takes a password on its command line, where every process can see it, or from the keyboard. So the
# login comes in a file that only Oracle's own user may read, and the first thing the file does is to go.
login=$(podman exec -i oracle sh -c '
  umask 077
  file=$(mktemp /tmp/login-XXXXXX.sql)
  { echo "HOST rm $file"; cat; } > "$file"
  echo "$file"' << LOGIN
WHENEVER SQLERROR EXIT FAILURE
CONNECT bo_support/"$(< "$secret")"@//localhost:1521/$pdb
WHENEVER SQLERROR CONTINUE
@/tmp/console.sql
LOGIN
)
exec "${exec[@]}" oracle sqlplus /nolog "@$login"
