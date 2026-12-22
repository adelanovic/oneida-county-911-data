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
             "population records cities cityInfo total basemap".split())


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
    allowed = {"index.html", ".nojekyll"}
    for path in docs.rglob("*"):
        name = path.relative_to(docs).as_posix()
        if name == "assets" and path.is_dir() and not path.is_symlink():
            continue
        regular(docs, name)
        if name in allowed:
            continue
        match = re.fullmatch(r"assets/(?:metadata\.json|records\.bin)-([a-f0-9]{16})\.gz", name)
        if not match or hashlib.sha256(path.read_bytes()).hexdigest()[:16] != match[1]:
            raise ValueError("Unexpected or corrupted Pages asset: " + name)
    page = regular(docs, "index.html").read_text(encoding="utf8")
    marker = '<script id="data" type="application/json">'
    payload = json.loads(page.split(marker)[1].split("</script>")[0])
    for key, stem in (("metadataUrl", "metadata.json"), ("recordsUrl", "records.bin")):
        if not re.fullmatch("assets/" + re.escape(stem) + r"-[a-f0-9]{16}\.gz", payload[key]):
            raise ValueError("Invalid Pages asset path")
        regular(docs, payload[key])


def prune_assets(docs):
    """Keep the last published pair for cached pages before building its successor."""
    check_pages(docs)
    page = (docs / "index.html").read_text(encoding="utf8")
    config = json.loads(page.split('<script id="data" type="application/json">')[1].split("</script>")[0])
    keep = {config["metadataUrl"], config["recordsUrl"]}
    for path in (docs / "assets").glob("*.gz"):
        if path.relative_to(docs).as_posix() not in keep:
            path.unlink()


if __name__ == "__main__":
    if sys.argv[1] == "prune":
        prune_assets(ROOT / "docs")
    elif sys.argv[1] == "pages":
        check_pages(ROOT / "docs")
    else:
        action, mode, folder = sys.argv[1:]
        if action not in ("pack", "apply"):
            raise ValueError("Unknown operation")
        transfer(ROOT, Path(folder).resolve(), mode, action == "pack")

