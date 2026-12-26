# Archive and recovery

The `archive/` folder holds the unredacted extraction, encrypted with AES-GCM. `00000.enc` contains the historical rows, Census reference files and one public test PDF. Each later file contains only the rows added by one update. Files are never edited or renumbered. The last one also records which version of [the report manifest](sources/report_manifest.csv) it belongs to, so a missing, altered or extra file stops a restore.

`ARCHIVE_KEY` opens every file. It is stored as a secret of the `oneida-archive` environment, which only `main` can use. GitHub cannot show it again, so **keep a second copy in a password manager**. Without a copy, losing the secret means rebuilding the archive from the original PDFs.

Do not add required reviewers or a wait timer to `oneida-archive`. Scheduled runs would stop and wait.

## What each job can reach

| Job | Archive key | County PDFs | Can write |
| --- | --- | --- | --- |
| prepare | yes | no | no |
| collect | no | downloads and parses them | no |
| build | yes, until the new rows are encrypted | no | no |
| assemble | no | no | `main` and the offline release |
| publish | no | no | Pages |
| review | no | no | no |

`prepare` authenticates the archive, then shares the list of covered dates and a public key made for that run. `collect` encrypts new rows with it. Only `build` can open them. Artifacts in a public repository can be downloaded by others, so new rows are never uploaded in readable form.

`build` accepts a report only if its fields, path and count are valid, its date is new and not in the future, and its volume is plausible. An implausible volume or repeated date sets that report aside and the others continue. A malformed transfer stops everything. It encrypts the new rows, decrypts the whole archive again and compares every byte before rebuilding the map. `assemble` checks the result against `main` and reads back the pushed file and the offline map.

## When a run fails

A `Set aside` warning means that report was left out and the valid ones were published. The `review` job then fails the run so the warning is noticed. Any other failed check publishes nothing. Read the last lines of the failed job first.

| Message | What to do |
| --- | --- |
| `Review <date>: ... typical` or `... hours` | Open the county PDF. If the report is complete, start a new run of the same mode with that date in **reviewed_dates**. Rerunning the failed job only repeats the result. If it is partial, wait for a corrected report. |
| `Review overlapping ...` or `Published report changed` | The county replaced a report or repeated a date. This needs a manual review. `reviewed_dates` does not bypass it. Daily runs stay red until the report leaves the county listing. |
| `... this revision replaces a published report` | The county posted a `-vN` file. Compare it with the published PDF. If it is complete, start a new run with that date in **reviewed_dates**. Its rows then replace the older version. |
| `Unexpected report link` | A PDF link did not match the known address pattern and was not downloaded. Check the county page. |
| `Review required: ... issues` | The PDF did not parse completely, or it prints no grand total and its last page is missing. Open the PDF. |
| `main changed ...` | Something else was pushed during the run. Start a new run with mode **redeploy**. |
| `The workflow changed ...` | Start a new run instead of rerunning the old one. |
| `Offline map was not replaced`, or the Pages deployment failed | Choose **Re-run failed jobs** within a day. The commit made by the first attempt is recognized and reused. After a day, use **redeploy**. |
| `<file> was altered or uses a different key` | Follow the next section. Do not start another update. |
| `Snapshot does not match published manifest` | The manifest and archive were changed separately. Restore both from the same commit. |

A daily or recovery run also compares the public site with the committed manifest and page code. If an earlier run saved data but did not finish publishing, the next one rebuilds and publishes it without waiting for a new report. The first run after this check was introduced republishes once.

## Test a restore

Do this after changing a key or an archive file, and every few months. In a separate clone, install `requirements-ci.txt` in a virtual environment. In PowerShell, enter the key without leaving it in the command history:

```powershell
$env:ARCHIVE_KEY = [Net.NetworkCredential]::new('', (Read-Host 'Archive key' -AsSecureString)).Password
python -I -B scripts/snapshot.py verify
Remove-Item Env:ARCHIVE_KEY
```

`verify` works in a temporary folder and does not change the clone. The Actions mode **verify** goes further: it also rebuilds and tests the map without publishing.

`restore` replaces the CSV files in `output/`. Add `--with-fixture` to include the test PDF. The restored files contain unredacted locations, so delete the clone when you are done.

## Repair a damaged archive

1. Disable the *Update Oneida dispatch map* and *Check for missed runs* workflows.
2. Find the last good commit with `git log --stat -- archive sources/report_manifest.csv`.
3. If a file was damaged after it was published, take that file from the commit that added it: `git checkout <commit> -- archive/00003.enc`.
4. If an update itself was wrong, use `git revert` on its commit, starting with the newest. This removes the archive file, manifest entry and README counts together. The daily run will add the report again if the county still lists it.
5. Run `verify`, push, enable the workflows, then run **redeploy**.

## Replace the key

If the key may have been exposed, replacing it protects only later files. The old files remain in the public Git history and the old key still opens them. Treat their contents as disclosed.

1. Disable both workflows. In a fresh clone, set the old key and run `python -I -B scripts/snapshot.py restore --with-fixture`.
2. Create a key with `python -c "import secrets; print(secrets.token_hex(32))"` and save it in the password manager.
3. Delete `archive/*.enc`, set the new key and run `python -I -B scripts/snapshot.py seed`. It reads the new archive back before finishing.
4. Update the `oneida-archive` secret and push the new archive to `main`.
5. Run **verify**, then enable the workflows.

If the key is lost, collect the original PDFs, including the ones supplied by the county, and run `scripts/download_inputs.py` and `extract_raw.py`. Continue at step 2. PDFs without a public URL exist only in your own backup.

## Reviewed county files

The october-november mode still imports `archive/county-update.bin` when it is present, using `SUPPLEMENT_KEY`. Store that key in the `oneida-archive` environment only while an import is pending. The import is validated, moved into the archive and removed in the same commit.
