"""Detached background jobs (database installs and analysis runs).

Each job lives in data/jobs/<id>/ with:
  job.json      metadata and steps
  script.sh     generated shell script that runs the steps in order
  job.log       combined stdout/stderr
  current_step  index of the step being executed
  exit_code     written when the script finishes
The script is started in its own session, so it keeps running if the UI server stops.
"""
from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import time
import uuid
from pathlib import Path

from .env import JOBS_DIR, tool_env

STEP_MARK = "### STEP"


def _job_dir(job_id: str) -> Path:
    if not job_id.replace("-", "").replace("_", "").isalnum():
        raise ValueError("invalid job id")
    return JOBS_DIR / job_id


def create_job(kind: str, title: str, steps: list[dict], meta: dict | None = None) -> dict:
    """steps: [{"name": str, "cmd": [str, ...], "cwd": str, "optional": bool}]"""
    job_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    d = _job_dir(job_id)
    d.mkdir(parents=True, exist_ok=False)
    lines = ["#!/usr/bin/env bash", f"cd {shlex.quote(str(d))}", "FAILED_OPTIONAL=0"]
    for i, st in enumerate(steps, 1):
        cmd = st["cmd"] if isinstance(st["cmd"], str) else shlex.join(st["cmd"])
        cwd = shlex.quote(st.get("cwd") or str(d))
        lines += [
            f"echo {i} > {shlex.quote(str(d / 'current_step'))}",
            f"echo; echo {shlex.quote(f'{STEP_MARK} {i}/{len(steps)}: ' + st['name'])}",
            f"echo {shlex.quote('$ ' + cmd)}",
            f"( cd {cwd} && {cmd} )",
            "rc=$?",
        ]
        if st.get("optional"):
            lines += [
                'if [ $rc -ne 0 ]; then echo "WARNING: this step failed (exit code $rc); continuing."; '
                f"FAILED_OPTIONAL=$((FAILED_OPTIONAL+1)); echo {i} >> {shlex.quote(str(d / 'failed_steps'))}; fi",
            ]
        else:
            lines += [
                f'if [ $rc -ne 0 ]; then echo "ERROR: step failed (exit code $rc)."; '
                f"echo $rc > {shlex.quote(str(d / 'exit_code'))}; exit $rc; fi",
            ]
    lines += [f"echo 0 > {shlex.quote(str(d / 'exit_code'))}", "echo; echo '### FINISHED'"]
    script = d / "script.sh"
    script.write_text("\n".join(lines) + "\n")
    script.chmod(0o755)

    job = {
        "id": job_id,
        "kind": kind,
        "title": title,
        "steps": [{"name": s["name"], "cmd": s["cmd"] if isinstance(s["cmd"], str) else shlex.join(s["cmd"]),
                   "optional": bool(s.get("optional"))} for s in steps],
        "meta": meta or {},
        "created": time.time(),
        "pid": None,
    }
    log = open(d / "job.log", "ab")
    proc = subprocess.Popen(["bash", str(script)], stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, start_new_session=True, env=tool_env(), cwd=str(d))
    log.close()
    job["pid"] = proc.pid
    (d / "job.json").write_text(json.dumps(job, indent=2, ensure_ascii=False))
    return get_job(job_id)


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A finished child that has not been reaped yet still answers kill(0).
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def get_job(job_id: str) -> dict | None:
    d = _job_dir(job_id)
    f = d / "job.json"
    if not f.exists():
        return None
    job = json.loads(f.read_text())
    exit_file = d / "exit_code"
    if (d / "stopped").exists():
        job["status"] = "stopped"
    elif exit_file.exists():
        job["status"] = "done" if exit_file.read_text().strip() == "0" else "failed"
    elif _alive(job.get("pid")):
        job["status"] = "running"
    else:
        job["status"] = "interrupted"
    try:
        job["current_step"] = int((d / "current_step").read_text().strip())
    except (OSError, ValueError):
        job["current_step"] = 0
    try:
        job["failed_steps"] = [int(x) for x in (d / "failed_steps").read_text().split()]
    except (OSError, ValueError):
        job["failed_steps"] = []
    log = d / "job.log"
    job["log_size"] = log.stat().st_size if log.exists() else 0
    job["finished"] = exit_file.stat().st_mtime if exit_file.exists() else None
    job["dir"] = str(d)
    return job


def list_jobs(kind: str | None = None) -> list[dict]:
    out = []
    if not JOBS_DIR.exists():
        return out
    for d in sorted(JOBS_DIR.iterdir(), reverse=True):
        if not (d / "job.json").exists():
            continue
        job = get_job(d.name)
        if job and (kind is None or job["kind"] == kind):
            out.append(job)
    return out


def read_log(job_id: str, offset: int = 0, limit: int = 200_000) -> dict:
    log = _job_dir(job_id) / "job.log"
    if not log.exists():
        return {"text": "", "offset": 0}
    size = log.stat().st_size
    if offset > size:
        offset = 0
    if size - offset > limit:
        offset = size - limit
    with open(log, "rb") as fh:
        fh.seek(offset)
        data = fh.read()
    return {"text": data.decode("utf-8", errors="replace"), "offset": offset + len(data)}


def stop_job(job_id: str) -> dict | None:
    job = get_job(job_id)
    if not job or job["status"] != "running":
        return job
    d = _job_dir(job_id)
    (d / "stopped").write_text(str(time.time()))
    try:
        os.killpg(job["pid"], signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    with open(d / "job.log", "a") as fh:
        fh.write("\n### STOPPED BY USER\n")
    return get_job(job_id)


def running_jobs(kind: str | None = None) -> list[dict]:
    return [j for j in list_jobs(kind) if j["status"] == "running"]


def rename_job(job_id: str, title: str) -> dict | None:
    """Change the display name only; the results folder keeps its original name."""
    title = title.strip()
    if not title:
        raise ValueError("The name cannot be empty")
    f = _job_dir(job_id) / "job.json"
    if not f.exists():
        return None
    job = json.loads(f.read_text())
    job["title"] = title[:120]
    f.write_text(json.dumps(job, indent=2, ensure_ascii=False))
    return get_job(job_id)
