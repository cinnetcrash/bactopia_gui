"""Tests for sample grouping, the sample sheet and database delete safety."""
import gzip
import json
from pathlib import Path

import pytest

from bui import databases, env, runs, samples


def _fq(path: Path, read_len: int, header: str = "@r1"):
    with gzip.open(path, "wt") as fh:
        for i in range(20):
            fh.write(f"{header}{i}\n{'A' * read_len}\n+\n{'I' * read_len}\n")


@pytest.fixture
def reads(tmp_path):
    _fq(tmp_path / "iso1_S5_L001_R1_001.fastq.gz", 150)
    _fq(tmp_path / "iso1_S5_L001_R2_001.fastq.gz", 150)
    _fq(tmp_path / "iso2_1.fq.gz", 150)
    _fq(tmp_path / "iso2_2.fq.gz", 150)
    _fq(tmp_path / "bc13.fastq.gz", 4000, "@x runid=abc ch=1 ")
    _fq(tmp_path / "short.fastq.gz", 100)
    _fq(tmp_path / "hyb_R1.fastq.gz", 150)
    _fq(tmp_path / "hyb_R2.fastq.gz", 150)
    _fq(tmp_path / "hyb.fastq.gz", 5000)
    _fq(tmp_path / "lonely_R1.fastq.gz", 150)
    (tmp_path / "asm.fna.gz").write_bytes(gzip.compress(b">c1\nACGT\n"))
    (tmp_path / "plain.fastq").write_text("@r\nA\n+\nI\n")
    (tmp_path / "notes.txt").write_text("x")
    return tmp_path


def test_grouping(reads):
    res = samples.group_files([str(p) for p in reads.iterdir()])
    by = {s["sample"]: s for s in res["samples"]}
    assert by["iso1"]["runtype"] == "paired-end" and by["iso1"]["r2"].endswith("R2_001.fastq.gz")
    assert by["iso2"]["runtype"] == "paired-end"
    assert by["bc13"]["runtype"] == "ont" and by["bc13"]["ont"]
    assert by["short"]["runtype"] == "single-end" and by["short"]["se"]
    assert by["hyb"]["runtype"] == "hybrid" and by["hyb"]["ont"].endswith("hyb.fastq.gz")
    assert by["asm"]["runtype"] == "assembly"
    assert by["lonely"]["runtype"] == "single-end"  # mate missing -> not a pair
    reasons = {Path(s["path"]).name: s["reason"] for s in res["skipped"]}
    assert "plain.fastq" in reasons and "notes.txt" in reasons
    assert samples.validate_samples(res["samples"]) == []


def test_fofn_matches_bactopia_prepare_format(reads, tmp_path):
    res = samples.group_files([str(p) for p in reads.iterdir()])
    out = samples.write_fofn(res["samples"], tmp_path / "samples.txt", "Staphylococcus aureus", 2800000)
    lines = out.read_text().splitlines()
    assert lines[0].split("\t") == ["sample", "runtype", "genome_size", "species", "r1", "r2", "se", "ont", "assembly"]
    row = dict(zip(lines[0].split("\t"), next(l for l in lines if l.startswith("hyb\t")).split("\t")))
    assert row["runtype"] == "hybrid" and row["r1"] and row["r2"] and row["ont"] and not row["se"]
    assert all(len(l.split("\t")) == 9 for l in lines)


def test_validation_errors(tmp_path):
    bad = [{"sample": "a b", "runtype": "paired-end", "r1": "/nope_R1.fastq.gz", "r2": ""},
           {"sample": "x", "runtype": "ont", "ont": "/nope.fastq.gz"}, {"sample": "x", "runtype": "weird"}]
    errs = samples.validate_samples(bad)
    assert len(errs) >= 5


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(env, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(env, "DATA_DIR", tmp_path)
    monkeypatch.setattr(env, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(databases.jobs, "JOBS_DIR", tmp_path / "jobs")
    root = tmp_path / "dbs" / "root"
    root.mkdir(parents=True)
    env.save_config({"db_root": str(root), "links": {}, "results_root": str(tmp_path / "results")})
    return root


def test_delete_only_inside_db_root(cfg, tmp_path):
    target = cfg / "checkm2"
    target.mkdir()
    (target / "x.dmnd").write_text("x")
    (target / databases.MARKER).write_text(json.dumps({"container": "c"}))
    with pytest.raises(ValueError):
        databases.delete("checkm2", "wrong name")
    assert target.exists()
    databases.delete("checkm2", "CheckM2")
    assert not target.exists() and cfg.exists()


def test_delete_refuses_symlink_and_linked(cfg, tmp_path):
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "data").write_text("keep")
    (cfg / "gtdb").symlink_to(precious)
    with pytest.raises(ValueError):
        databases.delete("gtdb", "GTDB-Tk")
    assert (precious / "data").exists()
    databases.link("kraken2", str(precious))
    with pytest.raises(ValueError):
        databases.delete("kraken2", "Kraken2")
    databases.unlink("kraken2")
    assert (precious / "data").exists()


def test_delete_refuses_unsafe_root(cfg, monkeypatch):
    c = env.load_config()
    c["db_root"] = str(Path.home())
    env.save_config(c)
    (Path.home() / "checkm2").exists() or None
    with pytest.raises(ValueError):
        databases._delete_target("checkm2")


def test_slug_and_unique_names(cfg, tmp_path, reads):
    assert runs.slug("Köpek İzolatları 2026/1") == "Kopek_Izolatlari_2026_1"
    res = samples.group_files([str(reads / "iso2_1.fq.gz"), str(reads / "iso2_2.fq.gz")])
    payload = {"samples": res["samples"], "settings": {"title": "Deneme 1"}, "tools": []}
    plan = runs.build(payload)
    assert plan["errors"] == []
    assert plan["steps"][0]["cmd"][:2] == ["bactopia", "--samples"]
    assert plan["steps"][-1]["name"].startswith("Report")
    Path(plan["project_dir"]).mkdir(parents=True)
    (Path(plan["project_dir"]) / "f").write_text("x")
    assert any("already exists" in e for e in runs.build(payload)["errors"])
    with pytest.raises(ValueError):
        runs.build({"samples": res["samples"], "settings": {"title": ""}})
    # a tool that needs a database that is not installed is rejected
    plan = runs.build({"samples": res["samples"], "settings": {"title": "D2"}, "tools": [{"name": "checkm2"}]})
    assert any("database" in e for e in plan["errors"])


def test_qualibact_rule():
    from bui import qualibact as q
    b = {"FINAL_lower": 20000.0, "FINAL_upper": None, "WARN_lower": 23000.0, "WARN_upper": 370000.0}
    assert q.judge(15000, b)[0] == "FAIL"
    assert q.judge(20000, b)[0] == "WARN"          # FINAL bound is inclusive
    assert q.judge(23000, b)[0] == "PASS"          # WARN bound is inclusive
    assert q.judge(900000, b)[0] == "PASS"         # WARN upper ignored: no FINAL upper
    none = {"FINAL_lower": None, "FINAL_upper": None, "WARN_lower": 1.0, "WARN_upper": 2.0}
    assert q.judge(50, none)[0] == "NOT_EVALUATED"
    up = {"FINAL_lower": None, "FINAL_upper": 670.0, "WARN_lower": 68.0, "WARN_upper": 600.0}
    assert [q.judge(v, up)[0] for v in (10, 600, 601, 670, 671)] == ["PASS", "PASS", "WARN", "WARN", "FAIL"]


def test_qualibact_evaluate(tmp_path, monkeypatch):
    from bui import qualibact as q
    # made-up thresholds: the real export is downloaded by install.sh and is not part of the repository
    ref = tmp_path / "ref"; ref.mkdir()
    rows = [("Genome_Size", 4500000, 5900000, 4600000, 5600000), ("GC_Content", 50, 51.2, 50.3, 51),
            ("N50", 20000, "", 30000, ""), ("no_of_contigs", "", 600, "", 400),
            ("Completeness_Specific", 95, "", 99, "")]
    (ref / "t.csv").write_text("species,scheme,metric,FINAL_lower,FINAL_upper,WARN_lower,WARN_upper\n" + "".join(
        f"Escherichia coli,qualibact-v1.0,{m},{a},{b},{c},{d}\n" for m, a, b, c, d in rows))
    (ref / "i.json").write_text('{"species": [{"name": "Escherichia coli", "preferred_scheme": "qualibact-v1.0"}]}')
    monkeypatch.setattr(q, "THRESHOLDS", ref / "t.csv"); monkeypatch.setattr(q, "INDEX", ref / "i.json")
    d = tmp_path / "S1" / "main" / "assembler"
    d.mkdir(parents=True)
    cols = ["sample", "total_contig", "total_contig_length", "max_contig_length", "n50_contig_length",
            "contig_percent_c", "contig_percent_g"]
    (d / "S1.tsv").write_text("\t".join(cols) + "\n" + "\t".join(["S1", "700", "5000000", "300000", "50000", "25.3", "25.3"]) + "\n")
    res = q.evaluate(tmp_path, ["S1"], {}, "Escherichia coli", [])["samples"][0]
    by = {m["metric"]: m["status"] for m in res["metrics"]}
    assert res["status"] == "FAIL" and by["Contigs"] == "FAIL" and by["Genome size (bp)"] == "PASS"
    assert by["Completeness (%)"] == "NOT_EVALUATED"
    long = q.evaluate(tmp_path, ["S1"], {"S1": "ont"}, "Escherichia coli", [])["samples"][0]
    assert long["status"] == "PASS"                # contig count is not applied to long reads
    unknown = q.evaluate(tmp_path, ["S1"], {}, "Candidatus Portiera aleyrodidarum", [])["samples"][0]
    assert unknown["status"] == "NOT_EVALUATED" and not unknown["metrics"]


def test_figures(tmp_path):
    import gzip, json
    from bui import figures as f
    a = tmp_path / "S1" / "main" / "assembler"; a.mkdir(parents=True)
    with gzip.open(a / "S1.fna.gz", "wt") as fh:
        fh.write(">c1\n" + "A" * 600 + "\n>c2\n" + "C" * 300 + "\n>c3\n" + "G" * 100 + "\n")
    q = tmp_path / "S1" / "main" / "qc" / "supplemental"; q.mkdir(parents=True)
    for stage in ("original", "final"):
        (q / f"S1_R1-{stage}.json").write_text(json.dumps(
            {"read_lengths": {"100": 5, "150": 20}, "per_base_quality": {str(i): 35 - i / 10 for i in range(1, 151)}}))
    assert f.contig_lengths(tmp_path, "S1") == [600, 300, 100]
    assert "N50 600 bp" in f.nx_chart([600, 300, 100])
    amr = {"rows": [{"Sample": "S1", "Element symbol": "blaZ", "Class": "BETA-LACTAM", "Type": "AMR",
                     "% Identity to reference": "99.5", "% Coverage of reference": "100"}], "searched": ["S1"]}
    qc = {"samples": [{"sample": "S1", "metrics": [{"metric": "Contigs", "status": "WARN", "num": 200.0, "final": "", "warn": "",
          "bounds": {"FINAL_lower": None, "FINAL_upper": 260.0, "WARN_lower": None, "WARN_upper": 170.0}}]}]}
    out = f.build(tmp_path, ["S1"], [], amr, qc, tmp_path / "figs")
    assert out["samples"][0]["nx"] and out["samples"][0]["quality"] and out["samples"][0]["lengths"]
    assert "blaZ" in out["amr"] and "warn" in out["tracks"]["S1"] and len(out["files"]) == 5
    two = f.amr_matrix_chart(amr["rows"], ["S1", "S2"])
    assert "S2: blaZ not reported" in two


def test_accfix(tmp_path):
    from bui import accfix
    f = tmp_path / "lookup-accessions.txt"
    f.write_text("accession\truntype\tspecies\tgenome_size\nSRX1\tont\tSalmonella enterica subsp. enterica\t0\n")
    rows = accfix.patch(str(f), "Salmonella enterica", "4800000")
    assert rows[0] == {"accession": "SRX1", "runtype": "ont", "species": "Salmonella enterica",
                       "genome_size": "4800000"}
    assert f.read_text().splitlines()[1] == "SRX1\tont\tSalmonella enterica\t4800000"
    accfix.patch(str(f))                      # nothing given: the looked-up values stay
    assert "ont\tSalmonella enterica\t4800000" in f.read_text()


def test_request_guard():
    import app as a
    c = a.app.test_client()
    js = {"Content-Type": "application/json"}
    ok = c.post("/api/samples/group", data='{"files": []}', headers={**js, "Origin": "http://localhost"})
    assert ok.status_code == 200
    # another web site: wrong origin, or a content type that needs no preflight
    assert c.post("/api/samples/group", data='{"files": []}',
                  headers={**js, "Origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/samples/group", data='{"files": []}', headers={"Content-Type": "text/plain"}).status_code == 415
    assert c.get("/api/system", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    # DNS rebinding: a foreign name pointing at 127.0.0.1
    assert c.get("/api/browse", headers={"Host": "evil.example:8765"}).status_code == 403
    assert "default-src 'self'" in c.get("/").headers["Content-Security-Policy"]
