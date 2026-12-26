"""Transfer only approved data between jobs. Never transfer executable map HTML."""
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import intake

MAP = "geo/map_data.json"
MANIFEST = "sources/report_manifest.csv"
READMES = {"README.md", "output/README.md"}
FILES = {*READMES, MANIFEST, MAP}
VERSION = "version.json"
LEDGER = "sources/recovery.json"
# Tracked files that shape the published pages. Rebuilt data in geo/ is left out.
CODE = ("build_dataset.py", "geo/*.py", "geo/*.html", "geo/*.js", "geo/reference/*", "geo/vendor/*",
        "sources/weather_events.json")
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


def prose(data):
    """Reduce a README to its wording. Builds may change only counts and the list of years."""
    text = re.sub(r"[0-9]+(?:,[0-9]{3})*", "#", "\n".join(data.decode("utf8").splitlines()))
    return re.sub(r"# in #(?:, # in #)*", "#", text)


def dispatches(data):
    return int(re.search(r"([0-9,]+) dispatches across", data.decode("utf8"))[1].replace(",", ""))


def check_update(root, folder, mode, segment):
    """Compare a transfer with the checkout it will replace."""
    def pair(name):
        return regular(root, name).read_bytes(), regular(folder, name).read_bytes()

    before, after = pair(MANIFEST) if mode != "ledger" else [regular(root, MANIFEST).read_bytes()] * 2
    intake.check_manifest(before, after, mode == "append")
    published = {row["report_date"] for row in csv.DictReader(after.decode("utf8").splitlines())}
    intake.check_ledger(*map(json.loads, pair(LEDGER)), published)
    if mode == "ledger":
        return
    for name in READMES:
        old, new = pair(name)
        if prose(old) != prose(new):
            raise ValueError("Unexpected wording change: " + name)
    old, new = map(dispatches, pair("README.md"))
    # A reviewed -vN report replaces rows, so only then may the total stay the same or fall.
    added = csv.DictReader(after[len(before):].decode("utf8").splitlines(), fieldnames=intake.META)
    revised = any(intake.version(row["file"])[1] > 1 for row in added)
    if (new != json.loads(regular(folder, MAP).read_bytes())["total"]
            or (mode == "append" and new <= old and not revised)):
        raise ValueError("Dispatch total does not match the update")
    for name in expected(root, mode) - FILES - {LEDGER}:
        if (root / name).exists():
            raise ValueError("Archive is append only")
        data = regular(folder, name).read_bytes()
        if not 28 < len(data) <= 50_000_000 or hashlib.sha256(data).hexdigest() != segment:
            raise ValueError("Archive segment differs from the verified one")


def transfer(root, folder, mode, pack, segment=""):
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
        if path.stat().st_size > 100_000_000:
            raise ValueError("Oversized transfer file: " + name)
        if name == MAP:
            data = json.loads(path.read_bytes())
            if set(data) != SCHEMA or type(data["total"]) is not int or data["total"] <= 0:
                raise ValueError("Unexpected map schema")
        if name == LEDGER and not isinstance(json.loads(path.read_bytes()), dict):
            raise ValueError("Invalid recovery ledger")
    if not pack:
        check_update(root, folder, mode, segment)
        for name in names:
            copy(folder, root, name)


def version(root):
    """Identify published data and page code so a later run can detect an unfinished deployment."""
    with (root / MANIFEST).open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    files = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in
             sorted(p.relative_to(root).as_posix() for pattern in CODE for p in root.glob(pattern))}
    return {"manifest": hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
            "code": hashlib.sha256(json.dumps(files).encode()).hexdigest()}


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
        if name == VERSION:
            stamp = json.loads(path.read_bytes())
            if (set(stamp) != {"manifest", "code"}
                    or not all(re.fullmatch(r"[a-f0-9]{64}", str(value)) for value in stamp.values())):
                raise ValueError("Invalid version file")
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
    elif sys.argv[1] == "version":
        (ROOT / "docs" / VERSION).write_text(json.dumps(version(ROOT)) + "\n", encoding="utf8")
    else:
        action, mode, folder = sys.argv[1:]
        if action not in ("pack", "apply"):
            raise ValueError("Unknown operation")
        transfer(ROOT, Path(folder).resolve(), mode, action == "pack", os.environ.get("SEGMENT", ""))
