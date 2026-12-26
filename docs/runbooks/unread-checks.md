# Zabbix cannot read some checks

"Zabbix cannot read 3 checks of this host for over 30m". Zabbix calls such a check "not supported". It shows its last
value, or none, and its alerts stay away whatever happens to what it watches. So find out first whether that still
works, and repair the check after that.

## Which ones, and why

[Latest data](http://127.0.0.1:8090/zabbix.php?action=latest.view&state=1&filter_set=1), with the state "Not
supported", has them for every host. The red "i" at the end of a line is the error. Mostly it is the same one for all
of them. The log of the server says since when:

```bash
podman exec mon01 grep 'became not supported' /var/log/zabbix/zabbix_server.log | tail -n 20 | cut -c 1-300
```

- **"Cannot perform request", "Get connection failed":** the service does not answer. It has other alerts by now, and
  theirs is the runbook to follow. Without any, somebody has switched it off: `podman ps -a` shows what runs, and
  `make okd-up` stops log01.
- **401, ORA-01017, "access denied":** the service has another password for Zabbix than the one in its settings.
  `make middleware` and `make monitoring` give both of them the lab's.
- **"Unsupported item key", "Unknown metric", "Cannot open file":** the agent lacks one of the lab's own checks, or a
  file that it reads. `make monitoring` installs them.
- **"cannot extract value", "is not suitable for value type":** the service answers something else than before. Compare
  with the last update, of the service or of Zabbix's template.

mon01 and the two edges have such checks for good, and no alert about them. mon01's ten are about processes of the
Zabbix server that the lab does not start. An edge has one, for the version of Nginx, which keeps it to itself.

## Check

`make monitoring` ends well: it asks every service for a value. The list above is empty for this host a few minutes
later, as Zabbix tries again at the usual interval of each check.

A check that has nothing to read in this lab, and never will, is no reason for an alert. Its template says how many
there are, in `roles/zabbix_config/defaults/main.yml`: `{$BANKOPS.UNREAD.MAX}`.
