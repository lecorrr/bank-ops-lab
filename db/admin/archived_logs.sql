-- Has Oracle archive its logs before it writes over them, without which a backup only brings back the moment
-- at which it was made. And has it log every change, also those of a load that asks for no log: what the logs
-- do not have, no restore brings back.
--
-- Run as SYSDBA in CDB$ROOT, once: the database is away for about a minute.

WHENEVER SQLERROR EXIT FAILURE
SHUTDOWN IMMEDIATE
STARTUP MOUNT
ALTER DATABASE ARCHIVELOG;
ALTER DATABASE FORCE LOGGING;
ALTER DATABASE OPEN;
EXIT
