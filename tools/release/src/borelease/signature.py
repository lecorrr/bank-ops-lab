"""Who signed a package. The release workflow signs it with a certificate that Sigstore issues for the
workflow itself: which file of which repository ran, for which tag, on which commit. There is no key to
keep, and the lab accepts one signer only: this repository's workflow, run for the package's version.

The same check with cosign, for anyone else:

    cosign verify-blob bo-0.2.0.tar.gz --bundle bo-0.2.0.tar.gz.sigstore.json \\
      --certificate-oidc-issuer https://token.actions.githubusercontent.com \\
      --certificate-identity https://github.com/lecorrr/bank-ops-lab/.github/workflows/release.yml@refs/tags/bo-v0.2.0
"""

from __future__ import annotations

from pathlib import Path

from sigstore.errors import Error as SigstoreError
from sigstore.errors import VerificationError
from sigstore.hashes import Hashed
from sigstore.models import Bundle, InvalidBundle
from sigstore.verify import Verifier, policy
from sigstore_models.common.v1 import HashAlgorithm

from borelease.build import SOURCE_URL, TAG_PREFIX
from borelease.errors import SignatureError
from borelease.manifest import sha256_of

ISSUER = "https://token.actions.githubusercontent.com"
WORKFLOW = f"{SOURCE_URL}/.github/workflows/release.yml"
SUFFIX = ".sigstore.json"


def signer(version: str) -> str:
    """The identity in the certificate of a package of this version."""
    return f"{WORKFLOW}@refs/tags/{TAG_PREFIX}{version}"


class Signature:
    """A package's signature, once verify() has accepted it."""

    def __init__(self, bundle: Bundle) -> None:
        self._bundle = bundle

    def require_commit(self, commit: str) -> None:
        """The workflow ran on the commit that the manifest names."""
        try:
            policy.OIDCSourceRepositoryDigest(commit).verify(self._bundle.signing_certificate)
        except VerificationError as e:
            raise SignatureError(
                f"the package names commit {commit}, but its signer ran on another: {e}"
            ) from e


def verify(archive: Path, bundle: Path, identity: str, offline: bool = False) -> Signature:
    """Checks that this identity signed the archive. Offline, with the root certificates known here
    already instead of today's."""
    try:
        content = Bundle.from_json(bundle.read_bytes())
    except FileNotFoundError as e:
        raise SignatureError(f"{archive.name} has no signature: {bundle.name} is missing") from e
    except InvalidBundle as e:
        raise SignatureError(f"{bundle.name} is not a Sigstore bundle") from e
    digest = Hashed(algorithm=HashAlgorithm.SHA2_256, digest=bytes.fromhex(sha256_of(archive)))
    try:
        verifier = Verifier.production(offline=offline)
        verifier.verify_artifact(digest, content, policy.Identity(identity=identity, issuer=ISSUER))
    except VerificationError as e:
        raise SignatureError(f"{archive.name} is not signed by {identity}: {e}") from e
    except SigstoreError as e:
        raise SignatureError(f"cannot check who signed {archive.name}: {e}") from e
    return Signature(content)
