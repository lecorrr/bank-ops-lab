"""Against a real TLS server: what a certificate does to a client is not worth faking."""

from __future__ import annotations

import contextlib
import dataclasses
import socket
import ssl
import threading
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from bodrill.clients import Client, trusting
from bodrill.desktop import Desktop
from bodrill.edge import Edge
from bodrill.errors import NotServedError
from bodrill.lab import Environment

# localhost is for the one test that resolves the name, as a client's program does.
NAMES = ["bo-test.localhost", "backoffice-test.localhost", "localhost"]


def write_key(path: Path) -> ec.EllipticCurvePrivateKey:
    key = ec.generate_private_key(ec.SECP256R1())
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return key


def usage(*, signs_certificates: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=not signs_certificates,
        key_cert_sign=signs_certificates,
        crl_sign=signs_certificates,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        encipher_only=False,
        decipher_only=False,
    )


def name(text: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])


@pytest.fixture
def pki(tmp_path: Path) -> Path:
    """A CA and an edge certificate for a year, as roles/lab_pki makes them."""
    ca_key, edge_key = write_key(tmp_path / "ca.key"), write_key(tmp_path / "edge-test.key")
    now = datetime.now(tz=UTC)
    common = x509.CertificateBuilder().issuer_name(name("lab CA")).not_valid_before(now - timedelta(days=1))
    ca = (
        common.subject_name(name("lab CA"))
        .public_key(ca_key.public_key())
        .serial_number(1)
        .not_valid_after(now + timedelta(days=1825))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(usage(signs_certificates=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    edge = (
        common.subject_name(name(NAMES[0]))
        .public_key(edge_key.public_key())
        .serial_number(2)
        .not_valid_after(now + timedelta(days=397))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in NAMES]), critical=False)
        .add_extension(usage(signs_certificates=False), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    for file, certificate in (("ca.crt", ca), ("edge-test.crt", edge)):
        (tmp_path / file).write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return tmp_path


class Nginx:
    """Serves the certificate that was installed last, once it is told to reload."""

    def __init__(self, pki: Path) -> None:
        self.pki = pki
        self.installed = (pki / "edge-test.crt").read_bytes()
        self.commands: list[list[str]] = []
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.reload()

    def reload(self) -> None:
        (self.pki / "served.crt").write_bytes(self.installed)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(self.pki / "served.crt", self.pki / "edge-test.key")

    def serve(self) -> None:
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            with contextlib.suppress(OSError), self.context.wrap_socket(connection, server_side=True) as tls:
                if tls.recv(4096):
                    tls.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")

    def run(self, argv: Sequence[str], stdin: bytes | None) -> str:
        self.commands.append(list(argv))
        if "tee" in argv:
            self.installed = stdin or b""
        elif "nginx" in argv:
            self.reload()
        return ""


@pytest.fixture
def nginx(pki: Path) -> Iterator[Nginx]:
    server = Nginx(pki)
    thread = threading.Thread(target=server.serve)
    thread.start()
    yield server
    # Closing alone does not wake accept().
    server.listener.shutdown(socket.SHUT_RDWR)
    server.listener.close()
    thread.join(timeout=5)


@pytest.fixture
def edge(environment: Environment, pki: Path, nginx: Nginx) -> Edge:
    here = dataclasses.replace(
        environment, web=f"https://{NAMES[0]}:{nginx.port}", backoffice=f"https://{NAMES[1]}:{nginx.port}"
    )
    return Edge(here, pki, Desktop(nginx.run))


def test_a_good_certificate_gives_no_reason_to_complain(edge: Edge) -> None:
    assert edge.complaints() == []


def test_an_expired_certificate_differs_in_nothing_but_its_dates(edge: Edge, nginx: Nginx, pki: Path) -> None:
    good = x509.load_pem_x509_certificate(edge.certificate().encode())
    edge.let_expire()
    expired = x509.load_pem_x509_certificate(edge.certificate().encode())

    assert expired.subject == good.subject
    assert expired.public_key() == good.public_key()
    assert [e.value for e in expired.extensions] == [e.value for e in good.extensions]
    assert expired.not_valid_after_utc < datetime.now(tz=UTC)
    assert nginx.installed == (pki / "edge-test.crt").read_bytes()
    assert nginx.commands == [
        ["podman", "exec", "--interactive", "test01", "tee", "/etc/nginx/tls/edge.crt"],
        ["podman", "exec", "test01", "nginx", "-s", "reload"],
    ]
    complaints = edge.complaints()
    assert [complaint.partition(": ")[2] for complaint in complaints] == ["certificate has expired"] * 2


def test_a_clients_program_names_what_is_wrong(
    environment: Environment, edge: Edge, nginx: Nginx, pki: Path
) -> None:
    here = dataclasses.replace(environment, web=f"https://localhost:{nginx.port}")
    accounting = Client(here, "token", trusting(pki / "ca.crt"))

    with pytest.raises(NotServedError, match="the bank answers with error 503"):
        accounting.status(1)
    edge.let_expire()
    with pytest.raises(NotServedError, match=r"^no connection: certificate has expired$"):
        accounting.status(1)


def test_the_old_certificate_can_be_put_back(edge: Edge) -> None:
    good = edge.certificate()
    edge.let_expire()
    edge.install(good)

    assert edge.complaints() == []


def test_a_certificate_near_its_end_is_no_repair(edge: Edge, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bodrill.edge.MIN_DAYS", 500)

    assert edge.complaints()[0].endswith("the certificate ends in 396 days")


def test_an_edge_that_does_not_listen_is_a_complaint_too(environment: Environment, pki: Path) -> None:
    with socket.create_server(("127.0.0.1", 0)) as unused:
        port = unused.getsockname()[1]
    here = dataclasses.replace(environment, web=f"https://a:{port}", backoffice=f"https://b:{port}")

    assert "Connection refused" in Edge(here, pki, Desktop()).complaints()[0]
