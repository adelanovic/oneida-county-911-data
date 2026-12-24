"""Import a reviewed, encrypted batch of county-supplied extractions once."""
import csv
import json
import os
from pathlib import Path
import sys
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).resolve().parent))
import intake
import snapshot


def main():
    path = snapshot.ARCHIVE / "county-update.bin"
    payload = path.read_bytes()
    plain = AESGCM(bytes.fromhex(os.environ["SUPPLEMENT_KEY"])).decrypt(
        payload[:12], payload[12:], b"oneida-supplement")
    additions = json.loads(zlib.decompress(plain))
    manifest = snapshot.rows(snapshot.MANIFEST)
    known = {m[key] for m in manifest for key in ("file", "sha256")}
    with snapshot.RAW.open(encoding="utf8", newline="") as f:
        dates = {r["datetime"].split()[0] for r in csv.DictReader(f)}
    for meta, rows in additions:
        intake.check_meta(meta)
        intake.check_rows(meta, rows, intake.utc_today())
        if {meta["file"], meta["sha256"]} & known:
            raise ValueError("County report already imported")
        known |= {meta["file"], meta["sha256"]}
        new = {r["datetime"].split()[0] for r in rows}
        if dates & new or len(rows) != meta["response_count"] or not rows:
            raise ValueError("Overlapping or incomplete county report")
        dates.update(new)
        print(len(rows), "dispatches across", len(new), "days")
    if not intake.append_cache(snapshot.RAW, snapshot.LOG, manifest, additions):
        raise ValueError("Historical cache mismatch")
    intake.append_manifest(snapshot.MANIFEST, additions)


if __name__ == "__main__":
    main()
