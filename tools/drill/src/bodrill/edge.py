"""The certificate that an environment's edge shows to its clients."""

from __future__ import annotations

import socket
import ssl
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from bodrill.clients import trusting
from bodrill.desktop import Desktop
from bodrill.errors import DrillError
from bodrill.lab import Environment

#: Zabbix warns below this many days, so a repair that leaves fewer is not one.
MIN_DAYS = 21
_INSTALLED = "/etc/nginx/tls/edge.crt"


def _now() -> datetime:
    return datetime.now(tz=UTC)


class Edge:
    def __init__(
        self,
        environment: Environment,
        pki: Path,
        desktop: Desktop,
        now: Callable[[], datetime] = _now,
        address: str = "127.0.0.1",
    ) -> None:
        self._environment = environment
        self._pki = pki
        self._desktop = desktop
        self._now = now
        self._address = address

    @property
    def _file(self) -> Path:
        return self._pki / f"edge-{self._environment.name}.crt"

    def certificate(self) -> str:
        return self._file.read_text(encoding="ascii")

    def let_expire(self) -> None:
        """Puts a certificate in place that ended three hours ago: what an edge has whose certificate
        nobody renewed for a year."""
        old = x509.load_pem_x509_certificate(self.certificate().encode())
        ca = x509.load_pem_x509_certificate((self._pki / "ca.crt").read_bytes())
        key = serialization.load_pem_private_key((self._pki / "ca.key").read_bytes(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey):
            raise DrillError(f"{self._pki / 'ca.key'} is a kind of key that the drill does not know")
        end = self._now() - timedelta(hours=3)
        builder = (
            x509.CertificateBuilder()
            .subject_name(old.subject)
            .issuer_name(ca.subject)
            .public_key(old.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(end - timedelta(days=397))
            .not_valid_after(end)
        )
        for extension in old.extensions:
            builder = builder.add_extension(extension.value, extension.critical)
        expired = builder.sign(key, hashes.SHA256())
        self.install(expired.public_bytes(serialization.Encoding.PEM).decode("ascii"))

    def install(self, certificate: str) -> None:
        """Into the lab's own store, from which Ansible installs it, and onto the edge."""
        new = self._file.with_suffix(".new")
        new.write_text(certificate, encoding="ascii")
        new.replace(self._file)
        edge = self._environment.edge
        self._desktop.in_container(edge, ["tee", _INSTALLED], certificate.encode("ascii"))
        self._desktop.in_container(edge, ["nginx", "-s", "reload"])

    def complaints(self) -> list[str]:
        """What is wrong with the certificate for a client of each of the environment's names."""
        found = []
        for address in (self._environment.web, self._environment.backoffice):
            try:
                days = self._days_left(address)
            except OSError as e:  # refused, timed out, or ssl.SSLError
                reason = e.verify_message if isinstance(e, ssl.SSLCertVerificationError) else str(e)
                found.append(f"{address}: {reason}")
                continue
            if days < MIN_DAYS:
                found.append(f"{address}: the certificate ends in {days} days")
        return found

    def _days_left(self, address: str) -> int:
        name, port = urlsplit(address).hostname, urlsplit(address).port
        context = trusting(self._pki / "ca.crt")
        with (
            socket.create_connection((self._address, port or 443), timeout=10) as plain,
            context.wrap_socket(plain, server_hostname=name) as tls,
        ):
            certificate = tls.getpeercert() or {}
        ends = ssl.cert_time_to_seconds(str(certificate["notAfter"]))
        return int((ends - time.time()) // 86400)
