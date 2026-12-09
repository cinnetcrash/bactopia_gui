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


# ---------------------------------------------------------------- request checks
# The server has no login: it trusts whoever can reach it. A web page open in the same browser can
# also reach 127.0.0.1, so every request is checked to come from the interface itself.
LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}
ALLOW_REMOTE = False        # set by --allow-remote


def _host_only(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):                       # [::1]:8765
        return value.split("]")[0] + "]"
    return value.rsplit(":", 1)[0] if ":" in value else value


@app.before_request
def guard():
    host = request.host.lower()
    # a foreign name that resolves to 127.0.0.1 (DNS rebinding) does not pass
    if not ALLOW_REMOTE and _host_only(host) not in LOOPBACK:
        return jsonify({"error": "Request refused: unexpected Host header"}), 403
    site = request.headers.get("Sec-Fetch-Site")
    if request.path.startswith("/api/") and site not in (None, "same-origin", "none"):
        return jsonify({"error": "Request refused: it does not come from this interface"}), 403
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("Origin")
        if origin is not None and origin.lower().split("://", 1)[-1] != host:
            return jsonify({"error": "Request refused: it does not come from this interface"}), 403
        # a cross-site form or fetch cannot send this content type without a preflight
        if request.mimetype != "application/json":
            return jsonify({"error": "Request refused: Content-Type must be application/json"}), 415
    return None


@app.after_request
def headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if not request.path.endswith("/report.html"):
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if request.path.endswith("/report.html"):
        # the report holds text from tool output: it is shown in a sandbox with its own origin,
        # so nothing in it can call this server's API
        resp.headers["Content-Security-Policy"] = ("sandbox allow-scripts allow-popups allow-downloads; "
                                                   "default-src 'none'; style-src 'unsafe-inline'; "
                                                   "script-src 'unsafe-inline'; img-src data:; font-src data:")
    elif resp.mimetype == "text/html":
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                   "img-src 'self' data:; object-src 'none'; base-uri 'none'; "
                                                   "frame-ancestors 'self'; form-action 'self'")
    return resp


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
    from bui import bactry
    out["bactry"] = _bactry_summary(bactry.status(project))
    return out


def _bactry_summary(manifest: dict | None) -> dict | None:
    if not manifest:
        return None
    return {"dir": manifest["dir"], "genomes": manifest["genomes"], "created": manifest["created"],
            "skipped": manifest["skipped"], "url": load_config().get("bactry_url") or ""}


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


@app.post("/api/runs/<job_id>/bactry")
def api_bactry_build(job_id):
    """Collect FASTA + GFF3 per genome and a sample table for Bactry (beta)."""
    from bui import bactry
    job = _run_job(job_id)
    if job["status"] == "running":
        raise ValueError("The analysis is still running")
    return jsonify(_bactry_summary(bactry.build_bundle(Path(job["meta"]["project_dir"]))))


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
    ap.add_argument("--allow-remote", action="store_true",
                    help="accept requests from other computers (no login: use only on a trusted network)")
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1") and not args.allow_remote:
        ap.error("--host other than 127.0.0.1 makes the interface reachable from other computers, and it has "
                 "no login. Add --allow-remote if that is what you want.")
    if args.allow_remote:
        ALLOW_REMOTE = True
        print("WARNING: remote access is on. Anyone who can reach this port can run analyses, browse "
              "folders and delete databases as this user.")
    print(f"Bactopia UI: http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=False, threaded=True)
