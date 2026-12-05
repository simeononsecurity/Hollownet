"""Certificate authority and per-site leaf certificates.

Layout under the PKI directory:

    root/root.key        root CA private key (move off the service host)
    root/root.crt        root CA certificate (install on client workstations)
    issuing/issuing.key  issuing CA private key (the service needs this one)
    issuing/issuing.crt  issuing CA certificate
    leaves/<site>/       key.pem, fullchain.pem, sans.json for one site

Every site gets its own key pair and its own certificate. No wildcard is
shared between sites.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import json
import os
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT_DAYS = 3650
ISSUING_DAYS = 1825
LEAF_DAYS = 397
BACKDATE_DAYS = 2  # tolerate lab clocks that run behind

# Two-label public suffixes the offline grouping understands. A host under
# any other suffix groups by its last two labels.
MULTI_SUFFIXES = frozenset(
    "co.uk org.uk ac.uk gov.uk com.au net.au org.au co.jp ne.jp or.jp co.kr "
    "com.br com.cn com.mx com.tr com.tw co.in co.nz co.za com.ar com.sg "
    "com.hk com.ua com.pl com.co".split()
)


def site_of(host: str) -> str:
    """Return the name one certificate covers: the registrable domain."""
    host = host.strip(".").lower()
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) <= 2:
        return host
    keep = 3 if ".".join(labels[-2:]) in MULTI_SUFFIXES else 2
    return ".".join(labels[-keep:])


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _name(common_name: str, org: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, org),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name[:64]),
        ]
    )


def _write_private(path: Path, key) -> None:
    data = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _pem(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def _ca_cert(subject, issuer, public_key, signing_key, days, path_length, issuer_public=None):
    now = _now()
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=BACKDATE_DAYS))
        .not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=path_length), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True,
                content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
    )
    if issuer_public is not None:
        builder = builder.add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_public), critical=False
        )
    algorithm = hashes.SHA384() if signing_key.curve.key_size > 256 else hashes.SHA256()
    return builder.sign(signing_key, algorithm)


def init(pki_dir: Path, org: str = "Hollownet Lab", force: bool = False) -> dict:
    """Create a root CA and an issuing CA unique to this deployment."""
    pki_dir = Path(pki_dir)
    root_crt = pki_dir / "root" / "root.crt"
    if root_crt.exists() and not force:
        raise FileExistsError(f"{root_crt} exists. Pass force to replace the whole PKI.")
    tag = os.urandom(3).hex().upper()
    root_key = ec.generate_private_key(ec.SECP384R1())
    root_name = _name(f"{org} Root CA {tag}", org)
    root = _ca_cert(root_name, root_name, root_key.public_key(), root_key, ROOT_DAYS, 1)
    issuing_key = ec.generate_private_key(ec.SECP256R1())
    issuing_name = _name(f"{org} Issuing CA {tag}", org)
    issuing = _ca_cert(
        issuing_name, root_name, issuing_key.public_key(), root_key,
        ISSUING_DAYS, 0, issuer_public=root_key.public_key(),
    )
    _write_private(pki_dir / "root" / "root.key", root_key)
    root_crt.write_bytes(_pem(root))
    _write_private(pki_dir / "issuing" / "issuing.key", issuing_key)
    (pki_dir / "issuing" / "issuing.crt").write_bytes(_pem(issuing))
    (pki_dir / "leaves").mkdir(exist_ok=True)
    return {"root": str(root_crt), "root_cn": f"{org} Root CA {tag}"}


class Issuer:
    """Issues and stores one leaf certificate per site."""

    def __init__(self, pki_dir: Path):
        self.dir = Path(pki_dir)
        issuing = self.dir / "issuing"
        self.key = serialization.load_pem_private_key(
            (issuing / "issuing.key").read_bytes(), password=None
        )
        self.cert = x509.load_pem_x509_certificate((issuing / "issuing.crt").read_bytes())
        self._lock = threading.Lock()

    def leaf_dir(self, site: str) -> Path:
        return self.dir / "leaves" / site.replace(":", "_")

    def ensure(self, host: str) -> tuple[Path, Path]:
        """Return (fullchain, key) for the site of host, issuing when needed.

        A new host name under a known site reissues the site certificate with
        the name added.
        """
        host = host.strip(".").lower()
        site = site_of(host)
        folder = self.leaf_dir(site)
        sans_file = folder / "sans.json"
        with self._lock:
            names = json.loads(sans_file.read_text()) if sans_file.exists() else []
            if host in names:
                return folder / "fullchain.pem", folder / "key.pem"
            wanted = {site, host, *names}
            if "." in site and not _is_ip(site):
                wanted.add("www." + site)
            self._issue(site, sorted(wanted), folder)
            return folder / "fullchain.pem", folder / "key.pem"

    def _issue(self, site: str, names: list[str], folder: Path) -> None:
        key = ec.generate_private_key(ec.SECP256R1())
        now = _now()
        alt = [
            x509.IPAddress(ipaddress.ip_address(n)) if _is_ip(n) else x509.DNSName(n)
            for n in names
        ]
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, site[:64])]))
            .issuer_name(self.cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=BACKDATE_DAYS))
            .not_valid_after(now + dt.timedelta(days=LEAF_DAYS))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True, key_cert_sign=False, crl_sign=False,
                    content_commitment=False, key_encipherment=False,
                    data_encipherment=False, key_agreement=False,
                    encipher_only=False, decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self.cert.public_key()),
                critical=False,
            )
            .sign(self.key, hashes.SHA256())
        )
        folder.mkdir(parents=True, exist_ok=True)
        _write_private(folder / "key.pem.tmp", key)
        (folder / "fullchain.pem.tmp").write_bytes(_pem(cert) + _pem(self.cert))
        os.replace(folder / "key.pem.tmp", folder / "key.pem")
        os.replace(folder / "fullchain.pem.tmp", folder / "fullchain.pem")
        (folder / "sans.json").write_text(json.dumps(names))


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False
