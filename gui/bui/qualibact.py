"""Traffic-light assembly check against QualiBact (QC.watch) species-specific thresholds.

Thresholds come from the public QualiBact export (one row per species, scheme and metric,
with FINAL and WARN bounds). The rule follows SpecCheck, the reference implementation:
bounds are inclusive, a value outside a FINAL bound fails, a value outside a WARN bound
warns, and a WARN bound without a FINAL bound on the same side is ignored.

The colours are this interface's presentation of PASS / WARN / FAIL / NOT_EVALUATED;
QualiBact itself does not define colours.
"""
from __future__ import annotations

import csv
import hashlib
import json
import time
import urllib.request
from pathlib import Path

from .env import APP_DIR

REF_DIR = APP_DIR / "reference"
THRESHOLDS = REF_DIR / "qualibact_thresholds.csv"
INDEX = REF_DIR / "qualibact_index.json"
META = REF_DIR / "qualibact_meta.json"
BASE_URL = "https://static.qualibact.org/api/v2/"
SITE = "https://www.qc.watch"
CITATION = ("Alikhan NF. Species specific quality control of bacterial de novo genome assemblies using QC.watch. "
            "Available at: https://gitlab.com/cgps/tools/qualibact")

LONG_READ = {"ont", "hybrid", "short_polish"}
# metrics QualiBact says remain informative for long-read assemblies
LONG_READ_OK = {"Genome_Size", "GC_Content"}
LABELS = {
    "Genome_Size": "Genome size (bp)", "GC_Content": "GC content (%)", "N50": "N50 (bp)",
    "no_of_contigs": "Contigs", "longest": "Longest contig (bp)",
    "Total_Coding_Sequences": "Coding sequences", "Completeness_Specific": "Completeness (%)",
    "Contamination": "Contamination (%)",
}
ORDER = list(LABELS)
LIGHT = {"PASS": "green", "WARN": "amber", "FAIL": "red", "NOT_EVALUATED": "grey"}


def _f(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def meta() -> dict:
    try:
        return json.loads(META.read_text())
    except (OSError, ValueError):
        return {}


def update() -> dict:
    """Download the current threshold export and species registry; keep the old files on any error."""
    got = {}
    for name, target in (("thresholds.csv", THRESHOLDS), ("index.json", INDEX)):
        req = urllib.request.Request(BASE_URL + name, headers={"User-Agent": "bactopia-ui"})
        with urllib.request.urlopen(req, timeout=60) as r:
            got[target] = r.read()
    head = got[THRESHOLDS].decode("utf-8", "replace").splitlines()[0]
    if not {"species", "scheme", "metric", "FINAL_lower", "FINAL_upper", "WARN_lower", "WARN_upper"} <= set(head.split(",")):
        raise ValueError("The downloaded threshold file does not have the expected columns")
    json.loads(got[INDEX])
    REF_DIR.mkdir(exist_ok=True)
    for target, data in got.items():
        target.write_bytes(data)
    return write_meta()


def write_meta() -> dict:
    idx = json.loads(INDEX.read_text()) if INDEX.exists() else {}
    m = {"source": BASE_URL + "thresholds.csv", "downloaded": time.strftime("%Y-%m-%d"),
         "sha256": hashlib.sha256(THRESHOLDS.read_bytes()).hexdigest(),
         "generated_at": idx.get("generated_at"), "species_count": idx.get("species_count")}
    META.write_text(json.dumps(m, indent=2))
    return m


def load() -> dict:
    """{species name: {"scheme": preferred scheme, "metrics": {metric: bounds}}}"""
    if not THRESHOLDS.exists():
        return {}
    preferred = {}
    try:
        for s in json.loads(INDEX.read_text())["species"]:
            preferred[s["name"]] = s["preferred_scheme"]
    except (OSError, ValueError, KeyError):
        pass
    by_species: dict[str, dict[str, dict]] = {}
    with THRESHOLDS.open(newline="") as fh:
        for r in csv.DictReader(fh):
            by_species.setdefault(r["species"], {}).setdefault(r["scheme"], {})[r["metric"]] = {
                k: _f(r.get(k)) for k in ("FINAL_lower", "FINAL_upper", "WARN_lower", "WARN_upper")}
    out = {}
    for sp, schemes in by_species.items():
        scheme = preferred.get(sp)
        if scheme not in schemes:
            scheme = sorted(s for s in schemes if s.startswith("qualibact-"))[-1:] or sorted(schemes)[-1:]
            scheme = scheme[0]
        out[sp] = {"scheme": scheme, "metrics": schemes[scheme]}
    return out


def _n(v: float) -> str:
    """Plain number text: whole numbers with thin grouping, others as written."""
    if float(v).is_integer():
        return f"{int(v):,}".replace(",", " ") if abs(v) >= 10000 else str(int(v))
    return f"{v:.10g}"


def judge(value: float, b: dict) -> tuple[str, str]:
    """Return (status, reason) for one value against one metric's bounds."""
    fl, fu, wl, wu = b["FINAL_lower"], b["FINAL_upper"], b["WARN_lower"], b["WARN_upper"]
    if fl is None and fu is None:
        return "NOT_EVALUATED", "no FINAL bound in this scheme"
    if fl is not None and value < fl:
        return "FAIL", f"below {_n(fl)}"
    if fu is not None and value > fu:
        return "FAIL", f"above {_n(fu)}"
    if fl is not None and wl is not None and value < wl:
        return "WARN", f"below {_n(wl)}"
    if fu is not None and wu is not None and value > wu:
        return "WARN", f"above {_n(wu)}"
    return "PASS", ""


def _bounds_text(b: dict) -> tuple[str, str]:
    def rng(lo, hi):
        if lo is None and hi is None:
            return ""
        if lo is None:
            return f"≤ {_n(hi)}"
        if hi is None:
            return f"≥ {_n(lo)}"
        return f"{_n(lo)} to {_n(hi)}"
    fl, fu = b["FINAL_lower"], b["FINAL_upper"]
    return rng(fl, fu), rng(b["WARN_lower"] if fl is not None else None, b["WARN_upper"] if fu is not None else None)


def sample_metrics(outdir: Path, name: str) -> dict:
    """Observed values for one sample: {metric: (value, source file)}.

    Assembly statistics come from Bactopia's assembly-scan table. Completeness, contamination
    and coding-sequence count are taken only from CheckM2 (the tool the thresholds were
    calibrated on); without a CheckM2 result they stay unevaluated.
    """
    vals: dict[str, tuple[float, str]] = {}
    f = outdir / name / "main" / "assembler" / f"{name}.tsv"
    if f.is_file():
        with f.open(newline="") as fh:
            row = next(csv.DictReader(fh, delimiter="\t"), None) or {}
        src = f"main/assembler/{name}.tsv"
        for metric, col in (("Genome_Size", "total_contig_length"), ("N50", "n50_contig_length"),
                            ("no_of_contigs", "total_contig"), ("longest", "max_contig_length")):
            v = _f(row.get(col))
            if v is not None:
                vals[metric] = (v, src)
        c, g = _f(row.get("contig_percent_c")), _f(row.get("contig_percent_g"))
        if c is not None and g is not None:
            vals["GC_Content"] = (round(c + g, 2), src + " (contig_percent_c + contig_percent_g)")
    f = outdir / name / "tools" / "checkm2" / f"{name}.tsv"
    if f.is_file():
        with f.open(newline="") as fh:
            row = next(csv.DictReader(fh, delimiter="\t"), None) or {}
        src = f"tools/checkm2/{name}.tsv"
        comp = _f(row.get("Completeness_Specific"))
        if comp is None and "specific" in str(row.get("Completeness_Model_Used", "")).lower():
            comp = _f(row.get("Completeness"))
        if comp is not None:
            vals["Completeness_Specific"] = (comp, src)
        for metric, col in (("Contamination", "Contamination"), ("Total_Coding_Sequences", "Total_Coding_Sequences")):
            v = _f(row.get(col))
            if v is not None:
                vals[metric] = (v, src)
    return vals


def species_for(name: str, user_species: str, sketch_rows: list[dict], known: set | None = None) -> tuple[str, str]:
    """Species name used for the lookup and where it came from. Exact names only, no guessing.

    Order: the name the user gave; the Sourmash GTDB species; a QualiBact species name that
    appears word for word in the description of the closest Mash RefSeq88 match.
    """
    if user_species and user_species.strip() and user_species.strip().upper() != "UNKNOWN_SPECIES":
        return user_species.strip(), "species given under Options"
    for r in sketch_rows:
        if r.get("Sample") == name:
            lineage = (r.get("Sourmash GTDB rs207 lineage") or "").split(" | ")[0]
            for part in lineage.split(";"):
                if part.startswith("s__") and len(part) > 3:
                    return part[3:], "Sourmash GTDB rs207 match (screening result)"
    for r in sketch_rows:
        if r.get("Sample") == name and known:
            text = f" {r.get('Mash RefSeq88 closest match') or ''} "
            hits = sorted((k for k in known if f" {k} " in text), key=len, reverse=True)
            if hits:
                return hits[0], (f"name in the closest Mash RefSeq88 match, identity "
                                 f"{r.get('Mash identity', '')} (screening result)")
    return "", ""


def evaluate(outdir: Path, names: list[str], runtypes: dict, user_species: str, sketch_rows: list[dict]) -> dict:
    table = load()
    samples = []
    for n in names:
        species, how = species_for(n, user_species, sketch_rows, set(table))
        entry = table.get(species)
        res = {"sample": n, "species": species, "species_source": how, "scheme": entry["scheme"] if entry else "",
               "status": "NOT_EVALUATED", "light": "grey", "note": "", "metrics": []}
        if not table:
            res["note"] = "QualiBact threshold file not found."
        elif not species:
            res["note"] = "No species name: none was given under Options, Sourmash returned no species and the closest Mash match names no QualiBact species."
        elif not entry:
            res["note"] = f"'{species}' has no thresholds in this QualiBact release (exact name match)."
        else:
            vals = sample_metrics(outdir, n)
            long_read = runtypes.get(n, "") in LONG_READ
            worst = None
            rank = {"PASS": 0, "WARN": 1, "FAIL": 2}
            for m in ORDER:
                b = entry["metrics"].get(m)
                if not b:
                    continue
                final_txt, warn_txt = _bounds_text(b)
                row = {"metric": LABELS[m], "value": "", "final": final_txt, "warn": warn_txt,
                       "status": "NOT_EVALUATED", "light": "grey", "reason": "", "source": ""}
                if m not in vals:
                    row["reason"] = ("needs a CheckM2 result (run the checkm2 extra tool)"
                                     if m in ("Completeness_Specific", "Contamination", "Total_Coding_Sequences")
                                     else "value not found in the output")
                else:
                    v, src = vals[m]
                    row["value"], row["source"] = f"{v:g}" if v % 1 else str(int(v)), src
                    row["num"], row["bounds"] = v, b
                    if long_read and m not in LONG_READ_OK:
                        row["reason"] = "not applied: thresholds are not tailored to long-read assemblies"
                    else:
                        st, why = judge(v, b)
                        row.update({"status": st, "light": LIGHT[st], "reason": why})
                        if st in rank and (worst is None or rank[st] > rank[worst]):
                            worst = st
                res["metrics"].append(row)
            if worst:
                res["status"], res["light"] = worst, LIGHT[worst]
            evaluated = sum(1 for r in res["metrics"] if r["status"] != "NOT_EVALUATED")
            res["note"] = f"{evaluated} of {len(res['metrics'])} metrics evaluated."
            if long_read:
                res["note"] += " Long-read or hybrid assembly: only genome size and GC content were applied."
        samples.append(res)
    counts = {k: sum(1 for s in samples if s["status"] == k) for k in LIGHT}
    return {"samples": samples, "counts": counts, "meta": meta(), "site": SITE, "citation": CITATION}


def write_tsv(result: dict, path: Path) -> None:
    with path.open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(["sample", "overall", "species", "species_source", "scheme", "metric", "value",
                    "final_range", "warn_range", "status", "reason", "value_source"])
        for s in result["samples"]:
            if not s["metrics"]:
                w.writerow([s["sample"], s["status"], s["species"], s["species_source"], s["scheme"],
                            "", "", "", "", "NOT_EVALUATED", s["note"], ""])
            for m in s["metrics"]:
                w.writerow([s["sample"], s["status"], s["species"], s["species_source"], s["scheme"], m["metric"],
                            m["value"], m["final"], m["warn"], m["status"], m["reason"], m["source"]])
