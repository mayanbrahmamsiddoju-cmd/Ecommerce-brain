"""Generate a local RS256 key pair; never use these keys in production."""

from pathlib import Path
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


KEYS_DIR = Path(__file__).resolve().parents[1] / "keys"


def main() -> int:
    KEYS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_path = KEYS_DIR / "private.pem"
    public_path = KEYS_DIR / "public.pem"
    if private_path.exists() or public_path.exists():
        print("Key file already exists; refusing to replace it.", file=sys.stderr)
        return 1

    # Exclusive creation also prevents concurrent invocations from replacing a key.
    try:
        fd = os.open(private_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print("Private key already exists; refusing to replace it.", file=sys.stderr)
        return 1

    with os.fdopen(fd, "wb") as private_file:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private_file.write(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
    with public_path.open("xb") as public_file:
        public_file.write(
            key.public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
    print(f"Development key pair created in {KEYS_DIR}")
    print("Protect the private key with OS permissions; never use it in production.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
