"""Authenticated snapshots for daily rebuilds without the historical PDF archive."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import zipfile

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


def save(seed=False):
    before = {} if seed else json.loads(STATE.read_text())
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
    cipher = AESGCM(bytes.fromhex(os.environ["ARCHIVE_KEY"]))
    with (ARCHIVE / name).open("xb") as f:
        f.write(nonce + cipher.encrypt(nonce, data.getvalue(), name.encode()))


def restore():
    cipher = AESGCM(bytes.fromhex(os.environ["ARCHIVE_KEY"]))
    current = None
    for i, path in enumerate(sorted(ARCHIVE.glob("*.enc"))):
        if path.name != f"{i:05d}.enc":
            raise ValueError("Missing archive segment")
        data = path.read_bytes()
        plain = cipher.decrypt(data[:12], data[12:], path.name.encode())
        with zipfile.ZipFile(io.BytesIO(plain)) as z:
            for name in z.namelist():
                if name in (RAW.name, LOG.name):
                    with (ROOT / "output" / name).open("ab" if i else "wb") as f:
                        f.write(z.read(name))
                elif name == "digest":
                    current = z.read(name).decode()
                elif not i and (name == FIXTURE or name.startswith(("geo/tiger/", "geo/census/"))):
                    z.extract(name, ROOT)
                else:
                    raise ValueError("Unexpected snapshot entry")
    if current != digest() or [r["source_file"] for r in rows(LOG)] != [r["file"] for r in rows(MANIFEST)]:
        raise ValueError("Snapshot does not match published manifest")
    STATE.write_text(json.dumps({p.name: p.stat().st_size for p in (RAW, LOG)}))


if __name__ == "__main__":
    {"seed": lambda: save(True), "restore": restore, "append": save}[sys.argv[1]]()
