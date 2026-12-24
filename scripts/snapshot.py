"""Authenticated snapshots for daily rebuilds without the historical PDF archive.

restore   replace the local extraction and reference files with the archive's copy
verify    decrypt every segment into a temporary folder and leave the checkout alone
append    encrypt rows added since the last restore
seed      start a new archive from a complete local build

Read ARCHIVE.md before replacing a key or an archive.
"""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import zipfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "archive"
RAW = ROOT / "output/raw_records.csv"
LOG = ROOT / "output/extraction_log.csv"
MANIFEST = ROOT / "sources/report_manifest.csv"
FIXTURE = "Oneida_County_911_Reports/reports/2025/01/3067152492444976115_Oneida-County-web-daily-blotter_867.pdf"
STATE = ROOT / "output/snapshot.json"


def rows(path):
    with path.open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


def digest():
    return hashlib.sha256(json.dumps(rows(MANIFEST), sort_keys=True).encode()).hexdigest()


def archive_key():
    """Read the key without repeating any part of it in an error."""
    try:
        key = bytes.fromhex(os.environ.get("ARCHIVE_KEY", ""))
    except ValueError:
        key = b""
    if len(key) not in (16, 24, 32):
        raise ValueError("ARCHIVE_KEY is missing or is not a hexadecimal AES key")
    return key


def save(seed=False):
    before = {} if seed else json.loads(STATE.read_text())
    cipher = AESGCM(archive_key())
    number = len(list(ARCHIVE.glob("*.enc")))
    if seed != (number == 0):
        raise ValueError("Unexpected archive sequence")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        if seed:
            z.write(ROOT / "geo/census/sub-est.csv", "geo/census/sub-est.csv")
            for folder in ["geo/tiger"]:
                for p in sorted((ROOT / folder).rglob("*")):
                    if p.is_file() and p.suffix.lower() in {".dbf", ".shp", ".shx", ".prj", ".cpg", ".csv"}:
                        z.write(p, p.relative_to(ROOT).as_posix())
            z.write(ROOT / FIXTURE, FIXTURE)
        for p in (RAW, LOG):
            with p.open("rb") as f:
                f.seek(before.get(p.name, 0))
                z.writestr(p.name, f.read())
        z.writestr("digest", digest())
    name = f"{number:05d}.enc"
    nonce = os.urandom(12)
    with (ARCHIVE / name).open("xb") as f:
        f.write(nonce + cipher.encrypt(nonce, data.getvalue(), name.encode()))
    return ARCHIVE / name


def unpack(target, fixture=False):
    """Decrypt every segment into an empty folder and compare it with the published manifest."""
    cipher = AESGCM(archive_key())
    segments = sorted(ARCHIVE.glob("*.enc"))
    if not segments:
        raise ValueError("No archive segments found")
    current = None
    for i, path in enumerate(segments):
        if path.name != f"{i:05d}.enc":
            raise ValueError("Missing archive segment")
        data = path.read_bytes()
        try:
            plain = cipher.decrypt(data[:12], data[12:], path.name.encode())
        except (InvalidTag, ValueError):
            raise ValueError(f"{path.name} was altered or uses a different key") from None
        with zipfile.ZipFile(io.BytesIO(plain)) as z:
            for name in z.namelist():
                if name in (RAW.name, LOG.name):
                    with (target / name).open("ab" if i else "wb") as f:
                        f.write(z.read(name))
                elif name == "digest":
                    current = z.read(name).decode()
                elif not i and name == FIXTURE:
                    if fixture:
                        z.extract(name, target)
                elif not i and name.startswith(("geo/tiger/", "geo/census/")) and ".." not in name.split("/"):
                    z.extract(name, target)
                else:
                    raise ValueError("Unexpected snapshot entry")
    if current != digest() or [r["source_file"] for r in rows(target / LOG.name)] != [r["file"] for r in rows(MANIFEST)]:
        raise ValueError("Snapshot does not match published manifest")


def restore(fixture=False):
    """Replace local files only after the whole archive has been authenticated."""
    RAW.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=RAW.parent) as folder:
        staged = Path(folder)
        unpack(staged, fixture)
        for path in [p for p in sorted(staged.rglob("*")) if p.is_file()]:
            name = path.relative_to(staged)
            target = RAW.parent / name if len(name.parts) == 1 else ROOT / name
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, target)
    STATE.write_text(json.dumps({p.name: p.stat().st_size for p in (RAW, LOG)}))


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(compare=False):
    """Read the archive back from disk. With compare, it must reproduce the current extraction."""
    with tempfile.TemporaryDirectory() as folder:
        staged = Path(folder)
        unpack(staged)
        if compare and any(file_hash(staged / p.name) != file_hash(p) for p in (RAW, LOG)):
            raise ValueError("Archive readback differs from the validated rows")
        print(f"Archive readback passed: {len(list(ARCHIVE.glob('*.enc')))} segments, {len(rows(MANIFEST))} reports, "
              f"extraction SHA-256 {file_hash(staged / RAW.name)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["restore", "verify", "append", "seed"])
    parser.add_argument("--with-fixture", action="store_true",
                        help="restore the public test PDF too, for the extraction test or a new seed")
    args = parser.parse_args()
    if args.action == "restore":
        restore(args.with_fixture)
    elif args.action == "verify":
        verify()
    else:
        save(seed=args.action == "seed")
        verify(compare=True)
