"""Local-only comparison of verified run records. No execution or provider calls."""
from collections import Counter
from fractions import Fraction
import json
import math
import stat
import uuid

from tools import workbench_analysis as analysis
from tools.workbench_analysis import WorkbenchError


def _plan_signature(plan):
    # The editor assigns fresh IDs when a preset is picked again. Compare the
    # actual operations and references, including sort order and Top N.
    metric_ids = {item['id']: i for i, item in enumerate(plan['metrics'])}
    derived_ids = {item['id']: i for i, item in enumerate(plan['derived'])}

    def reference(key):
        if key in metric_ids:
            return ('metric', metric_ids[key])
        if key in derived_ids:
            return ('derived', derived_ids[key])
        return key

    return dict(plan,
                metrics=[(m['op'], m['column'], m['label']) for m in plan['metrics']],
                derived=[(d['op'], reference(d['left']), reference(d['right']), d['label'])
                         for d in plan['derived']],
                sort=[(reference(s['key']), s['direction']) for s in plan['sort']])


def _matching_runs(root, run_id, plan):
    shape = _plan_signature(plan)
    candidates = []
    for path in (root / 'metadata').glob('*.json'):
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > 128 * 1024:
                continue
            if str(uuid.UUID(path.stem)) != path.stem:
                continue
            item = json.loads(path.read_bytes())
            if (item['id'] == path.stem and item['status'] == 'EXECUTED_UNVERIFIED'
                    and _plan_signature(item['spec']) == shape):
                stamp, name = item['created_at'], item['name']
                if not isinstance(stamp, str) or not isinstance(name, str):
                    continue
                # Reject a damaged label here, before it can break the whole JSON response.
                stamp.encode('utf-8')
                name.encode('utf-8')
                candidates.append((stamp, info.st_mtime_ns, path.stem, name))
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            continue
    candidates.sort(reverse=True)
    for i, (_, _, key, _) in enumerate(candidates):
        if key == run_id:
            return [{'id': key, 'name': name, 'created_at': date}
                    for date, _, key, name in candidates[i + 1:]]
    return []


def local_comparison(root, run_id, previous_id=None):
    current, plan = analysis.recover_with_spec(root / 'runs' / run_id)
    choices = _matching_runs(root, run_id, plan)
    if not choices:
        raise WorkbenchError('no_previous_run', '暂无相同口径的上期结果。请换一张表运行同一方案。')
    use_default = previous_id is None
    previous_id = previous_id or choices[0]['id']
    if previous_id not in {choice['id'] for choice in choices}:
        raise WorkbenchError('invalid_previous_run', '请选择相同口径的历史运行。')
    try:
        result = _compare_local_pair(root, current, run_id, plan, previous_id)
    except WorkbenchError as error:
        if not use_default or len(choices) == 1:
            raise
        return dict(choices=choices, previous_run_id=previous_id, needs_previous=error.message)
    return dict(result, choices=choices, previous_run_id=previous_id, limit=plan['limit'])


def _compare_local_pair(root, current, run_id, plan, previous_id):
    # Metadata is a discovery aid only. The signed-off input is the frozen
    # plan recovered together with each result, not the editable UI draft.
    previous, old_plan = analysis.recover_with_spec(root / 'runs' / previous_id)
    if (previous['run_id'] != previous_id or current['run_id'] != run_id
            or _plan_signature(plan) != _plan_signature(old_plan)):
        raise WorkbenchError('different_plan', '运行记录或分析口径不一致，无法比较。')
    keys = ['g%d' % i for i in range(len(plan['group_by']))]
    # A matching plan fixes column order. Retain each run's values under
    # the current editor IDs, even after selecting the same preset again.
    if previous['columns'] != current['columns']:
        pairs = list(zip(previous['columns'], current['columns']))
        if len(previous['columns']) != len(current['columns']) or any(
                (a['label'], a['type']) != (b['label'], b['type']) for a, b in pairs):
            raise WorkbenchError('different_columns', '两次运行的结果列或类型不一致。')
        previous = dict(previous, columns=current['columns'], rows=[
            {new['key']: row[old['key']] for old, new in pairs} for row in previous['rows']])
    return compare_tables(previous, current, keys)


def _completed(agent, task_id):
    # AgentWorkbench.get verifies the parent references, public approval,
    # input bindings, candidate bytes and the execution ledger.
    record = agent.get(task_id, require_run=True)
    if not record:
        raise WorkbenchError('missing_task', '找不到这次运行的协作任务。')
    lifecycle = record.get('lifecycle', {})
    if (record['status'] not in ('EXECUTED_UNVERIFIED', 'INTERPRETED_UNVERIFIED')
            or (record.get('result') or {}).get('status') != 'EXECUTED_UNVERIFIED'
            or lifecycle.get('cancelled') or lifecycle.get('state') in {'UNKNOWN_BLOCKED', 'RUNNING'}
            or lifecycle.get('operation', {}).get('status') == 'started'):
        raise WorkbenchError('unavailable_result', '只能比较两次已完成的运行。')
    return record


def distinct_labels(items, reserved=()):
    """Reserve original names so a generated suffix cannot displace another column."""
    counts = Counter(item['label'] for item in items)
    used = set(counts).union(reserved)
    labels = []
    for item in items:
        label = item['label']
        if counts[label] > 1 or label in reserved:
            stem = label + '（' + item['key'] + '）'
            label = stem
            n = 2
            while label in used:
                label = stem + ' ' + str(n)
                n += 1
            used.add(label)
        labels.append(label)
    return labels


def _ask_for_keys(columns, **details):
    prompt = dict(needs_keys=True, **details)
    if len({column['label'] for column in columns}) < len(columns):
        prompt['key_labels'] = distinct_labels(columns)
    return prompt


def agent_comparison(agent, task_id, previous_id, run_id, keys, *, as_total=False):
    current = _completed(agent, task_id)
    if (current.get('version_kind') != 'reuse' or current.get('parent_id') != previous_id
            or current.get('reused_from') != previous_id or current['result']['run_id'] != run_id):
        raise WorkbenchError('different_task', '请选择通过原程序换表复用的结果。')
    previous = _completed(agent, previous_id)
    if (current['candidate_sha256'] != previous['candidate_sha256']
            or current['bundle_sha256'] != previous['bundle_sha256']
            or current.get('reused_approval_sha256') != previous['proposal_sha256']):
        raise WorkbenchError('different_program', '两次运行的程序或批准材料不一致。')
    before, after = previous['result'], current['result']
    if keys == []:
        if len(before['rows']) != 1 or len(after['rows']) != 1:
            return _ask_for_keys(after['columns'])
        # A single row may still describe a different region, shop or product.
        # Only the user can say whether differing labels denote period totals.
        if before['columns'] == after['columns'] and as_total is not True:
            if any(before['rows'][0][c['key']] != after['rows'][0][c['key']]
                   for c in after['columns'] if c['type'] == 'string'):
                return _ask_for_keys(after['columns'], different_labels=True)
    return compare_tables(before, after, keys)


def _index(rows, keys):
    indexed = {}
    for row in rows:
        key = tuple(row[column] for column in keys)
        if any(value is None or (isinstance(value, str) and not value.strip()) for value in key):
            raise WorkbenchError('empty_key', '对齐列含空值，请选择其他列。')
        if key in indexed:
            raise WorkbenchError('duplicate_key', '对齐列组合有重复，请增加或更换对齐列。')
        indexed[key] = row
    return indexed


def _metric_values(before, after):
    if before is None or after is None:
        return before, after, None
    # Agent "number" results may mix integers and floats. An implicit float
    # conversion can erase a unit change above 2**53, even before JSON encoding.
    if type(before) is not type(after):
        if isinstance(before, float) and before.is_integer():
            before = int(before)
        if isinstance(after, float) and after.is_integer():
            after = int(after)
    if type(before) is type(after):
        change = after - before
    else:
        # Only a fractional float and an integer remain. Subtract before rounding.
        try:
            change = float(Fraction(after) - Fraction(before))
        except OverflowError:
            raise WorkbenchError('difference_overflow', '变化额超出可表示的数值范围。') from None
    if isinstance(change, float) and not math.isfinite(change):
        raise WorkbenchError('difference_overflow', '变化额超出可表示的数值范围。')
    # Two integral floats can have an exact difference that a float cannot
    # represent (e.g. 2**60 minus 1). Keep that difference for sorting too.
    if (isinstance(before, float) and isinstance(after, float) and abs(change) >= 2**53
            and before.is_integer() and after.is_integer()):
        change = int(after) - int(before)
    return before, after, change


def _display_metric(value):
    # Use the exact digits of the stored float for CSV and the browser's
    # existing large-integer transport. This cannot undo earlier rounding.
    if isinstance(value, float) and abs(value) >= 2**53 and value.is_integer():
        return int(value)
    return value


def _delta_orders(rows, metric):
    """Compute permutations before large integers are sent to the browser as strings."""
    values = [row['delta%d' % metric] for row in rows]
    present = [i for i, value in enumerate(values) if value is not None]
    missing = [i for i, value in enumerate(values) if value is None]
    return {
        'absolute': sorted(present, key=lambda i: abs(values[i]), reverse=True) + missing,
        'asc': sorted(present, key=values.__getitem__) + missing,
        'desc': sorted(present, key=values.__getitem__, reverse=True) + missing,
    }


def export_view(result, view):
    """Project only a server-computed subset of a newly recovered comparison."""
    groups = result.get('row_groups', [])
    if (not isinstance(view, dict) or set(view) - {'sort', 'query'} != {'metric', 'group'}
            or type(view['metric']) is not int or not 0 <= view['metric'] < len(groups)
            or not isinstance(view['group'], str)
            or view.get('sort', 'original') not in ('original', 'absolute', 'asc', 'desc')):
        raise WorkbenchError('invalid_view', '请重新选择指标、变化类型和排序。')
    metric, group = view['metric'], view['group']
    query = view.get('query', '')
    # The browser enforces maxlength in UTF-16 code units. It passes the
    # trimmed query, so match it literally on both sides.
    if (not isinstance(query, str) or len(query) > 128
            or len(query.encode('utf-16-le', 'surrogatepass')) > 256
            or (query and not result.get('key_search_text'))):
        raise WorkbenchError('invalid_view', '请检查分组查找条件。')
    rows = result['rows']
    order = view.get('sort', 'original')
    indices = range(len(rows)) if order == 'original' else result['row_orders'][metric][order]
    if group != 'all':
        if group not in groups[metric]:
            raise WorkbenchError('invalid_view', '请重新选择指标和变化类型。')
        allowed = set(groups[metric][group])
        indices = [index for index in indices if index in allowed]
    if query:
        labels = result['key_search_text']
        indices = [index for index in indices if any(query in value for value in labels[index])]
    rows = [rows[index] for index in indices]
    columns = [column for column in result['columns'] if 'metric' not in column or column['metric'] == metric]
    return {'status': result['status'], 'columns': columns, 'rows': rows}


def compare_tables(previous, current, keys):
    """Join by the chosen result columns, keeping exact integers and absent rows."""
    if any(result['status'] != 'EXECUTED_UNVERIFIED' for result in (previous, current)):
        raise WorkbenchError('unavailable_result', '只能比较两次已完成的运行。')
    if previous['columns'] != current['columns']:
        raise WorkbenchError('different_columns', '两次运行的结果列或类型不一致。')
    by_key = {column['key']: column for column in current['columns']}
    if (not isinstance(keys, list) or not all(isinstance(k, str) and k in by_key for k in keys)
            or len(keys) != len(set(keys))):
        raise WorkbenchError('invalid_keys', '请选择有效且不重复的对齐列。')
    metrics = [c for k, c in by_key.items() if k not in keys and c['type'] in ('integer', 'number')]
    if not metrics:
        raise WorkbenchError('missing_metric', '请至少保留一个数值列用于比较。')

    old = _index(previous['rows'], keys)
    new = _index(current['rows'], keys)

    metric_labels = distinct_labels(metrics)
    columns = [{'key': 'presence', 'label': '分组状态', 'type': 'string'}]
    for i, metric in enumerate(metrics):
        for prefix, label in [('before', '上期'), ('after', '本期'), ('delta', '变化额')]:
            columns.append({'key': prefix + str(i), 'type': metric['type'],
                            'label': label + ' · ' + metric_labels[i], 'metric': i})
    key_columns = [by_key[key] for key in keys]
    key_labels = distinct_labels(key_columns, {column['label'] for column in columns})
    columns = [dict(column, key='key%d' % i, label=key_labels[i])
               for i, column in enumerate(key_columns)] + columns
    # Index the original order, so the browser and a freshly verified export
    # use identical subsets without client-side arithmetic on large integers.
    row_groups = [{k: [] for k in ('changed', 'up', 'down', 'same', 'missing', 'new', 'old')}
                  for _ in metrics]
    rows = []
    for group in dict.fromkeys([*new, *old]):
        row = {'key%d' % i: value for i, value in enumerate(group)}
        presence = 'new' if group not in old else 'old' if group not in new else 'both'
        row['presence'] = {'new': '仅本期', 'old': '仅上期', 'both': '两期都有'}[presence]
        for i, metric in enumerate(metrics):
            before, after, delta = _metric_values(old.get(group, {}).get(metric['key']),
                                                  new.get(group, {}).get(metric['key']))
            row['before%d' % i] = _display_metric(before)
            row['after%d' % i] = _display_metric(after)
            row['delta%d' % i] = _display_metric(delta)
            bucket = presence
            if presence == 'both':
                if delta is None:
                    bucket = 'missing'
                elif after == before:
                    bucket = 'same'
                else:
                    bucket = 'up' if after > before else 'down'
                    row_groups[i]['changed'].append(len(rows))
            row_groups[i][bucket].append(len(rows))
        rows.append(row)
    return {'status': 'EXECUTED_UNVERIFIED', 'correctness': 'NOT_EVALUATED',
            'columns': columns, 'rows': rows, 'metrics': metric_labels,
            'row_groups': row_groups,
            'key_search_text': [[str(row['key%d' % i]) for i in range(len(keys))]
                                for row in rows] if keys else [],
            'row_orders': [_delta_orders(rows, i) for i in range(len(metrics))]}
