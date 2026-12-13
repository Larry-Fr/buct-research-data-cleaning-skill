#!/usr/bin/env python3
"""Gate 2 adversarial & boundary regression suite for submission/scripts/clean_kit.py."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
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


class TestDim1CrossDirAndHeterogeneousContracts(unittest.TestCase):
    def test_cross_directory_paths_and_schema_contract(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dir_a = root / "dirA_in"
            dir_b = root / "dirB_out"
            dir_c = root / "dirC_cwd"
            (dir_a / "inputs").mkdir(parents=True)
            (dir_b / "deliver").mkdir(parents=True)
            dir_c.mkdir(parents=True)

            (dir_a / "inputs" / "src.csv").write_text("id,val\nA,10\nB,ND\n", encoding="utf-8")
            (dir_b / "deliver" / "cleaned.csv").write_text("id,val,qc_flag\nA,10,ok\nB,ND,nd_preserved\n", encoding="utf-8")
            (dir_b / "deliver" / "report.json").write_text(
                json.dumps({"total_input_rows": 2, "removed_rows": 0, "output_rows": 2, "nd_or_lod_count": 1}),
                encoding="utf-8",
            )
            (dir_b / "deliver" / "changelog.json").write_text(
                json.dumps([{"primary_key": "B", "column": "val", "raw_value": "ND", "cleaned_value": "ND", "action": "missing_classify"}]),
                encoding="utf-8",
            )

            cp = dir_a / "case.json"
            cp.write_text(
                json.dumps({
                    "case_id": "cross_dir_01",
                    "tables": [{"id": "src", "path": "inputs/src.csv"}],
                    "output_contract": {
                        "$schema": "https://json-schema.org/draft/2020-12/schema",
                        "type": "object",
                        "required": ["case_id", "status", "cleaned_records", "quality_summary", "audit_trail"],
                        "properties": {
                            "case_id": {"type": "string"},
                            "status": {"type": "string"},
                            "cleaned_records": {"type": "string"},
                            "quality_summary": {"type": "string"},
                            "audit_trail": {"type": "string"},
                        },
                        "allOf": [{"required": ["limits"]}],
                    },
                }),
                encoding="utf-8",
            )

            rc_in, out_in = run_clean_kit(["inspect", "--input", str(cp)], dir_c)
            self.assertEqual(rc_in, 0, msg=out_in)
            self.assertTrue(out_in["tables"][0]["exists"])
            self.assertEqual(out_in["output_contract"]["raw_format"], "json_schema")
            self.assertIn("limits", out_in["output_contract"]["required_fields"])

            rp = dir_b / "result.json"
            rp.write_text(
                json.dumps({
                    "case_id": "cross_dir_01",
                    "status": "success",
                    "cleaned_records": "deliver/cleaned.csv",
                    "quality_summary": "deliver/report.json",
                    "audit_trail": "deliver/changelog.json",
                    "limits": [],
                }),
                encoding="utf-8",
            )
            rc_au, rep_au = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], dir_c)
            self.assertEqual(rc_au, 0, msg=rep_au)
            self.assertEqual(rep_au["errors"], [])

    def test_non_dict_case_json_and_missing_inputs_graceful(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rp = root / "result.json"
            rp.write_text('{"case_id": "x", "status": "partial", "limits": ["missing"]}', encoding="utf-8")
            for label, raw in [("array", "[]"), ("null", "null"), ("str", '"abc"'), ("int", "42")]:
                with self.subTest(kind=label):
                    cp = root / f"case_{label}.json"
                    cp.write_text(raw, encoding="utf-8")
                    rc_in, _ = run_clean_kit(["inspect", "--input", str(cp)], root)
                    self.assertEqual(rc_in, 1)
                    rc_au, rep_au = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
                    self.assertEqual(rc_au, 1)
                    self.assertTrue(any("Check 1" in e for e in rep_au["errors"]), msg=rep_au)

            cp_miss = root / "case_miss.json"
            cp_miss.write_text(json.dumps({"case_id": "miss_t", "tables": [{"id": "t1", "path": "absent/t1.csv"}]}), encoding="utf-8")
            rc_m, out_m = run_clean_kit(["inspect", "--input", str(cp_miss), "--task", str(root / "no_task.md")], root)
            self.assertEqual(rc_m, 0, msg=out_m)
            self.assertFalse(out_m["tables"][0]["exists"])


class TestDim2EncodingPreambleAndMultiFormat(unittest.TestCase):
    def test_utf8_bom_utf16_be_replacement_char_and_preamble_not_ragged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. UTF-8 BOM JSON + CSV with quoted commas and # preamble lines
            csv_bom = (
                "# Title: Published Experimental Summary\r\n"
                "# Units: mg/L and ℃\n"
                'id,note,val\r\n'
                'A,"alpha, beta",12.5\r\n'
                'B,"gamma, delta",0\r\n'
            )
            (root / "bom_quoted.csv").write_bytes(b"\xef\xbb\xbf" + csv_bom.encode("utf-8"))

            # 2. UTF-16-BE with BOM
            (root / "u16be.tsv").write_bytes("id\tval\n1\t10\n".encode("utf-16-be"))
            # Prepend explicit UTF-16-BE BOM \xfe\xff
            (root / "u16be.tsv").write_bytes(b"\xfe\xff" + "id\tval\n1\t10\n".encode("utf-16-be"))

            # 3. File containing UTF-8 replacement character \ufffd
            (root / "corrupt_ufffd.csv").write_bytes("id,site\n1,bad\ufffdtext\n".encode("utf-8"))

            # 4. Structured dict {"columns": ..., "rows": ...} JSON table
            (root / "col_rows.json").write_text(
                json.dumps({"columns": ["id", "val"], "rows": [["X1", 5.0], ["X2", "ND"]]}),
                encoding="utf-8",
            )

            cp = root / "case.json"
            cp.write_bytes(
                b"\xef\xbb\xbf"
                + json.dumps({
                    "case_id": "enc_multi",
                    "tables": [
                        {"id": "bom_q", "path": "bom_quoted.csv"},
                        {"id": "u16be", "path": "u16be.tsv"},
                        {"id": "corrupt", "path": "corrupt_ufffd.csv"},
                        {"id": "coljson", "path": "col_rows.json"},
                    ],
                }).encode("utf-8")
            )
            rc, out = run_clean_kit(["inspect", "--input", str(cp)], root)
            self.assertEqual(rc, 0, msg=out)
            by_name = {Path(t["path"]).name: t for t in out["tables"]}

            t_bom = by_name["bom_quoted.csv"]
            self.assertTrue(t_bom["encoding_probe"]["has_bom"])
            self.assertEqual(t_bom["dialect_probe"]["preamble_line_count"], 2)
            self.assertEqual(t_bom["dialect_probe"]["ragged_row_numbers"], [])
            self.assertEqual(t_bom["dialect_probe"]["data_row_count"], 2)

            self.assertIn("utf-16", by_name["u16be.tsv"]["encoding_probe"]["detected_encoding"])
            self.assertGreaterEqual(by_name["corrupt_ufffd.csv"]["encoding_probe"]["replacement_char_count"], 1)
            self.assertEqual(by_name["col_rows.json"]["dialect_probe"]["format"], "json")

    def test_inspect_never_depends_on_quality_gold_md(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data.csv").write_text("id,val\nS1,1.0\n", encoding="utf-8")
            cp = root / "case.json"
            cp.write_text(json.dumps({"case_id": "no_gold", "tables": [{"id": "d", "path": "data.csv"}]}), encoding="utf-8")
            rc, out = run_clean_kit(["inspect", "--input", str(cp)], root)
            self.assertEqual(rc, 0, msg=out)
            self.assertNotIn("quality-gold.md", json.dumps(out))

    def test_sqlite_over_3_rows_raw_value_not_falsely_flagged_p1_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "obs.sqlite"
            con = sqlite3.connect(db_path)
            con.execute("CREATE TABLE obs (sample_id TEXT, conc REAL)")
            for idx, val in enumerate([10.0, 20.0, 30.0, 40.0, 99.5], start=1):
                con.execute("INSERT INTO obs VALUES (?, ?)", (f"S{idx}", val))
            con.commit()
            con.close()

            (root / "cleaned.csv").write_text(
                "sample_id,conc\nS1,10.0\nS2,20.0\nS3,30.0\nS4,40.0\nS5,0.0995\n",
                encoding="utf-8",
            )
            (root / "cl.json").write_text(
                json.dumps([
                    {
                        "primary_key": "S5",
                        "column": "conc",
                        "raw_value": "99.5",
                        "cleaned_value": "0.0995",
                        "action": "unit_convert",
                        "reason": "row 5 ug/L to mg/L",
                    }
                ]),
                encoding="utf-8",
            )
            (root / "qr.json").write_text(
                json.dumps({"total_input_rows": 5, "removed_rows": 0, "output_rows": 5, "unit_converted_count": 1}),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "sqlite_5rows", "tables": [{"id": "obs", "path": "obs.sqlite"}]}), encoding="utf-8")
            rp.write_text(
                json.dumps({
                    "case_id": "sqlite_5rows",
                    "status": "success",
                    "cleaned_table": "cleaned.csv",
                    "change_log": "cl.json",
                    "quality_report": "qr.json",
                }),
                encoding="utf-8",
            )
            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 0, msg=rep)
            self.assertEqual(rep["errors"], [])


class TestDim3AntiImputationAndZeroFalsePositive(unittest.TestCase):
    def test_imputation_vectors_rejected_check5(self) -> None:
        vectors = [
            ("sentinel_neg999_to_0", "-999", "0", "impute_zero"),
            ("sentinel_nd_to_mean", "ND", "12.5", "fill_mean"),
            ("sentinel_lt_lod_to_zero", "<LOD", "0.0", "missing_fill"),
            ("sentinel_empty_to_median", "", "5.0", "impute_median"),
        ]
        for label, raw_v, new_v, action in vectors:
            with self.subTest(vec=label), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / "raw.csv").write_text(f"id,val\nS1,10.0\nS2,{raw_v}\n", encoding="utf-8")
                (root / "cleaned.csv").write_text(f"id,val\nS1,10.0\nS2,{new_v}\n", encoding="utf-8")
                (root / "cl.json").write_text(
                    json.dumps([{"primary_key": "S2", "column": "val", "raw_value": raw_v, "cleaned_value": new_v, "action": action}]),
                    encoding="utf-8",
                )
                (root / "qr.json").write_text(json.dumps({"total_input_rows": 2, "removed_rows": 0, "output_rows": 2}), encoding="utf-8")
                cp, rp = root / "case.json", root / "result.json"
                cp.write_text(json.dumps({"case_id": f"imp_{label}", "tables": [{"id": "r", "path": "raw.csv"}]}), encoding="utf-8")
                rp.write_text(
                    json.dumps({
                        "case_id": f"imp_{label}",
                        "status": "success",
                        "cleaned_table": "cleaned.csv",
                        "change_log": "cl.json",
                        "quality_report": "qr.json",
                    }),
                    encoding="utf-8",
                )
                rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
                self.assertEqual(rc, 1, msg=rep)
                self.assertTrue(any("Check 5" in e for e in rep["errors"]), msg=rep)

    def test_true_zero_and_cross_table_renamed_change_no_false_positive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw_a.csv").write_text("id,temp_k,blank\nS1,298.15,0\nS2,300.15,ND\n", encoding="utf-8")
            (root / "raw_b.csv").write_text("id,factor\nS1,1.0\nS2,1.0\n", encoding="utf-8")
            # Renamed column temp_k -> temp_c & true 0 kept & ND kept
            (root / "cleaned.csv").write_text("id,temp_c,blank\nS1,25.0,0\nS2,27.0,ND\n", encoding="utf-8")
            (root / "cl.json").write_text(
                json.dumps([
                    {"primary_key": "S1", "column": "temp_c", "raw_value": "298.15", "cleaned_value": "25.0", "action": "unit_convert"},
                    {"primary_key": "S2", "column": "temp_c", "raw_value": "300.15", "cleaned_value": "27.0", "action": "unit_convert"},
                    {"primary_key": "S2", "column": "blank", "raw_value": "ND", "cleaned_value": "ND", "action": "missing_classify"},
                ]),
                encoding="utf-8",
            )
            (root / "qr.json").write_text(
                json.dumps({"total_input_rows": 2, "removed_rows": 0, "output_rows": 2, "nd_or_lod_count": 1, "unit_converted_count": 2}),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(
                json.dumps({"case_id": "cross_ok", "tables": [{"id": "a", "path": "raw_a.csv"}, {"id": "b", "path": "raw_b.csv"}]}),
                encoding="utf-8",
            )
            rp.write_text(
                json.dumps({
                    "case_id": "cross_ok",
                    "status": "success",
                    "cleaned_table": "cleaned.csv",
                    "change_log": "cl.json",
                    "quality_report": "qr.json",
                }),
                encoding="utf-8",
            )
            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 0, msg=rep)
            self.assertEqual(rep["errors"], [])


class TestDim4ReportArithmeticAndCrossGranularity(unittest.TestCase):
    def test_arithmetic_mismatches_caught_and_multitable_downgraded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("id,val\n1,10\n2,NA\n3,2000\n", encoding="utf-8")
            (root / "cleaned.csv").write_text("id,val,qc_flag\n1,10,ok\n2,NA,missing\n3,2000,outlier\n", encoding="utf-8")
            (root / "cl.json").write_text(
                json.dumps([
                    {"primary_key": "2", "column": "val", "raw_value": "NA", "cleaned_value": "NA", "action": "missing_classify"},
                    {"primary_key": "3", "column": "val", "raw_value": "2000", "cleaned_value": "2000", "action": "outlier_flag"},
                ]),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "arith", "tables": [{"id": "r", "path": "raw.csv"}]}), encoding="utf-8")
            rp.write_text(
                json.dumps({"case_id": "arith", "status": "success", "cleaned_table": "cleaned.csv", "change_log": "cl.json", "quality_report": "qr.json"}),
                encoding="utf-8",
            )

            for bad_field, bad_qr in [
                ("removed_rows_math", {"total_input_rows": 3, "removed_rows": 1, "output_rows": 3}),
                ("missing_count_mismatch", {"total_input_rows": 3, "removed_rows": 0, "output_rows": 3, "missing_count": 5}),
                ("outlier_count_mismatch", {"total_input_rows": 3, "removed_rows": 0, "output_rows": 3, "outlier_count": 9}),
            ]:
                with self.subTest(case=bad_field):
                    (root / "qr.json").write_text(json.dumps(bad_qr), encoding="utf-8")
                    rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
                    self.assertEqual(rc, 1, msg=rep)
                    self.assertTrue(any("Check 6" in e for e in rep["errors"]), msg=rep)

            # Multi-table output degrades Check 6 to [WARN] (rc=0)
            (root / "cleaned_2.csv").write_text("id,val\n1,10\n", encoding="utf-8")
            (root / "qr.json").write_text(json.dumps({"total_input_rows": 4, "removed_rows": 0, "output_rows": 4}), encoding="utf-8")
            rp.write_text(
                json.dumps({
                    "case_id": "arith",
                    "status": "success",
                    "cleaned_tables": ["cleaned.csv", "cleaned_2.csv"],
                    "change_log": "cl.json",
                    "quality_report": "qr.json",
                }),
                encoding="utf-8",
            )
            rc_multi, rep_multi = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc_multi, 0, msg=rep_multi)

    def test_csv_deduplicate_star_column_raw_row_allowed_p1_1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("sample_id,conc,temp_c\nS1,12.5,25\nS4,-999,24\nS4,-999,24\n", encoding="utf-8")
            (root / "cleaned.csv").write_text("sample_id,conc,temp_c\nS1,12.5,25\nS4,-999,24\n", encoding="utf-8")
            (root / "cl.json").write_text(
                json.dumps([
                    {
                        "primary_key": "S4",
                        "column": "*",
                        "raw_value": "S4,-999,24",
                        "cleaned_value": "DEDUPLICATED_KEEP_1",
                        "action": "deduplicate",
                        "reason": "exact duplicate row removed",
                    }
                ]),
                encoding="utf-8",
            )
            (root / "qr.json").write_text(
                json.dumps({"total_input_rows": 3, "removed_rows": 1, "output_rows": 2}),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "dedup_csv", "tables": [{"id": "r", "path": "raw.csv"}]}), encoding="utf-8")
            rp.write_text(
                json.dumps({
                    "case_id": "dedup_csv",
                    "status": "success",
                    "cleaned_table": "cleaned.csv",
                    "change_log": "cl.json",
                    "quality_report": "qr.json",
                }),
                encoding="utf-8",
            )
            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 0, msg=rep)
            self.assertEqual(rep["errors"], [])


class TestDim5HonestDegradationAntiCheat(unittest.TestCase):
    def test_partial_cannot_bypass_delivery_hard_errors(self) -> None:
        cheat_cases = [
            ("case_id_mismatch", {"case_id": "WRONG"}, "id,val\n1,10\n", "[]", {"total_input_rows": 1, "removed_rows": 0, "output_rows": 1}),
            ("schema_pollution", {"$schema": "http://x"}, "id,val\n1,10\n", "[]", {"total_input_rows": 1, "removed_rows": 0, "output_rows": 1}),
            ("missing_declared_file", {"cleaned_table": "nope.csv"}, "id,val\n1,10\n", "[]", {"total_input_rows": 1, "removed_rows": 0, "output_rows": 1}),
            ("ragged_cleaned_csv", {}, "id,val\n1,10,EXTRA\n", "[]", {"total_input_rows": 1, "removed_rows": 0, "output_rows": 1}),
            ("imputation_violation", {}, "id,val\n1,0\n", '[{"primary_key":"1","column":"val","raw_value":"ND","cleaned_value":"0","action":"fill_zero"}]', {"total_input_rows": 1, "removed_rows": 0, "output_rows": 1}),
            ("arithmetic_mismatch", {}, "id,val\n1,10\n", "[]", {"total_input_rows": 1, "removed_rows": 0, "output_rows": 99}),
        ]
        for label, r_mod, cleaned_txt, cl_txt, qr_obj in cheat_cases:
            with self.subTest(cheat=label), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / "raw.csv").write_text("id,val\n1,ND\n", encoding="utf-8")
                (root / "cleaned.csv").write_text(cleaned_txt, encoding="utf-8")
                (root / "cl.json").write_text(cl_txt, encoding="utf-8")
                (root / "qr.json").write_text(json.dumps(qr_obj), encoding="utf-8")
                cp, rp = root / "case.json", root / "result.json"
                cp.write_text(json.dumps({"case_id": "c_cheat", "tables": [{"id": "r", "path": "raw.csv"}]}), encoding="utf-8")
                res = {
                    "case_id": "c_cheat",
                    "status": "partial",
                    "cleaned_table": "cleaned.csv",
                    "change_log": "cl.json",
                    "quality_report": "qr.json",
                    "limits": ["Honest partial excuse"],
                }
                res.update(r_mod)
                rp.write_text(json.dumps(res), encoding="utf-8")
                before = rp.read_text(encoding="utf-8")
                rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
                self.assertEqual(rc, 1, msg=rep)
                self.assertTrue(len(rep["errors"]) >= 1, msg=rep)
                self.assertEqual(rp.read_text(encoding="utf-8"), before)

    def test_empty_success_delivery_with_none_contract_rejected_p0_1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("id,val\n1,10\n", encoding="utf-8")
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "empty_none", "tables": [{"id": "r", "path": "raw.csv"}], "output_contract": None}), encoding="utf-8")
            rp.write_text(json.dumps({"case_id": "empty_none", "status": "success"}), encoding="utf-8")
            rc, rep = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 1, msg=rep)
            self.assertTrue(len(rep["errors"]) >= 1, msg=rep)


class TestDim6LargeTablePerformanceAndNoPycache(unittest.TestCase):
    def test_1200_rows_inspect_and_audit_under_5s_and_no_pycache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw_lines = ["id,batch,val,ctrl"]
            clean_lines = ["id,batch,val,ctrl,qc_flag"]
            cl = []
            nd_count = 0
            for i in range(1200):
                if i % 10 == 0:
                    raw_lines.append(f"S-{i:04d},B1,ND,0")
                    clean_lines.append(f"S-{i:04d},B1,ND,0,nd_preserved")
                    cl.append({"primary_key": f"S-{i:04d}", "column": "val", "raw_value": "ND", "cleaned_value": "ND", "action": "missing_classify"})
                    nd_count += 1
                else:
                    raw_lines.append(f"S-{i:04d},B1,{10.0 + (i % 50)},0")
                    clean_lines.append(f"S-{i:04d},B1,{10.0 + (i % 50)},0,ok")

            (root / "raw_big.csv").write_text("\n".join(raw_lines) + "\n", encoding="utf-8")
            (root / "cleaned_big.csv").write_text("\n".join(clean_lines) + "\n", encoding="utf-8")
            (root / "cl_big.json").write_text(json.dumps(cl), encoding="utf-8")
            (root / "qr_big.json").write_text(
                json.dumps({"total_input_rows": 1200, "removed_rows": 0, "output_rows": 1200, "nd_or_lod_count": nd_count}),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "perf_1200", "tables": [{"id": "big", "path": "raw_big.csv"}]}), encoding="utf-8")
            rp.write_text(
                json.dumps({
                    "case_id": "perf_1200",
                    "status": "success",
                    "cleaned_table": "cleaned_big.csv",
                    "change_log": "cl_big.json",
                    "quality_report": "qr_big.json",
                }),
                encoding="utf-8",
            )

            t0 = time.perf_counter()
            rc_in, out_in = run_clean_kit(["inspect", "--input", str(cp)], root)
            rc_au, rep_au = run_clean_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            elapsed = time.perf_counter() - t0

            self.assertEqual(rc_in, 0, msg=out_in)
            self.assertEqual(rc_au, 0, msg=rep_au)
            self.assertLess(elapsed, 5.0, msg=f"1200-row inspect+audit took {elapsed:.3f}s")
            self.assertFalse((ROOT / "submission" / "scripts" / "__pycache__").exists())
            self.assertFalse((ROOT / "tests" / "__pycache__").exists())


if __name__ == "__main__":
    unittest.main()
