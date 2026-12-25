"""Reproducible offline benchmark: real executable naive baseline vs H-version Skill engine.
Dynamically generates UTF-16-LE BOM, GB18030, SQLite, and ragged-row fixtures in temp dirs
so the submission package stays 100% pure UTF-8 text while testing real-world fault tolerance.
"""
from __future__ import annotations
import csv, hashlib, json, sqlite3, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from delivery import build


def _make_cases(root: Path):
    cases = []
    # Case 1: Typographic scientific notation + zero sentinel guard + censored <LOD
    c1 = root / "bench_01_sci_and_zero_guard"
    (c1 / "in").mkdir(parents=True)
    (c1 / "in" / "data.csv").write_text("sample_id,val,unit\nS01,1.20×10⁻³,mg/L\nS02,0,µg/L\nS03,< 0.50,µg/L\n", encoding="utf-8")
    cases.append({
        "id": c1.name, "dir": c1, "key": "sample_id", "target_col": "val",
        "spec": {
            "input": ".", "sources": [{"path": "data.csv", "encoding": "utf-8", "sep": ",", "skip": 0}],
            "key": ["sample_id"], "keep": ["sample_id"],
            "fields": {"val": {"source": "val", "rule_id": "R1", "unit_column": "unit",
                               "units": {"mg/L": "1000", "µg/L": "1"}, "target_unit": "µg/L",
                               "digits": 2, "marks": {"0": "nd"}, "zero": "zero"}},
            "layout": "wide",
        },
        "expected": {"S01": ("1.20", "ok"), "S02": ("0.00", "zero"), "S03": ("", "below_lod")},
    })

    # Case 2: Affine uncertainty (C -> K) + cross-source decimal (dot vs comma)
    c2 = root / "bench_02_uncertainty_affine_and_cross_decimal"
    (c2 / "in").mkdir(parents=True)
    (c2 / "in" / "a.csv").write_text("id,temp\nA1,25.0 ± 0.5\n", encoding="utf-8")
    (c2 / "in" / "b.csv").write_text('id,temp\nB1,"25,0 ± 0,5"\n', encoding="utf-8")
    cases.append({
        "id": c2.name, "dir": c2, "key": "id", "target_col": "temp",
        "spec": {
            "input": ".",
            "sources": [{"path": "a.csv", "encoding": "utf-8", "sep": ",", "skip": 0, "decimal": "."},
                        {"path": "b.csv", "encoding": "utf-8", "sep": ",", "skip": 0, "decimal": ","}],
            "key": ["id"], "keep": ["id"],
            "fields": {"temp": {"source": "temp", "rule_id": "R2", "unit": "C", "target_unit": "K",
                                "scale": "1", "offset": "273.15", "digits": 2}},
            "layout": "wide",
        },
        "expected": {"A1": ("298.15 ± 0.50", "ok"), "B1": ("298.15 ± 0.50", "ok")},
    })

    # Case 3: Order-independent most_complete dedupe + ambiguous date isolation
    c3 = root / "bench_03_order_independent_dedupe_and_date"
    (c3 / "in").mkdir(parents=True)
    (c3 / "in" / "data.csv").write_text("id,dt,v\n001,2024/03/15,\n001,2024/03/15,10\n002,03/04/2024,5\n", encoding="utf-8")
    cases.append({
        "id": c3.name, "dir": c3, "key": "id", "target_col": "dt",
        "spec": {
            "input": ".", "sources": [{"path": "data.csv", "encoding": "utf-8", "sep": ",", "skip": 0}],
            "key": ["id"], "keep": ["id"],
            "dedupe": {"rule": "D_MC", "tie_breaker": "most_complete"},
            "fields": {"dt": {"source": "dt", "rule_id": "T1", "field_type": "date"},
                       "v": {"source": "v", "rule_id": "V1"}},
            "layout": "wide",
        },
        "expected": {"001": ("2024-03-15", "ok"), "002": ("", "review")},
    })

    # Case 4: Dynamic multi-format stress (UTF-16-LE BOM + GB18030 join_excess + SQLite)
    c4 = root / "bench_04_sqlite_utf16_gb18030_join_excess"
    (c4 / "in").mkdir(parents=True)
    (c4 / "in" / "utf16.tsv").write_bytes("id\tval\nU01\t12.5\n".encode("utf-16"))
    (c4 / "in" / "gb_split.csv").write_bytes("id,val\nG01,3,25\n".encode("gb18030"))
    db = sqlite3.connect(c4 / "in" / "lab.sqlite")
    db.execute("CREATE TABLE readings (id TEXT, val TEXT)")
    db.execute("INSERT INTO readings VALUES ('Q01', '7.50')")
    db.commit()
    db.close()
    cases.append({
        "id": c4.name, "dir": c4, "key": "id", "target_col": "val",
        "spec": {
            "input": ".",
            "sources": [
                {"path": "utf16.tsv", "encoding": "utf-16", "sep": "\t", "skip": 0, "decimal": "."},
                {"path": "gb_split.csv", "encoding": "gb18030", "sep": ",", "skip": 0, "decimal": ",", "join_excess": {"1": "val"}},
                {"path": "lab.sqlite", "table": "readings", "decimal": "."},
            ],
            "key": ["id"], "keep": ["id"],
            "fields": {"val": {"source": "val", "rule_id": "M1", "digits": 2}},
            "layout": "wide",
        },
        "expected": {"U01": ("12.50", "ok"), "G01": ("3.25", "ok"), "Q01": ("7.50", "ok")},
    })
    return cases


def run_naive_baseline(case):
    """Real executable naive script: stdlib utf-8 csv.DictReader + float() + first-wins dedupe."""
    inp = case["dir"] / "in"
    kcol, tcol = case["key"], case["target_col"]
    marks = case["spec"]["fields"][tcol].get("marks", {})
    units = case["spec"]["fields"][tcol].get("units", {})
    offset = float(case["spec"]["fields"][tcol].get("offset", 0) or 0)
    out = {}
    crashes = 0
    for src in case["spec"]["sources"]:
        p = inp / src["path"]
        if p.suffix == ".sqlite":
            crashes += 1
            continue
        try:
            with p.open("r", encoding="utf-8") as fh:
                for row in csv.DictReader(fh, delimiter=src.get("sep", ",")):
                    key = row.get(kcol, "")
                    if key in out:
                        continue  # naive first-wins dedupe
                    raw = (row.get(tcol) or "").strip()
                    if raw in marks:
                        out[key] = ("", marks[raw])
                        continue
                    if "±" in raw:
                        a, b = [x.strip() for x in raw.split("±", 1)]
                        try:
                            out[key] = (f"{float(a)+offset:.2f} ± {float(b)+offset:.2f}", "ok")
                        except ValueError:
                            out[key] = ("", "parse_error")
                        continue
                    if raw.startswith("<"):
                        out[key] = (raw.lstrip("< ").strip(), "imputed_lod")
                        continue
                    if case["spec"]["fields"][tcol].get("field_type") == "date":
                        out[key] = (raw.replace("/", "-"), "ok")
                        continue
                    try:
                        mult = float(units.get((row.get("unit") or "").strip(), 1))
                        out[key] = (f"{float(raw)*mult + offset:.2f}", "ok")
                    except ValueError:
                        out[key] = ("", "parse_error")
        except Exception:
            crashes += 1
    mismatches = sum(1 for k, exp in case["expected"].items() if out.get(k) != exp)
    return {"output": out, "crashes": crashes, "error_cells": mismatches}


def run():
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for case in _make_cases(Path(tmp)):
            cdir = case["dir"]
            inp, out, recheck = cdir / "in", cdir / "out", cdir / "recheck"
            sp = cdir / "clean-spec.json"
            sp.write_text(json.dumps(case["spec"], ensure_ascii=False, indent=2), encoding="utf-8")

            t0 = time.perf_counter()
            summary = build(sp, out, inp)
            skill_ms = round((time.perf_counter() - t0) * 1000, 2)

            with (out / "cleaned.csv").open(encoding="utf-8") as fh:
                actual = {r[case["key"]]: (r[case["target_col"]], r[case["target_col"] + "_flag"]) for r in csv.DictReader(fh)}
            skill_errors = sum(1 for k, exp in case["expected"].items() if actual.get(k) != exp)
            assert skill_errors == 0, f"Skill mismatch on {case['id']}: {actual} vs {case['expected']}"

            proc = subprocess.run([sys.executable, "-B", str(out / "reproduce_clean.py"), str(inp), str(recheck)], capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr
            h1 = hashlib.sha256((out / "cleaned.csv").read_bytes()).hexdigest()
            h2 = hashlib.sha256((recheck / "cleaned.csv").read_bytes()).hexdigest()
            assert h1 == h2, f"Reproduce hash mismatch on {case['id']}"

            naive = run_naive_baseline(case)
            results.append({
                "case": case["id"], "input_rows": summary["input_rows"], "output_rows": summary["output_rows"],
                "expected_cells": len(case["expected"]), "skill_error_cells": skill_errors,
                "skill_elapsed_ms": skill_ms, "reproduce_sha256_match": h1 == h2,
                "naive_error_cells": naive["error_cells"], "naive_file_crashes": naive["crashes"],
            })

    report = {
        "benchmark_version": "H2-executable",
        "total_cases": len(results),
        "skill_pass_count": sum(1 for r in results if r["skill_error_cells"] == 0),
        "total_expected_cells": sum(r["expected_cells"] for r in results),
        "skill_total_error_cells": sum(r["skill_error_cells"] for r in results),
        "naive_total_error_cells": sum(r["naive_error_cells"] for r in results),
        "naive_total_file_crashes": sum(r["naive_file_crashes"] for r in results),
        "cases": results,
    }
    if "--no-write" not in sys.argv:
        (ROOT / "benchmarks" / "compare_summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
