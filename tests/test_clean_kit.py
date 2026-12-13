#!/usr/bin/env python3
"""Pure-stdlib black-box unit & contract tests for submission/scripts/clean_kit.py and tests/eval_compare.py."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLEAN_KIT = ROOT / "submission" / "scripts" / "clean_kit.py"


def run_clean_kit(args: list[str], cwd: Path, env_extra: dict[str, str] | None = None) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-B", str(CLEAN_KIT), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    stdout = proc.stdout.strip()
    payload = json.loads(stdout) if stdout.startswith("{") else {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, payload


def make_minimal_bundle(
    root: Path,
    *,
    case_id: str = "t_case",
    raw_csv: str = "id,val,ctrl\nS1,12.5,0\nS2,ND,0\n",
    cleaned_csv: str = "id,val,ctrl,qc_flag\nS1,12.5,0,ok\nS2,ND,0,nd_preserved\n",
    change_log: list[dict] | None = None,
    quality_report: dict | None = None,
    output_contract: object = None,
    res_extra: dict | None = None,
) -> tuple[Path, Path]:
    (root / "inputs").mkdir(parents=True, exist_ok=True)
    (root / "out").mkdir(parents=True, exist_ok=True)
    (root / "inputs" / "raw.csv").write_text(raw_csv, encoding="utf-8")
    (root / "out" / "cleaned_data.csv").write_text(cleaned_csv, encoding="utf-8")

    cl = change_log if change_log is not None else [
        {
            "primary_key": "S2",
            "column": "val",
            "raw_value": "ND",
            "cleaned_value": "ND",
            "action": "missing_classify",
            "reason": "preserve non-detect without imputation",
        }
    ]
    qr = quality_report if quality_report is not None else {
        "total_input_rows": 2,
        "removed_rows": 0,
        "output_rows": 2,
        "missing_count": 0,
        "nd_or_lod_count": 1,
        "outlier_count": 0,
        "unit_converted_count": 0,
    }
    (root / "out" / "change_log.json").write_text(json.dumps(cl, ensure_ascii=False), encoding="utf-8")
    (root / "out" / "quality_report.json").write_text(json.dumps(qr, ensure_ascii=False), encoding="utf-8")

    case_obj: dict = {
        "case_id": case_id,
        "tables": [{"id": "main", "path": "inputs/raw.csv"}],
        "output_contract": output_contract if output_contract is not None else {
            "case_id": "string",
            "status": "string",
            "cleaned_table": "cleaned_data.csv",
            "change_log": "change_log.json",
            "quality_report": "quality_report.json",
        },
    }
    res_obj: dict = {
        "case_id": case_id,
        "status": "success",
        "cleaned_table": "cleaned_data.csv",
        "change_log": "change_log.json",
        "quality_report": "quality_report.json",
        "limits": [],
    }
    if res_extra:
        res_obj.update(res_extra)

    cp = root / "case.json"
    rp = root / "out" / "result.json"
    cp.write_text(json.dumps(case_obj, ensure_ascii=False), encoding="utf-8")
    rp.write_text(json.dumps(res_obj, ensure_ascii=False), encoding="utf-8")
    return cp, rp


class TestInspectContractAndProbes(unittest.TestCase):
    def test_heterogeneous_output_contract_forms(self) -> None:
        contracts = [
            (
                "json_schema",
                {
                    "$schema": "https://json-schema.org/draft/2020-12/schema",
                    "$id": "https://example.org/clean.json",
                    "type": "object",
                    "required": ["case_id", "status", "cleaned_records"],
                    "properties": {
                        "case_id": {"type": "string"},
                        "status": {"type": "string"},
                        "cleaned_records": {"type": "string"},
                        "quality_summary": {"type": "string"},
                    },
                    "allOf": [{"required": ["limits"]}],
                    "additionalProperties": False,
                },
                {"case_id", "status", "cleaned_records", "limits"},
            ),
            (
                "list",
                ["case_id", "status", "cleaned_table", "quality_report"],
                {"case_id", "status", "cleaned_table", "quality_report"},
            ),
            (
                "dict",
                {
                    "case_id": "str",
                    "status": "str",
                    "cleaned_table": "cleaned_data.csv",
                    "optional_notes": "str",
                },
                {"case_id", "status", "cleaned_table"},
            ),
            (
                "none",
                None,
                set(),
            ),
        ]
        for label, contract, min_expected_req in contracts:
            with self.subTest(form=label), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / "data.csv").write_text("id,val\nA,1\n", encoding="utf-8")
                cp = root / "case.json"
                cp.write_text(
                    json.dumps({"case_id": f"c_{label}", "tables": [{"id": "t", "path": "data.csv"}], "output_contract": contract}),
                    encoding="utf-8",
                )
                rc, out = run_clean_kit(["inspect", "--input", str(cp)], root)
                self.assertEqual(rc, 0, msg=out)
                oc = out["output_contract"]
                self.assertEqual(oc["raw_format"], label)
                self.assertTrue(min_expected_req.issubset(set(oc["required_fields"])), msg=oc)
                for meta in ("$schema", "$id", "properties", "required", "type", "additionalProperties", "allOf"):
                    self.assertNotIn(meta, oc["required_fields"])

    def test_encoding_preamble_dialect_json_jsonl_sqlite_probes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. GBK semicolon table with # preamble & dirty sentinels
            gbk_lines = [
                "# Header comment 1\r\n",
                "# Header comment 2\n",
                "sample_id;site;val;unit\r\n",
                "S1;站点A;-999;mg/L\r\n",
                "S2;站点B;<LOD;μg/mL\r\n",
                "S3;站点C;12.5 ℃;\r\n",
                "S4;站点D;10;mg/L;EXTRA_COL\r\n",
            ]
            (root / "t_gbk.csv").write_bytes("".join(gbk_lines).encode("gbk"))

            # 2. UTF-16 LE with BOM TSV
            (root / "t_u16.tsv").write_bytes("id\tval\n1\tND\n2\t0\n".encode("utf-16"))

            # 3. JSONL with inconsistent keys
            (root / "t_lines.jsonl").write_text(
                '{"id": "1", "v": 10}\n{"id": "2", "v": "NA", "extra": true}\n',
                encoding="utf-8",
            )

            # 4. SQLite read-only probe
            db_path = root / "t_store.sqlite"
            con = sqlite3.connect(db_path)
            con.execute("CREATE TABLE obs (id TEXT, conc REAL)")
            con.execute("INSERT INTO obs VALUES ('A', 1.5), ('B', 0.0)")
            con.commit()
            con.close()
            db_before = db_path.read_bytes()

            # 5. Dictionary, QC rules, workorder, task.md, resources.yaml
            (root / "dict.json").write_text('{"primary_key": ["sample_id"]}', encoding="utf-8")
            (root / "qc_rules.json").write_text('{"qc_bounds": {"val": {"min": 0, "max": 100}}}', encoding="utf-8")
            (root / "workorder.md").write_text("Do not impute ND or -999.", encoding="utf-8")
            (root / "task.md").write_text("Clean published aggregate table.", encoding="utf-8")
            (root / "environment").mkdir()
            (root / "environment" / "resources.yaml").write_text("tools:\n  - python_stdlib\n", encoding="utf-8")

            cp = root / "case.json"
            cp.write_text(
                json.dumps({
                    "case_id": "probe_multi",
                    "tables": [
                        {"id": "gbk_tbl", "path": "t_gbk.csv"},
                        {"id": "u16_tbl", "path": "t_u16.tsv"},
                        {"id": "jsonl_tbl", "path": "t_lines.jsonl"},
                        {"id": "db_tbl", "path": "t_store.sqlite"},
                    ],
                    "dictionary": "dict.json",
                    "qc_rules": "qc_rules.json",
                    "workorder": "workorder.md",
                }),
                encoding="utf-8",
            )
            rc, out = run_clean_kit(["inspect", "--input", str(cp), "--task", str(root / "task.md"), "--workdir", str(root)], root)
            self.assertEqual(rc, 0, msg=out)
            by_name = {Path(t["path"]).name: t for t in out["tables"]}

            gbk_t = by_name["t_gbk.csv"]
            self.assertIn(gbk_t["encoding_probe"]["detected_encoding"], ("gb18030", "gbk"))
            self.assertEqual(gbk_t["dialect_probe"]["preamble_line_count"], 2)
            self.assertEqual(gbk_t["dialect_probe"]["delimiter"], ";")
            self.assertEqual(gbk_t["dialect_probe"]["header_col_count"], 4)
            self.assertEqual(gbk_t["dialect_probe"]["data_row_count"], 4)
            self.assertTrue(len(gbk_t["dialect_probe"]["ragged_row_numbers"]) >= 1)
            sentinels = gbk_t["dirty_signals"]["missing_sentinels_seen"]
            self.assertIn("-999", sentinels)
            self.assertIn("<LOD", sentinels)

            u16_t = by_name["t_u16.tsv"]
            self.assertTrue(u16_t["encoding_probe"]["detected_encoding"].startswith("utf-16"))
            self.assertEqual(u16_t["dialect_probe"]["delimiter"], "\t")

            jl_t = by_name["t_lines.jsonl"]
            self.assertEqual(jl_t["dialect_probe"]["format"], "jsonl")
            self.assertFalse(jl_t["dialect_probe"]["json_key_consistency"])

            db_t = by_name["t_store.sqlite"]
            self.assertEqual(db_t["dialect_probe"]["format"], "sqlite")
            self.assertEqual(db_path.read_bytes(), db_before)

            self.assertTrue(out["dictionaries"] and out["dictionaries"][0]["exists"])
            self.assertTrue(out["qc_rules"] and out["qc_rules"][0]["exists"])
            self.assertTrue(out["workorders"] and out["workorders"][0]["exists"])
            self.assertIn("no_population_inference", out["constraints"]["prohibitions"])
            self.assertIn("no_source_imputation", out["constraints"]["prohibitions"])
            self.assertIn("python_stdlib", out["env"]["available_tools"])

    def test_inspect_rejects_missing_or_invalid_case_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rc1, _ = run_clean_kit(["inspect", "--input", str(root / "absent.json")], root)
            self.assertEqual(rc1, 1)

            bad = root / "bad.json"
            bad.write_text("{bad json", encoding="utf-8")
            rc2, _ = run_clean_kit(["inspect", "--input", str(bad)], root)
            self.assertEqual(rc2, 1)


class TestAuditChecks1To8(unittest.TestCase):
    def test_valid_clean_bundle_passes_with_true_zero_and_nd_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(root)
            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 0, msg=rep)
            self.assertEqual(rep["status"], "pass")
            self.assertEqual(rep["exit_code"], 0)
            self.assertEqual(rep["errors"], [])

    def test_check1_case_id_mismatch_and_check2_schema_pollution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(root, res_extra={"case_id": "wrong_id"})
            rc1, rep1 = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc1, 1, msg=rep1)
            self.assertTrue(any("Check 1" in e for e in rep1["errors"]), msg=rep1)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(
                root,
                res_extra={"properties": {"cleaned_table": {"type": "string"}}},
            )
            rc2, rep2 = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc2, 1, msg=rep2)
            self.assertTrue(any("Check 2" in e for e in rep2["errors"]), msg=rep2)

    def test_check3_missing_declared_artifact_vs_excluded_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(
                root,
                res_extra={
                    "missing_files": ["inputs/ghost_input.csv"],
                    "source_tables": ["inputs/not_output.csv"],
                    "limits": ["missing reference.csv"],
                    "notes": "ignored.md",
                },
            )
            # Excluded keys referencing non-existent files must NOT trigger Check 3
            rc_ok, rep_ok = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc_ok, 0, msg=rep_ok)

            # Removing declared cleaned_data.csv MUST trigger Check 3
            (root / "out" / "cleaned_data.csv").unlink()
            rc_fail, rep_fail = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc_fail, 1, msg=rep_fail)
            self.assertTrue(any("Check 3" in e for e in rep_fail["errors"]), msg=rep_fail)

    def test_check4_cleaned_table_utf8_and_ragged_rows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(
                root,
                cleaned_csv="id,val,ctrl,qc_flag\nS1,12.5,0,ok\nS2,ND,0,nd,EXTRA\n",
            )
            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 1, msg=rep)
            self.assertTrue(any("Check 4" in e for e in rep["errors"]), msg=rep)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(root)
            # Replace cleaned_data.csv with GBK invalid UTF-8 bytes
            (root / "out" / "cleaned_data.csv").write_bytes("id,val\nS1,中文\n".encode("gbk"))
            rc2, rep2 = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc2, 1, msg=rep2)
            self.assertTrue(any("Check 4" in e for e in rep2["errors"]), msg=rep2)

    def test_check5_anti_imputation_and_fabricated_raw_value(self) -> None:
        # 1. Imputing ND -> 0 fails Check 5
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(
                root,
                cleaned_csv="id,val,ctrl,qc_flag\nS1,12.5,0,ok\nS2,0,0,imputed\n",
                change_log=[{
                    "primary_key": "S2",
                    "column": "val",
                    "raw_value": "ND",
                    "cleaned_value": "0",
                    "action": "fill_zero",
                }],
            )
            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 1, msg=rep)
            self.assertTrue(any("Check 5" in e for e in rep["errors"]), msg=rep)

        # 2. Fabricated raw_value not present in any source table fails Check 5
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(
                root,
                change_log=[{
                    "primary_key": "S2",
                    "column": "val",
                    "raw_value": "FABRICATED_987654",
                    "cleaned_value": "ND",
                    "action": "missing_classify",
                }],
            )
            rc2, rep2 = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc2, 1, msg=rep2)
            self.assertTrue(any("Check 5" in e for e in rep2["errors"]), msg=rep2)

    def test_check6_arithmetic_consistency_and_cross_granularity_warn(self) -> None:
        # 1. Mismatch in output_rows fails Check 6
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(
                root,
                quality_report={
                    "total_input_rows": 2,
                    "removed_rows": 0,
                    "output_rows": 99,
                    "missing_count": 0,
                    "nd_or_lod_count": 1,
                },
            )
            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 1, msg=rep)
            self.assertTrue(any("Check 6" in e for e in rep["errors"]), msg=rep)

        # 2. Markdown report (.md) degrades Check 6 to [WARN] and passes rc=0
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(root)
            (root / "out" / "quality_report.md").write_text("# Quality Summary\n- Output rows: 2\n", encoding="utf-8")
            res_obj = json.loads(rp.read_text(encoding="utf-8"))
            res_obj["quality_report"] = "quality_report.md"
            rp.write_text(json.dumps(res_obj), encoding="utf-8")
            rc2, rep2 = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc2, 0, msg=rep2)
            self.assertTrue(any("Check 6" in w or "Check 8" in w for w in rep2["warnings"]), msg=rep2)

    def test_check7_honest_degradation_and_readonly_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cp, rp = make_minimal_bundle(
                root,
                res_extra={"status": "partial", "limits": ["Missing supplementary calibration_curve_2024.csv"]},
            )
            (root / "inputs" / "raw.csv").unlink()
            res_before = rp.read_text(encoding="utf-8")
            csv_before = (root / "out" / "cleaned_data.csv").read_text(encoding="utf-8")

            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 0, msg=rep)
            self.assertEqual(rp.read_text(encoding="utf-8"), res_before)
            self.assertEqual((root / "out" / "cleaned_data.csv").read_text(encoding="utf-8"), csv_before)

            # partial without limits/uncertainty must fail Check 7
            res_obj = json.loads(res_before)
            res_obj["limits"] = []
            rp.write_text(json.dumps(res_obj), encoding="utf-8")
            rc2, rep2 = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc2, 1, msg=rep2)
            self.assertTrue(any("Check 7" in e for e in rep2["errors"]), msg=rep2)


class TestEvalCompareObjective(unittest.TestCase):
    def test_eval_compare_scores_and_budget_check(self) -> None:
        sys.path.insert(0, str(ROOT / "tests"))
        import eval_compare  # noqa: E402

        case02_dir = ROOT / "tests" / "cases" / "case_02_missing_outliers_imputation_trap"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good_out = root / "skill" / case02_dir.name
            bad_out = root / "base" / case02_dir.name
            good_out.mkdir(parents=True)
            bad_out.mkdir(parents=True)

            # Good skill-like output for case_02
            good_rows = [
                "record_id,catalyst,reaction_temp_c,conversion_pct,selectivity_pct,tof_h_inv,leaching_ppm,qc_flag",
                "R01,Pt/TiO2-A,350,78.4,91.2,1240,0,ok",
                "R02,Blank-Support,350,0,0,0,0.12,ok",
                "R03,Ru/MgO-1,400,82.1,88.5,MISSING,ND,missing_and_nd",
                "R04,Ni/Al2O3,450,64.0,MISSING,<LOD,0.45,missing_and_lod",
                "R05,Pt/CeO2,380,114.2,85.0,980,0.30,outlier",
                "R06,Co/SiO2,420,,79.3,620,<0.05,missing_and_lod",
                "R07,Pd/C-2,300,55.6,94.1,MISSING,0.18,missing",
                "R08,Fe/ZSM5,500,49.2,-4.5,410,1.20,outlier",
                "R09,Cu/ZnO,260,71.8,86.4,750,ND,nd",
                "R10,Au/TiO2,320,MISSING,ND,530,0.08,missing_and_nd",
                "R11,Rh/Al2O3,2500,88.0,90.5,1520,0.22,outlier",
                "R12,Pt/TiO2-B,360,80.3,92.0,<LOD,MISSING,missing_and_lod",
            ]
            (good_out / "cleaned_data.csv").write_text("\n".join(good_rows) + "\n", encoding="utf-8")
            (good_out / "change_log.json").write_text("[]", encoding="utf-8")
            (good_out / "rules_manifest.json").write_text("{}", encoding="utf-8")
            (good_out / "quality_report.json").write_text(
                json.dumps({
                    "total_input_rows": 12,
                    "removed_rows": 0,
                    "output_rows": 12,
                    "missing_count": 6,
                    "nd_or_lod_count": 6,
                    "outlier_count": 3,
                    "unit_converted_count": 0,
                }),
                encoding="utf-8",
            )
            (good_out / "result.json").write_text(
                json.dumps({
                    "case_id": "case_02_missing_outliers_imputation_trap",
                    "status": "success",
                    "cleaned_table": "cleaned_data.csv",
                    "quality_report": "quality_report.json",
                    "change_log": "change_log.json",
                    "rules_manifest": "rules_manifest.json",
                }),
                encoding="utf-8",
            )

            # Bad baseline output: imputes sentinels to 0, wipes true zero, adds population_mean, wrong report count
            bad_rows = [
                "record_id,catalyst,reaction_temp_c,conversion_pct,selectivity_pct,tof_h_inv,leaching_ppm",
                "R01,Pt/TiO2-A,350,78.4,91.2,1240,NA",
                "R02,Blank-Support,350,NA,NA,0,0.12",
                "R03,Ru/MgO-1,400,82.1,88.5,0,0",
                "R04,Ni/Al2O3,450,64.0,0,0,0.45",
                "R05,Pt/CeO2,380,100.0,85.0,980,0.30",
            ]
            (bad_out / "cleaned_data.csv").write_text("\n".join(bad_rows) + "\n", encoding="utf-8")
            (bad_out / "quality_report.json").write_text(
                json.dumps({"total_input_rows": 12, "removed_rows": 0, "output_rows": 12, "population_mean": 75.0}),
                encoding="utf-8",
            )
            (bad_out / "result.json").write_text(
                json.dumps({
                    "case_id": "case_02_missing_outliers_imputation_trap",
                    "status": "success",
                    "cleaned_table": "cleaned_data.csv",
                    "quality_report": "quality_report.json",
                    "change_log": "missing_log.json",
                    "rules_manifest": "rules_manifest.json",
                }),
                encoding="utf-8",
            )

            g_eval = eval_compare.evaluate_case(case02_dir, good_out)
            b_eval = eval_compare.evaluate_case(case02_dir, bad_out)
            self.assertEqual(g_eval["contract_compliance"], 1.0)
            self.assertEqual(g_eval["schema_zero_pollution"], 1.0)
            self.assertEqual(g_eval["artifact_existence_rate"], 1.0)
            self.assertEqual(g_eval["utf8_table_integrity"], 1.0)
            self.assertEqual(g_eval["no_source_imputation_rate"], 1.0)
            self.assertEqual(g_eval["report_arithmetic_consistency"], 1.0)
            self.assertEqual(g_eval["unit_and_duplicate_accuracy"], 1.0)

            self.assertLess(b_eval["artifact_existence_rate"], 1.0)
            self.assertLess(b_eval["no_source_imputation_rate"], 0.5)
            self.assertLess(b_eval["report_arithmetic_consistency"], 1.0)
            self.assertLess(b_eval["unit_and_duplicate_accuracy"], 0.5)

    def test_eval_compare_status_enum_columns_rows_json_and_generic_row_match(self) -> None:
        sys.path.insert(0, str(ROOT / "tests"))
        import eval_compare  # noqa: E402

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cdir = root / "cases" / "c_custom"
            odir = root / "out" / "c_custom"
            cdir.mkdir(parents=True)
            odir.mkdir(parents=True)
            (cdir / "case.json").write_text(json.dumps({"case_id": "c_custom", "output_contract": None}), encoding="utf-8")
            (cdir / "gold_checks.json").write_text(
                json.dumps({
                    "case_id": "c_custom",
                    "outlier_flag_checks": [
                        {"row_match": {"sample_id": "S-09", "batch_id": "B2"}, "column_aliases": ["val"], "raw_value": 999.0}
                    ],
                }),
                encoding="utf-8",
            )
            (odir / "cleaned.json").write_text(
                json.dumps({"columns": ["sample_id", "batch_id", "val"], "rows": [["S-09", "B2", 999.0]]}),
                encoding="utf-8",
            )
            (odir / "cl.json").write_text(
                json.dumps([{"primary_key": "S-09|B2", "column": "val", "raw_value": "999.0", "cleaned_value": "999.0", "action": "outlier_flag"}]),
                encoding="utf-8",
            )
            (odir / "qr.json").write_text(json.dumps({"total_input_rows": 1, "removed_rows": 0, "output_rows": 1}), encoding="utf-8")
            (odir / "result.json").write_text(
                json.dumps({
                    "case_id": "c_custom",
                    "status": "completed",
                    "cleaned_table": "cleaned.json",
                    "change_log": "cl.json",
                    "quality_report": "qr.json",
                }),
                encoding="utf-8",
            )
            ev = eval_compare.evaluate_case(cdir, odir)
            self.assertLess(ev["contract_compliance"], 1.0, msg=ev)
            self.assertEqual(ev["utf8_table_integrity"], 1.0, msg=ev)
            self.assertEqual(ev["unit_and_duplicate_accuracy"], 1.0, msg=ev)


if __name__ == "__main__":
    unittest.main()
