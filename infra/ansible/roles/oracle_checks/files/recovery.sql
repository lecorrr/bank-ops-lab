/* Managed by Ansible (bank-ops-lab): whether Oracle had to recover when it started, because it had ended
   without a shutdown. It recovers by itself and says so in its alert log only. Reading that log takes a while,
   so it is asked for in the first hour after a start, and the alert ends with that hour. One row on every run. */
SELECT TO_CHAR(i.startup_time, 'YYYY-MM-DD HH24:MI') AS started,
       CASE WHEN i.startup_time > SYSDATE - 1/24 THEN
           (SELECT COUNT(*)
              FROM v$diag_alert_ext a
             WHERE a.originating_timestamp >= SYSTIMESTAMP - NUMTODSINTERVAL(SYSDATE - i.startup_time, 'DAY')
               AND a.message_text LIKE '%Beginning crash recovery of%')
       ELSE 0 END AS recoveries
  FROM v$instance i
