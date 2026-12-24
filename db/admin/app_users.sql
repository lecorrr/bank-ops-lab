-- Creates the Business Online schema owner, one database user per application and one for the people who
-- support the clients, with their roles, inside one pluggable database (BOPROD or BOTEST). Where the
-- container database has Zabbix's common user (db/admin/monitoring_user.sql, run first), the user may also
-- connect here and gets the monitoring role, which reads the workflow's counts and ages and nothing else.
--
-- Run as SYSTEM connected to the PDB. The caller defines the passwords first, on stdin, so they
-- never show up in a process list:
--   DEFINE owner_password = '...'
--   DEFINE web_password = '...'
--   DEFINE backoffice_password = '...'
--   DEFINE b2_password = '...'
--   DEFINE support_password = '...'
--
-- Safe to re-run: existing objects are kept and passwords are reset to the given values, which is
-- also how a password rotation is applied.

WHENEVER SQLERROR EXIT FAILURE ROLLBACK
SET VERIFY OFF FEEDBACK OFF HEADING OFF SERVEROUTPUT ON

DECLARE
    e_profile_exists EXCEPTION;
    e_role_exists    EXCEPTION;
    e_user_exists    EXCEPTION;
    PRAGMA EXCEPTION_INIT(e_profile_exists, -2379);
    PRAGMA EXCEPTION_INIT(e_role_exists, -1921);
    PRAGMA EXCEPTION_INIT(e_user_exists, -1920);
    l_monitoring_users PLS_INTEGER;
    l_tablespaces      PLS_INTEGER;
    l_directory        dba_data_files.file_name%TYPE;

    PROCEDURE ensure_role(p_role VARCHAR2) IS
    BEGIN
        EXECUTE IMMEDIATE 'CREATE ROLE ' || p_role;
    EXCEPTION
        WHEN e_role_exists THEN NULL;
    END ensure_role;

    -- Creates the user or, if it exists, resets its password and profile.
    PROCEDURE ensure_user(
        p_user        VARCHAR2,
        p_password    VARCHAR2,
        p_profile     VARCHAR2,
        p_tablespace  VARCHAR2 DEFAULT 'users'
    ) IS
    BEGIN
        EXECUTE IMMEDIATE 'CREATE USER ' || p_user || ' IDENTIFIED BY "' || p_password || '"'
            || ' DEFAULT TABLESPACE ' || p_tablespace || ' PROFILE ' || p_profile;
    EXCEPTION
        WHEN e_user_exists THEN
            EXECUTE IMMEDIATE 'ALTER USER ' || p_user || ' IDENTIFIED BY "' || p_password || '"'
                || ' PROFILE ' || p_profile || ' ACCOUNT UNLOCK';
    END ensure_user;
BEGIN
    -- Service accounts must not expire on their own, but ten wrong passwords lock them for an
    -- hour: a misconfigured or hostile client shows up as ORA-28000 instead of guessing forever.
    BEGIN
        EXECUTE IMMEDIATE 'CREATE PROFILE bo_service LIMIT'
            || ' FAILED_LOGIN_ATTEMPTS 10 PASSWORD_LOCK_TIME 1/24 PASSWORD_LIFE_TIME UNLIMITED';
    EXCEPTION
        WHEN e_profile_exists THEN NULL;
    END;

    ensure_role('bo_web_role');
    ensure_role('bo_backoffice_role');
    ensure_role('bo_b2_role');
    ensure_role('bo_monitor_role');
    ensure_role('bo_support_role');

    ensure_user('bo_owner', '&&owner_password', 'bo_service');
    EXECUTE IMMEDIATE 'ALTER USER bo_owner QUOTA 2G ON users';
    EXECUTE IMMEDIATE 'GRANT CREATE SESSION, CREATE TABLE, CREATE SEQUENCE, CREATE PROCEDURE, CREATE VIEW TO bo_owner';

    ensure_user('bo_web', '&&web_password', 'bo_service');
    ensure_user('bo_backoffice', '&&backoffice_password', 'bo_service');
    ensure_user('bo_b2', '&&b2_password', 'bo_service');

    EXECUTE IMMEDIATE 'GRANT CREATE SESSION, bo_web_role TO bo_web';
    EXECUTE IMMEDIATE 'GRANT CREATE SESSION, bo_backoffice_role TO bo_backoffice';
    EXECUTE IMMEDIATE 'GRANT CREATE SESSION, bo_b2_role TO bo_b2';

    -- Whoever looks something up reads the application's tables and the dictionary, and changes nothing. What
    -- they copy to work with is theirs and lies in a tablespace that ends at 1 GB, so it cannot take the
    -- room that the payments need.
    SELECT COUNT(*) INTO l_tablespaces FROM dba_tablespaces WHERE tablespace_name = 'BO_SUPPORT';
    IF l_tablespaces = 0 THEN
        SELECT SUBSTR(MIN(file_name), 1, INSTR(MIN(file_name), '/', -1))
          INTO l_directory
          FROM dba_data_files
         WHERE tablespace_name = 'SYSTEM';
        EXECUTE IMMEDIATE 'CREATE TABLESPACE bo_support DATAFILE ''' || l_directory || 'bo_support01.dbf'''
            || ' SIZE 10M AUTOEXTEND ON NEXT 10M MAXSIZE 1G';
    END IF;
    ensure_user('bo_support', '&&support_password', 'bo_service', 'bo_support');
    EXECUTE IMMEDIATE 'ALTER USER bo_support QUOTA UNLIMITED ON bo_support';
    EXECUTE IMMEDIATE 'GRANT CREATE SESSION, CREATE TABLE, SELECT_CATALOG_ROLE, bo_support_role TO bo_support';

    -- A database without monitoring has no such user; the grant is made on the run after it gets one.
    SELECT COUNT(*) INTO l_monitoring_users FROM dba_users WHERE username = 'C##ZABBIX_MON';
    IF l_monitoring_users > 0 THEN
        EXECUTE IMMEDIATE 'GRANT CREATE SESSION, bo_monitor_role TO c##zabbix_mon';
    END IF;
END;
/

UNDEFINE owner_password web_password backoffice_password b2_password support_password
EXIT
