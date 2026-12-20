"""Import a reviewed, encrypted batch of county-supplied extractions once."""
import csv
import json
import os
from pathlib import Path
import sys
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily
import snapshot


def main():
    path = snapshot.ARCHIVE / "county-update.bin"
    payload = path.read_bytes()
    plain = AESGCM(bytes.fromhex(os.environ["SUPPLEMENT_KEY"])).decrypt(
        payload[:12], payload[12:], b"oneida-supplement")
    additions = json.loads(zlib.decompress(plain))
    manifest = snapshot.rows(snapshot.MANIFEST)
    with snapshot.RAW.open(encoding="utf8", newline="") as f:
        dates = {r["datetime"].split()[0] for r in csv.DictReader(f)}
    for meta, rows in additions:
        new = {r["datetime"].split()[0] for r in rows}
        if dates & new or len(rows) != meta["response_count"] or not rows:
            raise ValueError("Overlapping or incomplete county report")
        dates.update(new)
        print(len(rows), "dispatches across", len(new), "days")
    if not daily.append_cache(manifest, additions):
        raise ValueError("Historical cache mismatch")
    with snapshot.MANIFEST.open("a", encoding="utf8", newline="") as f:
        csv.DictWriter(f, fieldnames=list(manifest[0])).writerows(m for m, _ in additions)


if __name__ == "__main__":
    main()
