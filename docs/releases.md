# Releases of Business Online

The applications are released the way a vendor's software reaches a bank: as a numbered package with
release notes, built and signed somewhere else, and checked before anyone installs it.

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
the version in the sources, and a version without release notes. `make package` builds the same package
in `dist/`, without a signature.

## Fetching one

```bash
make fetch RELEASE=0.1.0
```

This downloads the package into `~/.local/share/bank-ops-lab/releases/packages`, checks it and unpacks
it. Nothing in the lab changes. A package is accepted only when

- its signature belongs to this repository's release workflow, run for the tag of that version. There
  is no key that could leak: Sigstore gives the workflow a certificate for one signature and records it
  in a public log;
- the commit in the manifest is the one the workflow ran on;
- every file has the size and SHA-256 that the manifest gives, and no file is missing or extra.

Anyone can check a downloaded package with
[cosign](https://docs.sigstore.dev/cosign/system_config/installation/):

```bash
cosign verify-blob bo-0.1.0.tar.gz --bundle bo-0.1.0.tar.gz.sigstore.json \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity https://github.com/lecorrr/bank-ops-lab/.github/workflows/release.yml@refs/tags/bo-v0.1.0
```
