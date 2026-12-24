-- What make sql and make dba run first. The queries of the runbooks then print one row per line and moments
-- with their time, and the prompt says which database this is, and whether one is its DBA.
SET LINESIZE 200 PAGESIZE 100 TAB OFF
ALTER SESSION SET NLS_DATE_FORMAT = 'YYYY-MM-DD HH24:MI:SS';
ALTER SESSION SET NLS_TIMESTAMP_TZ_FORMAT = 'YYYY-MM-DD HH24:MI:SS TZH:TZM';

COLUMN owner FORMAT A12
COLUMN username FORMAT A12
COLUMN program FORMAT A30
COLUMN module FORMAT A16
COLUMN action FORMAT A20
COLUMN event FORMAT A32
COLUMN held FORMAT A10
COLUMN object_name FORMAT A34
COLUMN segment_name FORMAT A34
COLUMN file_name FORMAT A50
COLUMN job_name FORMAT A22
COLUMN job_action FORMAT A60 WORD_WRAPPED
COLUMN comments FORMAT A40 WORD_WRAPPED
COLUMN repeat_interval FORMAT A30
COLUMN event_type FORMAT A20
COLUMN status_reason FORMAT A40 WORD_WRAPPED
COLUMN created_at FORMAT A26
COLUMN updated_at FORMAT A26
COLUMN published_at FORMAT A26

SET TERMOUT OFF
COLUMN console_of NEW_VALUE console_of
SELECT SYS_CONTEXT('USERENV', 'CON_NAME') || DECODE(USER, 'SYS', ' as DBA') AS console_of FROM dual;
SET TERMOUT ON
SET SQLPROMPT "&console_of> "
