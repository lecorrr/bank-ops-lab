"""The signature check against a real one: a small wheel that another project's release workflow signed
on GitHub (trailofbits/rfc8785.py 0.1.2, Apache-2.0). Offline, so with the root certificates that the
sigstore package brings along."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from borelease import signature
from borelease.errors import SignatureError

DATA = Path(__file__).parent / "data"
SIGNER = "https://github.com/trailofbits/rfc8785.py/.github/workflows/release.yml@refs/tags/v0.1.2"
COMMIT = "d8b4a6445f38c48b9137a8099706d9b8073146e4"


@pytest.fixture(autouse=True)
def _own_directories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """sigstore keeps the root certificates it knows in the user's directories."""
    for name in ("XDG_DATA_HOME", "XDG_CACHE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))


@pytest.fixture
def signed(tmp_path: Path) -> Path:
    for path in DATA.iterdir():
        shutil.copy(path, tmp_path)
    return tmp_path / "signed-by-github.whl"


def verify(archive: Path, identity: str = SIGNER) -> signature.Signature:
    return signature.verify(
        archive, archive.with_name(archive.name + ".sigstore.json"), identity, offline=True
    )


def test_the_expected_signer_is_this_repositorys_workflow_at_the_versions_tag() -> None:
    assert signature.signer("0.2.0") == (
        "https://github.com/lecorrr/bank-ops-lab/.github/workflows/release.yml@refs/tags/bo-v0.2.0"
    )


def test_a_file_that_this_workflow_signed_is_accepted(signed: Path) -> None:
    verify(signed).require_commit(COMMIT)


def test_a_signature_of_someone_else_is_refused(signed: Path) -> None:
    with pytest.raises(
        SignatureError, match=r"signed-by-github\.whl is not signed by https://github\.com/lecorrr/"
    ):
        verify(signed, signature.signer("0.2.0"))


def test_a_signature_for_another_tag_is_refused(signed: Path) -> None:
    with pytest.raises(SignatureError, match="is not signed by"):
        verify(signed, SIGNER.replace("v0.1.2", "v0.1.3"))


def test_a_changed_file_is_refused(signed: Path) -> None:
    signed.write_bytes(signed.read_bytes() + b"\0")
    with pytest.raises(SignatureError, match="is not signed by"):
        verify(signed)


def test_another_commit_than_the_signers_is_refused(signed: Path) -> None:
    with pytest.raises(SignatureError, match="but its signer ran on another"):
        verify(signed).require_commit("0" * 40)


def test_a_missing_or_broken_signature_is_refused(signed: Path) -> None:
    bundle = signed.with_name(signed.name + ".sigstore.json")
    bundle.write_text("{}")
    with pytest.raises(SignatureError, match="is not a Sigstore bundle"):
        verify(signed)
    bundle.unlink()
    with pytest.raises(SignatureError, match=r"signed-by-github\.whl has no signature"):
        verify(signed)
