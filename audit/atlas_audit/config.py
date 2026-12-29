"""Read explicit installation configuration. Never generate a new key on server startup."""

import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .proofs import private_key

ENV = "ATLAS_AUDIT_"


def option(key, default=""):
    return os.environ.get(ENV + key, default)


def limit(key, default, maximum, *, minimum=1):
    value = int(option(key, str(default)))
    if not minimum <= value <= maximum:
        raise ValueError(f"Invalid {ENV}{key}")
    return value


def flag(key, default=False):
    value = option(key, "1" if default else "0")
    if value not in {"0", "1"}:
        raise ValueError(f"Use 0 or 1 for {ENV}{key}")
    return value == "1"


def home():
    return Path(option("HOME", str(Path.home() / ".atlas-audit"))).expanduser().absolute()


def secret_file(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError(f"Missing or invalid secret file {path.name}")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError(f"Restrict access to {path.name} (mode 0600 or 0400)")
    return path.read_bytes()


def store_secret(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())


def seller_keys(directory):
    """Create a separate, seller-held signing identity. Never copy this private key to an installation."""
    from .proofs import fingerprint, public_pem

    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    key = Ed25519PrivateKey.generate()
    store_secret(
        directory / "seller.pem",
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
    )
    store_secret(directory / "seller-public.pem", public_pem(key.public_key()))
    return {"seller_key": fingerprint(key.public_key())}


def initialize_keys(root):
    import secrets

    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or not stat.S_ISDIR(root.stat().st_mode):
        raise ValueError("Use a dedicated private installation directory.")
    if os.name == "posix" and root.stat().st_mode & 0o077:
        raise ValueError("Restrict the installation directory to mode 0700.")
    if any((root / name).exists() for name in ["signing.pem", "session.key", "data.key", "database.sqlite3"]):
        raise ValueError("This directory already contains installation keys or data. They were not changed.")
    key = Ed25519PrivateKey.generate()
    store_secret(
        root / "signing.pem",
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
    )
    store_secret(root / "data.key", AESGCM.generate_key(bit_length=256))
    store_secret(root / "session.key", secrets.token_urlsafe(64).encode("ascii"))


def load_keys(root):
    if root.is_symlink() or (os.name == "posix" and root.stat().st_mode & 0o077):
        raise ValueError("Use a private installation directory with mode 0700.")
    signer = private_key(secret_file(root / "signing.pem"))
    encryption = secret_file(root / "data.key")
    secret = secret_file(root / "session.key").decode("ascii").strip()
    if len(encryption) != 32 or len(secret) < 64:
        raise ValueError("Invalid installation secret length.")
    return signer, encryption, secret


def origin_config():
    return parse_origin(option("ORIGIN", "http://127.0.0.1:8765"))


def parse_origin(origin):
    url = urlsplit(origin)
    if (
        not url.hostname
        or url.username
        or url.password
        or url.scheme not in ("https", "http")
        or origin != f"{url.scheme}://{url.netloc}"
        or not re.fullmatch(r"[a-zA-Z0-9.-]+(:\d+)?", url.netloc)
        or url.port == 0
    ):
        raise ValueError("Set an origin with a scheme and host, without credentials, path or trailing slash.")
    if url.scheme == "http" and url.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Use HTTPS outside loopback.")
    return origin, url.hostname, url.scheme == "https"


def database(root):
    host = option("PGHOST")
    if not host:
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": root / "database.sqlite3",
            "OPTIONS": {
                "timeout": 15,
                "transaction_mode": "IMMEDIATE",
                "init_command": "PRAGMA secure_delete=ON;",
            },
        }
    password = secret_file(Path(option("PGPASSWORD_FILE", str(root / "postgres.password")))).decode().strip()
    if not password:
        raise ValueError("A nonempty PostgreSQL password file is required.")
    options = {
        "sslmode": option("PGSSLMODE", "verify-full"),
        "connect_timeout": 5,
        "options": "-c statement_timeout=20000 -c lock_timeout=10000 -c idle_in_transaction_session_timeout=30000",
    }
    if option("PGROOTCERT"):
        options["sslrootcert"] = option("PGROOTCERT")
    if options["sslmode"] not in ("verify-full", "disable"):
        raise ValueError("Use verify-full, or disable only on an isolated deployment network.")
    return {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": host,
        "PORT": limit("PGPORT", 5432, 65535),
        "USER": option("PGUSER", "atlas"),
        "NAME": option("PGDATABASE", "atlas"),
        "PASSWORD": password,
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": options,
    }
