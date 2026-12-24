-- Gives the database four redo log groups of 100 MB. Oracle's container image has two of 10 MB: one is
-- always being written, and the other is not free before the checkpoint has passed it. At a busy moment
-- there is then no group to switch to, and every COMMIT waits.
--
-- Run as SYSDBA in CDB$ROOT, while the database is in use: the redo log belongs to the whole container
-- database.
--
-- Safe to re-run, also after a run that broke off half way. Without anything to do it prints nothing.

WHENEVER SQLERROR EXIT FAILURE
SET SERVEROUTPUT ON FEEDBACK OFF

DECLARE
    c_groups    CONSTANT PLS_INTEGER := 4;
    c_megabytes CONSTANT PLS_INTEGER := 100;
    c_patience  CONSTANT PLS_INTEGER := 120;

    e_group_is_current EXCEPTION;
    e_group_is_active  EXCEPTION;
    PRAGMA EXCEPTION_INIT(e_group_is_current, -1623);
    PRAGMA EXCEPTION_INIT(e_group_is_active, -1624);

    l_directory v$logfile.member%TYPE;
    l_present   PLS_INTEGER;

    PROCEDURE add_group(p_group IN PLS_INTEGER) IS
    BEGIN
        -- REUSE takes over the file that a dropped group has left behind, at the new size.
        EXECUTE IMMEDIATE 'ALTER DATABASE ADD LOGFILE GROUP ' || p_group || ' (''' || l_directory || 'redo'
            || TO_CHAR(p_group, 'FM00') || '.log'') SIZE ' || c_megabytes || 'M REUSE';
        DBMS_OUTPUT.PUT_LINE('Redo log group ' || p_group || ' has ' || c_megabytes || ' MB now.');
    END add_group;

    -- Oracle drops a group once it is neither written nor needed after a crash. A switch ends the first, and
    -- a checkpoint the second.
    PROCEDURE drop_group(p_group IN PLS_INTEGER) IS
        l_status v$log.status%TYPE;
    BEGIN
        FOR attempt IN 1 .. c_patience LOOP
            SELECT status INTO l_status FROM v$log WHERE group# = p_group;
            IF l_status = 'CURRENT' THEN
                EXECUTE IMMEDIATE 'ALTER SYSTEM SWITCH LOGFILE';
            ELSIF l_status = 'ACTIVE' THEN
                EXECUTE IMMEDIATE 'ALTER SYSTEM CHECKPOINT';
            ELSE
                BEGIN
                    EXECUTE IMMEDIATE 'ALTER DATABASE DROP LOGFILE GROUP ' || p_group;
                    RETURN;
                EXCEPTION
                    -- The database switched to it in the meantime.
                    WHEN e_group_is_current OR e_group_is_active THEN NULL;
                END;
            END IF;
            DBMS_SESSION.SLEEP(1);
        END LOOP;
        RAISE_APPLICATION_ERROR(-20001, 'redo log group ' || p_group || ' is still ' || l_status);
    END drop_group;
BEGIN
    SELECT MIN(SUBSTR(member, 1, INSTR(member, '/', -1))) INTO l_directory FROM v$logfile;

    -- The missing ones first: a database keeps two groups at least.
    FOR this_one IN 1 .. c_groups LOOP
        SELECT COUNT(*) INTO l_present FROM v$log WHERE group# = this_one;
        IF l_present = 0 THEN
            add_group(this_one);
        END IF;
    END LOOP;

    FOR small IN (SELECT group# FROM v$log WHERE bytes < c_megabytes * 1024 * 1024 ORDER BY group#) LOOP
        drop_group(small.group#);
        add_group(small.group#);
    END LOOP;
END;
/

EXIT
