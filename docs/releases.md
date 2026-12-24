# Releases of Business Online

The applications reach the lab the way a vendor's software reaches a bank: as a numbered package with
release notes, built and signed somewhere else. The lab installs what a package holds, first in test,
then in prod, and never builds the applications itself.

The applications and the lab have their own versions and changelogs. A tag `bo-v0.1.0` is a release of
the applications ([apps/CHANGELOG.md](../apps/CHANGELOG.md)); a tag `v0.3.0` is a version of the lab
([CHANGELOG.md](../CHANGELOG.md)) and publishes nothing.

## What is in a package

| Path in `bo-<version>.tar.gz` | What it is |
|---|---|
| `release.json` | the manifest: version, commit, and the size and SHA-256 of every other file |
| `RELEASE_NOTES.md` | this version's section of `apps/CHANGELOG.md` |
| `apps/bo-web.war`, `apps/bo-backoffice.war` | the client API for WildFly, the back office for Tomcat |
| `images/b2-side.tar` | the image of the B2 relay and worker, an OCI archive |
| `db/migrations/` | every Flyway migration of the schema, from the first one on |

What belongs to the bank is not in it: the rule sets, the clients and accounts, the database users, and
the core banking simulator, which stands in for the bank's own system.

## Publishing one

1. Set the version in `apps/pom.xml`, the three `pom.xml` below it and
   `services/b2-side/pyproject.toml` (then `uv lock` there), and write its section in
   `apps/CHANGELOG.md`.
2. Commit, push, and wait for the pipeline.
3. Tag that commit and push the tag:

   ```bash
   git tag -a bo-v0.1.0 -m "Business Online 0.1.0"
   git push origin bo-v0.1.0
   ```

The [release workflow](../.github/workflows/release.yml) runs every check again, builds the package,
signs it and publishes it on the repository's
[releases page](https://github.com/lecorrr/bank-ops-lab/releases). It refuses a tag that does not match
the version in the sources, a version without release notes, and one that is published already: a change
needs the next version. `make package` builds the same package in `dist/`, without a signature.

## Installing one

```bash
make deploy ENV=test RELEASE=0.2.0
make deploy ENV=prod RELEASE=0.2.0
```

A deployment takes a few minutes and does this:

1. It fetches the package and checks it (below).
2. For prod it requires that this very package passed on test, and was not taken back there since.
3. It requires that the environment answers now, so that a failure later is the release's own.
4. It exports the schema with Data Pump when the release brings migrations, then applies them.
5. It installs the B2 relay and worker, bo-web one node at a time, and the back office. Each node leaves
   the load balancer first and comes back once it is ready, so prod's API stays up. The back office has
   one node and is away for a moment. While OKD runs, test's bo-web there is updated too.
6. It requires that both applications answer with the new version, sends a payment through them, and sends the
   same file again, which has to bring the same payment back.

When a step after the third fails, the release before comes back the same way, with a payment through
it, and the command ends with an error. Nothing takes back a deployment that a power cut or Ctrl-C
ended: repeat it, or go back with `make rollback`. Every step looks at what really runs, so both also
finish a node that was left out of the load balancer.

`make releases` shows what each environment runs and the last deployments; each has its record and its
full output in `~/.local/share/bank-ops-lab/releases/deployments`.

An environment starts with `bo_first_release` from `versions.yml`, which `make lab` fetches. From then
on only `make deploy` and `make rollback` change it: `make site` and `make apps` repair what each
environment runs and never move it to another release.

### Trying a build of your own

```bash
make package
make deploy ENV=test RELEASE=dist/bo-0.2.1.tar.gz
```

A package that was built here has no signature, so prod refuses it. Each build is a release of its own
in the records, such as `0.2.1-local.3f9a1c2b`.

## Going back

```bash
make rollback ENV=prod
```

This installs the release that the current one replaced, and sends a payment through it. The database
stays as it is. That works because of one rule for migrations: **they only add**. A column gets a
default, and nothing is renamed, retyped or dropped while the release before still uses it; that waits
for a later release. The database tests check that the inserts of the release before still work.

The same command again does not go back further. Whoever repeats it by mistake would take a good release away, so
one more step back needs its name: `make rollback ENV=prod RELEASE=0.1.0`.

A release that was taken back on test needs a new deployment there before prod accepts it again.

### When a migration fails

Oracle commits every DDL statement by itself, so a migration that fails halfway leaves its first part
behind, and Flyway refuses to go on until somebody has looked at it. The applications are not touched:
the release before keeps running. The deployment's log names the statement and the error.

1. Undo by hand what the failed migration has already changed, as `BO_OWNER`. Its statements are in the
   package, under `db/migrations`.
2. Clear its entry from Flyway's history: `make repair-schema ENV=test`.
3. Install a release in which the migration is fixed.

If the schema itself is damaged, its export from before the deployment is in
`~/.local/share/bank-ops-lab/backups`, named like `test-before-0.2.0.dmp`. Importing it loses every
payment that came in since.

## What a package has to prove

`make fetch RELEASE=0.2.0` does only the first step of a deployment. It downloads the package into
`~/.local/share/bank-ops-lab/releases/packages`, checks it and unpacks it. A package is accepted only
when

- its signature belongs to this repository's release workflow, run for the tag of that version. There
  is no key that could leak: Sigstore gives the workflow a certificate for one signature and records it
  in a public log;
- the commit in the manifest is the one the workflow ran on;
- every file has the size and SHA-256 that the manifest gives, and no file is missing or extra.

All of it is checked again whenever the package is used. Anyone can check a downloaded package with
[cosign](https://docs.sigstore.dev/cosign/system_config/installation/):

```bash
cosign verify-blob bo-0.1.0.tar.gz --bundle bo-0.1.0.tar.gz.sigstore.json \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity https://github.com/lecorrr/bank-ops-lab/.github/workflows/release.yml@refs/tags/bo-v0.1.0
```
