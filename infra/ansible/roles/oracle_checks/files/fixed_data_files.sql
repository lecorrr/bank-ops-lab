/* Managed by Ansible (bank-ops-lab): the data files behind Business Online's tables that may not grow,
   because AUTOEXTEND is off or the file is as large as it may get. One row on every run, with a count of
   0 while all is well. Read in the root container, which sees the files of every database. */
SELECT COUNT(*) AS files,
       NVL(LISTAGG(c.name || ' ' || f.tablespace_name || ', file ' || f.file_id || ' with '
                   || ROUND(f.bytes / 1048576) || ' MB', '; ') WITHIN GROUP (ORDER BY c.name, f.file_id),
           'none') AS names
  FROM cdb_data_files f
  JOIN v$containers c ON c.con_id = f.con_id
 WHERE f.maxbytes <= f.bytes
   AND EXISTS (SELECT 1
                 FROM cdb_users u
                WHERE u.con_id = f.con_id
                  AND u.username = 'BO_OWNER'
                  AND u.default_tablespace = f.tablespace_name)
