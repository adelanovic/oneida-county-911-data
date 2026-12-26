from pathlib import Path
import contextlib
import importlib.util
import io
import os
import re
import subprocess
import tempfile
import hashlib
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("publication", root / "scripts/publication.py")
pub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pub)
import release  # publication adds the scripts folder to the path

NAME = "2026/12/December-4-2026.pdf"
ENTRY = f"2026-12-04,reports/{NAME},{pub.intake.FOLDER}{NAME},10,{'a' * 64},1,test,5,contains dispatch records\r\n"
README = "Contains {} dispatches across {} days with records (366 in 2024{}). Fixed text.\n"


def run(root, *args):
    return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                    "-c", "core.autocrlf=false", *args], cwd=root, text=True, stderr=subprocess.STDOUT).strip()


@contextlib.contextmanager
def checkout():
    """Create a disposable origin with main and one checkout of it."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        top = Path(tmp).resolve()
        root, origin = top / "work", top / "origin.git"
        for folder in ("sources", "archive", "output", "geo", ".github/workflows"):
            (root / folder).mkdir(parents=True)
        for name in pub.READMES:
            (root / name).write_text(README.format("1,000", 366, ""), newline="\n")
        (root / pub.LEDGER).write_text("{}")
        (root / pub.MANIFEST).write_text(",".join(pub.intake.META) + "\n", newline="\n")
        (root / "archive/00000.enc").write_bytes(b"first segment")
        (root / release.WORKFLOW).write_text("workflow")
        (root / ".gitignore").write_text("output/*\n!output/README.md\ngeo/map_data.json\n")
        run(top, "init", "-q", "--bare", "-b", "main", str(origin))
        run(root, "init", "-q", "-b", "main")
        run(root, "config", "core.autocrlf", "false")
        run(root, "add", ".")
        run(root, "commit", "-qm", "start")
        run(root, "remote", "add", "origin", origin.as_uri())
        run(root, "push", "-q", "origin", "main")
        with patch.object(pub, "ROOT", root), patch.object(release, "ROOT", root), \
             patch.object(release.publication, "ROOT", root), patch("builtins.print"), \
             patch.dict(os.environ, GITHUB_OUTPUT=str(top / "result.txt"), GITHUB_REPOSITORY="Sample/repo"):
            yield top, root


def update(top, total=1005):
    """Prepare what the build job would transfer for one new report."""
    folder = top / "transfer"
    source = top / "work"
    segment = b"encrypted segment, not raw rows"
    for name in pub.expected(source, "append"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
    for name in pub.READMES:
        (folder / name).write_text(README.format(f"{total:,}", 367, ", 1 in 2026"), newline="\n")
    (folder / pub.MANIFEST).write_bytes((source / pub.MANIFEST).read_bytes() + ENTRY.encode())
    (folder / pub.LEDGER).write_text("{}")
    (folder / pub.MAP).write_text(json.dumps({**dict.fromkeys(pub.SCHEMA), "total": total}))
    (folder / "archive/00001.enc").write_bytes(segment)
    return folder, hashlib.sha256(segment).hexdigest()


class Publication(unittest.TestCase):
    def test_only_ledger_is_transferred(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp).resolve()
            (source / "sources").mkdir()
            (source / pub.LEDGER).write_text("{}")
            (source / pub.MANIFEST).write_text(",".join(pub.intake.META) + "\n")
            target = source / "transfer"
            pub.transfer(source, target, "ledger", True)
            pub.transfer(source, target, "ledger", False)
            (target / "unexpected.py").write_text("unexpected")
            with self.assertRaises(ValueError):
                pub.transfer(source, target, "ledger", False)

    def test_unexpected_page_and_bad_hash(self):
        for name in ("secret.env", "assets/records-2024.bin-0000000000000000.gz"):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp).resolve()
                (folder / "assets").mkdir()
                (folder / name).write_text("test")
                with self.assertRaisesRegex(ValueError, "Unexpected or corrupted"):
                    pub.check_pages(folder)

    def test_only_current_assets_are_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp).resolve()
            (docs / "assets").mkdir()

            def asset(stem):
                data = stem.encode()
                name = f"assets/{stem}-{hashlib.sha256(data).hexdigest()[:16]}.gz"
                (docs / name).write_bytes(data)
                return name

            config = dict(formatVersion=2, metadataUrl=asset("metadata.json"),
                          recordsUrls=[asset("records-2024.bin"), asset("records-2025.bin")])
            (docs / "index.html").write_text('<script id="data" type="application/json">'
                                             + json.dumps(config) + '</script>')
            pub.check_pages(docs)
            extra = asset("records-2023.bin")
            with self.assertRaises(ValueError):
                pub.check_pages(docs)
            (docs / extra).unlink()
            (docs / config["recordsUrls"][0]).unlink()
            with self.assertRaises(ValueError):
                pub.check_pages(docs)

    def test_update_is_compared_with_the_checkout(self):
        with checkout() as (top, root):
            folder, digest = update(top)
            pub.transfer(root, folder, "append", False, digest)
            self.assertIn(b"2026-12-04", (root / pub.MANIFEST).read_bytes())
        manifest = ",".join(pub.intake.META) + "\n"
        for name, content in [
                (pub.MANIFEST, manifest), (pub.MANIFEST, manifest.replace("file", "path") + ENTRY),
                (pub.MANIFEST, manifest + ENTRY + ENTRY), (pub.MANIFEST, manifest + ENTRY.replace(NAME, "../x.pdf")),
                (pub.LEDGER, '{"2026-12-01": {"status": "validated"}}'), ("archive/00001.enc", "other bytes" * 5),
                ("README.md", README.format("1,005", 367, "") + "<script>"), ("README.md", README.format("1,004", 367, "")),
                (pub.MAP, json.dumps({"total": 1005}))]:
            with self.subTest(name=name), checkout() as (top, root):
                folder, digest = update(top)
                (folder / name).write_text(content, newline="")
                with self.assertRaises(ValueError):
                    pub.transfer(root, folder, "append", False, digest)
                self.assertEqual(run(root, "status", "--porcelain"), "")
        with checkout() as (top, root):
            folder, digest = update(top, total=1000)
            with self.assertRaisesRegex(ValueError, "total"):
                pub.transfer(root, folder, "append", False, digest)

    def test_reviewed_revision_may_lower_the_total(self):
        for name, total, accepted in [(NAME, 999, False), (NAME.replace(".pdf", "-v2.pdf"), 999, True)]:
            with self.subTest(name=name), checkout() as (top, root):
                folder, digest = update(top, total)
                path = folder / pub.MANIFEST
                path.write_bytes(path.read_bytes().replace(NAME.encode(), name.encode()))
                if accepted:
                    pub.transfer(root, folder, "append", False, digest)
                else:
                    with self.assertRaisesRegex(ValueError, "total does not match"):
                        pub.transfer(root, folder, "append", False, digest)

    def test_version_changes_with_page_code_but_not_rebuilt_data(self):
        with checkout() as (_, root):
            before = pub.version(root)
            (root / "geo").mkdir(exist_ok=True)
            (root / "geo/map_data.json").write_text("{}")
            (root / "geo/locations.csv").write_text("x")
            self.assertEqual(pub.version(root), before)
            (root / "geo/network.js").write_text("changed")
            after = pub.version(root)
            self.assertEqual(after["manifest"], before["manifest"])
            self.assertNotEqual(after["code"], before["code"])

    def test_published_readmes_allow_only_count_changes(self):
        for name in pub.READMES:
            text = (root / name).read_bytes()
            changed = text.replace(b" in 2024, ", b" in 2024, 12 in 2023, ").replace(b"dispatches across 9", b"dispatches across 19")
            self.assertEqual(pub.prose(text), pub.prose(changed))
            self.assertNotEqual(pub.prose(text), pub.prose(text + b"new text"))


class ReleaseTests(unittest.TestCase):
    def test_commit_reads_back_and_a_retry_adopts_it(self):
        with checkout() as (top, root):
            base = run(root, "rev-parse", "HEAD")
            folder, digest = update(top)
            pub.transfer(root, folder, "append", False, digest)
            release.commit("append", digest, False)
            pushed = release.remote_main()
            self.assertNotEqual(pushed, base)
            self.assertEqual(set(run(root, "show", "--format=", "--name-only", pushed).splitlines()),
                             {"README.md", "output/README.md", pub.MANIFEST, "archive/00001.enc"})
            # A later step failed: rerunning the job starts again from the original base.
            run(root, "reset", "-q", "--hard", base)
            pub.transfer(root, folder, "append", False, digest)
            with patch.dict(os.environ, GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z"):
                release.commit("append", digest, False)
            self.assertNotEqual(run(root, "rev-parse", "HEAD"), pushed)
            self.assertEqual(release.remote_main(), pushed)
            self.assertEqual((top / "result.txt").read_text().splitlines(), ["commit=" + pushed] * 2)

    def test_stale_main_is_rejected(self):
        for mode in ("append", "refresh"):
            with self.subTest(mode=mode), checkout() as (top, root):
                other = top / "other"
                run(top, "clone", "-q", (top / "origin.git").as_uri(), str(other))
                (other / "README.md").write_text("newer")
                run(other, "commit", "-qam", "newer")
                run(other, "push", "-q", "origin", "main")
                newer = release.remote_main()
                digest = ""
                if mode == "append":
                    folder, digest = update(top)
                    pub.transfer(root, folder, mode, False, digest)
                else:
                    (root / pub.MAP).write_text("{}")
                with self.assertRaisesRegex(SystemExit, "main changed"):
                    release.commit(mode, digest, False)
                self.assertEqual(release.remote_main(), newer)
                (root / release.MAP).parent.mkdir(parents=True)
                (root / release.MAP).write_text("map")
                with patch.object(release, "gh") as gh, self.assertRaisesRegex(SystemExit, "main changed"):
                    release.replace_offline(run(root, "rev-parse", "HEAD~1" if mode == "append" else "HEAD"))
                gh.assert_not_called()

    def test_changed_segment_and_unexpected_files_are_rejected(self):
        with checkout() as (top, root):
            folder, digest = update(top)
            pub.transfer(root, folder, "append", False, digest)
            (root / "archive/00000.enc").write_bytes(b"rewritten")
            run(root, "add", "archive/00000.enc")
            with self.assertRaisesRegex(ValueError, "Unexpected file"):
                release.commit("append", digest, False)
        with checkout() as (top, root):
            folder, digest = update(top)
            pub.transfer(root, folder, "append", False, digest)
            with self.assertRaisesRegex(ValueError, "segment differs"):
                release.commit("append", "0" * 64, False)

    def test_reviewed_import_is_removed_with_its_commit(self):
        with checkout() as (top, root):
            (root / release.SUPPLEMENT).write_bytes(b"import")
            run(root, "add", ".")
            run(root, "commit", "-qm", "import")
            run(root, "push", "-q", "origin", "main")
            folder, digest = update(top)
            pub.transfer(root, folder, "append", False, digest)
            release.commit("append", digest, True)
            self.assertNotIn(release.SUPPLEMENT, run(root, "ls-tree", "-r", "--name-only", "FETCH_HEAD"))

    def test_current_main_requires_the_same_workflow(self):
        with checkout() as (top, root):
            head = run(root, "rev-parse", "HEAD")
            blob = run(root, "rev-parse", "HEAD:" + release.WORKFLOW)
            with patch.dict(os.environ, GITHUB_SHA=head):
                release.check_base(None)
            with patch.dict(os.environ, GITHUB_SHA="0" * 40):
                release.check_base(lambda *a: "ahead" if "compare" in a[1] else blob)
                for status, sha in [("diverged", blob), ("ahead", "f" * 40)]:
                    with self.assertRaises(SystemExit):
                        release.check_base(lambda *a: status if "compare" in a[1] else sha)

    def test_unfinished_publication_is_detected(self):
        def response(value):
            return lambda request, timeout: contextlib.closing(io.BytesIO(value))

        def failing(error):
            def fetch(request, timeout):
                self.assertTrue(request.full_url.startswith("https://sample.github.io/repo/version.json?"))
                raise error
            return fetch

        with checkout() as (top, root):
            current = json.dumps(pub.version(root)).encode()
            for fetch, expected in [(response(current), "false"), (response(b'{"manifest": "old"}'), "true"),
                                    (response(b"<html>"), "false"), (failing(URLError("offline")), "false"),
                                    (failing(HTTPError("x", 404, "missing", {}, None)), "true"),
                                    (failing(HTTPError("x", 503, "busy", {}, None)), "false")]:
                release.check_live(fetch)
                self.assertEqual((top / "result.txt").read_text().splitlines()[-1], "republish=" + expected)

    def test_offline_map_is_retried_until_the_public_copy_matches(self):
        with checkout() as (top, root):
            path = root / release.MAP
            path.parent.mkdir(parents=True)
            path.write_bytes(b"map")
            head, uploads = run(root, "rev-parse", "HEAD"), []

            def gh(*args):
                if args[1] == "upload":
                    uploads.append(args)
                    if len(uploads) == 1:
                        raise subprocess.CalledProcessError(1, "gh")
                if args[1] == "download":
                    (Path(args[-1]) / path.name).write_bytes(b"map" if len(uploads) == good else b"old")

            real = subprocess.run

            def process(command, **options):
                return subprocess.CompletedProcess(command, 0) if command[0] == "gh" else real(command, **options)

            with patch.object(release, "gh", gh), patch.object(release.subprocess, "run", process):
                good = 3
                release.replace_offline(head, pause=lambda _: None)
                self.assertEqual(len(uploads), 3)
                good, uploads[:] = 0, []
                with self.assertRaisesRegex(SystemExit, "not replaced"):
                    release.replace_offline(head, pause=lambda _: None)


class WorkflowBoundaries(unittest.TestCase):
    """The job layout is the main protection for the archive key, so keep it from eroding."""

    def test_secrets_permissions_and_pdf_handling_stay_separate(self):
        text = (root / release.WORKFLOW).read_text(encoding="utf8")
        parts = re.split(r"^  ([a-z]+):\n", text.split("\njobs:\n")[1], flags=re.M)
        jobs = dict(zip(parts[1::2], parts[2::2]))
        self.assertEqual(list(jobs), ["prepare", "collect", "build", "assemble", "publish", "review"])
        for name, job in jobs.items():
            with self.subTest(job=name):
                keyed = name in ("prepare", "build")
                self.assertEqual("secrets." in job, keyed)
                self.assertEqual("name: oneida-archive" in job, keyed)
                self.assertEqual(any(s in job for s in ("daily.py\n", "daily.py ;;", "recovery.py", "backfill.py", "extract_raw")),
                                 name == "collect")
                self.assertEqual("contents: write" in job, name == "assemble")
                self.assertEqual("pip install" in job, name in ("prepare", "collect", "build"))
                self.assertEqual("id-token: write" in job, name == "publish")
        scripts = "".join(re.findall(r"run: \|\n((?: {10}.*\n|\n)+)", text))
        self.assertNotIn("${{ inputs", scripts)
        self.assertNotIn("${{ needs", scripts)
        # Set-aside reports turn the run red only after everything else, whatever happened to it.
        for line in ("needs: [collect, build, assemble, publish]", "if: ${{ !cancelled() }}", "permissions: {}",
                     "COLLECTED: ${{ needs.collect.outputs.set_aside }}", "MERGED: ${{ needs.build.outputs.set_aside }}"):
            self.assertIn(line, jobs["review"])
        self.assertTrue(all("set_aside" not in line for name in ("assemble", "publish") for line in jobs[name].splitlines()))
        for job in ("collect", "build"):
            self.assertIn("REVIEWED_DATES: ${{ inputs.reviewed_dates }}", jobs[job])
        self.assertIn("id: reports\n", jobs["collect"])
        after = jobs["build"].split("pipeline.py merge")[1]
        self.assertNotIn("secrets.", after)
        for paths in re.findall(r"upload-artifact@.*?path: (.*?)\n", text, flags=re.S):
            self.assertIn(paths, ("${{ runner.temp }}/reports", "${{ runner.temp }}/data"))
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in re.findall(r"uses: [^@]+@(\S+)", text)))
