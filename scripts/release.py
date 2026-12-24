"""Keep every write tied to the current main branch. Standard library, git and gh only.

base      confirm the checked-out main can be built by this workflow run
live      report whether the public site is behind the committed manifest
commit    commit an applied transfer, push it and read it back
offline   replace the offline map and read it back
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import publication

ROOT = publication.ROOT
WORKFLOW = ".github/workflows/dispatch.yml"
MAP = "output/map/oneida_911_map.html"
SUPPLEMENT = "archive/county-update.bin"
AUTHOR = ["-c", "user.name=github-actions[bot]",
          "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]
LOGIN = ["-c", "credential.helper=!gh auth git-credential"]
STALE = "main changed during this run. Start a new run with mode redeploy instead of rerunning this one."
NOTES = ("Download the HTML file and open it locally. "
         "The attachment is replaced after each validated map rebuild.")


def git(*args, root=None):
    return subprocess.check_output(["git", *args], cwd=root or ROOT, text=True).strip()


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True).strip()


def output(**values):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as stream:
            for name, value in values.items():
                stream.write(f"{name}={value}\n")


def remote_main():
    line = git(*LOGIN, "ls-remote", "origin", "refs/heads/main")
    if len(line.split()) != 2:
        raise ValueError("Cannot read the main branch")
    return line.split()[0]


def check_base(api=gh):
    """Build the current main, provided it still uses the workflow that started this run.

    A queued or fully rerun job therefore starts from fresh data rather than its original commit.
    """
    head, started = git("rev-parse", "HEAD"), os.environ["GITHUB_SHA"]
    repo = "repos/" + os.environ["GITHUB_REPOSITORY"]
    if head != started:
        if api("api", f"{repo}/compare/{started}...{head}", "--jq", ".status") != "ahead":
            raise SystemExit(STALE)
        before = api("api", f"{repo}/contents/{WORKFLOW}?ref={started}", "--jq", ".sha")
        if before != git("rev-parse", f"HEAD:{WORKFLOW}"):
            raise SystemExit("The workflow changed after this run was created. Start a new run.")
    output(commit=head)
    print("Building main at", head)


def check_live(fetch=urlopen):
    """Detect an earlier run that committed data but did not finish publishing it."""
    owner, name = os.environ["GITHUB_REPOSITORY"].split("/")
    request = Request(f"https://{owner.lower()}.github.io/{name}/{publication.VERSION}?check={time.time_ns()}",
                      headers={"User-Agent": "Oneida911Dataset/1.0", "Cache-Control": "no-cache"})
    try:
        with fetch(request, timeout=45) as response:
            live = json.loads(response.read(4096))
        behind = live != publication.version(ROOT)
    except HTTPError as error:
        error.close()
        behind = error.code == 404
        if not behind:
            print(f"::warning::Public site check returned {error.code}")
    except (URLError, OSError, ValueError):
        behind = False
        print("::warning::Public site check failed. The next run will repeat it.")
    if behind:
        print("The public site is behind the committed data and will be republished.")
    output(republish=str(behind).lower())


def commit(mode, segment, supplement):
    """Push one commit on top of the tested base, or adopt it if an earlier attempt already did."""
    base = git("rev-parse", "HEAD")
    if supplement and (ROOT / SUPPLEMENT).is_file():
        git("rm", "--quiet", SUPPLEMENT)
    names = [n for n in sorted(publication.expected(ROOT, mode)) if n != publication.MAP]
    git("add", "--force", "--", *names)
    changed = dict(reversed(line.split("\t")) for line in git("diff", "--cached", "--name-status", "--no-renames").splitlines())
    new = [name for name in names if name.endswith(".enc")]
    allowed = {**{name: "M" for name in names}, **{name: "A" for name in new}, SUPPLEMENT: "D"}
    if any(allowed.get(name) != status for name, status in changed.items()) or not set(new) <= set(changed):
        raise ValueError("Unexpected file in the data commit")
    head = base
    if changed:
        git(*AUTHOR, "commit", "--quiet", "-m", "Refresh validated Oneida dispatch map")
        head = git("rev-parse", "HEAD")
    current = remote_main()
    if current == base and changed:
        # A push that loses a race is not a fast-forward, so the server rejects it.
        git(*LOGIN, "push", "--quiet", "origin", "HEAD:refs/heads/main")
        current = remote_main()
    git(*LOGIN, "fetch", "--quiet", "--depth=2", "origin", "refs/heads/main")
    if current != head:
        parent = git("rev-list", "--parents", "-n", "1", "FETCH_HEAD").split()[1:]
        if (git("rev-parse", "FETCH_HEAD") != current or parent != [base]
                or git("rev-parse", "FETCH_HEAD^{tree}") != git("rev-parse", "HEAD^{tree}")):
            raise SystemExit(STALE)
        print("An earlier attempt already pushed this update")
    for name in new:
        data = subprocess.check_output(["git", "show", f"FETCH_HEAD:{name}"], cwd=ROOT)
        if hashlib.sha256(data).hexdigest() != segment:
            raise ValueError("Published archive segment differs from the verified one")
    output(commit=current)
    print("Published data commit", current)


def replace_offline(expected, attempts=3, pause=time.sleep):
    """Upload the offline map only for the commit that was tested, then compare the public copy."""
    path = ROOT / MAP
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if remote_main() != expected:
        raise SystemExit(STALE)
    for attempt in range(1, attempts + 1):
        try:
            if subprocess.run(["gh", "release", "view", "offline"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode:
                gh("release", "create", "offline", str(path), "--target", expected,
                   "--title", "Oneida 911 offline map", "--notes", NOTES)
            else:
                gh("release", "upload", "offline", str(path), "--clobber")
            with tempfile.TemporaryDirectory() as folder:
                gh("release", "download", "offline", "--pattern", path.name, "--dir", folder)
                if hashlib.sha256((Path(folder) / path.name).read_bytes()).hexdigest() == digest:
                    print("Offline map readback passed")
                    return
            print("Offline map readback differs")
        except subprocess.CalledProcessError as error:
            print(f"Offline map attempt {attempt} failed with exit code {error.returncode}")
        if attempt < attempts:
            pause(20 * attempt)
    raise SystemExit("Offline map was not replaced. Rerun the failed jobs or start mode redeploy.")


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "base":
        check_base()
    elif action == "live":
        check_live()
    elif action == "commit":
        commit(os.environ["PACKAGE"], os.environ.get("SEGMENT", ""), os.environ["MODE"] == "october-november")
    elif action == "offline":
        replace_offline(os.environ["COMMIT"])
    else:
        raise SystemExit(__doc__)
