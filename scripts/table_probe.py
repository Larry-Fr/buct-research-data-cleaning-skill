#!/usr/bin/env python3
"""Pure-stdlib encoding, schema, discovery, and multi-format table probe helpers."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

SCHEMA_META_KEYS = {"$schema", "properties", "required", "allOf", "items", "additionalProperties"}
ALL_SCHEMA_META_KEYS = SCHEMA_META_KEYS | {"type", "title", "description", "default", "enum", "anyOf", "oneOf", "format"}
MISSING_SENTINELS = {"", "na", "n/a", "nan", "null", "none", "-999", "-9999", "9999", "nd", "n.d.", "未检出", "<lod", "<loq"}
ND_EXACT = {"nd", "n.d.", "未检出", "<lod", "<loq"}
IMPUTE_ACTIONS = {"impute", "imputed", "imputation", "fill", "fill_mean", "fill_median", "fill_mode", "fill_zero", "fill_na"}
TABLE_EXTS = {".csv", ".tsv", ".txt", ".dat", ".json", ".jsonl", ".sqlite", ".db"}

LOD_RE = re.compile(r"^<\s*(?:lod|loq|\d+(?:\.\d+)?)(?:\s*\([^)]*\))?\s*$", re.I)
ND_ANNOT_RE = re.compile(r"^(?:nd|n\.d\.|未检出)\s*(?:\([^)]*\))?$", re.I)
THOUSANDS_RE = re.compile(r"^-?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
UNIT_INLINE_RE = re.compile(r"^-?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?\s*(?:mg/L|μg/mL|µg/mL|ug/mL|mg/kg|ug/L|%|℃|K|ppm|ppb|mmol/L|mol/L|g/L)\b", re.I)
UNIT_NUM_RE = re.compile(r"^-?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?\s*[A-Za-z%℃µμ°/][A-Za-z0-9/%µμ℃°\-\^]*$")
MOJIBAKE_RE = re.compile(r"(?:Ã[\x80-\xbf]|Â[\x80-\xbf]|ï»¿|â€[™œž¦“”])")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def load_json_sig(path: Path) -> Any:
    return json.loads(path.read_bytes().decode("utf-8-sig"))


def is_nd_or_lod(value: Any) -> bool:
    if value is None:
        return False
    s = str(value).strip()
    return s.lower() in ND_EXACT or bool(LOD_RE.match(s)) or bool(ND_ANNOT_RE.match(s))


def is_missing_sentinel(value: Any) -> bool:
    if value is None:
        return True
    s = str(value).strip()
    return s.lower() in MISSING_SENTINELS or is_nd_or_lod(s)


def is_finite_number(value: Any, allow_unit_suffix: bool = False) -> tuple[bool, float | None]:
    if isinstance(value, bool) or value is None:
        return False, None
    if isinstance(value, (int, float)):
        f = float(value)
        return math.isfinite(f), (f if math.isfinite(f) else None)
    s = str(value).strip().replace(",", "")
    if not s:
        return False, None
    if allow_unit_suffix and UNIT_NUM_RE.match(s):
        num_part = re.match(r"^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", s)
        if num_part:
            s = num_part.group(0)
    try:
        f = float(s)
        return math.isfinite(f), (f if math.isfinite(f) else None)
    except ValueError:
        return False, None


def find_schema_pollution(obj: Any, prefix: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if k in SCHEMA_META_KEYS:
                hits.append(path)
            hits.extend(find_schema_pollution(v, path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(find_schema_pollution(item, f"{prefix}[{idx}]"))
    return hits


def _guess_artifact_keys(fields: list[str], field_types: dict[str, str]) -> list[str]:
    hints = ("clean", "table", "report", "log", "manifest", "file", "path", "output", "data")
    skip = {"case_id", "status", "limits", "uncertainty", "notes", "warnings", "errors"}
    return [f for f in fields if f not in skip and any(h in f.lower() for h in hints) and field_types.get(f, "") in ("", "string", "str", "array", "object")]


def parse_output_contract(contract: Any) -> dict[str, Any]:
    if contract is None:
        return {"raw_format": "none", "required_fields": [], "field_types": {}, "explicit_artifact_keys": []}
    if isinstance(contract, list):
        fields = [str(x) for x in contract if isinstance(x, str) and x not in ALL_SCHEMA_META_KEYS]
        return {"raw_format": "list", "required_fields": fields, "field_types": {}, "explicit_artifact_keys": _guess_artifact_keys(fields, {})}
    if not isinstance(contract, dict):
        return {"raw_format": "none", "required_fields": [], "field_types": {}, "explicit_artifact_keys": []}

    is_schema = "$schema" in contract or isinstance(contract.get("properties"), dict) or isinstance(contract.get("allOf"), list) or (contract.get("type") == "object" and ("properties" in contract or "required" in contract))
    if is_schema:
        props, req = {}, []

        def _collect(node: Any) -> None:
            if not isinstance(node, dict):
                return
            if isinstance(node.get("properties"), dict):
                for pk, pv in node["properties"].items():
                    if pk not in ALL_SCHEMA_META_KEYS:
                        props[pk] = pv
            for rk in node.get("required") or []:
                if isinstance(rk, str) and rk not in ALL_SCHEMA_META_KEYS and rk not in req:
                    req.append(rk)
            for sub in node.get("allOf") or []:
                _collect(sub)

        _collect(contract)
        ftypes = {k: ("|".join(str(x) for x in v["type"]) if isinstance(v.get("type"), list) else v["type"]) for k, v in props.items() if isinstance(v, dict) and isinstance(v.get("type"), (str, list))}
        req_fields = req if req else list(props.keys())
        return {"raw_format": "json_schema", "required_fields": req_fields, "field_types": ftypes, "explicit_artifact_keys": _guess_artifact_keys(list(props.keys()) or req_fields, ftypes)}

    req_fields, ftypes = [], {}
    for k, v in contract.items():
        if k in ALL_SCHEMA_META_KEYS:
            continue
        if isinstance(v, dict):
            if v.get("required") is not False:
                req_fields.append(k)
            if isinstance(v.get("type"), str):
                ftypes[k] = v["type"]
        else:
            req_fields.append(k)
            if isinstance(v, str) and v.lower() in {"string", "str", "number", "integer", "boolean", "array", "object"}:
                ftypes[k] = v.lower()
    return {"raw_format": "dict", "required_fields": req_fields, "field_types": ftypes, "explicit_artifact_keys": _guess_artifact_keys(req_fields, ftypes)}


def probe_encoding(raw_bytes: bytes) -> tuple[str, dict[str, Any]]:
    has_bom, detected, text = False, "unknown", ""
    for bom, enc, label in ((b"\xef\xbb\xbf", "utf-8-sig", "utf-8-sig"), (b"\xff\xfe", "utf-16", "utf-16-le"), (b"\xfe\xff", "utf-16", "utf-16-be")):
        if raw_bytes.startswith(bom):
            has_bom = True
            try:
                text, detected = raw_bytes.decode(enc), label
            except UnicodeDecodeError:
                text = ""
            break
    if detected == "unknown":
        for enc, label in (("utf-8", "utf-8"), ("gb18030", "gb18030"), ("cp1252", "latin-1"), ("latin-1", "latin-1")):
            try:
                text, detected = raw_bytes.decode(enc), label
                break
            except UnicodeDecodeError:
                continue
        if detected == "unknown":
            text = raw_bytes.decode("utf-8", errors="replace")

    line_endings = [name for name, pat in (("CRLF", r"\r\n"), ("LF", r"(?<!\r)\n"), ("CR", r"\r(?!\n)")) if re.search(pat, text)]
    repl_count = text.count("\ufffd")
    mojibake = repl_count > 0 or bool(MOJIBAKE_RE.search(text)) or bool(CTRL_RE.search(text))
    return text, {"detected_encoding": detected, "has_bom": has_bom, "line_endings": line_endings, "mojibake_suspected": mojibake, "replacement_char_count": repl_count}


def _detect_preamble_and_delimiter(raw_lines: list[str], suffix: str) -> tuple[int, str]:
    preamble, n = 0, len(raw_lines)
    while preamble < n and (not raw_lines[preamble].strip() or raw_lines[preamble].lstrip().startswith("#")):
        preamble += 1
    sample_lines = [ln for ln in raw_lines[preamble : preamble + 40] if ln.strip() and not ln.lstrip().startswith("#")]
    if not sample_lines:
        return preamble, ("\t" if suffix == ".tsv" else ",")

    candidates = ["\t", ",", ";", "|"] if suffix == ".tsv" else [",", "\t", ";", "|"]
    best_delim, best_score, best_mode = candidates[0], (-1, -1.0), 1
    for delim in candidates:
        counts = []
        for ln in sample_lines[:25]:
            try:
                counts.append(len(next(csv.reader([ln], delimiter=delim))))
            except csv.Error:
                counts.append(ln.count(delim) + 1)
        multi = [c for c in counts if c >= 2]
        if not multi:
            continue
        mode_c, freq = Counter(multi).most_common(1)[0]
        score = (1 if freq >= 2 or len(sample_lines) == 1 else 0, freq / max(len(counts), 1) + (0.05 if delim == "\t" and suffix == ".tsv" else 0.0))
        # Decimal commas can tie the actual separator when a data row is ragged.
        score += (counts[0] == mode_c,)
        if score > best_score:
            best_score, best_delim, best_mode = score, delim, mode_c

    if best_mode >= 2:
        while preamble < n:
            s = raw_lines[preamble].strip()
            if not s or s.startswith("#"):
                preamble += 1
                continue
            try:
                cols = len(next(csv.reader([raw_lines[preamble]], delimiter=best_delim)))
            except csv.Error:
                cols = raw_lines[preamble].count(best_delim) + 1
            if cols < 2 and preamble + 1 < n:
                preamble += 1
            else:
                break
    return preamble, best_delim


def parse_delimited_table(text: str, suffix: str) -> dict[str, Any]:
    raw_lines = text.splitlines()
    preamble, delim = _detect_preamble_and_delimiter(raw_lines, suffix)
    body_lines = raw_lines[preamble:]
    quote_anomaly_rows: list[int] = []
    in_quote, open_line = False, 0
    for idx, ln in enumerate(body_lines, start=preamble + 1):
        i = 0
        while i < len(ln):
            if ln[i] == '"':
                if i + 1 < len(ln) and ln[i + 1] == '"':
                    i += 2
                    continue
                in_quote = not in_quote
                open_line = idx if in_quote else open_line
            i += 1
        if in_quote and idx - open_line >= 3 and open_line not in quote_anomaly_rows:
            quote_anomaly_rows.append(open_line)
    if in_quote and open_line and open_line not in quote_anomaly_rows:
        quote_anomaly_rows.append(open_line)

    parsed_rows: list[tuple[int, list[str]]] = []
    try:
        reader = csv.reader(io.StringIO("\n".join(body_lines)), delimiter=delim)
        prev_line = 0
        for row in reader:
            start_line = preamble + prev_line + 1
            prev_line = reader.line_num
            if any(cell.strip() for cell in row):
                parsed_rows.append((start_line, row))
    except csv.Error:
        for offset, ln in enumerate(body_lines, start=preamble + 1):
            if ln.strip():
                if offset not in quote_anomaly_rows:
                    quote_anomaly_rows.append(offset)
                parsed_rows.append((offset, ln.split(delim)))

    if not parsed_rows:
        return {"dialect_probe": {"format": "delimited", "preamble_line_count": preamble, "delimiter": delim, "header": [], "header_col_count": 0, "data_row_count": 0, "ragged_row_numbers": [], "quote_anomaly_rows": sorted(quote_anomaly_rows), "json_key_consistency": True}, "rows": []}
    header = [c.strip() for c in parsed_rows[0][1]]
    h_count, data_pairs = len(header), parsed_rows[1:]
    return {"dialect_probe": {"format": "delimited", "preamble_line_count": preamble, "delimiter": delim, "header": header, "header_col_count": h_count, "data_row_count": len(data_pairs), "ragged_row_numbers": [ln for ln, r in data_pairs if len(r) != h_count], "quote_anomaly_rows": sorted(quote_anomaly_rows), "json_key_consistency": True}, "rows": [r for _, r in data_pairs]}


def parse_json_table(text: str, is_jsonl: bool) -> dict[str, Any]:
    if is_jsonl:
        records = [json.loads(ln.strip()) for ln in text.splitlines() if ln.strip()]
    else:
        obj = json.loads(text)
        if isinstance(obj, list):
            records = obj
        elif isinstance(obj, dict) and isinstance(obj.get("columns"), list) and isinstance(obj.get("rows"), list):
            header = [str(c) for c in obj["columns"]]
            rows = [["" if v is None else str(v) for v in (r if isinstance(r, list) else [r])] for r in obj["rows"]]
            return {"dialect_probe": {"format": "json", "preamble_line_count": 0, "delimiter": "", "header": header, "header_col_count": len(header), "data_row_count": len(rows), "ragged_row_numbers": [i + 1 for i, r in enumerate(rows) if len(r) != len(header)], "quote_anomaly_rows": [], "json_key_consistency": True}, "rows": rows}
        elif isinstance(obj, dict):
            records = next((obj[k] for k in ("rows", "data", "records", "items") if isinstance(obj.get(k), list)), [obj])
        else:
            records = [obj]

    dict_recs = [r for r in records if isinstance(r, dict)]
    if dict_recs and len(dict_recs) == len(records):
        header, key_consistent = list(dict_recs[0].keys()), True
        first_set = set(header)
        for rec in dict_recs[1:]:
            if set(rec.keys()) != first_set:
                key_consistent = False
                header.extend(k for k in rec.keys() if k not in header)
        rows = [["" if rec.get(k) is None else str(rec.get(k)) for k in header] for rec in dict_recs]
    else:
        key_consistent = not (records and dict_recs)
        rows = [["" if v is None else str(v) for v in (r if isinstance(r, list) else [r])] for r in records]
        header = [f"col_{i+1}" for i in range(max((len(r) for r in rows), default=0))]
    ragged = [i for i, row in enumerate(rows, 1) if len(row) != len(header)]
    return {"dialect_probe": {"format": "jsonl" if is_jsonl else "json", "preamble_line_count": 0, "delimiter": "", "header": header, "header_col_count": len(header), "data_row_count": len(rows), "ragged_row_numbers": ragged, "quote_anomaly_rows": [], "json_key_consistency": key_consistent}, "rows": rows}


def probe_sqlite_table(path: Path, include_all_rows: bool = False, selected: str | None = None) -> dict[str, Any]:
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")]
        if selected is not None and selected not in tables:
            raise ValueError(f"Declared SQLite table {selected!r} missing in {path.name}")
        header, total_rows, rows = [], 0, []
        counts = {}
        for t in tables:
            name = t.replace('"', '""')
            counts[t] = cur.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            if selected is not None and t != selected:
                continue
            cols = [r[1] for r in cur.execute(f'PRAGMA table_info("{name}")').fetchall()]
            header = header or cols
            total_rows += counts[t]
            if include_all_rows or not rows:
                q = f'SELECT * FROM "{name}"' + ('' if include_all_rows else ' LIMIT 3')
                rows.extend([["" if v is None else str(v) for v in sr] for sr in cur.execute(q).fetchall()])
        return {"dialect_probe": {"format": "sqlite", "preamble_line_count": 0, "delimiter": "", "header": header, "header_col_count": len(header), "data_row_count": total_rows, "ragged_row_numbers": [], "quote_anomaly_rows": [], "json_key_consistency": True, "sqlite_tables": tables, "sqlite_counts": counts, "selected_table": selected}, "rows": rows}
    finally:
        conn.close()


def scan_dirty_signals(rows: list[list[str]]) -> dict[str, Any]:
    sentinels: Counter[str] = Counter()
    inline_hits = 0
    dup_groups = sum(1 for c in Counter(str(r[0]).strip() for r in rows if r and str(r[0]).strip()).values() if c > 1)
    for row in rows:
        for cell in row:
            s = str(cell).strip()
            if is_missing_sentinel(s):
                sentinels[s if s else "<EMPTY>"] += 1
            elif THOUSANDS_RE.match(s) or UNIT_INLINE_RE.match(s):
                inline_hits += 1
    return {"missing_sentinels_seen": dict(sentinels), "comma_thousands_or_unit_inline_hits": inline_hits, "duplicate_first_col_groups": dup_groups, "sample_rows": [list(r) for r in rows[:3]]}


def probe_any_table(path: Path, include_all_rows: bool = False, selected: str | None = None) -> tuple[dict[str, Any], list[list[str]]]:
    size_bytes, suffix = path.stat().st_size, path.suffix.lower()
    if suffix in (".sqlite", ".db"):
        parsed = probe_sqlite_table(path, include_all_rows=include_all_rows, selected=selected)
        enc = {"detected_encoding": "binary-sqlite", "has_bom": False, "line_endings": [], "mojibake_suspected": False, "replacement_char_count": 0}
        return {"size_bytes": size_bytes, "encoding_probe": enc, "dialect_probe": parsed["dialect_probe"], "dirty_signals": scan_dirty_signals(parsed["rows"])}, parsed["rows"]
    text, enc = probe_encoding(path.read_bytes())
    if suffix in (".json", ".jsonl"):
        try:
            parsed = parse_json_table(text, is_jsonl=(suffix == ".jsonl"))
        except (json.JSONDecodeError, ValueError):
            parsed = parse_delimited_table(text, suffix)
    else:
        parsed = parse_delimited_table(text, suffix)
    return {"size_bytes": size_bytes, "encoding_probe": enc, "dialect_probe": parsed["dialect_probe"], "dirty_signals": scan_dirty_signals(parsed["rows"])}, parsed["rows"]


def collect_case_files(case_data: dict[str, Any], case_dir: Path, workdir: Path) -> list[tuple[str, Path]]:
    found, all_exts = {}, TABLE_EXTS | {".yaml", ".yml", ".md"}

    def _resolve(raw: str) -> Path:
        p = Path(raw)
        if p.is_absolute():
            return p
        for base in (case_dir, workdir, case_dir.parent):
            if (base / p).exists():
                return (base / p).resolve()
        return (case_dir / p).resolve()

    def _walk(node: Any, hint: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k not in {"output_contract", "case_id", "status", "expected", "gold"}:
                    _walk(v, str(k))
        elif isinstance(node, list):
            for x in node:
                _walk(x, hint)
        elif isinstance(node, str) and node.strip() and any(node.strip().lower().endswith(e) for e in all_exts):
            rp = _resolve(node.strip())
            if rp.name.lower() != "quality-gold.md" and rp not in found:
                found[rp] = hint

    _walk(case_data, "")
    for d in (case_dir, case_dir / "data", case_dir / "inputs", case_dir / "tables", case_dir / "rules"):
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if p.is_file() and p.name.lower() not in {"case.json", "result.json", "task.md", "quality-gold.md", "resources.yaml"} and p.suffix.lower() in all_exts and p.resolve() not in found:
                    found[p.resolve()] = ""
    return [(h, p) for p, h in found.items()]


def classify_role(hint: str, path: Path) -> str | None:
    ln, lh = path.name.lower(), hint.lower()
    if ln == "quality-gold.md":
        return None
    if path.suffix.lower() in (".sqlite", ".db"):
        return "tables"
    note = any(word in path.stem.lower() or word in lh for word in ("note", "readme", "说明", "备注"))
    if note and path.suffix.lower() == ".txt" and lh not in ("table", "tables", "data") and path.is_file() and path.stat().st_size < 65536:
        text = probe_encoding(path.read_bytes())[0].strip()
        if len(text.splitlines()) == 1 and not any(c in text for c in (",", ";", "|", "\t")):
            return "workorders"
    if any(w in lh or w in ln for w in ("dict", "schema", "glossary", "字典")):
        return "dictionaries"
    if any(w in lh or w in ln for w in ("qc", "rule", "unit", "metric", "threshold", "规则", "标准")):
        return "qc_rules"
    if any(w in lh or w in ln for w in ("workorder", "order", "instruction", "工单")):
        return "workorders"
    if any(w in lh for w in ("table", "data", "input", "source", "file")) or path.suffix.lower() in TABLE_EXTS:
        return "tables"
    return None


def sqlite_selection(files, case_data, warnings):
    """Use an explicit, unambiguous selector only for a single database."""
    if sum(p.suffix.lower() in (".db", ".sqlite") for _, p in files) != 1:
        return None
    names = [case_data.get("sqlite_table")]
    for hint, path in files:
        if not hint or path.suffix.lower() != ".json" or classify_role(hint, path) != "qc_rules":
            continue
        try:
            rule = load_json_sig(path)
        except (OSError, ValueError):
            warnings.append(f"Cannot verify table selector in {path.name}")
            return None
        if isinstance(rule, dict):
            names.extend(rule.get(key) for key in ("table", "sqlite_table"))
    choices = {s for s in names if isinstance(s, str) and s.strip()}
    if len(choices) > 1:
        warnings.append("Conflicting SQLite table selectors. Review the input rules.")
    return next(iter(choices)) if len(choices) == 1 else None


def build_raw_pool(case_data: dict[str, Any], case_dir: Path, warnings=None, errors=None) -> tuple[set[str], list[int], bool]:
    pool, row_counts, all_ok = set(), [], True
    warnings = [] if warnings is None else warnings
    files = collect_case_files(case_data, case_dir, case_dir)
    selected = sqlite_selection(files, case_data, warnings)
    for hint, fpath in files:
        if classify_role(hint, fpath) == "tables":
            if not fpath.is_file():
                all_ok = False
                continue
            try:
                info, rows = probe_any_table(fpath, include_all_rows=True, selected=selected)
                dp = info["dialect_probe"]
                if len(dp.get("sqlite_tables", [])) > 1 and not selected:
                    warnings.append(f"{fpath.name}: ambiguous SQLite scope. Skipped external row total; raw pool covers all tables.")
                    all_ok = False
                row_counts.append(dp["data_row_count"])
                for r in rows:
                    for c in r:
                        s = str(c).strip()
                        pool.add(s)
                        ok, num = is_finite_number(s)
                        if ok and num is not None:
                            pool.add(f"__num__:{num}")
            except Exception as exc:
                must_read = selected and fpath.suffix.lower() in (".db", ".sqlite")
                target = errors if must_read and errors is not None else warnings
                target.append(f"Could not verify source {fpath.name}: {exc}")
                all_ok = False
    return pool, row_counts, all_ok
