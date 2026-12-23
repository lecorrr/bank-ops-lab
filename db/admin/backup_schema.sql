-- Exports the schema BO_OWNER of one pluggable database with Data Pump into the directory BO_BACKUP
-- (/opt/oracle/oradata/backup in the database's volume). All tables are exported as they were at one
-- moment, while the applications go on working. A release runs it before its migrations.
--
-- Run as SYSTEM connected to the PDB. The caller creates that directory and names the dump first:
--   DEFINE dump_file = 'test-before-0.2.0.dmp'
--
-- The export's own report is <dump_file>.log beside the dump. Its last line says whether it completed
-- without errors; this script only fails when the job could not run to its end.

WHENEVER SQLERROR EXIT FAILURE ROLLBACK
SET VERIFY OFF FEEDBACK OFF HEADING OFF SERVEROUTPUT ON

CREATE OR REPLACE DIRECTORY bo_backup AS '/opt/oracle/oradata/backup';

DECLARE
    l_job    NUMBER;
    l_state  VARCHAR2(30);
BEGIN
    -- Its own name per run: a job that a power cut ended keeps its name until somebody removes it.
    l_job := DBMS_DATAPUMP.OPEN(
        operation => 'EXPORT',
        job_mode  => 'SCHEMA',
        job_name  => 'BO_BACKUP_' || TO_CHAR(SYSTIMESTAMP, 'YYYYMMDDHH24MISS'));
    DBMS_DATAPUMP.ADD_FILE(
        handle    => l_job,
        filename  => '&&dump_file',
        directory => 'BO_BACKUP',
        filetype  => DBMS_DATAPUMP.KU$_FILE_TYPE_DUMP_FILE,
        reusefile => 1);
    DBMS_DATAPUMP.ADD_FILE(
        handle    => l_job,
        filename  => '&&dump_file..log',
        directory => 'BO_BACKUP',
        filetype  => DBMS_DATAPUMP.KU$_FILE_TYPE_LOG_FILE,
        reusefile => 1);
    DBMS_DATAPUMP.METADATA_FILTER(l_job, 'SCHEMA_EXPR', '= ''BO_OWNER''');
    DBMS_DATAPUMP.SET_PARAMETER(l_job, 'FLASHBACK_SCN', DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER);
    DBMS_DATAPUMP.START_JOB(l_job);
    DBMS_DATAPUMP.WAIT_FOR_JOB(l_job, l_state);
    IF l_state <> 'COMPLETED' THEN
        RAISE_APPLICATION_ERROR(-20010, 'the export ended as ' || l_state);
    END IF;
END;
/
EXIT
