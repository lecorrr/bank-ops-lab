-- Gives Oracle a place for its archived logs and backups, apart from the data files, and says how far back it
-- keeps them. Run as SYSDBA in CDB$ROOT, while the database is in use.
--
-- A log is archived when it is full or 15 minutes old, so whoever has the backup area and nothing else gets
-- everything back but the last quarter of an hour.
--
-- Safe to re-run. Without anything to do it prints nothing.

WHENEVER SQLERROR EXIT FAILURE
SET SERVEROUTPUT ON FEEDBACK OFF

DECLARE
    PROCEDURE set_parameter(p_name IN VARCHAR2, p_value IN VARCHAR2, p_as_sql IN VARCHAR2) IS
        l_now v$system_parameter.value%TYPE;
    BEGIN
        SELECT value INTO l_now FROM v$system_parameter WHERE name = p_name;
        IF l_now IS NULL OR l_now <> p_value THEN
            EXECUTE IMMEDIATE 'ALTER SYSTEM SET ' || p_name || ' = ' || p_as_sql || ' SCOPE = BOTH';
            DBMS_OUTPUT.PUT_LINE(p_name || ' is ' || p_as_sql || ' now.');
        END IF;
    END set_parameter;
BEGIN
    -- Backups of a week and the logs between them take about 5 GB. What is older stays until Oracle needs the
    -- room. If there is nothing old left to give up, it stops.
    set_parameter('db_recovery_file_dest_size', TO_CHAR(20 * POWER(1024, 3)), '20G');
    set_parameter('db_recovery_file_dest', '/opt/oracle/backup', '''/opt/oracle/backup''');
    set_parameter('archive_lag_target', '900', '900');
    -- The control file knows every backup of the last two weeks, a week longer than RMAN keeps them.
    set_parameter('control_file_record_keep_time', '14', '14');
END;
/

EXIT
