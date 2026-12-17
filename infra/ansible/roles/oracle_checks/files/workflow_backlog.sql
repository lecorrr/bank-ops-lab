/* Managed by Ansible (bank-ops-lab): what waits at each stage of the payment flow, counts and
   ages only (db/migrations/V4__workflow_backlog.sql). Zabbix's payment workflow template reads it
   through oracle.custom.query. */
SELECT stage, waiting, oldest_seconds
  FROM bo_owner.workflow_backlog
 ORDER BY stage
