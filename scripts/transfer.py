"""Encrypt parsed rows from the report job so only a job with the archive key can read them.

The archive job derives a key pair for one workflow run and shares only its public half.
The report job seals to it, so GitHub never stores raw rows as a readable artifact.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ROOT = Path(__file__).resolve().parents[1]
MAGIC = b"ONEIDA1\n"
SEALED, LEDGER = "reports.sealed", "recovery.json"
MAX_SEALED, MAX_PLAIN, MAX_LEDGER = 20_000_000, 200_000_000, 20_000_000


def run_context():
    """Bind a transfer to one run. Rerunning only its failed jobs keeps the same run ID."""
    return f"{os.environ['GITHUB_REPOSITORY']}:{os.environ['GITHUB_RUN_ID']}".encode()


def derive(secret, info):
    return HKDF(hashes.SHA256(), 32, None, info).derive(secret)


def raw(public):
    return public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def private_key(archive_key, context):
    return X25519PrivateKey.from_private_bytes(derive(archive_key, b"oneida transfer key\0" + context))


def public_key(archive_key, context):
    return raw(private_key(archive_key, context).public_key()).hex()


def cipher(shared, sender, recipient):
    return AESGCM(derive(shared, b"oneida sealed reports\0" + sender + recipient))


def seal(payload, recipient, context):
    peer = X25519PublicKey.from_public_bytes(bytes.fromhex(recipient))
    once = X25519PrivateKey.generate()
    sender, nonce = raw(once.public_key()), os.urandom(12)
    plain = zlib.compress(json.dumps(payload).encode())
    return MAGIC + sender + nonce + cipher(once.exchange(peer), sender, raw(peer)).encrypt(nonce, plain, MAGIC + context)


def unseal(data, archive_key, context):
    start = len(MAGIC)
    if not start + 60 <= len(data) <= MAX_SEALED or data[:start] != MAGIC:
        raise ValueError("Unexpected report transfer")
    sender, nonce, body = data[start:start + 32], data[start + 32:start + 44], data[start + 44:]
    private = private_key(archive_key, context)
    try:
        shared = private.exchange(X25519PublicKey.from_public_bytes(sender))
        plain = cipher(shared, sender, raw(private.public_key())).decrypt(nonce, body, MAGIC + context)
    except (InvalidTag, ValueError):
        raise ValueError("Report transfer failed authentication for this run") from None
    stream = zlib.decompressobj()
    content = stream.decompress(plain, MAX_PLAIN)
    if stream.unconsumed_tail or stream.unused_data or not stream.eof:
        raise ValueError("Oversized or incomplete report transfer")
    return json.loads(content)


def send(folder, additions):
    folder.mkdir(exist_ok=True)
    sealed = seal(additions, os.environ["ONEIDA_TRANSFER_KEY"], run_context())
    if len(sealed) > MAX_SEALED:
        raise ValueError("Oversized report transfer")
    with (folder / SEALED).open("xb") as stream:
        stream.write(sealed)


def receive(folder, archive_key):
    """Read exactly two regular files. Nothing from the transfer is written to disk."""
    files = {p.name: p for p in folder.iterdir()}
    if set(files) != {SEALED, LEDGER} or any(p.is_symlink() or not p.is_file() for p in files.values()):
        raise ValueError("Unexpected or missing report files")
    if files[SEALED].stat().st_size > MAX_SEALED or files[LEDGER].stat().st_size > MAX_LEDGER:
        raise ValueError("Oversized report files")
    ledger = json.loads(files[LEDGER].read_bytes())
    return unseal(files[SEALED].read_bytes(), archive_key, run_context()), ledger


def finish(folder):
    """Complete the transfer, including for modes that found no reports."""
    if not (folder / SEALED).exists():
        send(folder, [])
    shutil.copyfile(ROOT / "sources/recovery.json", folder / LEDGER)


if __name__ == "__main__":
    finish(Path(sys.argv[1]))
