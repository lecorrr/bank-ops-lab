/* Managed by Ansible (bank-ops-lab): what waits at each stage of the payment flow, and the statements that are
   missing, counts and ages only (the view workflow_backlog in db/migrations). Zabbix's payment workflow
   template reads it through oracle.custom.query. */
SELECT stage, waiting, oldest_seconds
  FROM bo_owner.workflow_backlog
 ORDER BY stage
