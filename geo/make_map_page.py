"""Build the hosted map with compressed assets and a standalone offline copy.

Usage: python -I geo/make_map_page.py geo/vendor/leaflet-1.9.4.css
"""
import base64
from itertools import groupby
import re
import struct
import gzip
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKELETON = '''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="description" content="Where Oneida County, NY 911 dispatches happened in __YEAR_RANGE__, filterable by call type, town, responder and year.">
<style>body { margin: 0; } [hidden] { display: none !important; }</style>
'''
WIDTHS = {"t": 2, "a": 1, "c": 1, "d": 2, "h": 1, "l": 2, "u": 1, "m": 1,
          "i": 4, "k": 2, "s": 2, "z": 4, "q": 1, "p": 1, "f": 2, "v": 2, "r": 2}


def yearly_records(data):
    """Encode consecutive years, preserving the original row order within every column."""
    if set(data["records"]) != set(WIDTHS):
        raise ValueError("Record schema changed; update the binary writer and loader together")
    columns = {}
    for key, width in WIDTHS.items():
        columns[key] = base64.b64decode(data["records"][key], validate=True)
        if len(columns[key]) != data["total"] * width:
            raise ValueError(f"Invalid record count for column {key}")
    years = [int(day[:4]) for day in data["dates"]]
    row_years = (years[d] for d, in struct.iter_unpack("<H", columns["d"]))
    start = 0
    for year, rows in groupby(row_years):
        count = sum(1 for _ in rows)
        binary = bytearray()
        layout = {}
        for key, width in WIDTHS.items():
            binary.extend(bytes(-len(binary) % 4))
            column = columns[key][start * width:(start + count) * width]
            field = {"offset": len(binary), "width": width}
            # These global dictionaries are sorted by frequency. Keep their volatile
            # IDs in metadata and use local first-seen IDs in the cached file.
            if key in ("t", "a", "c", "u"):
                fmt = "<" + ("H" if width == 2 else "B")
                ids = {}
                local = [ids.setdefault(value, len(ids)) for value, in struct.iter_unpack(fmt, column)]
                field["ids"] = list(ids)
                column = struct.pack(f"<{count}{fmt[-1]}", *local)
            layout[key] = field
            binary.extend(column)
        yield year, bytes(binary), {"year": year, "count": count, "bytes": len(binary), "fields": layout}
        start += count


def year_range(years):
    first, last = min(years), max(years)
    return str(first) if first == last else f"{first}-{last}"


def main():
    leaflet_css = Path(sys.argv[1]).read_text(encoding="utf-8")
    leaflet_js = (ROOT / "geo/vendor/leaflet-1.9.4.js").read_text(encoding="utf-8")
    loader = (ROOT / "geo/data_loader.js").read_text(encoding="utf-8")
    data = json.loads((ROOT / "geo/map_data.json").read_text(encoding="utf-8"))
    template = (ROOT / "geo/map_template.html").read_text(encoding="utf-8")
    template = template.replace("__LEAFLET_CSS__", leaflet_css).replace("__LEAFLET_JS__", leaflet_js).replace("__DATA_LOADER__", loader)
    template = template.replace("__NETWORK__", (ROOT / "geo/network.js").read_text(encoding="utf-8"))
    assets = ROOT / "docs/assets"
    assets.mkdir(parents=True, exist_ok=True)
    (ROOT / "docs/.nojekyll").touch()

    def asset(stem, payload):
        compressed = gzip.compress(payload, compresslevel=9, mtime=0)
        name = f"{stem}-{hashlib.sha256(compressed).hexdigest()[:16]}.gz"
        (assets / name).write_bytes(compressed)
        print(f"assets/{name}: {len(compressed) / 1e6:.2f} MB")
        return "assets/" + name

    parts, urls = [], []
    for year, binary, layout in yearly_records(data):
        parts.append(layout)
        urls.append(asset(f"records-{year}.bin", binary))
    if [part["year"] for part in parts] != data["years"]:
        raise ValueError("Expected chronological rows for each archive year")
    metadata = dict(data, records=parts, formatVersion=2)
    bootstrap = {"formatVersion": 2, "recordsUrls": urls,
                 "metadataUrl": asset("metadata.json", json.dumps(metadata, separators=(",", ":")).encode("utf-8"))}

    for path, payload in [(ROOT / "docs/index.html", bootstrap),
                          (ROOT / "output/map/oneida_911_map.html", data)]:
        embedded = json.dumps(payload, separators=(",", ":")).replace("</", r"<\/")
        page = SKELETON.replace("__YEAR_RANGE__", year_range(data["years"])) + template.replace("__DATA__", embedded) + "\n</html>\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(page, encoding="utf-8")
        print(f"{path}: {path.stat().st_size / 1e6:.2f} MB")

    # Repeated local builds may share a directory. Only retire generated assets.
    keep = {bootstrap["metadataUrl"], *urls}
    for path in assets.glob("*.gz"):
        if (re.fullmatch(r"(?:metadata\.json|records(?:-[0-9]{4})?\.bin)-[a-f0-9]{16}\.gz", path.name)
                and "assets/" + path.name not in keep and not path.is_symlink()):
            path.unlink()


if __name__ == "__main__":
    main()
