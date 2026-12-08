"""Charts for the report, drawn as SVG from Bactopia output files.

Every chart reads an output file of the analysis; no value is typed in. The SVG is embedded
in the HTML report and also written to <project>/report/figures/.

Sources
  reads     <sample>/main/qc/supplemental/<sample>*-original.json and *-final.json
  assembly  <sample>/main/assembler/<sample>.fna.gz
  qualibact the result of bui.qualibact.evaluate (thresholds in reference/)
  amr       <sample>/tools/amrfinderplus/<sample>.tsv
  compare   the bactopia-summary table
"""
from __future__ import annotations

import gzip
import json
import math
from html import escape
from pathlib import Path

INK, INK2, GRID, SURFACE = "#1c1830", "#5a5670", "#e4e2ec", "#ffffff"
S1, S2, CONTEXT = "#6f4bc4", "#d6336c", "#b9bccb"      # two series (validated pair) and grey context
STATUS = {"PASS": "#30a46c", "WARN": "#f5a524", "FAIL": "#e5484d"}
ZONE = {"PASS": "#cfeedd", "WARN": "#fde6b8", "FAIL": "#f9c9cb"}
FONT = "font-family=\"'Instrument Sans', system-ui, sans-serif\""


def _n(v: float, digits: int = 2) -> str:
    """Number text: thin-space grouping for whole numbers, short decimals otherwise."""
    if v is None:
        return ""
    if float(v).is_integer():
        return f"{int(v):,}".replace(",", " ")
    return f"{v:.{digits}f}".rstrip("0").rstrip(".")


def _short(v: float) -> str:
    """Compact axis label."""
    a = abs(v)
    if a >= 1e6:
        return f"{v / 1e6:.2f}".rstrip("0").rstrip(".") + " Mb"
    if a >= 1e4:
        return f"{v / 1e3:.0f} kb"
    return _n(v)


def _count(v: float) -> str:
    """Compact count label (reads)."""
    a = abs(v)
    if a >= 1e6:
        return f"{v / 1e6:.2f}".rstrip("0").rstrip(".") + "M"
    if a >= 1e4:
        return f"{v / 1e3:.0f}K"
    return _n(v)


def _ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi <= lo:
        return [lo]
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    t, out = math.ceil(lo / step) * step, []
    while t <= hi + step * 1e-9:
        out.append(round(t, 10))
        t += step
    return out


def _svg(w: int, h: int, body: list[str], label: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
            f'aria-label="{escape(label)}" {FONT} font-size="11">' + "".join(body) + "</svg>")


def _text(x, y, s, anchor="start", fill=INK2, size=11, weight=None) -> str:
    w = f' font-weight="{weight}"' if weight else ""
    return f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" fill="{fill}" font-size="{size}"{w}>{escape(str(s))}</text>'


# ------------------------------------------------------------------ data readers
def contig_lengths(outdir: Path, name: str) -> list[int]:
    f = outdir / name / "main" / "assembler" / f"{name}.fna.gz"
    if not f.is_file():
        return []
    out, cur = [], 0
    with gzip.open(f, "rt") as fh:
        for line in fh:
            if line.startswith(">"):
                if cur:
                    out.append(cur)
                cur = 0
            else:
                cur += len(line.strip())
    if cur:
        out.append(cur)
    return sorted(out, reverse=True)


def read_qc(outdir: Path, name: str) -> dict:
    """{'final': {label: json}, 'original': {label: json}} from Bactopia's per-file QC summaries."""
    d = outdir / name / "main" / "qc" / "supplemental"
    out = {"final": {}, "original": {}}
    for stage in out:
        for f in sorted(d.glob(f"{name}*-{stage}.json")):
            label = f.name[len(name):-len(f"-{stage}.json")].strip("_") or "reads"
            try:
                out[stage][label] = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
    return out


# ------------------------------------------------------------------ charts
def nx_chart(lengths: list[int]) -> str:
    """Nx curve: contig length (y) against the share of the assembly in contigs at least that long (x)."""
    if not lengths:
        return ""
    W, H, L, R, T, B = 460, 230, 62, 16, 14, 40
    total, top = sum(lengths), lengths[0]
    pw, ph = W - L - R, H - T - B
    x = lambda f: L + pw * f
    yt = _ticks(0, top, 4)
    ymax = max(top, yt[-1])
    y = lambda v: T + ph * (1 - v / ymax)
    body = []
    for t in yt:
        body.append(f'<line x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="{GRID}"/>')
        body.append(_text(L - 8, y(t) + 4, _short(t), "end"))
    for f in (0, .25, .5, .75, 1):
        body.append(_text(x(f), H - B + 16, f"{int(f * 100)}", "middle"))
    body.append(_text(L + pw / 2, H - 6, "Share of the assembly, largest contigs first (%)", "middle"))
    pts, cum, n50 = [], 0, None
    for ln in lengths:
        pts.append((x(cum / total), y(ln)))
        cum += ln
        pts.append((x(cum / total), y(ln)))
        if n50 is None and cum >= total / 2:
            n50 = ln
    path = "M" + " L".join(f"{a:.1f},{b:.1f}" for a, b in pts)
    body.append(f'<path d="{path} L{x(1):.1f},{y(0):.1f} L{x(0):.1f},{y(0):.1f} Z" fill="{S1}" fill-opacity="0.10"/>')
    body.append(f'<path d="{path}" fill="none" stroke="{S1}" stroke-width="2" stroke-linejoin="round"/>')
    body.append(f'<line x1="{x(.5):.1f}" x2="{x(.5):.1f}" y1="{y(n50):.1f}" y2="{y(0):.1f}" stroke="{INK2}"/>')
    body.append(f'<circle cx="{x(.5):.1f}" cy="{y(n50):.1f}" r="5" fill="{S1}" stroke="{SURFACE}" stroke-width="2">'
                f'<title>N50 {_n(n50)} bp</title></circle>')
    lab_y = y(n50) - 9 if y(n50) > T + 18 else y(n50) + 18
    body.append(_text(x(.5) + 9, lab_y, f"N50 {_n(n50)} bp", fill=INK, weight=600))
    return _svg(W, H, body, f"Nx curve of {len(lengths)} contigs, N50 {n50} bp")


def _rebin(d: dict, bins: int) -> list[tuple[float, float]]:
    items = sorted((int(k), float(v)) for k, v in d.items())
    if len(items) <= bins:
        return [(float(k), v) for k, v in items]
    size = math.ceil(len(items) / bins)
    out = []
    for i in range(0, len(items), size):
        chunk = items[i:i + size]
        out.append((sum(k for k, _ in chunk) / len(chunk), sum(v for _, v in chunk) / len(chunk)))
    return out


def quality_chart(qc: dict) -> str:
    """Mean base quality by position in the read: after QC (colour) and before QC (grey)."""
    finals = list(qc["final"].items())[:2]
    if not finals:
        return ""
    W, H, L, R, T, B = 460, 230, 40, 16, 30, 40
    series = [(lab, c, _rebin(j.get("per_base_quality", {}), 220)) for (lab, j), c in zip(finals, (S1, S2))]
    series = [s for s in series if s[2]]
    if not series:
        return ""
    before = [_rebin(j.get("per_base_quality", {}), 220) for j in list(qc["original"].values())[:2]]
    xmax = max(p[0] for s in series for p in s[2])
    xmax = max([xmax] + [p[0] for b in before for p in b])
    ymax = max(40, math.ceil(max(p[1] for s in series for p in s[2]) / 5) * 5)
    pw, ph = W - L - R, H - T - B
    x = lambda v: L + pw * v / xmax
    y = lambda v: T + ph * (1 - v / ymax)
    body = []
    for t in range(0, int(ymax) + 1, 10):
        body.append(f'<line x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="{GRID}"/>')
        body.append(_text(L - 8, y(t) + 4, f"Q{t}", "end"))
    for t in _ticks(0, xmax, 5):
        body.append(_text(x(t), H - B + 16, _short(t), "middle"))
    body.append(_text(L + pw / 2, H - 6, "Position in read (bp)", "middle"))
    line = lambda pts: "M" + " L".join(f"{x(a):.1f},{y(b):.1f}" for a, b in pts)
    for b in before:
        if b:
            body.append(f'<path d="{line(b)}" fill="none" stroke="{CONTEXT}" stroke-width="1.5" stroke-linejoin="round"/>')
    lx = L
    for lab, c, pts in series:
        body.append(f'<path d="{line(pts)}" fill="none" stroke="{c}" stroke-width="2" stroke-linejoin="round">'
                    f'<title>{escape(lab)} after QC</title></path>')
        body.append(f'<rect x="{lx}" y="8" width="14" height="3" rx="1.5" fill="{c}"/>')
        body.append(_text(lx + 19, 14, f"{lab} after QC"))
        lx += 34 + 6.2 * len(f"{lab} after QC")
    if any(before):
        body.append(f'<rect x="{lx}" y="8" width="14" height="3" rx="1.5" fill="{CONTEXT}"/>')
        body.append(_text(lx + 19, 14, "before QC"))
    return _svg(W, H, body, "Mean base quality by position in the read, before and after QC")


def length_chart(qc: dict) -> str:
    """Read length distribution after QC (bars), with the distribution before QC as a grey outline."""
    def merged(stage):
        tot: dict[int, float] = {}
        for j in qc[stage].values():
            for k, v in j.get("read_lengths", {}).items():
                tot[int(k)] = tot.get(int(k), 0) + float(v)
        return tot
    fin, org = merged("final"), merged("original")
    if not fin:
        return ""
    lo = max(1, min(list(fin) + list(org)))
    hi = max(list(fin) + list(org))
    if hi <= lo:
        hi = lo + 1
    logx, nb = hi / lo > 50, 40
    pos = (lambda v: math.log10(max(v, lo))) if logx else (lambda v: float(v))
    a, b = pos(lo), pos(hi)
    def hist(d):
        h = [0.0] * nb
        for k, v in d.items():
            h[min(nb - 1, int((pos(k) - a) / (b - a) * nb))] += v
        return h
    hf, ho = hist(fin), hist(org)
    W, H, L, R, T, B = 460, 230, 62, 16, 30, 40
    pw, ph = W - L - R, H - T - B
    yt = _ticks(0, max(hf + ho), 4)
    ymax = max(max(hf + ho), yt[-1])
    y = lambda v: T + ph * (1 - v / ymax)
    bw = pw / nb
    edge = lambda i: (10 ** (a + (b - a) * i / nb)) if logx else (a + (b - a) * i / nb)
    body = []
    for t in yt:
        body.append(f'<line x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="{GRID}"/>')
        body.append(_text(L - 8, y(t) + 4, _count(t), "end"))
    for i, v in enumerate(hf):
        if v <= 0:
            continue
        hgt = max(1.0, y(0) - y(v))
        r = min(2.5, hgt / 2, (bw - 2) / 2)
        x0, x1, y0, y1 = L + i * bw + 1, L + (i + 1) * bw - 1, y(0) - hgt, y(0)
        body.append(f'<path d="M{x0:.1f},{y1:.1f} V{y0 + r:.1f} Q{x0:.1f},{y0:.1f} {x0 + r:.1f},{y0:.1f} H{x1 - r:.1f} '
                    f'Q{x1:.1f},{y0:.1f} {x1:.1f},{y0 + r:.1f} V{y1:.1f} Z" fill="{S1}">'
                    f'<title>{_n(round(edge(i)))} to {_n(round(edge(i + 1)))} bp: {_n(v)} reads after QC'
                    f'{f", {_n(ho[i])} before" if org else ""}</title></path>')
    if org:
        d, prev = [], None
        for i, v in enumerate(ho):
            d.append(f'{"M" if prev is None else "L"}{L + i * bw:.1f},{y(v):.1f} L{L + (i + 1) * bw:.1f},{y(v):.1f}')
            prev = v
        body.append(f'<path d="{" ".join(d)}" fill="none" stroke="{INK2}" stroke-width="1.2" stroke-linejoin="round"/>')
    step = max(1, nb // 5)
    for i in range(0, nb + 1, step):
        body.append(_text(L + i * bw, H - B + 16, _short(round(edge(i))), "middle"))
    body.append(_text(L + pw / 2, H - 6, "Read length (bp)" + (", log scale" if logx else ""), "middle"))
    body.append(f'<rect x="{L}" y="6" width="10" height="10" rx="2" fill="{S1}"/>' + _text(L + 15, 15, "reads after QC"))
    if org:
        body.append(f'<rect x="{L + 108}" y="10" width="14" height="2" fill="{INK2}"/>' + _text(L + 127, 15, "before QC"))
    return _svg(W, H, body, "Read length distribution before and after QC")


def track_chart(sample_qc: dict) -> str:
    """One track per evaluated metric: FAIL / WARN / PASS zones from the thresholds, and the sample's value."""
    rows = [m for m in sample_qc.get("metrics", []) if m.get("status") in STATUS and m.get("bounds") and m.get("num") is not None]
    if not rows:
        return ""
    W, L, R, RH = 760, 150, 96, 54
    H = 12 + RH * len(rows)
    x0, x1 = L, W - R
    body = []
    for i, m in enumerate(rows):
        b, v = m["bounds"], m["num"]
        fl, fu = b.get("FINAL_lower"), b.get("FINAL_upper")
        wl = b.get("WARN_lower") if fl is not None and b.get("WARN_lower") is not None and b["WARN_lower"] > fl else None
        wu = b.get("WARN_upper") if fu is not None and b.get("WARN_upper") is not None and b["WARN_upper"] < fu else None
        pts = [p for p in (fl, wl, wu, fu, v) if p is not None]
        lo, hi = min(pts), max(pts)
        span = (hi - lo) or abs(hi) or 1
        d0, d1 = lo - .18 * span, hi + .18 * span
        if lo >= 0:
            d0 = max(0, d0)
        px = lambda q: x0 + (x1 - x0) * (q - d0) / (d1 - d0)
        cy = 12 + i * RH + 22
        edges = [(d0, None)] + [(p, k) for p, k in ((fl, "fl"), (wl, "wl"), (wu, "wu"), (fu, "fu")) if p is not None] + [(d1, None)]
        zone_after = {"fl": "WARN" if wl is not None else "PASS", "wl": "PASS", "wu": "WARN", "fu": "FAIL"}
        state = "FAIL" if fl is not None else "PASS"
        for (p, k), (q, _) in zip(edges, edges[1:]):
            if k:
                state = zone_after[k]
            a, c = px(p), px(q)
            if c - a > 0.5:
                body.append(f'<rect x="{a + 1:.1f}" y="{cy - 6}" width="{c - a - 2:.1f}" height="12" rx="3" fill="{ZONE[state]}">'
                            f'<title>{state.lower()} zone</title></rect>')
        last = -99.0
        for p, _ in edges[1:-1]:
            if px(p) - last >= 34:
                body.append(_text(px(p), cy + 21, _short(p) if p >= 1e4 else _n(p), "middle", size=10))
                last = px(p)
        body.append(_text(L - 12, cy + 4, m["metric"], "end", fill=INK, weight=600))
        body.append(f'<circle cx="{px(v):.1f}" cy="{cy}" r="6" fill="{INK}" stroke="{SURFACE}" stroke-width="2">'
                    f'<title>{escape(m["metric"])}: {_n(v)} ({m["status"].lower()}); FINAL {escape(m["final"])}; WARN {escape(m["warn"])}</title></circle>')
        body.append(_text(px(v), cy - 11, _n(v), "middle", fill=INK, weight=600))
        body.append(f'<circle cx="{x1 + 18}" cy="{cy}" r="5" fill="{STATUS[m["status"]]}"/>')
        body.append(_text(x1 + 28, cy + 4, m["status"].lower(), fill=INK, weight=600))
    return _svg(W, H, body, f"QualiBact threshold zones and values for {sample_qc.get('sample', '')}")


def _amr_groups(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        cls = r.get("Class") or ""
        key = (r.get("Type") or "other").capitalize() if cls in ("", "NA") else cls.capitalize()
        groups.setdefault(key, []).append(r)
    return sorted(groups.items(), key=lambda kv: (kv[0] in ("Virulence", "Stress"), kv[0]))


def _f(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


AMR_MAX = 26


def amr_identity_chart(rows: list[dict]) -> str:
    """One sample: each AMRFinderPlus record as a dot at its % identity to the reference, grouped by class."""
    groups = _amr_groups(rows)
    if not groups:
        return ""
    ids = [_f(r.get("% Identity to reference")) for r in rows]
    ids = [i for i in ids if i is not None]
    lo = min(90.0, math.floor(min(ids) / 5) * 5) if ids else 90.0
    W, L, R, RH = 760, 190, 92, 20
    n_lines = sum(len(g) + 1 for _, g in groups)
    H = 30 + RH * n_lines + 30
    x = lambda v: L + (W - L - R) * (v - lo) / (100 - lo)
    body, ty = [], 30
    ticks = _ticks(lo, 100, 5)
    for t in ticks:
        body.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="22" y2="{H - 30}" stroke="{GRID}"/>')
        body.append(_text(x(t), H - 14, _n(t), "middle"))
    body.append(_text((L + W - R) / 2, H - 1, "Identity to the reference sequence (%)", "middle"))
    body.append(_text(W - R + 14, 14, "coverage (%)"))
    for cls, grp in groups:
        body.append(_text(8, ty + 10, cls, fill=INK, weight=700))
        ty += RH
        for r in sorted(grp, key=lambda r: r.get("Element symbol", "")):
            cy, ident, cov = ty + 6, _f(r.get("% Identity to reference")), _f(r.get("% Coverage of reference"))
            body.append(_text(L - 12, cy + 4, r.get("Element symbol", ""), "end", fill=INK))
            if ident is not None:
                body.append(f'<line x1="{x(lo):.1f}" x2="{x(ident):.1f}" y1="{cy}" y2="{cy}" stroke="{CONTEXT}" stroke-width="1"/>')
                body.append(f'<circle cx="{x(ident):.1f}" cy="{cy}" r="5" fill="{S1}" stroke="{SURFACE}" stroke-width="2">'
                            f'<title>{escape(r.get("Element symbol", ""))}: {escape(r.get("Element name", ""))}; identity {_n(ident)}%, '
                            f'coverage {_n(cov) if cov is not None else "n/a"}%, method {escape(r.get("Method", ""))}</title></circle>')
            else:
                body.append(_text(x(lo) + 4, cy + 4, f"no identity value ({r.get('Method', '')})", size=10))
            body.append(_text(W - R + 14, cy + 4, _n(cov) if cov is not None else "n/a"))
            ty += RH
    return _svg(W, H, body, "AMRFinderPlus records by class with identity and coverage")


def amr_matrix_chart(rows: list[dict], names: list[str]) -> str:
    """Several samples: element (row) by sample (column) presence, grouped by class."""
    groups = _amr_groups(rows)
    if not groups or not names:
        return ""
    cell, L, RH = 22, 190, 20
    top = 16 + int(6.2 * max(len(n) for n in names) * 0.72)
    n_lines = sum(len({r.get("Element symbol", "") for r in g}) + 1 for _, g in groups)
    W, H = max(420, L + cell * len(names) + 20), top + RH * n_lines + 8
    body, ty = [], top
    for j, n in enumerate(names):
        cx = L + j * cell + cell / 2
        body.append(f'<text x="{cx:.1f}" y="{top - 8}" transform="rotate(-45 {cx:.1f} {top - 8})" fill="{INK2}" font-size="11">{escape(n)}</text>')
    for cls, grp in groups:
        body.append(_text(8, ty + 10, cls, fill=INK, weight=700))
        ty += RH
        for sym in sorted({r.get("Element symbol", "") for r in grp}):
            body.append(_text(L - 12, ty + 10, sym, "end", fill=INK))
            for j, n in enumerate(names):
                hits = [r for r in grp if r.get("Element symbol", "") == sym and r.get("Sample") == n]
                xx = L + j * cell + 2
                if hits:
                    tip = "; ".join(f'identity {r.get("% Identity to reference", "n/a")}%, coverage {r.get("% Coverage of reference", "n/a")}%' for r in hits)
                    body.append(f'<rect x="{xx}" y="{ty}" width="{cell - 4}" height="{RH - 5}" rx="3" fill="{S1}"><title>{escape(n)}: {escape(sym)} ({escape(tip)})</title></rect>')
                else:
                    body.append(f'<rect x="{xx}" y="{ty}" width="{cell - 4}" height="{RH - 5}" rx="3" fill="#f1f0f6"><title>{escape(n)}: {escape(sym)} not reported</title></rect>')
            ty += RH
    return _svg(W, H, body, "AMRFinderPlus elements by sample")


def compare_chart(sum_rows: list[dict]) -> str:
    """Several samples: one small bar chart per metric from the bactopia-summary table."""
    metrics = [("Genome size (bp)", "assembler_total_contig_length"), ("N50 (bp)", "assembler_n50_contig_length"),
               ("Contigs", "assembler_total_contig"), ("Coverage (x)", "qc_final_coverage")]
    rows = [r for r in sum_rows if r.get("sample")]
    panels = [(lab, [(r["sample"], _f(r.get(col))) for r in rows]) for lab, col in metrics]
    panels = [(lab, vals) for lab, vals in panels if any(v is not None for _, v in vals)]
    if len(rows) < 2 or not panels:
        return ""
    names = [r["sample"] for r in rows]
    L, PW, GAP, RH = 12 + int(6.4 * max(len(n) for n in names)), 150, 64, 22
    W, H = L + len(panels) * (PW + GAP), 34 + RH * len(rows)
    body = []
    for i, n in enumerate(names):
        body.append(_text(L - 8, 34 + i * RH + 12, n, "end", fill=INK))
    for k, (lab, vals) in enumerate(panels):
        px = L + k * (PW + GAP)
        vmax = max(v for _, v in vals if v is not None) or 1
        body.append(_text(px, 16, lab, fill=INK, weight=700))
        body.append(f'<line x1="{px}" x2="{px}" y1="26" y2="{H - 2}" stroke="{GRID}"/>')
        for i, (n, v) in enumerate(vals):
            if v is None:
                continue
            y0, w = 34 + i * RH + 2, max(1.5, PW * v / vmax)
            r = min(4, w / 2)
            body.append(f'<path d="M{px},{y0} H{px + w - r:.1f} Q{px + w:.1f},{y0} {px + w:.1f},{y0 + r} V{y0 + 14 - r} '
                        f'Q{px + w:.1f},{y0 + 14} {px + w - r:.1f},{y0 + 14} H{px} Z" fill="{S1}"><title>{escape(n)}: {lab} {_n(v)}</title></path>')
            body.append(_text(px + w + 5, y0 + 11, _short(v) if v >= 1e4 else _n(v), size=10))
    return _svg(W, H, body, "Assembly and coverage values by sample")


# ------------------------------------------------------------------ entry point
def build(outdir: Path, names: list[str], sum_rows: list[dict], amr: dict, qc: dict, dest: Path) -> dict:
    """Draw every chart the outputs allow, write the SVG files to dest, return them for the template."""
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.glob("*.svg"):
        old.unlink()
    written: list[str] = []

    def keep(stem: str, svg: str) -> str:
        if svg:
            (dest / f"{stem}.svg").write_text(svg, encoding="utf-8")
            written.append(f"{stem}.svg")
        return svg

    samples = []
    for n in names:
        rq = read_qc(outdir, n)
        lengths = contig_lengths(outdir, n)
        entry = {"sample": n,
                 "lengths": keep(f"{n}_read_length", length_chart(rq)),
                 "quality": keep(f"{n}_read_quality", quality_chart(rq)),
                 "nx": keep(f"{n}_assembly_nx", nx_chart(lengths)),
                 "n_contigs": len(lengths), "read_files": ", ".join(rq["final"]) or ""}
        if entry["lengths"] or entry["quality"] or entry["nx"]:
            samples.append(entry)
    tracks = {s["sample"]: keep(f"{s['sample']}_qualibact", track_chart(s)) for s in qc.get("samples", [])}
    rows = amr.get("rows", [])
    amr_names = [n for n in names if n in amr.get("searched", [])]
    amr_svg, amr_only = "", False
    if rows:
        # More than AMR_MAX records do not fit on one page: the chart then shows the records of type
        # AMR only; virulence and stress records stay in the table.
        chart_rows, amr_only = rows, False
        if len(amr_names) == 1 and len(rows) > AMR_MAX:
            sub = [r for r in rows if (r.get("Type") or "").upper() == "AMR"]
            if sub:
                chart_rows, amr_only = sub, True
        amr_svg = keep("amr", amr_identity_chart(chart_rows) if len(amr_names) == 1 else amr_matrix_chart(rows, amr_names))
    return {"samples": samples, "tracks": tracks, "amr": amr_svg, "amr_single": len(amr_names) == 1, "amr_only": amr_only, "amr_total": len(rows) if amr_names else 0,
            "compare": keep("sample_comparison", compare_chart(sum_rows)), "files": written}
