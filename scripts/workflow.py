"""Deterministic field decisions, record disposition and output views."""
import json
import re
import unicodedata
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from cleaning import ABSENT, cell, fingerprint, rows, select, _unique


def read_spec(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'), parse_float=str,
                      object_pairs_hook=_unique)


def _only(obj, names, context):
    if not isinstance(obj, dict):
        raise ValueError(f'{context}: expected an object')
    unexpected = set(obj).difference(names.split())
    if unexpected:
        raise ValueError(f'{context}: unknown option {sorted(unexpected)}')


def _names(items, label):
    if (not isinstance(items, list) or any(not isinstance(v, str) or not v for v in items)
            or len(set(items)) != len(items)):
        raise ValueError(f'{label}: expected distinct column names')
    return items


def _local_file(root, name):
    path = (root / name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f'Expected a file under the input directory: {name}')
    return path


def _load(spec, root):
    data, paths, seen = [], {}, set()
    for src in spec['sources']:
        _only(src, 'path table sep skip encoding', 'source')
        p = _local_file(root, src['path'])
        name = p.relative_to(root).as_posix()
        ident = (name, src.get('table'))
        if ident in seen:
            raise ValueError(f'Duplicate input table: {ident}')
        seen.add(ident)
        paths[name] = p
        options = {k: v for k, v in src.items() if k != 'path'}
        data.extend(rows(p, source=name, **options))
    if not data:
        raise ValueError('Select data sources with records in clean-spec.json')
    if len({r.ref for r in data}) != len(data):
        raise ValueError('Ambiguous source references')
    for name in spec.get('evidence', []):
        p = _local_file(root, name)
        paths[p.relative_to(root).as_posix()] = p
    hashes = fingerprint(paths.values())
    return data, {k: hashes[str(p)] for k, p in paths.items()}


def _decisions(data, spec, keys):
    """Unknown priorities, absent identity and top ties never authorize deletion."""
    policy = spec.get('dedupe')
    norm = spec.get('normalize_key', {})
    steps = {'strip': str.strip, 'casefold': str.casefold,
             'nfkc': lambda s: unicodedata.normalize('NFKC', s)}
    if not isinstance(norm, dict) or set(norm) - set(keys):
        raise ValueError('normalize_key must name key columns')
    for ops in norm.values():
        if not isinstance(ops, list) or set(ops) - set(steps):
            raise ValueError('Use a list of strip, casefold or nfkc')
    ranks = {}
    if policy is not None:
        _only(policy, 'by priority rule', 'dedupe')
        if not keys or not policy.get('rule') or not policy.get('by'):
            raise ValueError('dedupe needs key, by and rule')
        order = _names(policy['priority'], 'priority')
        if not order:
            raise ValueError('List highest priority first')
        ranks = {v: -i for i, v in enumerate(order)}

    grouped, decisions = defaultdict(list), {}
    for r in data:
        match = []
        for k in keys:
            part = '' if r.get(k) is None else str(r[k])
            for op in norm.get(k, []):
                part = steps[op](part)
            match.append(part)
        if not keys:
            decisions[r.ref] = ('keep', r.ref, '', 'source identity')
        elif not all(v.strip() for v in match):
            decisions[r.ref] = ('review', r.ref, '', 'incomplete key')
        else:
            grouped[tuple(match)].append(r)
    resolved = unresolved = 0
    for key, group in grouped.items():
        if len(group) == 1:
            r = group[0]
            decisions[r.ref] = ('keep', r.ref, '', 'unique key')
            continue
        rule = policy['rule'] if policy else ''
        reason = 'duplicate key without priority'
        if policy:
            by = policy['by']
            reason = 'unknown priority'
            if all(r.get(by) is not None and str(r[by]) in ranks for r in group):
                kept, _, ties = select(group, lambda r: key, lambda r: ranks[str(r[by])])
                if not ties:
                    winner = kept[0]
                    resolved += 1
                    for r in group:
                        action = 'keep' if r is winner else 'deduplicate'
                        why = f'{by}={r[by]}, winner {by}={winner[by]}'
                        decisions[r.ref] = (action, winner.ref, rule, why)
                    continue
                reason = 'tied top priority'
        unresolved += 1
        for r in group:
            decisions[r.ref] = ('review', r.ref, rule, reason)
    return decisions, resolved, unresolved


_METRIC = ('source rule unit unit_column units target_unit digits rounding low high stage '
           'marks missing_flags zero decimal scale offset')
_NUMERIC = re.compile(r'[+\-−]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+\-]?\d+)?')


def _options(field, cfg, columns):
    _only(cfg, _METRIC, field)
    src = cfg.get('source', field)
    if not cfg.get('rule') or src not in columns:
        raise ValueError(f'{field}: specify rule and a known source column')
    if 'unit_column' in cfg or 'units' in cfg:
        if (cfg.get('unit_column') not in columns or not isinstance(cfg.get('units'), dict)
                or not cfg.get('target_unit') or {'unit','scale','offset'} & cfg.keys()):
            raise ValueError(f'{field}: use unit_column, units and target_unit together')
        for unit, v in cfg['units'].items():
            if not unit.strip():
                raise ValueError(f'{field}: unspecified unit')
            if isinstance(v, dict):
                _only(v, 'scale offset', unit)
                if 'scale' not in v:
                    raise ValueError(f'{field}: scale required for {unit}')
    elif cfg.get('unit') != cfg.get('target_unit') and 'unit' in cfg and 'scale' not in cfg:
        raise ValueError(f'{field}: explicit scale required for a unit change')
    if not isinstance(cfg.get('marks', {}), dict):
        raise ValueError(f'{field}: marks must map tokens to flags')
    if 'low' in cfg and 'high' in cfg and Decimal(str(cfg['low'])) > Decimal(str(cfg['high'])):
        raise ValueError(f'{field}: reversed QC bounds')
    _names(cfg.get('missing_flags', []), 'missing_flags')
    return {k: v for k, v in cfg.items() if k not in ('source','unit_column','units','missing_flags')}


def _observe(r, key, name, cfg, options):
    params = options.copy()
    src = cfg.get('source', name)
    if 'unit_column' in cfg:
        unit = r.get(cfg['unit_column'])
        factor = cfg['units'].get(str(unit).strip()) if unit is not None else None
        params['unit'] = unit
        if isinstance(factor, dict):
            params.update(factor)
        else:
            params['scale'] = factor
    raw = r.get(src, ABSENT)
    event = cell(r, key, src, column=name, **params)
    # Decimal accepts separators like 1_2. No implicit cleaning of damaged numbers.
    if event['valid']:
        text = str(raw).strip()
        if (not _NUMERIC.fullmatch(text)
                or (cfg.get('decimal') == ',' and '.' in text)):
            event.update(valid=False, value='', flag='review', converted=False,
                         reason='unexpected number notation')
        elif params.get('unit') is not None and params.get('target_unit') is not None:
            event['converted'] |= str(params['unit']).strip() != params['target_unit']
    return event


def execute(spec, root):
    """Return a single set of rows, row decisions, observations and field summaries."""
    _only(spec, 'input sources evidence key keep fields dedupe normalize_key layout output_contract', 'spec')
    root = Path(root).resolve()
    keys = _names(spec.get('key', []), 'key')
    keep = _names(spec.get('keep', keys), 'keep')
    fields = spec['fields']
    if not isinstance(fields, dict) or not fields:
        raise ValueError('Fill fields with the measurement rules from the work order')
    layout = spec.get('layout', 'wide')
    if layout not in ('wide', 'long'):
        raise ValueError('layout must be wide or long')
    generated = (['field','value','flag','unit'] if layout == 'long' else
                 [c for name in fields for c in (name, name + '_flag')])
    _names(keep + generated, 'keep and output')
    data, inputs = _load(spec, root)
    columns = set().union(*(r.keys() for r in data))
    needed = set(keys + keep)
    if spec.get('dedupe'):
        needed.add(spec['dedupe']['by'])
    if needed - columns:
        raise ValueError(f'Unknown source columns: {sorted(needed - columns)}')
    options = {name: _options(name, cfg, columns) for name, cfg in fields.items()}
    decisions, resolved, unresolved = _decisions(data, spec, keys)
    clean, log, mapping, output_rows = [], [], [], {}
    summaries = {k: dict(total=0, non_numeric=0, converted=0, changed=0,
                         out_of_range=0, missing=0, flags=Counter(),
                         target_unit=v.get('target_unit'), rule_id=v['rule'])
                 for k, v in fields.items()}
    for r in data:
        action, winner, rule, reason = decisions[r.ref]
        key = {k: r.get(k) for k in keys} if keys else {'ref': r.ref}
        identity = dict(row_ref=r.ref, source_file=r.source, source_table=r.table,
                        source_row=r.number, key=key)
        mapping.append(dict(identity, action=action, winner_ref=winner,
                            rule_id=rule, reason=reason))
        if action == 'deduplicate':
            continue
        base = {k: r.get(k) for k in keep}
        start = len(clean) + 1
        for name, cfg in fields.items():
            e = _observe(r, key, name, cfg, options[name])
            value, flag = e['value'], e['flag']
            if layout == 'long':
                clean.append(dict(base, field=name, value=value, flag=flag, unit=e['target_unit']))
                pos = len(clean)
            else:
                base[name], base[name+'_flag'] = value, flag
                pos = start
            before = '' if e['raw'] is None else str(e['raw'])
            changed = before != value or e['converted']
            log.append(dict(identity, output_row=pos, column=name, source_column=e['source_field'],
                            kind=e['kind'], raw_value=e['raw'], cleaned_value=value,
                            source_unit=e['unit'], target_unit=e['target_unit'],
                            flag=flag, converted=e['converted'], changed=changed,
                            valid=e['valid'], rule_id=e['rule'], reason=e['reason']))
            m = summaries[name]
            m['total'] += 1
            m['non_numeric'] += int(not e['valid'])
            m['converted'] += int(e['converted'])
            m['changed'] += int(changed)
            m['out_of_range'] += int(flag in ('low','high') and e['valid'])
            m['missing'] += int(not e['valid'] and flag in cfg.get('missing_flags', []))
            m['flags'][flag] += 1
        if layout == 'wide':
            clean.append(base)
        output_rows[r.ref] = list(range(start, len(clean)+1))
    for entry in mapping:
        entry['output_rows'] = output_rows[entry['winner_ref']]
    for name, m in summaries.items():
        m['non_numeric_rate'] = m['non_numeric'] / m['total']
        if 'missing_flags' in fields[name]:
            m['missing_rate'] = m['missing'] / m['total']
        else:
            del m['missing']
    report = dict(input_rows=len(data), retained_rows=len(output_rows),
                  output_rows=len(clean), removed_rows=len(data)-len(output_rows),
                  resolved_groups=resolved, unresolved_groups=unresolved,
                  review_rows=sum(m['action']=='review' for m in mapping),
                  review_cells=sum(e['flag']=='review' for e in log),
                  observed_cells=len(log), changed_cells=sum(e['changed'] for e in log),
                  conversions=sum(e['converted'] for e in log),
                  fields=summaries, inputs=inputs)
    return dict(cleaned_table=clean, change_log=log, record_map=mapping, quality_report=report)
