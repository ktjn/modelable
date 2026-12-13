from __future__ import annotations

import json
import platform
import shutil
import subprocess
from pathlib import Path


def run_cmd(cmd: list[str]) -> dict[str, object]:
    exe = shutil.which(cmd[0])
    if not exe:
        return {"found": False, "command": cmd}
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        return {
            "found": True,
            "executable": exe,
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }
    except Exception as exc:
        return {"found": True, "executable": exe, "error": str(exc)}


def main() -> None:
    out_path = Path(
        r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval\results\00_env.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    info = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "repo_commit": run_cmd(["git", "-C", r"C:\git\modelable", "rev-parse", "HEAD"]),
        "tools": {
            "python": run_cmd(["python", "--version"]),
            "uv": run_cmd(["uv", "--version"]),
            "modelable": run_cmd(["uv", "run", "--project", r"C:\git\modelable\cli", "modelable", "--version"]),
            "node": run_cmd(["node", "--version"]),
            "tsc": run_cmd(["tsc", "--version"]),
            "javac": run_cmd(["javac", "-version"]),
            "java": run_cmd(["java", "-version"]),
            "dotnet": run_cmd(["dotnet", "--version"]),
            "rustc": run_cmd(["rustc", "--version"]),
            "cargo": run_cmd(["cargo", "--version"]),
            "go": run_cmd(["go", "version"]),
            "protoc": run_cmd(["protoc", "--version"]),
        },
    }
    out_path.write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
