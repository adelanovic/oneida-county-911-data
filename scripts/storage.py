"""Report storage budgets without blocking publication on size warnings."""
import os
from pathlib import Path
import sys

BUDGET_MB = {"Pages": 50, "Encrypted archive": 100, "Offline map": 100, "GitHub repository": 250}


def report(root, repo_kib):
    sizes = {"Encrypted archive": sum(p.stat().st_size for p in (root / "archive").glob("*.enc"))}
    docs = root / "docs"
    if docs.is_dir():
        sizes["Pages"] = sum(p.stat().st_size for p in docs.rglob("*") if p.is_file())
    offline = root / "output/map/oneida_911_map.html"
    if offline.is_file():
        sizes["Offline map"] = offline.stat().st_size
    if repo_kib.isdigit():
        sizes["GitHub repository"] = int(repo_kib) * 1024
    lines = ["### Storage usage", ""]
    for label, size in sizes.items():
        limit = BUDGET_MB[label]
        line = f"{label} uses {size / 1e6:.2f} MB (warning at {limit} MB)"
        if size >= limit * 1_000_000:
            print("::warning::" + line)
            line = "**" + line + "**"
        lines.append("- " + line)
    return "\n".join(lines)


if __name__ == "__main__":
    summary = report(Path(__file__).resolve().parents[1], sys.argv[1])
    print(summary)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
            print(summary, file=output)
