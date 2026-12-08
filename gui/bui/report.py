"""Build the HTML and PDF report of a finished Bactopia project.

Every number in the report is read from a file written by Bactopia or one of its
tools; nothing is estimated here. The report states findings only and adds no
biological interpretation.

Usage: python -m bui.report /path/to/project
"""
from __future__ import annotations

import csv
import html
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import figures, qualibact
from .env import APP_DIR, DATA_DIR, bactopia_share, tool_env, versions

MAX_ROWS = 300
MAX_CELL = 300     # a column with longer cells (sequences in the RGI table) is left out of the report
MAX_COLS = 12      # widest table that still reads on a page
WIDE_ROWS = 4      # up to this many rows a wide table is printed one line per column (template macro)
DOI_CACHE = DATA_DIR / "doi_cache.json"

# column in bactopia-summary output -> label shown in the report
SUMMARY_COLS = [
    ("sample", "Sample"),
    ("rank", "Quality rank"),
    ("reason", "Rank reason"),
    ("genome_size", "Expected genome size (bp)"),
    ("species", "Species (input)"),
    ("runtype", "Read type"),
    ("qc_original_total_bp", "Raw total bases"),
    ("qc_original_read_total", "Raw reads"),
    ("qc_final_read_total", "Reads after QC"),
    ("qc_final_coverage", "Coverage after QC (x)"),
    ("qc_final_read_mean", "Mean read length"),
    ("qc_final_qual_mean", "Mean quality (Q)"),
    ("assembler_total_contig", "Contigs"),
    ("assembler_total_contig_length", "Assembly length (bp)"),
    ("assembler_n50_contig_length", "N50 (bp)"),
    ("assembler_max_contig_length", "Longest contig (bp)"),
    ("annotator_total_CDS", "CDS"),
    ("annotator_total_rRNA", "rRNA"),
    ("annotator_total_tRNA", "tRNA"),
    # Bakta names the same counts differently and adds a few
    ("annotator_total_CDSs", "CDS"),
    ("annotator_total_rRNAs", "rRNA"),
    ("annotator_total_tRNAs", "tRNA"),
    ("annotator_total_tmRNAs", "tmRNA"),
    ("annotator_total_ncRNAs", "ncRNA"),
    ("annotator_total_hypotheticals", "Hypothetical CDS"),
    ("annotator_total_pseudogenes", "Pseudogenes"),
    ("annotator_total_CRISPR arrays", "CRISPR arrays"),
]

# the same columns, split into narrow tables for reading
SUMMARY_GROUPS = [
    ("Reads", ["sample", "runtype", "qc_original_read_total", "qc_original_total_bp", "qc_final_read_total",
               "qc_final_coverage", "qc_final_read_mean", "qc_final_qual_mean"]),
    ("Assembly", ["sample", "genome_size", "assembler_total_contig", "assembler_total_contig_length",
                  "assembler_n50_contig_length", "assembler_max_contig_length"]),
    ("Annotation", ["sample", "species", "annotator_total_CDS", "annotator_total_rRNA", "annotator_total_tRNA",
                    "annotator_total_CDSs", "annotator_total_rRNAs", "annotator_total_tRNAs", "annotator_total_tmRNAs",
                    "annotator_total_ncRNAs", "annotator_total_hypotheticals", "annotator_total_pseudogenes",
                    "annotator_total_CRISPR arrays"]),
]

# bactopia-summary default rank cutoffs (printed in its bactopia-summary.txt): bronze, silver, gold
GAUGES = [
    ("qc_final_coverage", "Coverage", "x", (20, 50, 100), False),
    ("qc_final_qual_mean", "Mean quality", "Q", (12, 20, 30), False),
    ("qc_final_read_mean", "Read length", "bp", (49, 75, 95), False),
    ("assembler_total_contig", "Contigs", "", (500, 200, 100), True),
]


def _num(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def build_cards(sum_rows: list[dict], sketch: dict, mlst: dict, amr: dict) -> list[dict]:
    """One overview card per sample; every value is copied from the tables shown below it."""
    sk = {r["Sample"]: r for r in sketch["rows"]}
    ml = {}
    for r in mlst["rows"]:
        ml.setdefault(r["Sample"], r)
    cards = []
    for r in sum_rows:
        n = r.get("sample", "")
        gauges = []
        no_gsize = not _num(r.get("genome_size"))
        for col, label, unit, cuts, lower_better in GAUGES:
            v = _num(r.get(col))
            if v is None or (no_gsize and col == "qc_final_coverage"):
                continue
            top = max(cuts) * 1.5
            scale = max(top, v * 1.05)
            if lower_better:
                level = "gold" if v < cuts[2] else "silver" if v < cuts[1] else "bronze" if v < cuts[0] else "exclude"
            else:
                level = "gold" if v >= cuts[2] else "silver" if v >= cuts[1] else "bronze" if v >= cuts[0] else "exclude"
            gauges.append({"label": label, "unit": unit, "value": fmt(f"{v:.2f}" if v % 1 else str(int(v))),
                           "pct": round(100 * v / scale, 1), "level": level, "lower_better": lower_better,
                           "ticks": [{"pct": round(100 * c / scale, 1), "v": c} for c in cuts]})
        amr_n = sum(1 for a in amr["rows"] if a.get("Sample") == n)
        m, k = ml.get(n), sk.get(n)
        cards.append({
            "sample": n, "rank": (r.get("rank") or "").lower(),
            "reason": [x.strip() for x in (r.get("reason") or "").split(";") if x.strip()],
            "gauges": gauges,
            "species": (k or {}).get("Mash RefSeq88 closest match", ""),
            "species_id": (k or {}).get("Mash identity", ""),
            "lineage": (k or {}).get("Sourmash GTDB rs207 lineage", ""),
            "mlst": ("" if not m else "no scheme assigned" if m["Scheme"] in ("-", "") else
                     f"{m['Scheme']}, ST {m['ST']}"),
            "no_gsize": no_gsize,
            "amr": amr_n if n in amr["searched"] else None,
            "assembly": fmt(r.get("assembler_total_contig_length", "")),
            "n50": fmt(r.get("assembler_n50_contig_length", "")),
            "cds": fmt(r.get("annotator_total_CDS") or r.get("annotator_total_CDSs") or ""),
        })
    return cards


# ---------------------------------------------------------------- helpers
def read_table(path: Path, delimiter: str | None = None) -> tuple[list[str], list[dict]]:
    """Read a delimited text table; returns (header, rows)."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return [], []
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [], []
    if delimiter is None:
        delimiter = "\t" if "\t" in lines[0] else ("," if lines[0].count(",") >= 1 else "\t")
    reader = csv.reader(lines, delimiter=delimiter)
    header = [h.strip() for h in next(reader)]
    rows = []
    for rec in reader:
        rows.append({h: (rec[i].strip() if i < len(rec) else "") for i, h in enumerate(header)})
    return header, rows


def fmt(v) -> str:
    """Format numbers for reading; leave everything else untouched."""
    if v is None:
        return ""
    s = str(v).strip()
    if re.fullmatch(r"-?\d{5,}", s):
        return f"{int(s):,}".replace(",", " ")
    if re.fullmatch(r"-?\d+\.\d{3,}", s):
        return f"{float(s):.2f}"
    return s


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


# ---------------------------------------------------------------- collectors
def run_bactopia_summary(outdir: Path, dest: Path) -> dict:
    """Run Bactopia's own summary command; it parses the per-sample result files."""
    dest.mkdir(parents=True, exist_ok=True)
    cmd = ["bactopia-summary", "--bactopia-path", str(outdir), "--outdir", str(dest), "--force"]
    info = {"cmd": " ".join(cmd), "ok": False, "log": ""}
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=tool_env())
        info["ok"] = res.returncode == 0
        info["log"] = re.sub(r"\x1b\[[0-9;]*m", "", (res.stdout + res.stderr))[-4000:]
        if not info["ok"]:
            # bactopia-summary stops when a tool wrote a versions.yml that is not valid YAML.
            # Retry on a view of the output (symbolic links) that leaves those tool folders out.
            view, skipped = _summary_view(outdir, dest / "_view")
            if skipped:
                cmd2 = ["bactopia-summary", "--bactopia-path", str(view), "--outdir", str(dest), "--force"]
                res = subprocess.run(cmd2, capture_output=True, text=True, timeout=1800, env=tool_env())
                info.update({"ok": res.returncode == 0, "cmd": " ".join(cmd2), "skipped": skipped,
                             "log": re.sub(r"\x1b\[[0-9;]*m", "", (res.stdout + res.stderr))[-4000:]})
    except (OSError, subprocess.SubprocessError) as exc:
        info["log"] = str(exc)
    return info


def _summary_view(outdir: Path, view: Path) -> tuple[Path, list[str]]:
    """Mirror the sample folders with links, without tool folders whose versions.yml cannot be parsed."""
    skipped = []
    if view.exists():
        shutil.rmtree(view)
    for d in sample_dirs(outdir):
        (view / d.name / "tools").mkdir(parents=True)
        (view / d.name / "main").symlink_to((d / "main").resolve(), target_is_directory=True)
        for t in sorted((d / "tools").iterdir()) if (d / "tools").is_dir() else []:
            bad = False
            for f in t.rglob("versions.yml"):
                try:
                    yaml.safe_load(f.read_text(errors="replace"))
                except (OSError, yaml.YAMLError):
                    bad = True
            if bad:
                skipped.append(f"{d.name}/tools/{t.name}")
            else:
                (view / d.name / "tools" / t.name).symlink_to(t.resolve(), target_is_directory=True)
    return view, skipped


def sample_dirs(outdir: Path) -> list[Path]:
    if not outdir.is_dir():
        return []
    return sorted(d for d in outdir.iterdir()
                  if d.is_dir() and d.name != "bactopia-runs" and (d / "main").is_dir())


def collect_amr(outdir: Path, names: list[str]) -> dict:
    header, rows, searched, missing = [], [], [], []
    for n in names:
        f = outdir / n / "tools" / "amrfinderplus" / f"{n}.tsv"
        if not f.is_file():
            missing.append(n)
            continue
        searched.append(n)
        h, r = read_table(f, "\t")
        header = header or h
        for row in r:
            rows.append({"Sample": n, **row})
    full = (["Sample"] + header) if header else []
    # The report prints the columns a reader checks first; the rest stay in the tool's own file.
    want = ["Sample", "Contig id", "Start", "Stop", "Element symbol", "Element name", "Scope", "Type", "Class",
            "Subclass", "Method", "% Coverage of reference", "% Identity to reference"]
    shown = [h for h in want if h in full] or full
    return {"header": shown, "all_header": full, "hidden": [h for h in full if h not in shown],
            "rows": rows, "searched": searched, "missing": missing}


def collect_mlst(outdir: Path, names: list[str]) -> dict:
    rows, missing = [], []
    for n in names:
        f = outdir / n / "tools" / "mlst" / f"{n}.tsv"
        if not f.is_file():
            missing.append(n)
            continue
        lines = [l.split("\t") for l in f.read_text(errors="replace").splitlines() if l.strip()]
        has_header = bool(lines) and lines[0][0].upper() in ("FILE", "SAMPLE")
        head = [c.upper() for c in lines[0]] if has_header else []
        for parts in lines[1:] if has_header else lines:
            parts = parts + [""] * (6 - len(parts))
            if has_header and "STATUS" in head:
                # mlst >= 2.24 layout: FILE SCHEME ST STATUS SCORE ALLELES
                rec = dict(zip(head, parts))
                rows.append({"Sample": n, "Scheme": rec.get("SCHEME", ""), "ST": rec.get("ST", ""),
                             "Status": rec.get("STATUS", ""), "Score": rec.get("SCORE", ""),
                             "Alleles": rec.get("ALLELES", "")})
            else:
                rows.append({"Sample": n, "Scheme": parts[1], "ST": parts[2], "Status": "", "Score": "",
                             "Alleles": " ".join(x for x in parts[3:] if x)})
    return {"header": ["Sample", "Scheme", "ST", "Status", "Score", "Alleles"], "rows": rows, "missing": missing}


def collect_sketch(outdir: Path, names: list[str]) -> dict:
    """Closest minmer matches, read from each sample's main/sketcher files.

    Mash: the row with the highest identity in <sample>-mash-refseq88-k21.txt.
    Sourmash: the lineage row(s) in <sample>-sourmash-gtdb-rs207-k31.txt.
    """
    header = ["Sample", "Mash RefSeq88 closest match", "Mash accession", "Mash identity",
              "Shared hashes", "Sourmash GTDB rs207 lineage", "Sourmash status"]
    rows, missing = [], []
    for n in names:
        d = outdir / n / "main" / "sketcher"
        row = {h: "" for h in header}
        row["Sample"] = n
        got = False
        mash = d / f"{n}-mash-refseq88-k21.txt"
        if mash.is_file():
            _, mrows = read_table(mash, "\t")
            best, best_id = None, -1.0
            for r in mrows:
                try:
                    v = float(r.get("identity", ""))
                except ValueError:
                    continue
                if v > best_id:
                    best, best_id = r, v
            if best:
                got = True
                row["Mash RefSeq88 closest match"] = best.get("query-comment", "")
                row["Mash accession"] = best.get("query-ID", "")
                row["Mash identity"] = best.get("identity", "")
                row["Shared hashes"] = best.get("shared-hashes", "")
        sm = d / f"{n}-sourmash-gtdb-rs207-k31.txt"
        if sm.is_file():
            _, srows = read_table(sm, ",")
            ranks = ["superkingdom", "phylum", "class", "order", "family", "genus", "species", "strain"]
            if srows:
                got = True
                row["Sourmash GTDB rs207 lineage"] = " | ".join(
                    ";".join(r.get(k, "") for k in ranks if r.get(k)) for r in srows)
                row["Sourmash status"] = " | ".join(r.get("status", "") for r in srows)
        if got:
            rows.append(row)
        else:
            missing.append(n)
    return {"header": header, "rows": rows, "missing": missing}


def collect_tool_tables(outdir: Path) -> list[dict]:
    """Merged result tables written by Bactopia Tools (bactopia-runs/<tool>-<time>/merged-results)."""
    tables = []
    runs = outdir / "bactopia-runs"
    if not runs.is_dir():
        return tables
    for run in sorted(runs.iterdir()):
        merged = run / "merged-results"
        if not merged.is_dir():
            continue
        tool = re.sub(r"-\d{8}-\d{6}$", "", run.name)
        if tool == "bactopia":
            continue  # the main workflow's merged tables repeat the per-sample sections above
        for f in sorted(merged.glob("*")):
            if f.suffix.lower() not in (".tsv", ".csv", ".txt") or not f.is_file():
                continue
            header, rows = read_table(f)
            if not header or len(header) < 2:
                continue
            # A table of up to WIDE_ROWS rows is printed turned on its side (one line per column), so
            # only its sequence columns are left out. A longer table loses, in this order: sequence
            # columns, columns with the same value in every row, columns past MAX_COLS. All of them
            # are named under the table.
            part = rows[:MAX_ROWS]
            long_cols = [h for h in header if any(len(str(r.get(h) or "")) > MAX_CELL for r in part)]
            keep = [h for h in header if h not in long_cols]
            hidden = list(long_cols)
            if len(part) > WIDE_ROWS and len(keep) > MAX_COLS:
                const = [h for h in keep[1:] if len({str(r.get(h) or "") for r in part}) == 1]
                keep = [h for h in keep if h not in const]
                hidden += const + keep[MAX_COLS:]
                keep = keep[:MAX_COLS]
            shown = [{h: r.get(h, "") for h in keep} for r in part]
            tables.append({"tool": tool, "run": run.name, "file": str(f.relative_to(outdir.parent)),
                           "header": keep, "rows": shown, "total": len(rows),
                           "truncated": len(rows) > MAX_ROWS, "hidden": hidden,
                           "shortened": bool(hidden)})
    return tables


def collect_versions(outdir: Path) -> list[dict]:
    """Tool versions recorded by the pipeline (versions.yml files written next to the results)."""
    found: dict[tuple[str, str], set] = {}
    for f in outdir.rglob("versions.yml"):
        try:
            data = yaml.safe_load(f.read_text(errors="replace")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(data, dict):
            continue
        for process, tools in data.items():
            if not isinstance(tools, dict):
                continue
            for tool, ver in tools.items():
                found.setdefault((str(tool), str(ver).strip()), set()).add(str(process).split(":")[-1])
    return [{"tool": t, "version": v, "processes": ", ".join(sorted(p))}
            for (t, v), p in sorted(found.items(), key=lambda kv: kv[0][0].lower())]


def collect_nextflow_runs(outdir: Path) -> list[dict]:
    runs = []
    base = outdir / "bactopia-runs"
    if not base.is_dir():
        return runs
    for run in sorted(base.iterdir()):
        rep = run / "nf-reports"
        files = sorted(p.name for p in rep.glob("*")) if rep.is_dir() else []
        runs.append({"name": run.name, "reports": files, "path": str(run.relative_to(outdir.parent))})
    return runs


# ---------------------------------------------------------------- references
def _load_doi_cache() -> dict:
    try:
        return json.loads(DOI_CACHE.read_text())
    except (OSError, ValueError):
        return {}


def verify_doi(doi: str, cache: dict) -> bool:
    """A DOI counts as verified when Crossref returns a record for it."""
    if cache.get(doi) is True:
        return True
    url = "https://api.crossref.org/works/" + urllib.request.quote(doi, safe="/")
    req = urllib.request.Request(url, headers={"User-Agent": "bactopia-ui-report/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            ok = resp.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        ok = False
    if ok:
        cache[doi] = True
    return ok


def md_inline(text: str) -> str:
    """Render the small Markdown subset used in Bactopia's citations.yml."""
    out = html.escape(text.strip())
    out = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', out)
    out = re.sub(r"(?<![\w])_([^_]+)_(?![\w])", r"<i>\1</i>", out)
    return out


def collect_references(tool_names: list[str]) -> dict:
    """References for the tools that actually ran, taken from Bactopia's citations.yml."""
    share = bactopia_share()
    result = {"refs": [], "unverified": [], "unmatched": [], "source": None}
    if not share or not (share / "data" / "citations.yml").exists():
        return result
    result["source"] = str(share / "data" / "citations.yml")
    data = yaml.safe_load((share / "data" / "citations.yml").read_text())
    entries = {}
    for section in ("tools", "datasets_generic", "datasets_minmer"):
        for key, val in (data.get(section) or {}).items():
            entries[_norm(key)] = val
            entries.setdefault(_norm(val.get("name", key)), val)
    wanted = [("bactopia", data["workflows"]["bactopia"])]
    seen = {"bactopia"}
    for name in tool_names:
        n = _norm(name)
        if n in seen:
            continue
        seen.add(n)
        if n in entries:
            wanted.append((name, entries[n]))
        else:
            result["unmatched"].append(name)
    cache = _load_doi_cache()
    used_cites = set()
    for name, entry in wanted:
        cite = (entry.get("cite") or "").strip()
        if not cite or cite in used_cites:
            continue
        m = re.search(r"https?://(?:dx\.)?doi\.org/([^)\s]+)", cite)
        if not m:
            # software cited by repository only (no journal article to verify)
            result["unverified"].append({"tool": entry.get("name", name), "reason": "no DOI (software repository only)"})
            continue
        if verify_doi(m.group(1), cache):
            used_cites.add(cite)
            result["refs"].append({"tool": entry.get("name", name), "html": md_inline(cite), "doi": m.group(1)})
        else:
            result["unverified"].append({"tool": entry.get("name", name), "reason": f"DOI could not be verified at Crossref: {m.group(1)}"})
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        DOI_CACHE.write_text(json.dumps(cache, indent=1))
    except OSError:
        pass
    result["refs"].sort(key=lambda r: r["tool"].lower())
    return result


# ---------------------------------------------------------------- assembly
def gather(project: Path) -> dict:
    outdir = project / "bactopia"
    report_dir = project / "report"
    report_dir.mkdir(parents=True, exist_ok=True)
    meta = {}
    meta_file = project / "bactopia_ui_run.json"
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text())
        except ValueError:
            meta = {}
    job = None
    if meta.get("job_id"):
        from . import jobs
        job = jobs.get_job(meta["job_id"])

    names = [d.name for d in sample_dirs(outdir)]
    summary_info = run_bactopia_summary(outdir, report_dir / "bactopia-summary") if names else {
        "cmd": "", "ok": False, "log": "No sample folder found"}
    sum_header, sum_rows, excluded = [], [], []
    for f in sorted((report_dir / "bactopia-summary").glob("*")):
        if f.name.endswith("report.tsv") or f.name.endswith("-report.tsv"):
            sum_header, sum_rows = read_table(f, "\t")
        elif "exclude" in f.name and f.suffix == ".tsv":
            excluded = read_table(f, "\t")[1]

    def pick(cols):
        have = [(c, label) for c, label in cols if c in sum_header]
        return {"header": [label for _, label in have],
                "rows": [{label: fmt(r.get(c, "")) for c, label in have} for r in sum_rows]}

    amr = collect_amr(outdir, names)
    mlst = collect_mlst(outdir, names)
    tool_tables = collect_tool_tables(outdir)
    vers = collect_versions(outdir)
    refs = collect_references([v["tool"] for v in vers])

    steps = []
    for i, s in enumerate(meta.get("steps") or (job or {}).get("steps") or [], 1):
        state = "unknown"
        if job:
            if i in job["failed_steps"]:
                state = "failed"
            elif i < job["current_step"] or job["status"] == "done":
                state = "completed"
            elif i == job["current_step"]:
                state = {"running": "running", "done": "completed"}.get(job["status"], "failed")
            else:
                state = "not run"
        steps.append({"n": i, "name": s["name"], "cmd": s["cmd"], "state": state})

    requested = [s["sample"] for s in meta.get("samples", [])] + list(meta.get("accessions", []))
    not_processed = [n for n in requested if n not in names] if requested else []
    in_summary = {r.get("sample") for r in sum_rows}

    limits = []
    if not names:
        limits.append("No processed sample was found in the Bactopia output folder; the tables are empty.")
    if summary_info.get("skipped"):
        limits.append("bactopia-summary stopped on a versions.yml file that is not valid YAML. The summary table was "
                      "built without these tool folders: " + ", ".join(summary_info["skipped"]) + ". Their results are "
                      "still listed under Extra analyses; their versions are missing from Tool versions.")
    if not summary_info["ok"] and names:
        limits.append("bactopia-summary could not be run; the sample summary table was not produced (details: report/bactopia-summary).")
    for n in not_processed:
        limits.append(f"No output folder was created for the requested sample {n} (it may have been dropped at download or input checking; see the log).")
    for n in names:
        if in_summary and n not in in_summary:
            limits.append(f"{n}: bactopia-summary left this sample out of the summary table (missing output file; see the bactopia-exclude file).")
    for s in steps:
        if s["state"] in ("failed", "not run"):
            limits.append(f"Step {s['n']} ({s['name']}) {s['state']}; its results are not in this report.")
    no_gs = [r.get("sample", "") for r in sum_rows if not _num(r.get("genome_size"))]
    if no_gs:
        limits.append("No expected genome size was given for: " + ", ".join(no_gs) + ". Bactopia computes coverage from "
                      "the genome size, so it reports 0x coverage and ranks these samples 'exclude' for low coverage; "
                      "the rank says nothing about the reads. Give a genome size under Options and run again to get a coverage value.")
    if amr["missing"]:
        limits.append("Samples without AMRFinderPlus output: " + ", ".join(amr["missing"]) + ".")
    if mlst["missing"]:
        limits.append("Samples without MLST output: " + ", ".join(mlst["missing"]) + ".")
    ran = {t["tool"] for t in tool_tables} | set(meta.get("tools", []))
    if names and not ({"abricate", "rgi", "abritamr"} & ran):
        limits.append("AMR genes were screened with one source only (AMRFinderPlus); no cross-check with a second tool (ABRicate, RGI) was run.")
    if names and not ({"gtdb", "fastani", "kraken2", "bracken", "sylph"} & ran):
        limits.append("Species information rests on Mash/Sourmash minmer matches only; it was not confirmed with GTDB-Tk, ANI or Kraken2.")
    if any(t["truncated"] for t in tool_tables):
        limits.append(f"Long tables are cut to the first {MAX_ROWS} rows in this report; the full table is in the file named above it.")
    if any(t.get("shortened") for t in tool_tables):
        limits.append(f"Wide tables show at most {MAX_COLS} columns, and columns with values longer than {MAX_CELL} characters (sequences) are left out; the columns left out are named under each table and are in the file named above it.")
    for u in refs["unverified"]:
        limits.append(f"Reference not listed ({u['tool']}): {u['reason']}.")
    if refs["unmatched"]:
        limits.append("Version records without an entry in Bactopia's citation list: " + ", ".join(sorted(set(refs["unmatched"]))) + ".")
    limits.append("The traffic light is a classification under the named QualiBact scheme version, not a definitive "
                  "judgement of genome quality; the species used for the lookup comes from the source named in that section.")
    limits.append("This report lists findings only; it contains no biological interpretation.")

    st = meta.get("settings", {})
    sketch = collect_sketch(outdir, names)
    runtypes = {r.get("sample", ""): ("ont" if "ont" in (r.get("runtype") or "").lower() else "") for r in sum_rows}
    runtypes.update({x["sample"]: x.get("runtype", "") for x in meta.get("samples", [])})
    qc = qualibact.evaluate(outdir, names, runtypes, st.get("species", ""), sketch["rows"])
    report_dir.mkdir(parents=True, exist_ok=True)
    qualibact.write_tsv(qc, report_dir / "qualibact_qc.tsv")
    (report_dir / "qualibact_qc.json").write_text(json.dumps(
        {"samples": [{k: x[k] for k in ("sample", "status", "light", "species", "scheme")} for x in qc["samples"]],
         "counts": qc["counts"]}, indent=2))
    labels = dict(SUMMARY_COLS)
    groups = []
    for gname, cols in SUMMARY_GROUPS:
        have = [c for c in cols if c in sum_header]
        if len(have) > 1:
            groups.append({"name": gname, "header": [labels[c] for c in have],
                           "rows": [{labels[c]: fmt(r.get(c, "")) for c in have} for r in sum_rows]})
    by_proc: dict[str, list] = {}
    for v in vers:
        for proc in [x.strip() for x in str(v["processes"]).split(",") if x.strip()]:
            by_proc.setdefault(proc, []).append({"tool": v["tool"], "version": v["version"]})
    return {
        "cards": build_cards(sum_rows, sketch, mlst, amr),
        "qc": qc,
        "figs": figures.build(outdir, names, sum_rows, amr, qc, report_dir / "figures"),
        "qc_by_sample": {x["sample"]: x for x in qc["samples"]},
        "summary_groups": groups,
        "versions_by_process": sorted(by_proc.items()),
        "title": (job or {}).get("title") or st.get("title") or project.name,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "project": str(project),
        "outdir": str(outdir),
        "settings": st,
        "inputs": meta.get("samples", []),
        "accessions": meta.get("accessions", []),
        "n_samples": len(names),
        "sample_names": names,
        "steps": steps,
        "ui_versions": versions(),
        "summary": pick(SUMMARY_COLS),
        "sketch": sketch,
        "summary_all": {"header": sum_header, "n": len(sum_rows)},
        "summary_cmd": summary_info["cmd"],
        "excluded": excluded,
        "amr": amr,
        "mlst": mlst,
        "tool_tables": tool_tables,
        "versions": vers,
        "nf_runs": collect_nextflow_runs(outdir),
        "refs": refs,
        "limits": limits,
        "fmt": fmt,
    }


def render_html(ctx: dict) -> str:
    env = Environment(loader=FileSystemLoader(str(APP_DIR / "templates")),
                      autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)
    env.filters["fmt"] = fmt
    fonts = {}
    for name in ("BricolageGrotesque-400-800-latin", "BricolageGrotesque-400-800-latin-ext",
                 "InstrumentSans-400-700-latin", "InstrumentSans-400-700-latin-ext"):
        f = APP_DIR / "static" / "fonts" / f"{name}.woff2"
        if f.exists():
            import base64
            fonts[name] = base64.b64encode(f.read_bytes()).decode()
    return env.get_template("report.html").render(fonts=fonts, **ctx)


def html_to_pdf(html_file: Path, pdf_file: Path) -> tuple[bool, str]:
    chrome = next((c for c in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
                   if shutil.which(c)), None)
    if not chrome:
        return False, "Chrome/Chromium not found for PDF output"
    cmd = [chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
           f"--print-to-pdf={pdf_file}", html_file.resolve().as_uri()]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    ok = pdf_file.is_file() and pdf_file.stat().st_size > 1000
    return ok, "" if ok else (res.stderr[-500:] or "PDF could not be created")


def build_report(project: Path) -> dict:
    project = Path(project)
    if not (project / "bactopia").is_dir():
        raise ValueError(f"Bactopia output folder missing: {project / 'bactopia'}")
    ctx = gather(project)
    report_dir = project / "report"
    html_file = report_dir / "bactopia_report.html"
    pdf_file = report_dir / "bactopia_report.pdf"
    html_file.write_text(render_html(ctx), encoding="utf-8")
    ok, err = html_to_pdf(html_file, pdf_file)
    return {"html": str(html_file), "pdf": str(pdf_file) if ok else None, "pdf_error": err,
            "samples": ctx["n_samples"]}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = build_report(Path(sys.argv[1]))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    if not out["pdf"]:
        print("WARNING: PDF was not produced:", out["pdf_error"])
