/* Managed by Ansible (bank-ops-lab): how old the last complete backup is, how the newest one ended, how full the
   backup area is, and whether Oracle can archive its logs into it. Without a backup it counts from the day on
   which Business Online came: the database itself is as old as Oracle's image. One row on every run. Read in the
   root container, which has the backups of every database. */
SELECT ROUND((SYSDATE - COALESCE((SELECT MAX(j.end_time)
                                    FROM v$rman_backup_job_details j
                                   WHERE j.input_type = 'DB FULL'
                                     AND j.status LIKE 'COMPLETED%'),
                                 (SELECT MIN(u.created) FROM cdb_users u WHERE u.username = 'BO_OWNER'),
                                 SYSDATE)) * 86400) AS age,
       NVL((SELECT MAX(j.status) KEEP (DENSE_RANK LAST ORDER BY j.session_key)
              FROM v$rman_backup_job_details j), 'NONE') AS newest,
       NVL((SELECT ROUND((f.space_used - f.space_reclaimable) / NULLIF(f.space_limit, 0) * 100)
              FROM v$recovery_file_dest f), 0) AS used_percent,
       i.archiver,
       ROUND((SYSDATE - i.startup_time) * 86400) AS up
  FROM v$instance i
