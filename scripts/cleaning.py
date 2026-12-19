"""Small, composable helpers for a case-specific Python cleaning script. Python 3.11+."""
import csv
import hashlib
import io
import json
import sqlite3
from collections import defaultdict
from decimal import Decimal, InvalidOperation, localcontext, ROUND_HALF_UP
from pathlib import Path
from table_probe import probe_encoding, _detect_preamble_and_delimiter

ABSENT = object()


class Token(str):
    """A JSON number with its original exponent and trailing zeros."""


class Row(dict):
    def __init__(self, values, filename, number, table=None):
        super().__init__(values)
        self.source, self.table, self.number = filename, table, number
        self.ref = filename + (f'/{table}' if table else '') + f':{number}'


def fingerprint(paths):
    return {str(p): hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in paths}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Repeated JSON key, resolve from source before use')
    return obj


def rows(path, *, sep=None, encoding=None, skip=None, table=None, repair=None, source=None, join_excess=None):
    """Preserve logical record numbers, source tokens and JSON key presence."""
    p = Path(path)
    name = source or p.name
    suffix = p.suffix.lower()
    if suffix in ('.db', '.sqlite', '.sqlite3'):
        if not table:
            raise ValueError('Specify table= explicitly')
        db = sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True)
        try:
            cur = db.execute('SELECT * FROM "' + table.replace('"','""') + '"')
            for n, values in enumerate(cur, 1):
                yield Row(zip((d[0] for d in cur.description),values), name, n, table)
        finally:
            db.close()
        return
    raw = p.read_bytes()
    if encoding:
        text = raw.decode(encoding).removeprefix('\ufeff')
    else:
        text, info = probe_encoding(raw)
        if info['replacement_char_count'] or info['mojibake_suspected']:
            raise ValueError(f'{name}: verify encoding, then specify encoding=')
    header = None
    if suffix in ('.json', '.jsonl', '.ndjson'):
        def load(s):
            return json.loads(s, parse_float=Token, parse_int=Token, object_pairs_hook=_unique)
        if suffix != '.json':
            items = (load(line) for line in text.splitlines() if line.strip())
        else:
            obj = load(text)
            if table:
                items = obj[table]
            elif isinstance(obj, dict):
                header = obj.get('columns')
                items = next((obj[k] for k in ('rows','records','data','items')
                              if isinstance(obj.get(k), list)), [obj])
            else:
                items = obj
        if isinstance(items, (dict, str)):
            raise ValueError('Expected records')
    else:
        offset, delimiter = _detect_preamble_and_delimiter(text.splitlines(),suffix)
        stream = io.StringIO(text, newline='')
        for _ in range(offset if skip is None else skip):
            stream.readline()
        items = csv.reader(stream, delimiter=sep or delimiter, strict=True)
        header = next(items, None)
    if header is not None and len(header) != len(set(header)):
        raise ValueError(f'{name}: repeated column names')
    # A work order may identify one split field on a particular logical row.
    if join_excess is not None and (not isinstance(join_excess, dict) or not header
            or suffix not in ('.csv','.tsv','.txt','.dat') or repair):
        raise ValueError('join_excess requires a delimited table and explicit row mapping')
    for n, item in enumerate(items, 1):
        if not isinstance(item, dict):
            if not isinstance(item, list) or header is None:
                raise ValueError(f'{name}:{n} needs field names')
            if len(item) == len(header)+1 and join_excess and str(n) in join_excess:
                col = header.index(join_excess[str(n)])
                item[col:col+2] = [(sep or delimiter).join(item[col:col+2])]
            if len(item) != len(header) and repair:
                item = repair(item, n)
            if len(item) != len(header):
                raise ValueError(f'{name}:{n} expected {len(header)} fields, saw {len(item)}')
            item = dict(zip(header,item))
        yield Row(item, name, n, table)


def select(records, key, rank):
    """Keep unique best ranked rows. Unresolved groups survive intact."""
    data = list(records)
    groups = defaultdict(list)
    for i,r in enumerate(data):
        k = key(r)
        parts = k if isinstance(k,tuple) else (k,)
        if any(v is None or v is ABSENT or not str(v).strip() for v in parts):
            raise ValueError(f'Incomplete key at record {i+1}')
        groups[k].append(i)
    dropped, ties = {}, []
    for ix in groups.values():
        if len(ix) < 2:
            continue
        ranks = [rank(data[i]) for i in ix]
        best = max(ranks)
        if ranks.count(best) != 1:
            ties.append([data[i] for i in ix])
            continue
        winner = ix[ranks.index(best)]
        dropped.update((i,winner) for i in ix if i != winner)
    return ([r for i,r in enumerate(data) if i not in dropped],
            [(data[i],data[w]) for i,w in sorted(dropped.items())],ties)


_WIDTH = str.maketrans('０１２３４５６７８９．＋－，Ｅｅ', '0123456789.+-,Ee')


def measure(raw, *, marks=None, scale=1, offset=0, digits=None, rounding=ROUND_HALF_UP,
            low=None, high=None, stage='target', decimal='.', zero='ok', converted=None, fullwidth=False):
    """Explicit sentinels only. No guessed unit, grouping separator or imputation."""
    if stage not in ('raw','target','rounded') or decimal not in ('.',','):
        raise ValueError('Unknown QC stage or decimal notation')
    original = None if raw is ABSENT else raw
    kind = ('absent' if raw is ABSENT else 'null' if raw is None else
            'number' if isinstance(raw,(Token,int,float,Decimal)) and not isinstance(raw,bool) else 'text')
    rec = dict(raw=original,kind=kind,value='',valid=False,converted=False)
    s = '' if raw is ABSENT or raw is None else str(raw).strip()
    token = raw if raw is ABSENT or raw is None else s
    if marks and token in marks:
        return dict(rec,flag=marks[token],reason=f'dictionary {kind} {s!r}')
    if not s:
        return dict(rec,flag='blank' if kind=='text' else kind,reason=f'{kind} without number')
    if fullwidth:
        s = s.translate(_WIDTH)
    if scale is None or offset is None:
        return dict(rec,flag='review',reason='unit mapping unresolved')
    try:
        x = Decimal(s.replace('−','-').replace(decimal,'.'))
    except InvalidOperation:
        return dict(rec,flag='review',reason='not a scalar, retain source')
    if not x.is_finite():
        return dict(rec,flag='invalid',reason='non-finite')
    a,b = Decimal(str(scale)), Decimal(str(offset))
    if not (a.is_finite() and b.is_finite()) or not a:
        raise ValueError('Expected a finite nonzero scale and finite offset')
    with localcontext() as ctx:
        ctx.prec = max(40,sum(len(d.as_tuple().digits)+abs(d.as_tuple().exponent) for d in (x,a,b))
                       +abs(digits or 0)+5)
        target = x*a + b
        final = target if digits is None else target.quantize(Decimal(1).scaleb(-digits),rounding=rounding)
    v = {'raw':x, 'target':target, 'rounded':final}[stage]
    flag = zero if x == 0 else 'ok'
    if low is not None and v < Decimal(str(low)):
        flag = 'low'
    if high is not None and v > Decimal(str(high)):
        flag = 'high'
    why = f'{x} × {a} + {b} = {target}'
    if digits is not None:
        why += f', {rounding}({digits})'
    if low is not None or high is not None:
        why += f', QC {stage} {v} in [{low},{high}]? {flag}'
    shown = format(final,'f')
    if digits is None and '.' in shown and (a != 1 or b != 0):
        shown = shown.rstrip('0').rstrip('.')
    rec.update(value=shown,flag=flag,valid=True,target=target,reason=why,
               converted=(a!=1 or b!=0) if converted is None else bool(converted))
    return rec


def cell(row, key, field, *, rule, column=None, unit=None, target_unit=None, **options):
    """Create one immutable-in-use observation from the chosen source, before sorting."""
    fact = measure(row.get(field, ABSENT), **options)
    return dict(fact,ref=row.ref,key=key,field=column or field,source_field=field,
                unit=unit,target_unit=target_unit,rule=rule)


def products(events, *, drops=(), ties=()):
    """Pivot observations; one ledger record per cell and per-field counts on retained rows."""
    by_key, ledger, counts = {}, [], {}
    for e in events:
        col,k = e['field'],e['key']
        row = by_key.setdefault(k,dict(key=k))
        if col in row or col+'_flag' in row:
            raise ValueError(f'Ambiguous output identity: {k!r}, {col}')
        row[col],row[col+'_flag'] = e['value'],e['flag']
        ledger.append(dict(row_ref=e['ref'],key=k,column=col,raw_value=e['raw'],
                           cleaned_value=e['value'],action=e['flag'],rule_id=e['rule'],
                           reason=e['reason'],source_column=e['source_field'],kind=e['kind'],
                           source_unit=e['unit'],target_unit=e['target_unit']))
        m = counts.setdefault(col,dict(total=0,non_numeric=0,converted=0,flags={},changed=0))
        m['total'] += 1
        m['non_numeric'] += int(not e['valid'])
        m['converted'] += int(e['converted'])
        f=e['flag']
        m['flags'][f] = m['flags'].get(f,0)+1
        m['changed'] += int(str(e['raw'])!=e['value'] or e['converted'] or f!='ok')
    for m in counts.values():
        m['non_numeric_rate'] = m['non_numeric']/m['total']
    for loser,winner in drops:
        ledger.append(dict(row_ref=loser.ref, winner=winner.ref,
                           column='*',action='deduplicate',reason='explicit priority'))
    if drops or ties:
        if '_rows' in counts:
            raise ValueError('reserved summary name _rows already in use')
        counts['_rows'] = dict(removed=len(drops),output=len(by_key),unresolved_groups=len(ties),
                               resolved_groups=len({winner.ref for _,winner in drops}))
    return list(by_key.values()),ledger,counts


def check(result, *, required=(), files=(), counts=(), events=()):
    """Only concrete contradictions. Pass exact keys, promised paths and comparable counts."""
    errors = [f'missing key {k}' for k in required if k not in result]
    for path in files:
        p=Path(path)
        try:
            with p.open('rb') as f:
                if not f.read(1):
                    errors.append(f'empty file {p}')
            if p.suffix.lower()=='.json':
                json.loads(p.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    errors.extend(f'count {a} != {b}' for a,b in counts if a!=b)
    errors.extend(f"imputed {e.get('ref','')} {e.get('field','')}" for e in events
                  if e.get('valid') is False and e.get('value') not in ('',None))
    return errors
