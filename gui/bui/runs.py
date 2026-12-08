"""Bactopia Tools catalog and construction of analysis runs."""
from __future__ import annotations

import json
import re
import shlex
import sys
from functools import lru_cache
from pathlib import Path

from . import databases, jobs, samples as smp
from .env import APP_DIR, bactopia_share, load_config, system_info

# Bactopia Tool -> database id (bui.databases) it cannot run without.
TOOL_DB = {
    "checkm2": ["checkm2"],
    "gtdb": ["gtdb"],
    "kraken2": ["kraken2"],
    "bracken": ["kraken2"],
    "eggnog": ["eggnog"],
    "sylph": ["sylph"],
    "bakta": ["bakta-full", "bakta-light"],  # any one of these
}
# Tools that need an input the UI does not collect; the user supplies it as extra parameters.
TOOL_NEEDS = {
    "blastn": "--blastn_query", "blastp": "--blastp_query", "blastx": "--blastx_query",
    "tblastn": "--tblastn_query", "tblastx": "--tblastx_query",
    "gamma": "--gamma_db", "snippy": "--reference", "ismapper": "--reference and --insertions",
    "ariba": "--ariba_db", "midas": "--midas_db", "traitar": "--traitar_db",
    "fastani": "--reference", "mashdist": "--mash_sketch", "scrubber": "a host database",
}
CATEGORIES = [
    ("Quality and completeness", ["quast", "busco", "checkm", "checkm2"]),
    ("Species and taxonomy", ["gtdb", "kraken2", "bracken", "sylph", "fastani", "mashdist", "midas"]),
    ("Resistance and virulence", ["amrfinderplus", "abricate", "abritamr", "rgi", "ariba", "tbprofiler", "mykrobe"]),
    ("Plasmids and mobile elements", ["mobsuite", "plasmidfinder", "phispy", "defensefinder", "ismapper", "mcroni"]),
    ("Annotation", ["bakta", "prokka", "eggnog", "traitar"]),
    ("Comparative analysis", ["pangenome", "mashtree", "snippy"]),
    ("Species-specific typing", [
        "merlin", "mlst", "staphtyper", "staphscan", "agrvate", "spatyper", "sccmec", "kleborate", "ectyper",
        "clermontyping", "stecfinder", "stxtyper", "shigatyper", "shigeifinder", "shigapass", "sistr", "seqsero2",
        "genotyphi", "lissero", "legsta", "emmtyper", "pbptyper", "seroba", "pneumocat", "meningotype", "ngmaster",
        "hicap", "hpsuissero", "ssuissero", "pasty", "btyper3", "gigatyper",
    ]),
]
MULTI_SAMPLE = {"pangenome", "mashtree", "snippy"}
TOOL_NAME_RE = re.compile(r"^[a-z0-9_]+$")
PROFILES = ("docker", "singularity", "apptainer", "conda")


@lru_cache(maxsize=1)
def _catalog() -> dict:
    share = bactopia_share()
    if not share or not (share / "catalog.json").exists():
        return {}
    return json.loads((share / "catalog.json").read_text()).get("workflows", {})


def list_tools() -> list[dict]:
    cat = _catalog()
    tools = {k: v for k, v in cat.items() if v.get("type") == "tool"}
    placed, out = set(), []
    order = CATEGORIES + [("Other", [])]
    for cat_name, names in order:
        if cat_name == "Other":
            names = sorted(set(tools) - placed)
        items = []
        for n in names:
            if n not in tools:
                continue
            placed.add(n)
            dbs = TOOL_DB.get(n, [])
            ready = [d for d in dbs if databases.usable_path(d)]
            items.append({
                "name": n,
                "description": tools[n].get("description", ""),
                "requires_db": dbs,
                "db_ready": (not dbs) or bool(ready),
                "needs": TOOL_NEEDS.get(n),
                "multi_sample": n in MULTI_SAMPLE,
            })
        if items:
            out.append({"category": cat_name, "tools": items})
    return out


def _db_args(tool: str) -> list[str]:
    for db_id in TOOL_DB.get(tool, []):
        path = databases.usable_path(db_id)
        if path:
            return [f"--{databases.BY_ID[db_id]['param']}", path]
    if tool in TOOL_DB:
        raise ValueError(f"The database required by '{tool}' is not installed")
    return []


def slug(title: str) -> str:
    """Folder name for a run title (Turkish letters transliterated)."""
    table = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    out = re.sub(r"[^A-Za-z0-9._-]+", "_", title.translate(table)).strip("_.")
    return out[:80]


def _clean_settings(s: dict) -> dict:
    machine = system_info()["settings"]
    title = str(s.get("title") or "").strip()
    if not title:
        raise ValueError("Give the analysis a name")
    if not slug(title):
        raise ValueError("The analysis name needs at least one letter or digit")
    project = Path(load_config()["results_root"]).expanduser() / slug(title)
    annot = s.get("annotation") or "prokka"
    if annot not in ("prokka", "bakta-light", "bakta-full"):
        raise ValueError("Invalid annotation choice")
    return {
        "cpus": machine["cpus"], "mem_gb": machine["mem_gb"], "profile": machine["profile"],
        "project_dir": str(project),
        "species": str(s.get("species") or "").strip(),
        "genome_size": int(s.get("genome_size") or 0),
        "annotation": annot,
        "ask_merlin": bool(s.get("ask_merlin")),
        "extra": str(s.get("extra") or "").strip(),
        "title": title,
    }


def build(payload: dict) -> dict:
    """Validate a run request and return its steps without starting anything."""
    st = _clean_settings(payload.get("settings") or {})
    sample_rows = payload.get("samples") or []
    accessions = [a.strip() for a in (payload.get("accessions") or []) if a.strip()]
    tools = [{"name": t} if isinstance(t, str) else t for t in (payload.get("tools") or [])]
    errors = smp.validate_samples(sample_rows)
    if not sample_rows and not accessions:
        errors.append("Add at least one sample file or accession")
    for a in accessions:
        if not re.match(r"^[A-Za-z0-9_.]+$", a):
            errors.append(f"Invalid accession: {a}")
    project = Path(st["project_dir"])
    if project.exists() and any(project.iterdir()):
        errors.append(f"An analysis named '{st['title']}' already exists; choose another name")
    outdir = project / "bactopia"
    common = ["-profile", st["profile"], "--max_cpus", str(st["cpus"]), "--max_memory", f"{st['mem_gb']}.GB",
              "-ansi-log", "false"]
    main_opts: list[str] = []
    if st["species"]:
        main_opts += ["--species", st["species"]]
    if st["genome_size"]:
        main_opts += ["--genome_size", str(st["genome_size"])]
    if st["ask_merlin"]:
        main_opts += ["--ask_merlin"]
    if st["annotation"] != "prokka":
        path = databases.usable_path(st["annotation"])
        if not path:
            errors.append("The selected Bakta database is not installed (install it under Settings > Databases)")
        else:
            main_opts += ["--use_bakta", "--bakta_db", path]
    try:
        extra = shlex.split(st["extra"]) if st["extra"] else []
    except ValueError:
        extra, _ = [], errors.append("Extra parameters could not be parsed (check the quotes)")

    steps = []
    if sample_rows:
        steps.append({"name": f"Main analysis ({len(sample_rows)} samples)", "cwd": str(project),
                      "cmd": ["bactopia", "--samples", str(project / "samples.txt"), "--outdir", str(outdir)]
                      + main_opts + common + extra})
    if accessions:
        # The accessions always go through "bactopia search": it looks each one up at ENA and writes
        # the runtype (illumina / ont) next to it. A bare `--accession` is assembled as short reads
        # even when the record is Nanopore.
        lookup = str(project / "lookup-accessions.txt")
        n = len(accessions)
        label = "1 accession" if n == 1 else f"{n} accessions"
        steps.append({"name": "Look up accessions at ENA", "cwd": str(project),
                      "cmd": ["bactopia-search", "--query", str(project / "accessions.txt"),
                              "--outdir", str(project), "--prefix", "lookup", "--force"]})
        steps.append({"name": "Set species and genome size", "cwd": str(project),
                      "cmd": ["python3", str(Path(__file__).with_name("accfix.py")), lookup,
                              "--species", st["species"] or "", "--genome-size", str(st["genome_size"] or "")]})
        steps.append({"name": f"Main analysis ({label})", "cwd": str(project),
                      "cmd": ["bactopia", "--accessions", lookup, "--outdir", str(outdir)]
                      + main_opts + common + extra})
    n_samples = len(sample_rows) + len(accessions)
    for t in tools:
        name = t.get("name", "")
        if not TOOL_NAME_RE.match(name) or name not in _catalog():
            errors.append(f"Unknown tool: {name}")
            continue
        try:
            db_args = _db_args(name)
            t_extra = shlex.split(t.get("extra") or "")
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if name in TOOL_NEEDS and not t_extra:
            errors.append(f"'{name}' needs an extra parameter: {TOOL_NEEDS[name]}")
        if name in MULTI_SAMPLE and n_samples < 3:
            errors.append(f"'{name}' is a comparative analysis; it needs at least 3 samples")
        steps.append({"name": f"Extra tool: {name}", "cwd": str(project), "optional": True,
                      "cmd": ["bactopia", "--wf", name, "--bactopia", str(outdir)] + db_args + common + t_extra})
    steps.append({"name": "Report (HTML + PDF)", "cwd": str(APP_DIR), "optional": True,
                  "cmd": [sys.executable, "-m", "bui.report", str(project)]})
    return {"settings": st, "steps": steps, "errors": errors, "samples": sample_rows, "accessions": accessions,
            "tools": [t.get("name") for t in tools], "project_dir": str(project), "outdir": str(outdir)}


def start(payload: dict) -> dict:
    from . import setup
    missing = [i["name"] for i in setup.status()["items"] if not i["ok"] and not i.get("manual")]
    if missing:
        raise ValueError("Setup is not finished (missing: " + ", ".join(missing) + "). Install it from the start page.")
    plan = build(payload)
    if plan["errors"]:
        raise ValueError("\n".join(plan["errors"]))
    if jobs.running_jobs("run"):
        raise ValueError("An analysis is already running; wait for it to finish or stop it")
    project = Path(plan["project_dir"])
    project.mkdir(parents=True, exist_ok=True)
    st = plan["settings"]
    if plan["samples"]:
        smp.write_fofn(plan["samples"], project / "samples.txt", st["species"], st["genome_size"])
    if plan["accessions"]:
        (project / "accessions.txt").write_text("\n".join(plan["accessions"]) + "\n")
    meta = {"project_dir": str(project), "outdir": plan["outdir"], "settings": st,
            "samples": plan["samples"], "accessions": plan["accessions"], "tools": plan["tools"]}
    job = jobs.create_job("run", st["title"], plan["steps"], meta)
    (project / "bactopia_ui_run.json").write_text(json.dumps(
        {"job_id": job["id"], "steps": job["steps"], **meta}, indent=2, ensure_ascii=False))
    return job


PROC_RE = re.compile(r"(?:\[PROCESS [^\]]+\]|Submitted process >) (\S+)")


def progress(job_id: str) -> dict:
    """Count Nextflow task submissions in the log of the step that is running."""
    data = jobs.read_log(job_id, 0, 2_000_000)["text"]
    last = data.rsplit(jobs.STEP_MARK, 1)[-1]
    procs = PROC_RE.findall(last)
    names = [p.split(":")[-1] for p in procs]
    return {"submitted": len(procs), "latest": names[-1] if names else None,
            "errors": len(re.findall(r"^ERROR ~|Error executing process", last, re.M))}
