#!/usr/bin/env python3
"""Bactopia UI: local web interface for running Bactopia.

Start with ./run.sh (or `python3 app.py`) and open http://127.0.0.1:8765
The server only listens on localhost.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from bui import databases, jobs, runs, samples
from bui.env import APP_DIR, HOME, load_config, save_config, system_info, update_settings

app = Flask(__name__, static_folder=str(APP_DIR / "static"), static_url_path="/static")
app.json.ensure_ascii = False


@app.errorhandler(ValueError)
@app.errorhandler(FileNotFoundError)
@app.errorhandler(PermissionError)
@app.errorhandler(RuntimeError)
def handle_user_error(exc):
    return jsonify({"error": str(exc)}), 400


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/system")
def api_system():
    return jsonify(system_info())


@app.post("/api/settings")
def api_settings():
    return jsonify(update_settings(request.get_json(force=True)))


# ---------------------------------------------------------------- files
@app.get("/api/browse")
def api_browse():
    path = request.args.get("path") or load_config().get("last_browse") or str(HOME)
    try:
        data = samples.browse(path)
    except FileNotFoundError:
        data = samples.browse(str(HOME))
    cfg = load_config()
    cfg["last_browse"] = data["path"]
    save_config(cfg)
    return jsonify(data)


@app.post("/api/samples/group")
def api_group():
    body = request.get_json(force=True)
    return jsonify(samples.group_files(body.get("files") or []))


# ---------------------------------------------------------------- databases
@app.get("/api/databases")
def api_databases():
    return jsonify(databases.list_databases())


@app.post("/api/databases/root")
def api_db_root():
    return jsonify(databases.set_db_root(request.get_json(force=True).get("path", "")))


@app.post("/api/databases/<db_id>/install")
def api_db_install(db_id):
    body = request.get_json(silent=True) or {}
    return jsonify(databases.install(db_id, retry=bool(body.get("retry"))))


@app.post("/api/databases/<db_id>/link")
def api_db_link(db_id):
    return jsonify(databases.link(db_id, request.get_json(force=True).get("path", "")))


@app.post("/api/databases/<db_id>/unlink")
def api_db_unlink(db_id):
    return jsonify(databases.unlink(db_id))


@app.post("/api/databases/<db_id>/delete")
def api_db_delete(db_id):
    return jsonify(databases.delete(db_id, request.get_json(force=True).get("confirm", "")))


# ---------------------------------------------------------------- tools and runs
@app.get("/api/tools")
def api_tools():
    return jsonify(runs.list_tools())


@app.post("/api/runs/preview")
def api_preview():
    plan = runs.build(request.get_json(force=True))
    return jsonify({"errors": plan["errors"],
                    "steps": [{"name": s["name"], "cmd": " ".join(map(_q, s["cmd"]))} for s in plan["steps"]]})


def _q(arg: str) -> str:
    import shlex
    return shlex.quote(arg)


@app.post("/api/runs")
def api_run_start():
    return jsonify(runs.start(request.get_json(force=True)))


@app.get("/api/jobs")
def api_jobs():
    return jsonify(jobs.list_jobs(request.args.get("kind")))


@app.get("/api/jobs/<job_id>")
def api_job(job_id):
    job = jobs.get_job(job_id)
    if not job:
        abort(404)
    if job["kind"] == "run":
        job["progress"] = runs.progress(job_id)
        job["reports"] = _report_files(job)
    return jsonify(job)


@app.post("/api/jobs/<job_id>/rename")
def api_job_rename(job_id):
    job = jobs.rename_job(job_id, request.get_json(force=True).get("title", ""))
    if not job:
        abort(404)
    return jsonify(job)


@app.get("/api/jobs/<job_id>/log")
def api_job_log(job_id):
    return jsonify(jobs.read_log(job_id, int(request.args.get("offset", 0))))


@app.post("/api/jobs/<job_id>/stop")
def api_job_stop(job_id):
    return jsonify(jobs.stop_job(job_id))


@app.get("/api/qualibact")
def api_qualibact():
    from bui import qualibact
    return jsonify(qualibact.meta())


@app.post("/api/qualibact/update")
def api_qualibact_update():
    from bui import qualibact
    return jsonify(qualibact.update())


# ---------------------------------------------------------------- setup
@app.get("/api/setup")
def api_setup():
    from bui import setup
    return jsonify(setup.status())


@app.post("/api/setup/install")
def api_setup_install():
    from bui import setup
    return jsonify(setup.install())


# ---------------------------------------------------------------- reports
def _report_files(job: dict) -> dict:
    project = Path(job["meta"].get("project_dir", ""))
    out = {}
    for ext in ("html", "pdf"):
        f = project / "report" / f"bactopia_report.{ext}"
        out[ext] = f.stat().st_mtime if f.is_file() else None
    try:
        out["qc"] = json.loads((project / "report" / "qualibact_qc.json").read_text())
    except (OSError, ValueError):
        out["qc"] = None
    return out


def _run_job(job_id: str) -> dict:
    job = jobs.get_job(job_id)
    if not job or job["kind"] != "run":
        abort(404)
    return job


@app.post("/api/runs/<job_id>/report")
def api_report_build(job_id):
    from bui import report
    job = _run_job(job_id)
    result = report.build_report(Path(job["meta"]["project_dir"]))
    return jsonify(result)


@app.get("/api/runs/<job_id>/report.<ext>")
def api_report_get(job_id, ext):
    if ext not in ("html", "pdf"):
        abort(404)
    job = _run_job(job_id)
    f = Path(job["meta"]["project_dir"]) / "report" / f"bactopia_report.{ext}"
    if not f.is_file():
        abort(404)
    return send_file(f, as_attachment=request.args.get("download") == "1",
                     download_name=f"{Path(job['meta']['project_dir']).name}_bactopia_report.{ext}")


@app.post("/api/open-folder")
def api_open_folder():
    path = Path(request.get_json(force=True).get("path", ""))
    if not path.is_dir():
        raise ValueError("Folder not found")
    subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return jsonify({"ok": True})


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Bactopia UI")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    print(f"Bactopia UI: http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=False, threaded=True)
