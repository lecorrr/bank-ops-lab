-- Creates C##ZABBIX_MON, the common user Zabbix's Oracle plugin monitors the database with, in the
-- container database (CDB$ROOT). It reads the data dictionary and the dynamic performance views,
-- across containers for the tablespaces, with the grants Zabbix's plugin documents. It reads no
-- application table: in each pluggable database, db/admin/app_users.sql, run after this script,
-- lets it connect and read the workflow's counts and ages (bo_monitor_role).
--
-- Run as SYSDBA in CDB$ROOT. The caller defines the password first, on stdin, so it never shows
-- up in a process list:
--   DEFINE zabbix_password = '...'
--
-- Safe to re-run: existing objects are kept and the password is reset to the given value, which
-- is also how a password rotation is applied.

WHENEVER SQLERROR EXIT FAILURE ROLLBACK
SET VERIFY OFF FEEDBACK OFF HEADING OFF

DECLARE
    e_profile_exists EXCEPTION;
    e_user_exists    EXCEPTION;
    PRAGMA EXCEPTION_INIT(e_profile_exists, -2379);
    PRAGMA EXCEPTION_INIT(e_user_exists, -1920);
BEGIN
    -- Like bo_service in the PDBs: the password does not expire on its own, but ten wrong ones
    -- lock the account for an hour.
    BEGIN
        EXECUTE IMMEDIATE 'CREATE PROFILE c##bo_monitor LIMIT'
            || ' FAILED_LOGIN_ATTEMPTS 10 PASSWORD_LOCK_TIME 1/24 PASSWORD_LIFE_TIME UNLIMITED'
            || ' CONTAINER=ALL';
    EXCEPTION
        WHEN e_profile_exists THEN NULL;
    END;

    BEGIN
        EXECUTE IMMEDIATE 'CREATE USER c##zabbix_mon IDENTIFIED BY "&&zabbix_password"'
            || ' PROFILE c##bo_monitor CONTAINER=ALL';
    EXCEPTION
        WHEN e_user_exists THEN
            EXECUTE IMMEDIATE 'ALTER USER c##zabbix_mon IDENTIFIED BY "&&zabbix_password"'
                || ' PROFILE c##bo_monitor ACCOUNT UNLOCK CONTAINER=ALL';
    END;
END;
/

-- The CDB_* views show the user every container's rows, which the tablespace checks need.
ALTER USER c##zabbix_mon SET CONTAINER_DATA=ALL CONTAINER=CURRENT;

GRANT CONNECT, CREATE SESSION TO c##zabbix_mon;
GRANT SELECT_CATALOG_ROLE TO c##zabbix_mon;
GRANT SELECT ON v_$instance TO c##zabbix_mon;
GRANT SELECT ON v_$database TO c##zabbix_mon;
GRANT SELECT ON v_$sysmetric TO c##zabbix_mon;
GRANT SELECT ON v_$system_parameter TO c##zabbix_mon;
GRANT SELECT ON v_$session TO c##zabbix_mon;
GRANT SELECT ON v_$recovery_file_dest TO c##zabbix_mon;
GRANT SELECT ON v_$active_session_history TO c##zabbix_mon;
GRANT SELECT ON v_$osstat TO c##zabbix_mon;
GRANT SELECT ON v_$process TO c##zabbix_mon;
GRANT SELECT ON v_$datafile TO c##zabbix_mon;
GRANT SELECT ON v_$pgastat TO c##zabbix_mon;
GRANT SELECT ON v_$sgastat TO c##zabbix_mon;
GRANT SELECT ON v_$log TO c##zabbix_mon;
GRANT SELECT ON v_$archive_dest TO c##zabbix_mon;
GRANT SELECT ON v_$asm_diskgroup TO c##zabbix_mon;
GRANT SELECT ON v_$asm_diskgroup_stat TO c##zabbix_mon;
GRANT SELECT ON dba_users TO c##zabbix_mon;
-- The alert log, which alone says whether Oracle had to recover when it started.
GRANT SELECT ON v_$diag_alert_ext TO c##zabbix_mon;

UNDEFINE zabbix_password
EXIT
