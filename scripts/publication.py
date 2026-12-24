"""Transfer only approved data between jobs. Never transfer executable map HTML."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MAP = "geo/map_data.json"
FILES = {"README.md", "output/README.md", "sources/report_manifest.csv", MAP}
LEDGER = "sources/recovery.json"
SCHEMA = set("dateReportFormats weatherEvents types years yearDays agencyTypes locations "
             "dates agencies streets sources reportedCoordinates reportedCities agencyKind "
             "network population records cities cityInfo total basemap".split())


def regular(root, name):
    path = root / name
    if not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
        raise ValueError("Expected regular file: " + name)
    return path


def copy(root, dest, name):
    source = regular(root, name)
    target = dest / name
    if target.resolve() != target or (target.exists() and target.stat().st_nlink != 1):
        raise ValueError("Unsafe destination")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def expected(root, mode):
    if mode == "ledger":
        return {LEDGER}
    if mode not in ("append", "refresh", "verify"):
        raise ValueError("Unknown publication mode")
    names = FILES | {LEDGER}
    if mode == "append":
        tracked = subprocess.check_output(["git", "ls-files", "archive/*.enc"],
                                          cwd=root, text=True).splitlines()
        names.add(f"archive/{len(tracked):05d}.enc")
    return names


def transfer(root, folder, mode, pack):
    names = expected(root, mode)
    if pack:
        folder.mkdir()
        for name in names:
            copy(root, folder, name)
    actual = {p.relative_to(folder).as_posix() for p in folder.rglob("*")
              if p.is_symlink() or not p.is_dir()}
    if actual != names:
        raise ValueError("Unexpected or missing transfer files")
    for name in names:
        path = regular(folder, name)
        if name == MAP:
            data = json.loads(path.read_bytes())
            if set(data) != SCHEMA or type(data["total"]) is not int or data["total"] <= 0:
                raise ValueError("Unexpected map schema")
        if name == LEDGER and not isinstance(json.loads(path.read_bytes()), dict):
            raise ValueError("Invalid recovery ledger")
        if not pack and name.endswith(".enc") and (root / name).exists():
            raise ValueError("Archive is append only")
    if not pack:
        for name in names:
            copy(folder, root, name)


def check_pages(docs):
    assets = set()
    allowed = {"index.html", ".nojekyll"}
    for path in docs.rglob("*"):
        name = path.relative_to(docs).as_posix()
        if name == "assets" and path.is_dir() and not path.is_symlink():
            continue
        regular(docs, name)
        if name in allowed:
            continue
        match = re.fullmatch(r"assets/(?:metadata\.json|records-[0-9]{4}\.bin)-([a-f0-9]{16})\.gz", name)
        if not match or hashlib.sha256(path.read_bytes()).hexdigest()[:16] != match[1]:
            raise ValueError("Unexpected or corrupted Pages asset: " + name)
        assets.add(name)
    page = regular(docs, "index.html").read_text(encoding="utf8")
    marker = '<script id="data" type="application/json">'
    payload = json.loads(page.split(marker)[1].split("</script>")[0])
    urls = payload.get("recordsUrls")
    meta = payload.get("metadataUrl", "")
    if (payload.get("formatVersion") != 2 or not isinstance(urls, list) or not urls
            or not re.fullmatch(r"assets/metadata\.json-[a-f0-9]{16}\.gz", meta)):
        raise ValueError("Invalid Pages configuration")
    years = []
    for url in urls:
        match = re.fullmatch(r"assets/records-([0-9]{4})\.bin-[a-f0-9]{16}\.gz", url)
        if not match:
            raise ValueError("Invalid Pages asset path")
        years.append(match[1])
    if years != sorted(set(years)) or assets != {meta, *urls}:
        raise ValueError("Missing, unordered or extra Pages assets")


if __name__ == "__main__":
    if sys.argv[1] == "pages":
        check_pages(ROOT / "docs")
    else:
        action, mode, folder = sys.argv[1:]
        if action not in ("pack", "apply"):
            raise ValueError("Unknown operation")
        transfer(ROOT, Path(folder).resolve(), mode, action == "pack")

