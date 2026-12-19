#!/usr/bin/env python3
"""Pure-stdlib pre-inspection (inspect) and read-only audit (audit) CLI for research data cleaning."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from table_probe import sqlite_selection
from table_probe import (IMPUTE_ACTIONS, build_raw_pool, classify_role, collect_case_files, find_schema_pollution, is_finite_number, is_missing_sentinel, is_nd_or_lod, load_json_sig, parse_delimited_table, parse_json_table, parse_output_contract, probe_any_table, probe_encoding)  # noqa: E402

EXCLUDED_KEYS = {"limits", "uncertainty", "warnings", "errors", "notes", "logs"}
EXCLUDED_PREFIXES = ("missing", "source", "input", "reference")
ARTIFACT_EXTS = {".csv", ".tsv", ".json", ".jsonl", ".md", ".txt"}
CLEANED_KEYS = ("cleaned_table", "cleaned_data", "cleaned_tables", "cleaned_records", "cleaned_file", "output_table", "cleaned_csv", "cleaned_path")
REPORT_KEYS = ("quality_report", "quality_summary", "qc_summary", "data_quality_report", "report", "qc_report")
CHANGELOG_KEYS = ("change_log", "cleaning_log", "audit_log", "audit_trail", "changelog")
VALID_STATUSES = {"success", "partial", "needs_review"}
CL_SIG_KEYS = {"raw_value", "original_value", "old_value", "before", "source_value", "cleaned_value", "new_value", "after", "action", "operation"}


def _non_empty(v: Any) -> bool:
    return False if v is None else (True if isinstance(v, (bool, int, float)) else (bool(v.strip()) if isinstance(v, str) else bool(v)))


def _resolve_out(raw: str, result_dir: Path, cwd: Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (c1 if (c1 := (result_dir / p).resolve()).exists() or not (c2 := (cwd / p).resolve()).exists() else c2)


def _summarize_aux(path: Path, role: str) -> dict[str, Any]:
    item: dict[str, Any] = {"path": str(path), "exists": path.exists()}
    if not path.exists():
        return item
    field = "keys_or_columns" if role == "dictionaries" else ("metrics" if role == "qc_rules" else "summary")
    try:
        text, suf = probe_encoding(path.read_bytes())[0], path.suffix.lower()
        if suf == ".json":
            obj = json.loads(text)
            keys = list(obj.keys()) if isinstance(obj, dict) else (list(obj[0].keys()) if isinstance(obj, list) and obj and isinstance(obj[0], dict) else [])
            item[field] = text[:240].strip() if role == "workorders" else keys[:30]
        elif suf in (".csv", ".tsv"):
            first = next(csv.reader([text.splitlines()[0]], delimiter="\t" if suf == ".tsv" else ","), []) if text.splitlines() else []
            item[field] = " | ".join(first[:12]) if role == "workorders" else first[:30]
        else:
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:5]
            item[field] = " ".join(lines)[:240] if role == "workorders" else lines
    except Exception:
        item[field] = "" if role == "workorders" else []
    return item


def cmd_inspect(args: argparse.Namespace) -> int:
    case_path = Path(args.input).resolve()
    try:
        case_data = load_json_sig(case_path) if case_path.is_file() else None
    except Exception as exc:
        print(json.dumps({"error": f"invalid case.json: {exc}"}, ensure_ascii=False)); return 1
    if not isinstance(case_data, dict):
        print(json.dumps({"error": f"missing or non-object case.json: {case_path}"}, ensure_ascii=False)); return 1
    case_dir, workdir, warnings = case_path.parent, Path(args.workdir).resolve() if args.workdir else case_path.parent, []
    task_file = next((p for p in ([Path(args.task).resolve()] if args.task else []) + [case_dir / "task.md", case_dir.parent / "task.md", workdir / "task.md"] if p.is_file()), None)
    task_excerpt = probe_encoding(task_file.read_bytes())[0][:500].strip() if task_file else ""
    res_file = next((p for p in (case_dir / "environment" / "resources.yaml", case_dir.parent / "environment" / "resources.yaml", workdir / "environment" / "resources.yaml") if p.is_file()), None)
    avail_tools = ["python_stdlib"] + ([t for t in ("pandas", "numpy", "duckdb", "scipy", "openpyxl", "sqlite3") if t in res_file.read_text(encoding="utf-8", errors="replace").lower()] if res_file else [])
    tables, dictionaries, qc_rules, workorders = [], [], [], []
    buckets = {"dictionaries": dictionaries, "qc_rules": qc_rules, "workorders": workorders}
    files = collect_case_files(case_data, case_dir, workdir)
    selected = sqlite_selection(files, case_data, warnings)
    for hint, fpath in files:
        role = classify_role(hint, fpath)
        if role == "tables":
            entry: dict[str, Any] = {"id": fpath.stem, "path": str(fpath), "exists": fpath.exists()}
            if fpath.is_file():
                try:
                    entry.update(probe_any_table(fpath, selected=selected)[0])
                    if len(entry["dialect_probe"].get("sqlite_tables", [])) > 1 and not selected:
                        warnings.append(f"{fpath.name}: multiple SQLite tables. Confirm scope before using counts.")
                except Exception as exc:
                    warnings.append(f"Failed probing table {fpath.name}: {exc}"); entry["size_bytes"] = fpath.stat().st_size
            else:
                entry["size_bytes"] = 0; warnings.append(f"Declared input table missing: {fpath}")
            tables.append(entry)
        elif role in buckets:
            buckets[role].append(_summarize_aux(fpath, role))
    print(json.dumps({"case_id": str(case_data.get("case_id") or ""), "output_contract": parse_output_contract(case_data.get("output_contract")), "tables": tables, "dictionaries": dictionaries, "qc_rules": qc_rules, "workorders": workorders, "constraints": {"task_md_excerpt": task_excerpt, "prohibitions": ["no_population_inference", "no_source_imputation"]}, "env": {"python_version": sys.version.split()[0], "resources_yaml_found": res_file is not None, "available_tools": avail_tools}, "warnings": warnings}, ensure_ascii=False, indent=2))
    return 0


def _type_matches(val: Any, expected: str) -> bool:
    if not expected:
        return True
    tmap = {"string": str, "str": str, "boolean": bool, "bool": bool, "array": list, "list": list, "object": dict, "dict": dict}
    for t in (p.strip().lower() for p in expected.split("|") if p.strip()):
        if (t in ("integer", "int") and isinstance(val, int) and not isinstance(val, bool)) or (t in ("number", "float") and isinstance(val, (int, float)) and not isinstance(val, bool)) or (t in tmap and isinstance(val, tmap[t]) and not (t in ("string", "str") and isinstance(val, bool))):
            return True
    return False


def _collect_declared_artifacts(result_data: dict[str, Any], explicit_keys: list[str], result_dir: Path, cwd: Path) -> list[tuple[str, Path]]:
    items: list[tuple[str, Path]] = []

    def _walk(node: Any, key_name: str) -> None:
        low = key_name.lower()
        if low in EXCLUDED_KEYS or any(low.startswith(p) for p in EXCLUDED_PREFIXES):
            return
        if isinstance(node, dict):
            for k, v in node.items():
                _walk(v, str(k))
        elif isinstance(node, list):
            for x in node:
                _walk(x, key_name)
        elif isinstance(node, str) and node.strip() and (Path(node.strip()).suffix.lower() in ARTIFACT_EXTS or key_name in explicit_keys):
            items.append((key_name, _resolve_out(node.strip(), result_dir, cwd)))

    _walk(result_data, "")
    return items


def _load_changelog(val: Any, result_dir: Path, cwd: Path, errors: list[str]) -> tuple[list[dict[str, Any]], bool]:
    if isinstance(val, list):
        return [x for x in val if isinstance(x, dict)], True
    if isinstance(val, dict):
        for k in ("entries", "changes", "logs", "items", "records"):
            if isinstance(val.get(k), list):
                return [x for x in val[k] if isinstance(x, dict)], True
        for v in val.values():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v) and any(CL_SIG_KEYS & set(x.keys()) for x in v):
                return list(v), True
        return [], False
    if isinstance(val, str) and val.strip():
        p = _resolve_out(val.strip(), result_dir, cwd)
        if not p.is_file():
            return [], False
        try:
            text, suf = p.read_bytes().decode("utf-8-sig"), p.suffix.lower()
            if suf == ".json":
                return _load_changelog(json.loads(text), result_dir, cwd, errors)
            if suf == ".jsonl":
                return [json.loads(ln) for ln in text.splitlines() if ln.strip()], True
            if suf in (".csv", ".tsv"):
                return list(csv.DictReader(text.splitlines(), delimiter="\t" if suf == ".tsv" else ",")), True
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, csv.Error) as exc:
            errors.append(f"[Check 5] Failed loading change_log ({p.name}): {exc}")
    return [], False


ND_FLAGS = {"nd", "nd_or_lod", "below_lod", "below_loq"}


def _metric_pairs(header):
    positions = {name: i for i, name in enumerate(header)}
    return {i: positions[h[:-8]] for i, h in enumerate(header)
            if h.endswith("_qc_flag") and h[:-8] in positions}


def _parse_cleaned(path: Path, honest_degraded: bool, warnings: list[str]) -> tuple[list[str], list[list[str]], list[str]]:
    errs: list[str] = []
    try:
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            warnings.append(f"[Check 4/8] Cleaned table has UTF-8 BOM: {path.name}")
        text = raw.decode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [], [], [f"[Check 4] Cleaned file is not valid UTF-8 ({path.name}): {exc}"]
    if "\ufffd" in text:
        errs.append(f"[Check 4] Cleaned file contains replacement char U+FFFD: {path.name}")
    suf = path.suffix.lower()
    if suf in (".json", ".jsonl"):
        try:
            parsed = parse_json_table(text, is_jsonl=(suf == ".jsonl"))
        except Exception as exc:
            return [], [], errs + [f"[Check 4] Invalid JSON/JSONL in {path.name}: {exc}"]
        dp = parsed["dialect_probe"]
        if dp["ragged_row_numbers"]:
            errs.append(f"[Check 4] Ragged rows in {path.name}: records {dp['ragged_row_numbers'][:5]}")
        if dp["data_row_count"] == 0 or not dp["header"] or not dp["json_key_consistency"]:
            errs.append(f"[Check 4] Empty or structurally inconsistent JSON table: {path.name}")
        return dp["header"], parsed["rows"], errs
    dp_res = parse_delimited_table(text, suf)
    dp = dp_res["dialect_probe"]
    if not dp["header"] or dp["header_col_count"] == 0:
        errs.append(f"[Check 4] Cleaned table has empty header: {path.name}")
    if dp["data_row_count"] == 0 and not honest_degraded:
        errs.append(f"[Check 4] Cleaned table has 0 data rows: {path.name}")
    if dp["ragged_row_numbers"]:
        errs.append(f"[Check 4] Ragged rows in {path.name}: lines {dp['ragged_row_numbers'][:5]}")
    if dp["quote_anomaly_rows"]:
        errs.append(f"[Check 4] Quote anomalies in {path.name}: lines {dp['quote_anomaly_rows'][:5]}")
    return dp["header"], dp_res["rows"], errs


def _cell(value):
    text = str(value).strip()
    try:
        number = Decimal(text)
        return number if number.is_finite() else text
    except InvalidOperation:
        return text


def _check_pairs(header, rows, entries, errors):
    """Match raw/final pairs with multiplicity, never by output position."""
    positions = {name: i for i, name in enumerate(header)}
    fields = {name for name in positions if name + "_raw" in positions}
    if not fields or len(positions) != len(header):
        return
    by_field = defaultdict(lambda: defaultdict(set))
    for e in entries:
        name = e.get("column")
        ref = str(e.get("row_ref", ""))
        if not isinstance(name, str) or name not in fields or not ref.isdecimal():
            continue
        if "raw_value" in e and "cleaned_value" in e:
            by_field[name][ref].add((_cell(e["raw_value"]), _cell(e["cleaned_value"])))
    for name, groups in by_field.items():
        col, raw = positions[name], positions[name + "_raw"]
        actual = Counter((_cell(row[raw]), _cell(row[col])) for row in rows)
        for ref, pairs in groups.items():
            if len(pairs) != 1:  # Ambiguous intermediate conversions.
                continue
            pair = next(iter(pairs))
            if not isinstance(pair[1], Decimal):
                continue
            if not isinstance(pair[0], Decimal) and not isinstance(_cell(pair[0].replace(",", ".")), Decimal):
                continue
            if actual[pair] <= 0:
                errors.append(f"[Check 6] {name}: no matching raw/final pair for change_log row_ref={ref}")
                break
            actual[pair] -= 1


def _check_report(qr: dict[str, Any], tables: list[tuple[Path, list[str], list[list[str]]]], cl: list[dict[str, Any]], in_counts: list[int], all_inputs_ok: bool, errors: list[str], warnings: list[str], passes: list[str]) -> None:
    t_field = qr.get("tables")
    if len(tables) != 1 or (isinstance(t_field, (list, dict)) and len(t_field) > 1) or any(bool(qr.get(k)) for k in ("merged_from", "reshaped", "long_to_wide", "wide_to_long")):
        warnings.append("[Check 6] Multi-table or reshaped structure detected; skipped strict 1:1 arithmetic check.")
        return

    eff_qr = dict(qr)
    if isinstance(qr.get("summary"), dict):
        for k, v in qr["summary"].items():
            if k in qr and isinstance(qr[k], int) and not isinstance(qr[k], bool) and isinstance(v, int) and not isinstance(v, bool) and qr[k] != v:
                errors.append(f"[Check 6] Conflicting top-level and summary.{k}: {qr[k]} != {v}")
            if eff_qr.get(k) is None:
                eff_qr[k] = v

    _, header, rows = tables[0]
    out_n = len(rows)
    if eff_qr.get("removed_rows") == 0 and eff_qr.get("total_input_rows") == out_n and all_inputs_ok and in_counts == [out_n]:
        _check_pairs(header, rows, cl, errors)
    if all(isinstance(eff_qr.get(k), int) for k in ("total_input_rows", "removed_rows", "output_rows")) and eff_qr["total_input_rows"] - eff_qr["removed_rows"] != eff_qr["output_rows"]:
        errors.append(f"[Check 6] Arithmetic mismatch: {eff_qr['total_input_rows']} - {eff_qr['removed_rows']} != {eff_qr['output_rows']}")
    if isinstance(eff_qr.get("output_rows"), int) and eff_qr["output_rows"] != out_n:
        errors.append(f"[Check 6] quality_report output_rows={eff_qr['output_rows']} != cleaned table rows={out_n}")
    if all_inputs_ok and len(in_counts) == 1 and isinstance(eff_qr.get("total_input_rows"), int) and eff_qr["total_input_rows"] != in_counts[0]:
        errors.append(f"[Check 6] quality_report total_input_rows={eff_qr['total_input_rows']} != input table rows={in_counts[0]}")

    cols_block = eff_qr.get("columns")
    if isinstance(cols_block, (dict, list)):
        col_items = list(cols_block.values()) if isinstance(cols_block, dict) else [c for c in cols_block if isinstance(c, dict)]
        for m in ("missing_count", "nd_or_lod_count", "outlier_count", "unit_converted_count"):
            if isinstance(eff_qr.get(m), int) and col_items and all(isinstance(c, dict) and isinstance(c.get(m), int) for c in col_items) and sum(c[m] for c in col_items) != eff_qr[m]:
                errors.append(f"[Check 6] Sum of column {m} != table-level {m}={eff_qr[m]}")

    cl_unit = cl_out = cl_m = cl_nd = 0
    for e in cl:
        act = str(e.get("action") or e.get("operation") or e.get("change_type") or "").strip().lower()
        rv = e.get("raw_value") if "raw_value" in e else (e.get("original_value") or e.get("old_value") or "")
        cv = e.get("cleaned_value") if "cleaned_value" in e else (e.get("new_value") or e.get("after") or "")
        if act in ("unit_convert", "unit_converted", "unit_conversion"):
            cl_unit += 1
        elif act in ("outlier_flag", "outlier_flagged"):
            cl_out += 1
        elif act in ("missing_classify", "missing_classified", "preserve_nd_lod"):
            is_nd = is_nd_or_lod(rv) or is_nd_or_lod(cv)
            cl_nd += int(is_nd)
            cl_m += int(not is_nd)

    flag_cols = {i for i, h in enumerate(header) if any(w in h.lower() for w in ("flag", "status", "qc", "missing"))}
    raw_cols = {i for i, h in enumerate(header) if "raw" in h.lower() or "original" in h.lower()}
    t_nd_c = t_nd_f = t_m_c = t_m_f = t_out = 0
    pairs = _metric_pairs(header)
    paired_nd = 0
    for r in rows:
        for i, cell in enumerate(r):
            s = str(cell).strip(); low = s.lower()
            if i in pairs and low in ND_FLAGS:
                paired_nd += 1
            if i in flag_cols:
                t_nd_f, t_m_f, t_out = t_nd_f + int("lod" in low or "loq" in low or low in ("nd", "nd_or_lod")), t_m_f + int("missing" in low), t_out + int("outlier" in low)
            elif i not in raw_cols:
                t_nd_c += int(is_nd_or_lod(s))
                t_m_c += int(s != "" and not is_nd_or_lod(s) and is_missing_sentinel(s))

    if paired_nd == cl_nd > 0 and eff_qr.get("nd_or_lod_count") == 0:
        errors.append(f"[Check 6] nd_or_lod_count=0 contradicts metric flags and change_log ({paired_nd})")
    if isinstance(eff_qr.get("unit_converted_count"), int) and cl and eff_qr["unit_converted_count"] != cl_unit:
        errors.append(f"[Check 6] unit_converted_count={eff_qr['unit_converted_count']} != change_log={cl_unit}")
    if isinstance(eff_qr.get("outlier_count"), int) and eff_qr["outlier_count"] not in (cl_out, t_out) and (cl_out or t_out or eff_qr["outlier_count"]):
        errors.append(f"[Check 6] outlier_count={eff_qr['outlier_count']} mismatches change_log({cl_out})/table({t_out})")
    if isinstance(eff_qr.get("missing_count"), int) and eff_qr["missing_count"] not in ({t_m_c, t_m_f} | ({cl_m} if (cl_m + cl_nd) > 0 else set())):
        errors.append(f"[Check 6] missing_count={eff_qr['missing_count']} mismatches change_log({cl_m})/table({t_m_c}/{t_m_f})")
    if isinstance(eff_qr.get("nd_or_lod_count"), int) and eff_qr["nd_or_lod_count"] not in ({t_nd_c, t_nd_f} | ({cl_nd} if (cl_m + cl_nd) > 0 else set())):
        errors.append(f"[Check 6] nd_or_lod_count={eff_qr['nd_or_lod_count']} mismatches change_log({cl_nd})/table({t_nd_c}/{t_nd_f})")
    passes.append(f"[Check 6] Single-table arithmetic check completed (output_rows={out_n}).")


def _audit_changelog(cl_entries: list[dict[str, Any]], raw_pool: set[str], errors: list[str], warnings: list[str], passes: list[str]) -> None:
    missing_meta = 0
    for idx, entry in enumerate(cl_entries):
        act = str(entry.get("action") or entry.get("operation") or entry.get("change_type") or entry.get("type") or "").strip().lower()
        rv_present = any(k in entry for k in ("raw_value", "original_value", "old_value", "before", "source_value"))
        rv = next((entry[k] for k in ("raw_value", "original_value", "old_value", "before", "source_value") if k in entry), None)
        cv = next((entry[k] for k in ("cleaned_value", "new_value", "after", "target_value", "value") if k in entry), None)
        if act in IMPUTE_ACTIONS or act.startswith("fill_"):
            errors.append(f"[Check 5] Prohibited imputation action '{act}' at change_log[{idx}]")
        elif is_missing_sentinel(rv) and is_finite_number(cv, allow_unit_suffix=True)[0]:
            errors.append(f"[Check 5] Prohibited imputation: sentinel '{rv}' -> finite '{cv}' at change_log[{idx}]")
        if rv_present and rv is not None and raw_pool:
            rs = str(rv).strip()
            ok_num, num_val = is_finite_number(rs)
            structural = act in {"merge", "join", "split", "reshape", "rename", "rename_column", "deduplicate", "deduplicate_merge", "encoding_fix"} or str(entry.get("column") or "").strip() == "*" or any(c in rs for c in (";", "|", "{", "["))
            if rs and rs not in raw_pool and not (ok_num and num_val is not None and f"__num__:{num_val}" in raw_pool):
                (warnings if structural else errors).append(f"[Check 5] {'Unmatched structural' if structural else 'Fabricated'} raw_value '{rs}' at change_log[{idx}]")
        missing_meta += int(not entry.get("reason") and not entry.get("rule_id"))
    if missing_meta:
        warnings.append(f"[Check 8] {missing_meta} change_log entries lack both 'reason' and 'rule_id'.")
    passes.append(f"[Check 5] Audited {len(cl_entries)} change_log entries.")


def cmd_audit(args: argparse.Namespace) -> int:
    errors, warnings, passes = [], [], []
    cwd, case_path, result_path = Path.cwd().resolve(), Path(args.input).resolve(), Path(args.output).resolve()
    result_dir, case_data, result_data = result_path.parent, None, None
    for label, p in (("case.json", case_path), ("result.json", result_path)):
        try:
            obj = load_json_sig(p) if p.is_file() else None
            if obj is None:
                errors.append(f"[Check 1] Missing {label}: {p}")
            elif not isinstance(obj, dict):
                errors.append(f"[Check 1] {label} root must be a JSON object")
            elif label == "case.json":
                case_data = obj
            else:
                result_data = obj
        except Exception as exc:
            errors.append(f"[Check 1] Invalid {label}: {exc}")
    if case_data is None or result_data is None:
        print(json.dumps({"status": "fail", "exit_code": 1, "summary": {"checked_artifacts": 0, "verified_metrics": {}}, "errors": errors, "warnings": warnings, "passes": passes}, ensure_ascii=False, indent=2))
        return 1
    exp_id, got_id = str(case_data.get("case_id") or ""), str(result_data.get("case_id") or "")
    errors.append(f"[Check 1] case_id mismatch: expected '{exp_id}', got '{got_id}'") if (not got_id or (exp_id and got_id != exp_id)) else passes.append(f"[Check 1] case_id verified: {got_id}")
    res_status, has_reason = result_data.get("status"), _non_empty(result_data.get("limits")) or _non_empty(result_data.get("uncertainty"))
    honest_degraded, pollution = res_status in ("partial", "needs_review") and has_reason, find_schema_pollution(result_data)
    if pollution:
        errors.append(f"[Check 2] Schema meta-key pollution in result.json: {pollution[:5]}")
    schema = case_data.get("output_contract")
    contract = parse_output_contract(schema)
    if contract["raw_format"] == "json_schema" and schema.get("additionalProperties") is False and not schema.get("patternProperties"):
        allowed = set(schema.get("properties") or {})
        if set(contract["required_fields"]) - allowed:
            warnings.append("[Check 2] Closed schema requires undeclared fields; review contract conflict.")
        elif extra := sorted(result_data.keys() - allowed):
            errors.append(f"[Check 2] Unexpected fields in closed contract: {extra[:5]}")
    for req_k in contract["required_fields"]:
        val_ok = req_k in result_data and (result_data[req_k] is not None if req_k in ("limits", "uncertainty") else _non_empty(result_data.get(req_k)))
        if not val_ok:
            (warnings if honest_degraded and req_k not in ("case_id", "status") else errors).append(f"[Check 2] Missing or empty required contract field: {req_k}")
        elif req_k in contract["field_types"] and not _type_matches(result_data[req_k], contract["field_types"][req_k]):
            errors.append(f"[Check 2] Type mismatch for '{req_k}': expected {contract['field_types'][req_k]}")
    if not pollution:
        passes.append(f"[Check 2] Contract checked ({contract['raw_format']}, 0 schema pollution).")
    declared = _collect_declared_artifacts(result_data, contract["explicit_artifact_keys"], result_dir, cwd) + [(t, _resolve_out(fv, result_dir, cwd)) for t, fv in (("cleaned", args.cleaned), ("report", args.report), ("changelog", args.changelog)) if fv]
    seen_paths, checked_artifacts = set(), 0
    for key_name, apath in declared:
        if apath not in seen_paths:
            seen_paths.add(apath); checked_artifacts += 1
            if not apath.is_file() or apath.stat().st_size == 0:
                errors.append(f"[Check 3] Declared artifact '{key_name}' missing or empty: {apath}")
    cleaned_cands: list[Path] = [_resolve_out(args.cleaned, result_dir, cwd)] if args.cleaned else [_resolve_out(s.strip(), result_dir, cwd) for k in CLEANED_KEYS for v in [result_data.get(k)] for s in (v if isinstance(v, list) else ([v] if isinstance(v, str) else [])) if isinstance(s, str) and s.strip()]
    parsed_tables: list[tuple[Path, list[str], list[list[str]]]] = []
    for cp in cleaned_cands:
        if cp.is_file() and cp.stat().st_size > 0:
            hdr, trows, c4_errs = _parse_cleaned(cp, honest_degraded, warnings)
            errors.extend(c4_errs)
            if not c4_errs:
                for flag, value in _metric_pairs(hdr).items():
                    for number, row in enumerate(trows, 1):
                        if max(flag, value) >= len(row):
                            continue
                        label = row[flag].strip().lower()
                        if (label in ND_FLAGS or label == "missing_source") and is_finite_number(row[value], allow_unit_suffix=True)[0]:
                            errors.append(f"[Check 4] {cp.name} data row {number}: {hdr[value]} must be empty for {label}")
                            break
                parsed_tables.append((cp, hdr, trows)); passes.append(f"[Check 4] Cleaned table valid UTF-8 & aligned: {cp.name} ({len(trows)} rows)")
    cl_val = args.changelog or next((result_data.get(k) for k in CHANGELOG_KEYS if result_data.get(k) is not None), None)
    cl_entries, cl_loaded = _load_changelog(cl_val, result_dir, cwd, errors)
    raw_pool, in_counts, all_inputs_ok = build_raw_pool(case_data, case_path.parent, warnings, None if honest_degraded else errors)
    if cl_loaded:
        _audit_changelog(cl_entries, raw_pool, errors, warnings, passes)
    rep_val = args.report or next((result_data.get(k) for k in REPORT_KEYS if result_data.get(k) is not None), None)
    if isinstance(rep_val, dict) and parsed_tables:
        _check_report(rep_val, parsed_tables, cl_entries, in_counts, all_inputs_ok, errors, warnings, passes)
    elif isinstance(rep_val, str) and rep_val.strip():
        rp = _resolve_out(rep_val.strip(), result_dir, cwd)
        if rp.is_file() and rp.stat().st_size > 0:
            if rp.suffix.lower() in (".md", ".txt"):
                warnings.append(f"[Check 6] Quality report '{rp.name}' is Markdown/text; skipped strict JSON arithmetic check.")
            elif rp.suffix.lower() == ".json" and parsed_tables:
                try:
                    qr_obj = load_json_sig(rp)
                    _check_report(qr_obj, parsed_tables, cl_entries, in_counts, all_inputs_ok, errors, warnings, passes) if isinstance(qr_obj, dict) else warnings.append("[Check 6] quality_report JSON is not an object; skipped strict check.")
                except Exception as exc:
                    errors.append(f"[Check 6] Invalid quality_report JSON ({rp.name}): {exc}")
    if contract["raw_format"] == "none" and not honest_degraded:
        if not parsed_tables:
            errors.append("[Check 2/3] output_contract=None with status='success' requires at least 1 valid cleaned table artifact")
        if rep_val is None and not cl_loaded:
            errors.append("[Check 2/3] output_contract=None with status='success' requires quality_report or change_log")

    if res_status not in VALID_STATUSES:
        errors.append(f"[Check 7] Invalid status '{res_status}'; expected one of {sorted(VALID_STATUSES)}")
    elif res_status in ("partial", "needs_review") and not has_reason:
        errors.append(f"[Check 7] status='{res_status}' requires non-empty 'limits' or 'uncertainty'")
    elif res_status == "success" and errors:
        errors.append("[Check 7] status='success' is incompatible with audit errors")
    else:
        passes.append(f"[Check 7] Status '{res_status}' boundary satisfied.")
    if parsed_tables and not cl_entries:
        for cp, _, trows in parsed_tables:
            hits = sum(1 for r in trows for c in r if str(c).strip() in ("-999", "-9999", "9999"))
            if hits:
                warnings.append(f"[Check 8] {cp.name} retains {hits} numeric sentinel cell(s) without change_log documentation.")
    exit_code = 1 if errors else 0
    print(json.dumps({"status": "fail" if errors else "pass", "exit_code": exit_code, "summary": {"checked_artifacts": checked_artifacts, "verified_metrics": {"output_rows": sum(len(r) for _, _, r in parsed_tables), "change_log_entries": len(cl_entries)}}, "errors": errors, "warnings": warnings, "passes": passes}, ensure_ascii=False, indent=2))
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean scientific tables, trace records and reproduce results")
    sub = parser.add_subparsers(dest="command", required=True)
    p_ins = sub.add_parser("inspect", help="Inspect input case, tables, encoding, dialect, and rules")
    p_ins.add_argument("--input", required=True); p_ins.add_argument("--task"); p_ins.add_argument("--workdir")
    p_aud = sub.add_parser("audit", help="Read-only audit of result.json and output artifacts")
    p_aud.add_argument("--input", required=True); p_aud.add_argument("--output", required=True)
    p_aud.add_argument("--cleaned"); p_aud.add_argument("--report"); p_aud.add_argument("--changelog")
    p_init = sub.add_parser("init", help="Index materials and prepare clean-spec.json")
    p_init.add_argument("--input", required=True)
    p_init.add_argument("--workdir", required=True)
    p_build = sub.add_parser("build", help="Apply field rules and deliver results")
    p_build.add_argument("--spec", required=True)
    p_build.add_argument("--out", required=True)
    p_build.add_argument("--input", help="Override the input directory for reuse")
    args = parser.parse_args()
    if args.command in ("init", "build"):
        import sqlite3
        try:
            if args.command == "init":
                from profile_inputs import initialize
                summary = initialize(Path(args.input), Path(args.workdir))
            else:
                from delivery import build
                summary = build(args.spec, args.out, args.input)
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0
        except (ValueError, KeyError, OSError, TypeError, ArithmeticError, LookupError,
                csv.Error, sqlite3.Error) as exc:
            parser.error(f"{args.command}: {exc}")
    return cmd_inspect(args) if args.command == "inspect" else cmd_audit(args)


if __name__ == "__main__":
    sys.exit(main())
