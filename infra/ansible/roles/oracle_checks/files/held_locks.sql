/* Managed by Ansible (bank-ops-lab): the locks on the tables of Business Online that are older than a
   second, who holds them, and how many sessions wait behind them. The applications keep a lock for
   milliseconds, and an upload gives up waiting for one within seconds, so the lock's age tells what a
   look at those who wait can miss. A session that waits itself has locks too, but is not the cause. One
   row on every run, so that Zabbix has a value while there is no such lock. Read in the root container,
   which sees the sessions of every database. The tables are looked up only for a lock that old. */
WITH holders AS (
    SELECT sid, MAX(ctime) AS seconds
      FROM v$lock
     WHERE type = 'TM'
       AND ctime > 1
     GROUP BY sid
), held AS (
    SELECT h.seconds,
           (SELECT COUNT(*)
              FROM v$session w
             WHERE w.final_blocking_session = h.sid
               AND w.final_blocking_session_status = 'VALID') AS waiting,
           (SELECT LISTAGG(DECODE(l.locked_mode, 6, o.object_name || ' exclusively',
                                                 4, o.object_name || ' for reading',
                                                 'rows of ' || o.object_name), ', ')
                   WITHIN GROUP (ORDER BY l.locked_mode DESC, o.object_name)
              FROM v$locked_object l
              JOIN cdb_objects o ON o.con_id = l.con_id AND o.object_id = l.object_id
             WHERE l.session_id = h.sid
               AND o.owner = 'BO_OWNER') AS what,
           CASE WHEN s.module = 'DBMS_SCHEDULER' THEN 'the job ' || s.action
                ELSE NVL(s.username, 'Oracle') || ' in ' || NVL(s.module, s.program) END
           || ' (session ' || s.sid || ',' || s.serial# || ') in ' || c.name AS who
      FROM holders h
      JOIN v$session s ON s.sid = h.sid AND s.final_blocking_session IS NULL
      JOIN v$containers c ON c.con_id = s.con_id
)
SELECT NVL(MAX(seconds), 0) AS oldest_seconds,
       NVL(SUM(waiting), 0) AS waiting,
       NVL(LISTAGG(what || ' by ' || who || CASE WHEN waiting > 0 THEN ', and ' || waiting || ' wait' END, '; '
                   ON OVERFLOW TRUNCATE) WITHIN GROUP (ORDER BY seconds DESC), 'none') AS locks
  FROM held
 WHERE what IS NOT NULL
