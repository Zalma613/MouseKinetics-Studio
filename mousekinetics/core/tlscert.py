"""Self-signed certificate for the optional HTTPS port (phone browsers allow the camera only on HTTPS)."""

from __future__ import annotations

import datetime as dt
import ipaddress
from pathlib import Path

from . import settings as user_settings


def ensure_cert(ip: str) -> tuple[Path, Path] | None:
    """Return ``(certificate, key)`` for ``ip``, creating them once; ``None`` when that is not possible."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    base = user_settings.settings_file().parent / "tls"
    name = str(addr).replace(":", "_")
    cert, key = base / f"{name}.crt", base / f"{name}.key"
    if cert.exists() and key.exists():
        return cert, key
    try:
        from cryptography import x509  # noqa: PLC0415
        from cryptography.hazmat.primitives import hashes, serialization  # noqa: PLC0415
        from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: PLC0415
        from cryptography.x509.oid import NameOID  # noqa: PLC0415

        pk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "MouseKinetics Studio")])
        now = dt.datetime.now(dt.timezone.utc)
        built = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(pk.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=397))
            .add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(addr), x509.DNSName("localhost")]), critical=False
            )
            .sign(pk, hashes.SHA256())
        )
        base.mkdir(parents=True, exist_ok=True)
        cert.write_bytes(built.public_bytes(serialization.Encoding.PEM))
        key.write_bytes(
            pk.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        )
        return cert, key
    except Exception:  # noqa: BLE001 - the feature is optional
        return None
