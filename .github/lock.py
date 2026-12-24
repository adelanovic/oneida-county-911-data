"""Check that requirements-ci.lock matches the reviewed pins, or regenerate it with uv.

python .github/lock.py                    check (used by the repository checks)
python .github/lock.py update             apply changed pins, keep everything else
python .github/lock.py update --upgrade   also refresh indirect dependencies
"""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE, LOCK = "requirements-ci.txt", "requirements-ci.lock"
PIN = re.compile(r"([A-Za-z0-9._-]+)==([^\s;\\]+)")


def pins(name):
    """Return exact pins, following -r includes. Anything looser than == is refused."""
    found = {}
    for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
        line = line.split(" #")[0].strip()
        if not line or line.startswith(("#", "--hash=")):
            continue
        if line.startswith("-r "):
            found.update(pins(line[3:].strip()))
            continue
        match = PIN.match(line)
        if not match or line[match.end():].strip() not in ("", "\\"):
            raise SystemExit(f"{name}: expected an exact name==version pin, found: {line}")
        found[re.sub(r"[-_.]+", "-", match[1]).lower()] = match[2]
    return found


def update(extra):
    subprocess.run(["uv", "pip", "compile", SOURCE, "--output-file", LOCK, "--quiet",
                    "--generate-hashes", "--only-binary", ":all:", "--no-emit-index-url",
                    # Match the ubuntu-latest runners, whatever machine this runs on.
                    "--python-version", "3.13", "--python-platform", "x86_64-manylinux_2_28",
                    "--custom-compile-command", "python .github/lock.py update", *extra],
                   cwd=ROOT, check=True)


def main():
    if sys.argv[1:2] == ["update"]:
        update(sys.argv[2:])
    wanted, locked = pins(SOURCE), pins(LOCK)
    stale = [f"{name}=={version} (lock has {locked.get(name, 'nothing')})"
             for name, version in wanted.items() if locked.get(name) != version]
    if stale:
        raise SystemExit(f"{LOCK} is out of date: {', '.join(stale)}\n"
                         "Run `python .github/lock.py update` and commit the result to this branch.")
    print(f"{LOCK}: {len(wanted)} reviewed pins, {len(locked)} packages")


if __name__ == "__main__":
    main()
