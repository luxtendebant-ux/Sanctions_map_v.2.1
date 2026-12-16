"""Native recovery of an incomplete weekday release; no legal work in this gate."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tomllib
from zoneinfo import ZoneInfo
from digest_gate import load
import critical_update as critical
import full_update_gate as full
import cli_worker

ZONE = ZoneInfo("Europe/Amsterdam")

def native_activity(root):
    state = load(root / ".codex/full-update-native-state.json", {})
    return {"known": True, "active": critical.worker_alive(state),
            "reason": "native_full_worker" if state.get("phase") == "processing" else "no_native_worker"}

def decide(gate, desktop, native, scoped, writer_busy=False):
    if gate.get("phase") in ("complete", "outside_schedule") or not gate.get("due"):
        return {"ready": False, "reason": gate.get("phase", "gate_not_due")}
    if writer_busy:
        return {"ready": False, "reason": "writer_busy"}
    if not desktop.get("known") or desktop.get("active"):
        return {"ready": False, "reason": "desktop_full_active_or_unknown"}
    if native.get("active"):
        return {"ready": False, "reason": "native_full_active"}
    if scoped.get("active"):
        return {"ready": False, "reason": "critical_worker_active"}
    return {"ready": True, "reason": "incomplete_release_without_worker"}

def lease_health(root):
    path = root / ".codex/project-run.lock"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"busy": False, "valid": True}
    except (ValueError, OSError):
        return {"busy": True, "valid": False}
    return {"busy": True, "valid": isinstance(value, dict) and bool(value.get("owner") and value.get("started_at"))}

def status(root):
    lease = lease_health(root)
    if not lease["valid"]:
        return {"ready": False, "reason": "invalid_project_lease", "gate_phase": "blocked",
                "model_called": False, "operator_repair_required": True}
    gate = full.inspect(root, remote=True)
    if gate.get("phase") in ("complete", "outside_schedule") or not gate.get("due"):
        return {"ready": False, "reason": gate.get("phase"), "gate_phase": gate.get("phase"), "model_called": False}
    try:
        settings(root)
    except ValueError:
        return {"ready": False, "reason": "automation_paused_or_unavailable", "gate_phase": gate.get("phase"), "model_called": False}
    desktop = critical.full_activity(root, include_native=False)
    native = native_activity(root)
    scoped = {"active": critical.worker_alive(load(root / ".codex/critical-worker-state.json", {}))}
    result = decide(gate, desktop, native, scoped, lease["busy"])
    return {**result, "gate_phase": gate.get("phase"), "desktop": desktop,
            "native": native, "critical": scoped, "model_called": False}

def settings(root, home=None):
    aid = load(root / ".codex/full-update-automation.json", {})["automation_id"]
    # ID is data, never a path supplied by a source document.
    if not aid or "/" in aid or "\\" in aid or aid in (".", ".."):
        raise ValueError("Invalid automation ID")
    path = (home or Path.home() / ".codex") / "automations" / aid / "automation.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    if data.get("status") != "ACTIVE":
        raise ValueError("Full automation paused; recovery must not override operator")
    prompt = data.get("prompt") or data.get("model_prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Full automation prompt unavailable")
    return data, prompt

def run_worker(root):
    state = load(root / ".codex/full-update-native-state.json", {})
    if os.environ.get("CM21_NATIVE_FULL_WORKER") != "1" or state.get("wrapper_pid") != os.getppid() or not critical.worker_alive(state):
        raise ValueError("Only the reserved native launcher can start a worker")
    config, prompt = settings(root)
    runtime = load(root / ".codex/runtime-paths.json", {})
    cache = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OpenAI/Codex/bin"
    candidates = sorted(cache.glob("*/codex.exe"), key=lambda p:p.stat().st_mtime, reverse=True) if cache.exists() else []
    executable = str(candidates[0]) if candidates else runtime["codex"]
    if not Path(executable).is_file():
        raise ValueError("Agent CLI unavailable")
    prefix = ("You are the reserved native recovery worker for the EXISTING full-update automation. "
              "CM21_NATIVE_FULL_WORKER=1 identifies this worker; do not defer to your own reservation. "
              "Read the active automation memory in the local Codex home using the ID from full-update-automation.json. "
              "Resume the persisted daily checkpoint and all seven sections under the existing runbook. "
              "Do not create a second automation or repeat a completed audit. ")
    return cli_worker.run(root, executable, prefix + prompt,
                          model=config.get("model", "gpt-6.1-sol"),
                          effort=config.get("reasoning_effort", "high"), timeout=6900)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--native-activity", action="store_true")
    parser.add_argument("--desktop-activity", action="store_true")
    parser.add_argument("--run-worker", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        if args.native_activity:
            result = native_activity(root)
        elif args.desktop_activity:
            result = critical.full_activity(root, include_native=False)
        elif args.run_worker:
            result = run_worker(root)
        else:
            result = status(root)
    except Exception as error:
        result = {"ready": False, "error_type": type(error).__name__, "model_called": False}
        print(json.dumps(result)); return 2
    print(json.dumps(result)); return 0

if __name__ == "__main__":
    raise SystemExit(main())
