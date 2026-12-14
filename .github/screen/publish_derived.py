"""Publish generated data with bounded retries when main advances during CI."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

FILES = (
    "map-data-open.json", "deadlines.ics", "screen-index.json", "screen-delta.json",
    "screen-fetch-status.json", "digest-queue.json", "status.json",
)

def git(root, *args, check=True):
    return subprocess.run(["git", "-C", str(root), *args], check=check,
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

def merge_candidates(root, candidates):
    path = root / "digest-queue.json"
    current = json.loads(path.read_text(encoding="utf-8"))
    # Latest upstream decisions/metadata win; never drop candidates from a rejected push.
    items = {x["event_id"]: x for x in candidates}
    items.update({x["event_id"]: x for x in current["items"]})
    current["items"] = list(items.values())
    path.write_text(json.dumps(current, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

def rebuild(root, refresh):
    def py(script, *args):
        subprocess.run([sys.executable, "-I", str(root / ".github/screen" / script), *args],
                       cwd=root, check=True)
    py("map_quality.py", "validate")
    py("export_open_map.py", "index.html", "map-data-open.json")
    py("build_deadlines_ics.py", "map-data-open.json", "deadlines.ics")
    if refresh:
        py("build_screen_index.py", ".")
    py("event_queue.py", ".")
    py("run_status.py", ".")
    py("validate_index.py")
    py("check_package.py")
    subprocess.run(["node", str(root / "tools/smoke.cjs"), "index.html"], cwd=root, check=True)

def commit(root):
    git(root, "add", "--", *FILES)
    if git(root, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return False
    staged = set(git(root, "diff", "--cached", "--name-only").stdout.splitlines())
    if not staged.issubset(FILES):
        raise RuntimeError("Unexpected staged files; refusing data commit")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    git(root, "commit", "-m", "Данные и технический статус карты " + stamp)
    return True

def publish(root, refresh=False, attempts=3, builder=rebuild, push=None):
    root = Path(root).resolve()
    candidates = json.loads((root / "digest-queue.json").read_text(encoding="utf-8"))["items"]
    push = push or (lambda directory: git(directory, "push", "origin", "HEAD:main", check=False))
    retry_base = None
    for attempt in range(attempts):
        if attempt == 0:
            work = root
            if not commit(work):
                return {"status": "unchanged", "attempts": 1}
            result = push(work)
        else:
            with tempfile.TemporaryDirectory(prefix="cm21-publish-") as scratch:
                work = Path(scratch).resolve() / "checkout"
                git(root, "worktree", "add", "--detach", str(work), retry_base)
                try:
                    merge_candidates(work, candidates)
                    builder(work, refresh)
                    commit(work)
                    result = push(work)
                finally:
                    # Only this helper's isolated checkout may be removed.
                    if work.resolve().parent != Path(scratch).resolve():
                        raise RuntimeError("Unexpected retry checkout path")
                    git(root, "worktree", "remove", "--force", str(work))
        if result.returncode == 0:
            return {"status": "published", "attempts": attempt + 1}
        # A genuine transport/permission failure must stay a failure.
        git(root, "fetch", "origin", "main")
        latest = git(root, "rev-parse", "origin/main").stdout.strip()
        base = retry_base or git(root, "rev-parse", "HEAD^").stdout.strip()
        if latest == base:
            raise RuntimeError("Data push failed without upstream advancement")
        retry_base = latest
    raise RuntimeError("Main kept advancing; data publication exhausted bounded retries")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-lists", action="store_true")
    args = parser.parse_args()
    print(json.dumps(publish(Path.cwd(), args.refresh_lists)))

if __name__ == "__main__":
    main()
