# The edge certificate

Clients cannot connect, and their programs say "certificate has expired". bo-web and the back office have one
certificate per environment, so operators have the same trouble.

Zabbix warns 30 days before the end. After the end, bo-web and the back office "do not answer through the
edge", with status 0.

## Is it the certificate

What the edge serves, and what the lab has for it:

```bash
openssl s_client -connect 127.0.0.1:8443 -servername bo.localhost < /dev/null 2> /dev/null | openssl x509 -noout -enddate
openssl x509 -noout -subject -enddate -in ~/.local/share/bank-ops-lab/pki/edge-prod.crt
```

- Both are over: nobody has renewed it.
- Only the first is over: it was renewed and never installed.
- Neither is over, and clients still complain: they do not trust the lab CA, or their clock is wrong.

Test's edge is on port 9443 and is called `bo-test.localhost`.

## Repair

```bash
make lab      # issues a new certificate for every one that has less than 30 days left
make hosts    # installs it and reloads Nginx, without breaking open connections
```

If the edge keeps serving the old one, `podman exec edge01 nginx -t` says what Nginx has against the new one.

## Check

The first command shows the new date, and `make smoke ENV=prod` passes, which verifies the certificate as a
client does. `pki/log01.crt` and the certificates of the log shippers are renewed by the same `make lab`;
`make logging` installs those.
