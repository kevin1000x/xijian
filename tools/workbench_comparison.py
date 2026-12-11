"""Local-only comparison of verified run records. No execution or provider calls."""
import json
import math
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
            if path.stat().st_size > 128 * 1024 or str(uuid.UUID(path.stem)) != path.stem:
                continue
            item = json.loads(path.read_bytes())
            if (item['id'] == path.stem and item['status'] == 'EXECUTED_UNVERIFIED'
                    and _plan_signature(item['spec']) == shape):
                candidates.append((str(item['created_at']), path.stat().st_mtime_ns,
                                   path.stem, str(item['name'])))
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


def agent_comparison(agent, task_id, previous_id, run_id, keys):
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
    if keys == [] and (len(before['rows']) != 1 or len(after['rows']) != 1):
        return {'needs_keys': True}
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


def _delta(before, after):
    if before is None or after is None:
        return None
    change = after - before
    if isinstance(change, float) and not math.isfinite(change):
        raise WorkbenchError('difference_overflow', '变化额超出可表示的数值范围。')
    return change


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
    columns = [dict(by_key[key], key='key%d' % i) for i, key in enumerate(keys)]
    columns.append({'key': 'presence', 'label': '分组状态', 'type': 'string'})
    for i, metric in enumerate(metrics):
        for prefix, label in [('before', '上期'), ('after', '本期'), ('delta', '变化额')]:
            columns.append({'key': prefix + str(i), 'type': metric['type'],
                            'label': label + ' · ' + metric['label'], 'metric': i})
    rows = []
    for group in dict.fromkeys([*new, *old]):
        row = {'key%d' % i: value for i, value in enumerate(group)}
        row['presence'] = '两期都有'
        if group not in old:
            row['presence'] = '仅本期'
        elif group not in new:
            row['presence'] = '仅上期'
        for i, metric in enumerate(metrics):
            before = old.get(group, {}).get(metric['key'])
            after = new.get(group, {}).get(metric['key'])
            row['before%d' % i] = before
            row['after%d' % i] = after
            row['delta%d' % i] = _delta(before, after)
        rows.append(row)
    return {'status': 'EXECUTED_UNVERIFIED', 'correctness': 'NOT_EVALUATED',
            'columns': columns, 'rows': rows, 'metrics': [c['label'] for c in metrics]}
