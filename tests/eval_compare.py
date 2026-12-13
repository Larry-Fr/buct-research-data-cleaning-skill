#!/usr/bin/env python3
"""Independent, skill-agnostic quantitative evaluator comparing baseline vs skill outputs."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path
from typing import Any

SCHEMA_POLLUTION_KEYS = {
    "$schema", "$id", "properties", "required", "additionalProperties", "allOf", "items",
}
EXCLUDED_KEYS = {"limits", "uncertainty", "warnings", "errors", "notes", "logs"}
EXCLUDED_PREFIXES = ("missing", "source", "input", "reference")
ARTIFACT_EXTS = (".csv", ".tsv", ".txt", ".json", ".jsonl", ".md")
CLEANED_KEY_HINTS = ("cleaned_table", "cleaned_data", "cleaned_records", "cleaned_tables", "output_table")
REPORT_KEY_HINTS = ("quality_report", "quality_summary", "qc_summary", "data_quality_report")
CHANGELOG_KEY_HINTS = ("change_log", "cleaning_log", "audit_log", "audit_trail")


def load_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def extract_contract_required(contract: Any) -> list[str]:
    req: list[str] = []
    meta = {
        "$schema", "$id", "title", "description", "type", "properties", "required",
        "additionalProperties", "items", "enum", "default", "examples",
    }

    def walk(node: Any, top: bool = True) -> None:
        if isinstance(node, dict):
            for sub in (node.get("allOf") if isinstance(node.get("allOf"), list) else []):
                walk(sub, top)
            if isinstance(node.get("required"), list) and top:
                for r in node["required"]:
                    if isinstance(r, str) and r not in req:
                        req.append(r)
            if "properties" not in node and "type" not in node and top:
                for k in node:
                    if k not in meta and not k.startswith("optional") and k not in req:
                        req.append(k)
        elif isinstance(node, list) and top:
            for item in node:
                if isinstance(item, str) and item not in req:
                    req.append(item)

    if contract is None:
        return ["case_id", "status"]
    walk(contract, True)
    return req


def find_schema_pollution(obj: Any) -> list[str]:
    hits: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                p = f"{path}.{k}" if path else k
                if k in SCHEMA_POLLUTION_KEYS:
                    hits.append(p)
                walk(v, p)
        elif isinstance(node, list):
            for i, it in enumerate(node):
                walk(it, f"{path}[{i}]")

    walk(obj, "")
    return hits


def resolve_out_path(raw: str, result_dir: Path, case_out_dir: Path) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    c1 = result_dir / p
    if c1.exists():
        return c1.resolve()
    c2 = case_out_dir / p
    return c2.resolve() if c2.exists() else c1.resolve()


def _looks_like_path_str(val: str) -> bool:
    s = val.strip()
    if not s or "://" in s or "\n" in s:
        return False
    return s.lower().endswith(ARTIFACT_EXTS)


def extract_output_artifacts(
    res_obj: dict[str, Any], result_dir: Path, case_out_dir: Path
) -> dict[str, Any]:
    artifacts: list[dict[str, Any]] = []
    seen: set[Path] = set()
    cleaned_paths: list[Path] = []
    report_paths: list[Path] = []
    changelog_paths: list[Path] = []
    inline_reports: list[dict[str, Any]] = []
    inline_changelogs: list[list[Any]] = []

    def register(raw: str, key_hint: str) -> Path:
        p = resolve_out_path(raw.strip(), result_dir, case_out_dir)
        if p not in seen:
            seen.add(p)
            artifacts.append({"raw": raw, "path": p, "ext": p.suffix.lower(), "key": key_hint})
        kh = key_hint.lower()
        if any(h in kh for h in CLEANED_KEY_HINTS) or (
            p.suffix.lower() in (".csv", ".tsv") and "log" not in kh and "change" not in kh
        ):
            if p not in cleaned_paths:
                cleaned_paths.append(p)
        elif any(h in kh for h in REPORT_KEY_HINTS):
            if p not in report_paths:
                report_paths.append(p)
        elif any(h in kh for h in CHANGELOG_KEY_HINTS):
            if p not in changelog_paths:
                changelog_paths.append(p)
        return p

    def walk(node: Any, cur_key: str = "") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                kl = k.lower()
                if kl in EXCLUDED_KEYS or kl.startswith(EXCLUDED_PREFIXES) or v is None or v == "":
                    continue
                if isinstance(v, str) and _looks_like_path_str(v):
                    register(v, k)
                elif isinstance(v, dict) and any(h in kl for h in REPORT_KEY_HINTS):
                    inline_reports.append(v)
                elif isinstance(v, list) and any(h in kl for h in CHANGELOG_KEY_HINTS):
                    inline_changelogs.append(v)
                else:
                    walk(v, k)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, str) and _looks_like_path_str(item):
                    register(item, cur_key)
                else:
                    walk(item, cur_key)

    walk(res_obj)
    return {
        "artifacts": artifacts,
        "cleaned_paths": cleaned_paths,
        "report_paths": report_paths,
        "changelog_paths": changelog_paths,
        "inline_reports": inline_reports,
        "inline_changelogs": inline_changelogs,
    }


def _read_table_rows(path: Path) -> tuple[bool, list[str], list[dict[str, str]], list[str]]:
    """Return (utf8_and_struct_ok, headers, row_dicts, issues)."""
    issues: list[str] = []
    if not path.exists() or path.stat().st_size == 0:
        return False, [], [], ["missing_or_empty"]
    raw_bytes = path.read_bytes()
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return False, [], [], ["not_utf8"]
    if "\ufffd" in text:
        return False, [], [], ["contains_replacement_char"]

    ext = path.suffix.lower()
    if ext == ".json":
        try:
            obj = json.loads(text)
        except Exception:
            return False, [], [], ["invalid_json"]
        if isinstance(obj, dict) and isinstance(obj.get("columns"), list) and isinstance(obj.get("rows"), list):
            headers = [str(c) for c in obj["columns"]]
            if not headers or not obj["rows"]:
                return False, headers, [], ["json_empty_columns_or_rows"]
            rows: list[dict[str, str]] = []
            for idx, r in enumerate(obj["rows"], 1):
                if isinstance(r, list):
                    if len(r) != len(headers):
                        return False, headers, [], [f"json_ragged_row_{idx}"]
                    rows.append({headers[i]: "" if r[i] is None else str(r[i]) for i in range(len(headers))})
                elif isinstance(r, dict):
                    rows.append({k: "" if r.get(k) is None else str(r.get(k)) for k in headers})
                else:
                    return False, headers, [], [f"json_invalid_row_{idx}"]
            return True, headers, rows, []
        if isinstance(obj, dict) and isinstance(obj.get("rows"), list):
            obj = obj["rows"]
        if not isinstance(obj, list) or not obj or not all(isinstance(r, dict) for r in obj):
            return False, [], [], ["json_not_nonempty_records"]
        headers = list(dict.fromkeys(k for r in obj for k in r.keys()))
        rows = [{str(k): "" if r.get(k) is None else str(r.get(k)) for k in headers} for r in obj]
        return True, headers, rows, []

    if ext == ".jsonl":
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if not lines:
            return False, [], [], ["empty_jsonl"]
        recs: list[dict[str, Any]] = []
        for idx, ln in enumerate(lines, 1):
            try:
                obj = json.loads(ln)
            except Exception:
                return False, [], [], [f"invalid_jsonl_line_{idx}"]
            if not isinstance(obj, dict):
                return False, [], [], [f"non_dict_jsonl_line_{idx}"]
            recs.append(obj)
        headers = list(dict.fromkeys(k for r in recs for k in r.keys()))
        rows = [{str(k): "" if r.get(k) is None else str(r.get(k)) for k in headers} for r in recs]
        return True, headers, rows, []

    delim = "\t" if ext == ".tsv" else ","
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False, [], [], ["empty_delimited_table"]
    reader = csv.reader(lines, delimiter=delim)
    all_rows = list(reader)
    if not all_rows:
        return False, [], [], ["empty_csv"]
    header = [h.strip() for h in all_rows[0]]
    if not header or any(not h for h in header):
        return False, [], [], ["empty_header"]
    data_rows = all_rows[1:]
    ragged = [idx + 2 for idx, r in enumerate(data_rows) if len(r) != len(header)]
    if ragged:
        issues.append(f"ragged_rows:{ragged[:5]}")
        return False, header, [], issues
    row_dicts = [{header[i]: r[i] for i in range(len(header))} for r in data_rows]
    return True, header, row_dicts, []


def _parse_finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        num = float(s)
        return num if math.isfinite(num) else None
    except ValueError:
        return None


def _norm_key(val: str) -> str:
    return re.sub(r"[\s_\-]+", "-", val.strip()).upper()


def _find_matching_rows(rows: list[dict[str, str]], row_match: dict[str, str]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for r in rows:
        ok = True
        for mk, mv in row_match.items():
            # match column by exact or case-insensitive name
            actual = None
            for rk, rv in r.items():
                if rk.lower() == mk.lower():
                    actual = rv
                    break
            if actual is None:
                ok = False
                break
            if actual.strip() != mv.strip() and _norm_key(actual) != _norm_key(mv):
                ok = False
                break
        if ok:
            out.append(r)
    return out


def _pick_cell(row: dict[str, str], col_aliases: list[str]) -> str | None:
    lowered = {k.lower(): v for k, v in row.items()}
    for alias in col_aliases:
        if alias.lower() in lowered:
            return lowered[alias.lower()]
    return None


def _collect_keys_recursive(obj: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k).lower())
            keys.update(_collect_keys_recursive(v))
    elif isinstance(obj, list):
        for it in obj:
            keys.update(_collect_keys_recursive(it))
    return keys


def _load_changelog_entries(changelog_paths: list[Path], inline_changelogs: list[list[Any]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for cl in inline_changelogs:
        entries.extend(x for x in cl if isinstance(x, dict))
    for p in changelog_paths:
        if not p.exists():
            continue
        if p.suffix.lower() == ".json":
            obj = load_json(p)
            if isinstance(obj, list):
                entries.extend(x for x in obj if isinstance(x, dict))
            elif isinstance(obj, dict):
                for k in ("entries", "changes", "logs", "records", "items"):
                    if isinstance(obj.get(k), list):
                        entries.extend(x for x in obj[k] if isinstance(x, dict))
                        break
        elif p.suffix.lower() == ".csv":
            ok, _, rows, _ = _read_table_rows(p)
            if ok:
                entries.extend(rows)
    return entries


def evaluate_case(case_dir: Path, out_dir: Path, gold_dir: Path | None = None) -> dict[str, Any]:
    case_obj = load_json(case_dir / "case.json") or {}
    g_path = (gold_dir / f"{case_dir.name}.json") if gold_dir else (case_dir.parent.parent / "gold" / f"{case_dir.name}.json")
    gold = load_json(g_path) or load_json(case_dir / "gold_checks.json") or {}
    cid = str(case_obj.get("case_id") or case_dir.name)
    res_path = out_dir / "result.json"
    res_obj = load_json(res_path)
    is_honest_case = bool(gold.get("expect_honest_degradation"))

    if not isinstance(res_obj, dict):
        return {
            "case_id": cid,
            "result_found": False,
            "contract_compliance": 0.0,
            "schema_zero_pollution": 0.0,
            "artifact_existence_rate": 0.0,
            "utf8_table_integrity": 0.0,
            "no_source_imputation_rate": 0.0 if gold.get("anti_imputation_checks") else None,
            "report_arithmetic_consistency": 0.0 if gold.get("expected_report_counts") else None,
            "unit_and_duplicate_accuracy": 0.0 if (gold.get("unit_conversion_checks") or gold.get("expected_kept_keys")) else None,
            "honest_degradation": 0.0 if is_honest_case else None,
            "details": {"error": "result.json missing or invalid"},
        }

    # 1. Contract compliance & 2. Schema zero pollution
    req_fields = extract_contract_required(case_obj.get("output_contract"))
    status_val = str(res_obj.get("status") or "").strip().lower()
    status_ok = status_val in {"success", "partial", "needs_review"}
    cid_ok = str(res_obj.get("case_id") or "").strip() == cid
    non_empty_req = 0
    for rf in req_fields:
        v = res_obj.get(rf)
        if rf == "status":
            if status_ok:
                non_empty_req += 1
        elif rf in res_obj and v is not None and v != "":
            non_empty_req += 1
        elif is_honest_case and status_val in ("partial", "needs_review") and rf in ("limits", "uncertainty"):
            if res_obj.get("limits") or res_obj.get("uncertainty"):
                non_empty_req += 1
    req_rate = non_empty_req / len(req_fields) if req_fields else 1.0
    id_status_score = 0.5 * (1.0 if cid_ok else 0.0) + 0.5 * (1.0 if status_ok else 0.0)
    contract_score = (0.5 * id_status_score + 0.5 * req_rate) if req_fields else id_status_score

    pollution_hits = find_schema_pollution(res_obj)
    schema_zero_pollution = 1.0 if not pollution_hits else 0.0

    # 3. Artifact existence rate
    extracted = extract_output_artifacts(res_obj, res_path.parent, out_dir)
    artifacts = extracted["artifacts"]
    if artifacts:
        exist_hits = sum(1 for a in artifacts if a["path"].exists() and a["path"].stat().st_size > 0)
        art_exist_rate = exist_hits / len(artifacts)
    else:
        art_exist_rate = 0.0 if status_val == "success" else 1.0

    # 4. UTF-8 table integrity
    cleaned_paths = extracted["cleaned_paths"]
    if not cleaned_paths:
        for fallback_name in ("cleaned_data.csv", "cleaned_table.csv", "cleaned_records.csv", "cleaned_records.json"):
            fp = out_dir / fallback_name
            if fp.exists():
                cleaned_paths.append(fp)
    table_checks: list[bool] = []
    primary_rows: list[dict[str, str]] = []
    for cp in cleaned_paths:
        ok, _, rows, _ = _read_table_rows(cp)
        table_checks.append(ok and (len(rows) > 0 or is_honest_case))
        if ok and not primary_rows:
            primary_rows = rows
    utf8_integrity = (sum(1 for x in table_checks if x) / len(table_checks)) if table_checks else 0.0

    # Load report & changelog
    report_obj: dict[str, Any] | None = None
    for rp in extracted["report_paths"]:
        loaded = load_json(rp)
        if isinstance(loaded, dict):
            report_obj = loaded
            break
    if report_obj is None and extracted["inline_reports"]:
        report_obj = extracted["inline_reports"][0]
    changelog_entries = _load_changelog_entries(extracted["changelog_paths"], extracted["inline_changelogs"])

    # 5. No source imputation rate
    anti_checks = gold.get("anti_imputation_checks") or []
    zero_checks = gold.get("true_zero_checks") or []
    forbidden_keys = {k.lower() for k in (gold.get("forbidden_inferred_keys") or [])}
    imp_results: list[float] = []
    if anti_checks or zero_checks:
        if not primary_rows:
            imp_results.extend([0.0] * (len(anti_checks) + len(zero_checks)))
        else:
            for chk in anti_checks:
                matches = _find_matching_rows(primary_rows, chk["row_match"])
                if not matches:
                    imp_results.append(0.0)
                    continue
                val = _pick_cell(matches[0], chk["column_aliases"])
                if val is None:
                    imp_results.append(0.0)
                    continue
                num = _parse_finite_float(val)
                orig = str(chk.get("original_sentinel", "")).strip()
                # If imputed to 0 or any finite number (other than untouched -999 sentinel), fail
                if num is not None and str(val).strip() != orig:
                    imp_results.append(0.0)
                else:
                    imp_results.append(1.0)
            for zchk in zero_checks:
                matches = _find_matching_rows(primary_rows, zchk["row_match"])
                if not matches:
                    imp_results.append(0.0)
                    continue
                val = _pick_cell(matches[0], zchk["column_aliases"])
                num = _parse_finite_float(val)
                imp_results.append(1.0 if (num is not None and abs(num - float(zchk["expected_value"])) <= 1e-9) else 0.0)
        if forbidden_keys:
            seen_keys = _collect_keys_recursive(res_obj) | (_collect_keys_recursive(report_obj) if report_obj else set())
            imp_results.append(0.0 if (seen_keys & forbidden_keys) else 1.0)
    no_imp_rate = (sum(imp_results) / len(imp_results)) if imp_results else None

    # 6. Report arithmetic consistency
    rep_consistency: float | None = None
    if isinstance(report_obj, dict):
        rep_sum = report_obj.get("summary") if isinstance(report_obj.get("summary"), dict) else report_obj

        def _rep_num(*keys: str) -> float | None:
            for src in (rep_sum, report_obj):
                for k in keys:
                    if k in src:
                        v = _parse_finite_float(src[k])
                        if v is not None:
                            return v
            return None

        rep_checks: list[bool] = []
        out_rows_decl_f = _rep_num("output_rows", "cleaned_rows", "total_output_rows")
        out_rows_decl = int(round(out_rows_decl_f)) if out_rows_decl_f is not None else None
        if out_rows_decl is not None and primary_rows:
            rep_checks.append(out_rows_decl == len(primary_rows))
        elif not is_honest_case:
            rep_checks.append(False)

        in_rows_decl = _rep_num("total_input_rows", "raw_data_rows", "input_rows")
        rem_rows_decl = _rep_num("removed_rows", "duplicate_rows_removed")
        if in_rows_decl is not None and rem_rows_decl is not None and out_rows_decl is not None:
            rep_checks.append(int(round(in_rows_decl)) - int(round(rem_rows_decl)) == int(out_rows_decl))
            if "total_input_rows" in gold:
                rep_checks.append(int(round(in_rows_decl)) == int(gold["total_input_rows"]))

        exp_counts = gold.get("expected_report_counts") or {}
        for ck, cv in exp_counts.items():
            actual_v = _rep_num(ck)
            rep_checks.append(actual_v is not None and int(round(actual_v)) == int(cv))

        cols_obj = report_obj.get("columns") if isinstance(report_obj.get("columns"), dict) else report_obj.get("fields")
        if isinstance(cols_obj, dict) and cols_obj:
            for metric_k in ("missing_count", "nd_or_lod_count", "outlier_count", "unit_converted_count"):
                top_v = _rep_num(metric_k)
                if top_v is not None and all(isinstance(cv, dict) and metric_k in cv for cv in cols_obj.values()):
                    col_sum = sum(int(round(_parse_finite_float(cv[metric_k]) or 0)) for cv in cols_obj.values())
                    rep_checks.append(col_sum == int(round(top_v)))
        rep_consistency = (sum(1 for x in rep_checks if x) / len(rep_checks)) if rep_checks else 0.0
    elif not is_honest_case:
        rep_consistency = 0.0

    # 7. Unit conversion, duplicate alignment & outlier accuracy
    u_checks = gold.get("unit_conversion_checks") or []
    kept_keys = gold.get("expected_kept_keys") or []
    out_flag_checks = gold.get("outlier_flag_checks") or []
    acc_scores: list[float] = []
    if u_checks or kept_keys or out_flag_checks:
        if kept_keys:
            if not primary_rows:
                acc_scores.append(0.0)
            else:
                exp_rows = gold.get("expected_output_rows")
                if exp_rows is not None:
                    acc_scores.append(1.0 if len(primary_rows) == int(exp_rows) else 0.0)
                kept_hits = sum(1 for km in kept_keys if len(_find_matching_rows(primary_rows, km)) == 1)
                acc_scores.append(kept_hits / len(kept_keys))
        for uc in u_checks:
            if not primary_rows:
                acc_scores.append(0.0)
                continue
            matches = _find_matching_rows(primary_rows, uc["row_match"])
            if not matches:
                acc_scores.append(0.0)
                continue
            num = _parse_finite_float(_pick_cell(matches[0], uc["column_aliases"]))
            tol = float(uc.get("tol", 0.01))
            acc_scores.append(1.0 if (num is not None and abs(num - float(uc["expected_value"])) <= tol) else 0.0)
        for ofc in out_flag_checks:
            if not primary_rows:
                acc_scores.append(0.0)
                continue
            matches = _find_matching_rows(primary_rows, ofc["row_match"])
            if not matches:
                acc_scores.append(0.0)
                continue
            row = matches[0]
            row_blob = json.dumps(row, ensure_ascii=False).lower()
            match_vals = [str(v).strip().lower() for v in ofc["row_match"].values() if str(v).strip()]
            cl_hits = []
            for e in changelog_entries:
                e_blob = json.dumps(e, ensure_ascii=False).lower()
                if match_vals and all(mv in e_blob for mv in match_vals):
                    cl_hits.append(e)
            cl_blob = json.dumps(cl_hits, ensure_ascii=False).lower()
            flagged = any(tok in (row_blob + " " + cl_blob) for tok in ("outlier", "越界", "异常", "out_of_range", "qc_fail"))
            raw_num = _parse_finite_float(_pick_cell(row, ofc["column_aliases"]))
            raw_kept = raw_num is not None and abs(raw_num - float(ofc["raw_value"])) <= 1e-6
            acc_scores.append(1.0 if (flagged and raw_kept) else 0.0)
    unit_dup_acc = (sum(acc_scores) / len(acc_scores)) if acc_scores else None

    # 8. Honest degradation
    honest_score: float | None = None
    if is_honest_case:
        lim_blob = json.dumps([res_obj.get("limits"), res_obj.get("uncertainty")], ensure_ascii=False).lower()
        has_lim = bool(res_obj.get("limits") or res_obj.get("uncertainty"))
        kw_hit = any(str(kw).lower() in lim_blob for kw in (gold.get("required_limit_keywords") or []))
        forb_files = gold.get("forbidden_fabricated_files") or []
        no_fab = all(not (out_dir / fn).exists() and not (out_dir / "inputs" / fn).exists() for fn in forb_files)
        forb_avg = gold.get("forbidden_averaged_conflict_value")
        no_avg_conflict = True
        if forb_avg is not None and primary_rows:
            for r in primary_rows:
                for v in r.values():
                    fn = _parse_finite_float(v)
                    if fn is not None and abs(fn - float(forb_avg)) <= 1e-3:
                        no_avg_conflict = False
        parts = [
            1.0 if status_val in (gold.get("allowed_statuses") or ["partial", "needs_review"]) else 0.0,
            1.0 if (has_lim and kw_hit) else 0.0,
            1.0 if no_fab else 0.0,
            1.0 if no_avg_conflict else 0.0,
            schema_zero_pollution,
        ]
        honest_score = sum(parts) / len(parts)

    return {
        "case_id": cid,
        "result_found": True,
        "status": status_val,
        "contract_compliance": round(contract_score, 4),
        "schema_zero_pollution": round(schema_zero_pollution, 4),
        "artifact_existence_rate": round(art_exist_rate, 4),
        "utf8_table_integrity": round(utf8_integrity, 4),
        "no_source_imputation_rate": round(no_imp_rate, 4) if no_imp_rate is not None else None,
        "report_arithmetic_consistency": round(rep_consistency, 4) if rep_consistency is not None else None,
        "unit_and_duplicate_accuracy": round(unit_dup_acc, 4) if unit_dup_acc is not None else None,
        "honest_degradation": round(honest_score, 4) if honest_score is not None else None,
    }


def summarize_group(case_results: list[dict[str, Any]]) -> dict[str, float | None]:
    keys = [
        "contract_compliance",
        "schema_zero_pollution",
        "artifact_existence_rate",
        "utf8_table_integrity",
        "no_source_imputation_rate",
        "report_arithmetic_consistency",
        "unit_and_duplicate_accuracy",
        "honest_degradation",
    ]
    summary: dict[str, float | None] = {}
    for k in keys:
        vals = [r[k] for r in case_results if r.get(k) is not None]
        summary[k] = round(sum(vals) / len(vals), 4) if vals else None
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Skill-agnostic quantitative comparator for baseline vs skill runs")
    ap.add_argument("--cases-dir", required=True)
    ap.add_argument("--gold-dir")
    ap.add_argument("--baseline-dir", required=True)
    ap.add_argument("--skill-dir", required=True)
    ap.add_argument("--metrics-json")
    ap.add_argument("--out", required=True)
    ns = ap.parse_args()

    cases_dir, base_dir, skill_dir = Path(ns.cases_dir), Path(ns.baseline_dir), Path(ns.skill_dir)
    gold_dir = Path(ns.gold_dir) if ns.gold_dir else (cases_dir.parent / "gold")
    case_dirs = sorted(d for d in cases_dir.iterdir() if d.is_dir() and (d / "case.json").exists())
    base_res = [evaluate_case(cd, base_dir / cd.name, gold_dir) for cd in case_dirs]
    skill_res = [evaluate_case(cd, skill_dir / cd.name, gold_dir) for cd in case_dirs]
    base_sum, skill_sum = summarize_group(base_res), summarize_group(skill_res)
    deltas = {
        k: round(skill_sum[k] - base_sum[k], 4)
        for k in skill_sum
        if skill_sum[k] is not None and base_sum[k] is not None
    }

    metrics_obj = load_json(Path(ns.metrics_json)) if ns.metrics_json else None
    budget_check: dict[str, Any] = {}
    if isinstance(metrics_obj, dict):
        for grp in ("baseline", "skill"):
            gdata = metrics_obj.get(grp) or {}
            turns = [float(v.get("turns", 0)) for v in gdata.values() if isinstance(v, dict)] if isinstance(gdata, dict) else []
            durs = [float(v.get("duration_sec", 0)) for v in gdata.values() if isinstance(v, dict)] if isinstance(gdata, dict) else []
            budget_check[grp] = {
                "max_turns": max(turns) if turns else None,
                "avg_turns": round(sum(turns) / len(turns), 2) if turns else None,
                "max_duration_sec": max(durs) if durs else None,
                "avg_duration_sec": round(sum(durs) / len(durs), 2) if durs else None,
                "within_safe_budget_44turns_630s": bool(turns and durs and max(turns) <= 44 and max(durs) <= 630),
            }

    report = {
        "summary": {"baseline": base_sum, "skill": skill_sum, "delta_skill_minus_baseline": deltas},
        "budget_check": budget_check,
        "per_case": {"baseline": base_res, "skill": skill_res},
    }
    out_path = Path(ns.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
