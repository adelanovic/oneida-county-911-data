# Updating dependencies

| What | Where | How it changes |
| --- | --- | --- |
| Actions | `.github/workflows/*.yml`, pinned to commits | Dependabot pull request |
| Python packages | `requirements.txt`, `requirements-ci.txt` | Dependabot pull request, then the lock step below |
| Installed files and hashes | `requirements-ci.lock` | Generated, never edited by hand |
| Neo4j image | `IMAGE` in `geo/build_network.py`, pinned to a digest | By hand |
| Leaflet | `geo/vendor/` | By hand |

## Python packages

The workflows install only the files listed in `requirements-ci.lock`, for Python 3.13 on Ubuntu. Dependabot does not update that file, so its pull requests fail the repository checks until the lock is regenerated. On the pull request branch, with [uv](https://docs.astral.sh/uv/) installed:

```
python .github/lock.py update
```

Review the version changes, commit the lock to the same branch and let the checks run again. Dependabot does not see indirect dependencies. Refresh those occasionally with `python .github/lock.py update --upgrade`.

## Neo4j and Leaflet

After changing the Neo4j digest, run `python -I -B geo/build_network.py` and `node tests/network.cjs geo/map_data.json`. The second command compares every link with an independent calculation. The container runs without root, capabilities or a writable image, so a new version may need an extra temporary folder in `docker_run`.

After changing Leaflet or any page script, rebuild the pages. The content policy hashes are calculated during the build. `node tests/security.cjs` checks them without private data; the Actions **verify** mode checks them in a browser.
