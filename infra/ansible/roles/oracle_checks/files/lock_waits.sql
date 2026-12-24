/* Managed by Ansible (bank-ops-lab): sessions that wait for a lock, and who is in front of them. One
   row on every run, so that Zabbix has a value while nobody waits. Read in the root container, which
   sees the sessions of every database. The objects are looked up only when somebody waits. */
WITH waiting AS (
    SELECT con_id, final_blocking_session AS sid, COUNT(*) AS sessions, MAX(wait_time_micro) / 1000000 AS seconds
      FROM v$session
     WHERE event LIKE 'enq: %'
       AND final_blocking_session_status = 'VALID'
     GROUP BY con_id, final_blocking_session
), in_front AS (
    SELECT w.sessions, w.seconds,
           w.sessions || ' in ' || c.name || ' behind '
           || CASE WHEN b.module = 'DBMS_SCHEDULER' THEN 'the job ' || b.action
                   ELSE NVL(b.username, 'Oracle') || ' in ' || NVL(b.module, b.program) END
           || ' (session ' || b.sid || ',' || b.serial# || '), which holds '
           || NVL((SELECT LISTAGG(DECODE(l.locked_mode, 6, o.object_name || ' exclusively',
                                                        4, o.object_name || ' for reading',
                                                        'rows of ' || o.object_name), ', ')
                          WITHIN GROUP (ORDER BY l.locked_mode DESC, o.object_name)
                     FROM v$locked_object l
                     JOIN cdb_objects o ON o.con_id = l.con_id AND o.object_id = l.object_id
                    WHERE l.con_id = w.con_id AND l.session_id = w.sid), 'no table') AS queue
      FROM waiting w
      JOIN v$session b ON b.con_id = w.con_id AND b.sid = w.sid
      JOIN v$containers c ON c.con_id = w.con_id
)
SELECT NVL(SUM(sessions), 0) AS waiting,
       NVL(TRUNC(MAX(seconds)), 0) AS longest_seconds,
       NVL(LISTAGG(queue, '; ' ON OVERFLOW TRUNCATE) WITHIN GROUP (ORDER BY sessions DESC), 'nobody') AS in_front
  FROM in_front
