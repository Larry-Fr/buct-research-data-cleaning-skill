#!/usr/bin/env python3
"""Gate 2 independent adversarial, stress, and bug-reproduction probes for clean_kit.py."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLEAN_KIT = ROOT / "submission" / "scripts" / "clean_kit.py"


def run_kit(args: list[str], cwd: Path) -> tuple[int, dict, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-B", str(CLEAN_KIT), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    stdout = proc.stdout.strip()
    payload = json.loads(stdout) if stdout.startswith("{") else {"raw": proc.stdout}
    return proc.returncode, payload, proc.stderr


class TestChallengerAdversarialAndStress(unittest.TestCase):
    def test_a1_alias_audit_log_blocks_half_lod_and_zero_imputation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("id,conc\nS1,<LOD\nS2,ND\nS3,1.2\n", encoding="utf-8")
            (root / "cleaned.csv").write_text("id,conc\nS1,0.005\nS2,0\nS3,1.2\n", encoding="utf-8")
            (root / "audit_log.json").write_text(
                json.dumps([
                    {"row_ref": "S1", "column": "conc", "original_value": "<LOD", "new_value": "0.005", "action": "format_normalize"},
                    {"row_ref": "S2", "column": "conc", "original_value": "ND", "new_value": 0, "action": "lod_replace"},
                ]),
                encoding="utf-8",
            )
            (root / "qr.json").write_text(
                json.dumps({"total_input_rows": 3, "removed_rows": 0, "output_rows": 3, "nd_or_lod_count": 2}),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "adv_a1", "input_tables": ["raw.csv"]}), encoding="utf-8")
            rp.write_text(
                json.dumps({
                    "case_id": "adv_a1",
                    "status": "success",
                    "cleaned_table": "cleaned.csv",
                    "audit_log": "audit_log.json",
                    "quality_report": "qr.json",
                }),
                encoding="utf-8",
            )
            rc, rep, stderr = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(stderr, "")
            self.assertEqual(rc, 1, msg=rep)
            self.assertTrue(any("Check 5" in e for e in rep.get("errors", [])), msg=rep)

    def test_b_5200_rows_utf16le_semicolon_preamble_special_symbols_scale(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [
                "# 跨实验室汇总表",
                "# 单位: μg/mL, ℃",
                "",
                "# 分隔符为 ;",
                "样本编号;指标;浓度(μg/mL);温度(℃);备注",
            ]
            cl = []
            nd_cnt = 0
            clean_lines = ["sample_id,metric,conc_ug_ml,temp_c,qc_flag"]
            for i in range(5200):
                val = "ND" if i % 50 == 0 else ("<LOD" if i % 75 == 0 else f"{(i % 100) * 0.125:.3f}")
                lines.append(f"S-{i:05d};Cd;{val};25.0;ok")
                flag = "nd" if val == "ND" else ("lod" if val == "<LOD" else "ok")
                clean_lines.append(f"S-{i:05d},Cd,{val},25.0,{flag}")
                if val in ("ND", "<LOD"):
                    nd_cnt += 1
                    cl.append({"row_ref": f"S-{i:05d}", "column": "conc_ug_ml", "raw_value": val, "cleaned_value": val, "action": "missing_classify"})
            (root / "big_u16.csv").write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-16"))
            (root / "cleaned_5k.csv").write_text("\n".join(clean_lines) + "\n", encoding="utf-8")
            (root / "cl_5k.json").write_text(json.dumps(cl), encoding="utf-8")
            (root / "qr_5k.json").write_text(
                json.dumps({"total_input_rows": 5200, "removed_rows": 0, "output_rows": 5200, "nd_or_lod_count": nd_cnt}),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "scale_5k", "input_tables": ["big_u16.csv"]}), encoding="utf-8")
            rp.write_text(
                json.dumps({
                    "case_id": "scale_5k",
                    "status": "success",
                    "cleaned_table": "cleaned_5k.csv",
                    "change_log": "cl_5k.json",
                    "quality_report": "qr_5k.json",
                }),
                encoding="utf-8",
            )
            t0 = time.perf_counter()
            rc_in, out_in, err_in = run_kit(["inspect", "--input", str(cp)], root)
            rc_au, rep_au, err_au = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            dt = time.perf_counter() - t0
            self.assertEqual(err_in, "")
            self.assertEqual(err_au, "")
            self.assertEqual(rc_in, 0, msg=out_in)
            self.assertEqual(rc_au, 0, msg=rep_au)
            self.assertLess(dt, 5.0)
            t0_probe = out_in["tables"][0]
            self.assertEqual(t0_probe["encoding_probe"]["detected_encoding"], "utf-16-le")
            self.assertEqual(t0_probe["dialect_probe"]["delimiter"], ";")
            self.assertEqual(t0_probe["dialect_probe"]["preamble_line_count"], 4)
            self.assertEqual(t0_probe["dialect_probe"]["data_row_count"], 5200)
            self.assertEqual(t0_probe["dialect_probe"]["ragged_row_numbers"], [])

    def test_d_graceful_zero_byte_corrupt_case_and_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "zero.csv").write_bytes(b"")
            cp = root / "case.json"
            cp.write_text(json.dumps({"case_id": "d_zero", "input_tables": ["zero.csv", "../../nonexistent_outside.csv"]}), encoding="utf-8")
            rc, out, err = run_kit(["inspect", "--input", str(cp)], root)
            self.assertEqual(err, "")
            self.assertEqual(rc, 0, msg=out)

            bad = root / "bad_case.json"
            bad.write_text("{corrupt", encoding="utf-8")
            rc_i, _, err_i = run_kit(["inspect", "--input", str(bad)], root)
            self.assertEqual(rc_i, 1)
            self.assertNotIn("Traceback", err_i)


class TestChallengerBugReproductions(unittest.TestCase):
    """Reproducible boundary/anti-cheat defects discovered during Gate 2 probing."""

    def test_bug1_check6_must_validate_nested_summary_report_counts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("id,val\n1,10\n2,NA\n", encoding="utf-8")
            (root / "cleaned.csv").write_text("id,val,qc_flag\n1,10,ok\n2,,missing_source\n", encoding="utf-8")
            (root / "cl.json").write_text(
                json.dumps([{"row_ref": "2", "column": "val", "raw_value": "NA", "cleaned_value": "", "action": "missing_classify"}]),
                encoding="utf-8",
            )
            (root / "qr.json").write_text(
                json.dumps({
                    "case_id": "bug1",
                    "summary": {
                        "total_input_rows": 999,
                        "removed_rows": 1,
                        "output_rows": 123,
                        "missing_count": 888,
                    },
                }),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "bug1", "input_tables": ["raw.csv"]}), encoding="utf-8")
            rp.write_text(
                json.dumps({
                    "case_id": "bug1",
                    "status": "success",
                    "cleaned_table": "cleaned.csv",
                    "change_log": "cl.json",
                    "quality_report": "qr.json",
                }),
                encoding="utf-8",
            )
            rc, rep, _ = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 1, msg=f"Nested summary arithmetic tampering bypassed Check 6: {rep}")
            self.assertTrue(any("Check 6" in e for e in rep.get("errors", [])), msg=rep)

    def test_bug2_check6_false_positive_on_numeric_lod_lt_value_and_sparse_col(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("id,val\n1,<0.05\n2,1000\n3,5\n", encoding="utf-8")
            (root / "cleaned.csv").write_text(
                "id,val,qc_flag,outlier_columns\n1,<0.05,PASS,\n2,1000,OUTLIER,val\n3,5,PASS,\n",
                encoding="utf-8",
            )
            (root / "cl.json").write_text(
                json.dumps([
                    {"row_ref": "1", "column": "val", "raw_value": "<0.05", "cleaned_value": "<0.05", "action": "preserve_nd_lod"},
                    {"row_ref": "2", "column": "val", "raw_value": "1000", "cleaned_value": "1000", "action": "outlier_flag"},
                ]),
                encoding="utf-8",
            )
            (root / "qr.json").write_text(
                json.dumps({
                    "total_input_rows": 3,
                    "removed_rows": 0,
                    "output_rows": 3,
                    "missing_count": 0,
                    "nd_or_lod_count": 1,
                    "outlier_count": 1,
                    "unit_converted_count": 0,
                }),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "bug2", "input_tables": ["raw.csv"]}), encoding="utf-8")
            rp.write_text(
                json.dumps({
                    "case_id": "bug2",
                    "status": "success",
                    "cleaned_table": "cleaned.csv",
                    "change_log": "cl.json",
                    "quality_report": "qr.json",
                }),
                encoding="utf-8",
            )
            rc, rep, _ = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 0, msg=f"Valid <0.05 LOD report failed Check 6: {rep}")

    def test_bug3_corrupt_or_bom_changelog_must_not_crash_with_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("id,val\n1,10\n", encoding="utf-8")
            (root / "cleaned.csv").write_text("id,val\n1,10\n", encoding="utf-8")
            (root / "bad_cl.json").write_text("{corrupt", encoding="utf-8")
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "bug3", "input_tables": ["raw.csv"]}), encoding="utf-8")
            rp.write_text(
                json.dumps({"case_id": "bug3", "status": "success", "cleaned_table": "cleaned.csv", "change_log": "bad_cl.json"}),
                encoding="utf-8",
            )
            rc, rep, stderr = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertNotIn("Traceback", stderr)
            self.assertEqual(rc, 1)
            self.assertEqual(rep.get("status"), "fail")

            # Valid UTF-8 BOM change_log.json should also not crash
            (root / "bom_cl.json").write_bytes(
                b"\xef\xbb\xbf" + json.dumps([{"row_ref": "1", "raw_value": "10", "cleaned_value": "10", "action": "keep"}]).encode("utf-8")
            )
            rp.write_text(
                json.dumps({"case_id": "bug3", "status": "success", "cleaned_table": "cleaned.csv", "change_log": "bom_cl.json"}),
                encoding="utf-8",
            )
            rc_bom, rep_bom, stderr_bom = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertNotIn("Traceback", stderr_bom)
            self.assertEqual(rc_bom, 0, msg=rep_bom)

    def test_bug4_check5_must_block_unit_suffixed_lod_imputation_and_custom_dict_audit_log(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("id,conc\nS1,<LOD\nS2,<LOD (0.01)\n", encoding="utf-8")
            (root / "cleaned.csv").write_text("id,conc\nS1,0.005 mg/L\nS2,0.005\n", encoding="utf-8")
            (root / "rep.md").write_text("# Report\n", encoding="utf-8")
            (root / "cl.json").write_text(
                json.dumps([
                    {"row_ref": "S1", "column": "conc", "original_value": "<LOD", "new_value": "0.005 mg/L", "action": "unit_convert"},
                    {"row_ref": "S2", "column": "conc", "original_value": "<LOD (0.01)", "new_value": "0.005", "action": "format_normalize"},
                ]),
                encoding="utf-8",
            )
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "bug4", "input_tables": ["raw.csv"]}), encoding="utf-8")
            rp.write_text(
                json.dumps({"case_id": "bug4", "status": "success", "cleaned_table": "cleaned.csv", "change_log": "cl.json", "quality_report": "rep.md"}),
                encoding="utf-8",
            )
            rc1, rep1, _ = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc1, 1, msg=f"Unit-suffixed / annotated LOD imputation bypassed Check 5: {rep1}")

            # Custom dict wrapper key in audit_log.json
            (root / "al_custom.json").write_text(
                json.dumps({"audit_entries": [{"row_ref": "S1", "original_value": "<LOD", "new_value": "0.005", "action": "format_normalize"}]}),
                encoding="utf-8",
            )
            rp.write_text(
                json.dumps({"case_id": "bug4", "status": "success", "cleaned_table": "cleaned.csv", "audit_log": "al_custom.json", "quality_report": "rep.md"}),
                encoding="utf-8",
            )
            rc2, rep2, _ = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc2, 1, msg=f"Custom wrapper dict audit_log bypassed Check 5: {rep2}")

    def test_bug5_header_only_zero_row_csv_must_fail_when_status_success(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "raw.csv").write_text("id,val\n1,10\n", encoding="utf-8")
            (root / "hdr_only.csv").write_text("id,val\n", encoding="utf-8")
            cp, rp = root / "case.json", root / "result.json"
            cp.write_text(json.dumps({"case_id": "bug5", "input_tables": ["raw.csv"]}), encoding="utf-8")
            rp.write_text(
                json.dumps({"case_id": "bug5", "status": "success", "cleaned_table": "hdr_only.csv"}),
                encoding="utf-8",
            )
            rc, rep, _ = run_kit(["audit", "--input", str(cp), "--output", str(rp)], root)
            self.assertEqual(rc, 1, msg=f"0-data-row CSV passed audit with status=success: {rep}")


if __name__ == "__main__":
    unittest.main()
