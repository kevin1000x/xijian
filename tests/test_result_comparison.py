"""Comparisons of already completed runs, independent of any model provider."""
import csv
import io
import json
import os
from pathlib import Path
import uuid

import pytest

from tools import workbench_analysis as analysis


def table(rows):
    return {
        'status': 'EXECUTED_UNVERIFIED', 'correctness': 'NOT_EVALUATED',
        'columns': [{'key': 'g0', 'label': '地区', 'type': 'string'},
                    {'key': 'd1', 'label': '净额', 'type': 'integer'}],
        'rows': [{'g0': region, 'd1': amount} for region, amount in rows],
    }


def test_local_comparison_aligns_groups_and_preserves_missing_values():
    from tools.workbench_comparison import compare_tables

    before = table([('North', 150), ('South', 100), ('East', 80), ('Old', 23)])
    after = table([('South', 145), ('East', 80), ('North', 170), ('New', 18)])
    result = compare_tables(before, after, ['g0'])
    by_region = {row['key0']: row for row in result['rows']}
    assert {key: row['delta0'] for key, row in by_region.items()} == {
        'North': 20, 'South': 45, 'East': 0, 'Old': None, 'New': None}
    assert by_region['Old']['presence'] == '仅上期'
    assert by_region['New']['presence'] == '仅本期'
    assert by_region['New']['before0'] is None
    assert result['correctness'] == 'NOT_EVALUATED'


def test_comparison_labels_keep_group_keys_distinct_from_generated_csv_columns():
    from tools.workbench_comparison import compare_tables, export_view
    from tools.workbench_server import export_csv

    # The source names are unique, but two also name generated columns. The
    # third already uses the suffix that would normally distinguish the second.
    columns = [
        dict(key='g0', label='分组状态', type='string'),
        dict(key='g1', label='上期 · 毛利 · 直营', type='string'),
        dict(key='g2', label='上期 · 毛利 · 直营（g1）', type='string'),
        dict(key='m1', label='毛利 · 直营', type='integer'),
    ]
    before = dict(status='EXECUTED_UNVERIFIED', columns=columns,
                  rows=[dict(g0='华东', g1='杭州', g2='一店', m1=13)])
    after = dict(before, rows=[dict(before['rows'][0], m1=6)])
    result = compare_tables(before, after, ['g0', 'g1', 'g2'])
    labels = [column['label'] for column in result['columns']]
    assert len(set(labels)) == len(labels)
    assert labels[2:] == ['上期 · 毛利 · 直营（g1）', '分组状态', '上期 · 毛利 · 直营',
                          '本期 · 毛利 · 直营', '变化额 · 毛利 · 直营']
    for output in (result, export_view(result, dict(metric=0, group='down'))):
        row, = csv.DictReader(io.StringIO(export_csv(output).decode('utf-8-sig')))
        assert list(row.values()) == ['华东', '杭州', '一店', '两期都有', '13', '6', '-7']


def test_agent_duplicate_metric_and_key_labels_are_unambiguous_in_picker_and_csv():
    from tools.workbench_comparison import agent_comparison, export_view
    from tools.workbench_server import export_csv

    columns = [dict(key=key, label=label, type=kind) for key, label, kind in [
        ('area', '地区', 'string'), ('city', '地区', 'string'),
        ('gross', '净额', 'integer'), ('net', '净额', 'integer'), ('other', '净额（gross）', 'integer')]]
    before = dict(status='EXECUTED_UNVERIFIED', columns=columns,
                  rows=[dict(area='华东', city='杭州', gross=13, net=20, other=1)])
    after = dict(before, rows=[dict(before['rows'][0], gross=6, net=23)])
    result = agent_comparison(agent_pair(before, after), 'B', 'A', 'new', ['area', 'city'])
    labels = result['metrics']
    assert len(set(labels)) == 3
    assert 'gross' in labels[0] and 'net' in labels[1] and labels[2] == '净额（gross）'
    assert [column['label'] for column in columns] == ['地区', '地区', '净额', '净额', '净额（gross）']
    full, = csv.DictReader(io.StringIO(export_csv(result).decode('utf-8-sig')))
    assert len(full) == len(result['columns'])
    assert list(full.values())[:2] == ['华东', '杭州']
    for metric, expected in enumerate(['-7', '3', '0']):
        view = export_view(result, dict(metric=metric, group='all'))
        row, = csv.DictReader(io.StringIO(export_csv(view).decode('utf-8-sig')))
        header = '变化额 · ' + labels[metric]
        assert row[header] == full[header] == expected


def test_filter_groups_count_numeric_changes_separately_from_absent_rows_and_nulls():
    from tools.workbench_comparison import compare_tables

    before = table([('N', 8), ('S', 2**60), ('E', 0), ('W', None), ('Old', 3)])
    after = table([('N', 2), ('W', 4), ('S', 2**60 + 1), ('New', 5), ('E', 0)])
    before['columns'].append({'key': 'm1', 'label': '件数', 'type': 'integer'})
    after['columns'] = before['columns']
    for row in before['rows'] + after['rows']:
        row['m1'] = 0
    result = compare_tables(before, after, ['g0'])
    net, count = result['row_groups']
    assert net == {'changed': [0, 2], 'up': [2], 'down': [0], 'same': [4],
                   'missing': [1], 'new': [3], 'old': [5]}
    assert count['same'] == [0, 1, 2, 4]
    assert not count['changed']


def test_agent_number_column_preserves_unit_changes_next_to_large_floats():
    from tools.workbench_comparison import agent_comparison, export_view
    from tools.workbench_server import _wire, export_csv

    value = 2**60
    before = table([('N', value + 1), ('S', float(value)), ('E', 3.5)])
    after = table([('N', float(value)), ('S', value + 1), ('E', 2)])
    before['columns'][1]['type'] = after['columns'][1]['type'] = 'number'
    result = agent_comparison(agent_pair(before, after), 'B', 'A', 'new', ['g0'])
    assert [row['delta0'] for row in result['rows']] == [-1, 1, -1.5]
    assert _wire(result)['rows'][0]['after0'] == str(value)
    assert result['row_groups'][0]['up'] == [1]
    assert result['row_groups'][0]['down'] == [0, 2]
    down = export_view(result, dict(metric=0, group='down'))
    assert f'N,两期都有,{value + 1},{value},-1' in export_csv(down).decode('utf-8-sig')


def test_large_integral_float_metrics_use_stored_digits_in_browser_and_csv():
    from tools.workbench_comparison import compare_tables
    from tools.workbench_server import _wire, export_csv

    big = 2**60
    before = table([(1.0, float(big)), (float(big), 1.0), (2.5, None)])
    after = table([(1.0, float(big + 256)), (float(big), 1.25), (2.5, -float(big))])
    for column in before['columns'] + after['columns']:
        column['type'] = 'number'
    result = compare_tables(before, after, ['g0'])
    changed, normal, missing = _wire(result)['rows']
    assert (changed['before0'], changed['after0']) == (str(big), str(big + 256))
    assert int(changed['after0']) - int(changed['before0']) == changed['delta0'] == 256
    assert (normal['before0'], normal['after0'], normal['delta0']) == (1.0, 1.25, 0.25)
    assert (missing['before0'], missing['after0'], missing['delta0']) == (None, str(-big), None)
    assert result['key_search_text'] == [['1.0'], [str(float(big))], ['2.5']]
    _, changed, normal, missing = csv.reader(io.StringIO(export_csv(result).decode('utf-8-sig')))
    assert changed[2:4] == [str(big), str(big + 256)]
    assert normal == [str(float(big)), '两期都有', '1.0', '1.25', '0.25']
    assert missing[2:] == ['', str(-big), '']
    assert type(before['rows'][0]['d1']) is type(after['rows'][0]['d1']) is float


def test_integral_float_differences_keep_unit_changes_and_sort_in_export():
    from tools.workbench_comparison import agent_comparison, export_view
    from tools.workbench_server import _wire, export_csv

    big = 2**60
    before = table([('A', 2.0), ('B', 1.0), ('C', -float(big))])
    after = table([('A', float(big)), ('B', float(big)), ('C', -float(2**53))])
    before['columns'][1]['type'] = after['columns'][1]['type'] = 'number'
    result = agent_comparison(agent_pair(before, after), 'B', 'A', 'new', ['g0'])
    assert [r['delta0'] for r in _wire(result)['rows']] == [str(big - 2), str(big - 1), str(big - 2**53)]
    assert result['row_orders'][0]['desc'] == [1, 0, 2]
    view = export_view(result, dict(metric=0, group='up', sort='desc'))
    _, first, second, last = csv.reader(io.StringIO(export_csv(view).decode('utf-8-sig')))
    assert first == ['B', '两期都有', '1.0', str(big), str(big - 1)]
    assert second[-1] == str(big - 2)
    assert last[2:] == [str(-big), str(-2**53), str(big - 2**53)]


def test_integral_float_difference_still_rejects_nonfinite_results():
    from tools.workbench_comparison import compare_tables

    before, after = table([('A', -1e308)]), table([('A', 1e308)])
    before['columns'][1]['type'] = after['columns'][1]['type'] = 'number'
    with pytest.raises(analysis.WorkbenchError) as error:
        compare_tables(before, after, ['g0'])
    assert error.value.code == 'difference_overflow'


def test_filtered_csv_uses_only_selected_metric_and_server_verified_rows(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from test_workbench_history import gui
    from test_workbench_analysis import spec
    from tools.workbench_server import Store

    # The token budget initializes a Windows file lock even for read-only API calls.
    if os.name != 'nt':
        monkeypatch.setattr('tools.local_synthetic_workflow._Writer', nullcontext)
    store = Store(tmp_path)
    saved = {}
    for day, amounts in enumerate(([('=A', 2**60), ('S', 0)], [('=A', 2**60 + 1), ('S', 0)]), 1):
        key = str(uuid.uuid4())
        meta = dict(id=key, name=str(day), spec=spec(), status='EXECUTED_UNVERIFIED',
                    created_at='2026-12-0%d' % day)
        (tmp_path / 'metadata' / (key + '.json')).write_text(json.dumps(meta))
        result = table(amounts)
        result['columns'].append({'key': 'm1', 'label': '其他', 'type': 'integer'})
        for row in result['rows']:
            row['m1'] = 99
        saved[key] = (dict(result, run_id=key), spec())
    monkeypatch.setattr(analysis, 'recover_with_spec', lambda path: saved[path.name])
    path = '/api/compare/export'
    with gui(store) as call:
        request = dict(run_id=key, previous_run_id=next(iter(saved)))
        assert '其他' in call(path, request)
        view = dict(metric=0, group='changed')
        filtered = call(path, dict(request, view=view))
        header, row = list(csv.reader(io.StringIO(filtered)))
        assert header == ['地区', '分组状态', '上期 · 净额', '本期 · 净额', '变化额 · 净额']
        assert row == ["'=A", '两期都有', str(2**60), str(2**60 + 1), '1']
        for bad in [None, [], {}, dict(view, metric=True), dict(view, metric=-1), dict(view, metric=2),
                    dict(view, group='unknown'), dict(view, group=[]), dict(view, rows=[1])]:
            assert call(path, dict(request, view=bad), expected=400)['error']['code'] == 'invalid_view'
        # Do not keep an exportable copy of a result after its evidence is lost.
        def missing(path):
            raise analysis.WorkbenchError('missing_evidence')
        monkeypatch.setattr(analysis, 'recover_with_spec', missing)
        assert call(path, dict(request, view=view), expected=400)['error']['code'] == 'missing_evidence'


def test_local_compare_selects_last_matching_plan_and_checks_persisted_plan(tmp_path, monkeypatch):
    from tools import workbench_comparison as compare
    from test_workbench_analysis import spec

    # Only the Windows ledger reader is substituted. Selection and comparison use real files.
    (tmp_path / 'metadata').mkdir()
    saved = {}
    def add(day, net, plan):
        key = str(uuid.uuid4())
        meta = dict(id=key, name=str(day), spec=plan, status='EXECUTED_UNVERIFIED',
                    created_at='2026-11-%02d 09:00:00' % day)
        (tmp_path / 'metadata' / (key + '.json')).write_text(json.dumps(meta))
        saved[key] = (dict(table([('North', net)]), run_id=key), plan)
        return key

    previous = add(1, 150, spec())
    add(2, 99, spec(limit=1))
    current = add(3, 170, spec())
    add(4, 210, spec())
    monkeypatch.setattr(analysis, 'recover_with_spec', lambda path: saved[path.name])
    result = compare.local_comparison(tmp_path, current)
    assert result['previous_run_id'] == previous
    assert result['rows'][0]['delta0'] == 20
    saved[previous] = (saved[previous][0], spec(limit=1))
    with pytest.raises(analysis.WorkbenchError, match='口径'):
        compare.local_comparison(tmp_path, current, previous)

    # A newer run can match the plan while producing different output types.
    # Never silently skip it, and keep the older usable choice accessible.
    newer = add(2, 160.5, spec())
    saved[newer][0]['columns'][1]['type'] = 'number'
    saved[previous] = (saved[previous][0], spec())
    unavailable = compare.local_comparison(tmp_path, current)
    assert unavailable['previous_run_id'] == newer and '类型' in unavailable['needs_previous']
    assert [option['id'] for option in unavailable['choices']] == [newer, previous]
    assert 'rows' not in unavailable
    assert compare.local_comparison(tmp_path, current, previous)['rows'][0]['delta0'] == 20


def test_local_choices_isolate_damaged_metadata_from_valid_results(tmp_path, monkeypatch):
    from test_workbench_analysis import spec
    from tools.workbench_comparison import local_comparison
    from tools.workbench_server import _bytes

    folder = tmp_path / 'metadata'
    folder.mkdir()
    plan = spec()

    def add(name, stamp, link=False):
        key = str(uuid.uuid4())
        meta = dict(id=key, name=name, created_at=stamp, spec=plan, status='EXECUTED_UNVERIFIED')
        path = folder / (key + '.json')
        if link:
            path.symlink_to(tmp_path / 'outside.json')
        path.write_text(json.dumps(meta), encoding='utf-8')
        return key

    old = add('上期', '2026-01-01')
    current = add('本期', '2026-01-03')
    add('\ud800', '2026-01-02')
    add('坏时间', '2026-01-02\udfff')
    add(12, '2026-01-02')
    add('非文本时间', 1)
    if os.name != 'nt':
        add('外部记录', '2026-01-02', link=True)
    monkeypatch.setattr(analysis, 'recover_with_spec',
                        lambda path: (dict(table([('East', 20)]), run_id=path.name), plan))
    result = local_comparison(tmp_path, current)
    assert _bytes(result)
    assert result['choices'] == [dict(id=old, name='上期', created_at='2026-01-01')]
    assert result['previous_run_id'] == old


class SavedTasks(dict):
    def get(self, key, *, require_run):
        assert require_run
        return self[key]


def agent_pair(before, after):
    parent = {'id': 'A', 'proposal_sha256': 'approval', 'candidate_sha256': 'same-code',
              'bundle_sha256': 'same-package', 'status': 'EXECUTED_UNVERIFIED',
              'result': dict(before, run_id='old')}
    reuse = dict(parent, id='B', version_kind='reuse', parent_id='A', reused_from='A',
                 reused_approval_sha256='approval', result=dict(after, run_id='new'))
    return SavedTasks(A=parent, B=reuse)


def test_compare_exact_program_reuse_never_guesses_multi_row_keys():
    from tools.workbench_comparison import agent_comparison
    records = agent_pair(table([('A', 13), ('B', None)]), table([('B', 2), ('A', 6)]))
    assert agent_comparison(records, 'B', 'A', 'new', [])['needs_keys']
    result = agent_comparison(records, 'B', 'A', 'new', ['g0'])
    assert [row['delta0'] for row in result['rows']] == [None, -7]
    with pytest.raises(analysis.WorkbenchError, match='对齐'):
        agent_comparison(records, 'B', 'A', 'new', ['g0', 'g0'])
    records['B']['result']['rows'][0]['g0'] = 'A'
    with pytest.raises(analysis.WorkbenchError, match='重复'):
        agent_comparison(records, 'B', 'A', 'new', ['g0'])


@pytest.mark.parametrize('change', [
    {'candidate_sha256': 'other'}, {'bundle_sha256': 'different'}, {'version_kind': 'repair'},
    {'status': 'EXECUTION_UNKNOWN_BLOCKED'}, {'parent_id': 'unrelated'},
    {'lifecycle': {'operation': {'status': 'started'}}},
    {'lifecycle': {'state': 'RUNNING'}},
])
def test_reject_changed_or_unfinished_comparisons(change):
    from tools.workbench_comparison import agent_comparison
    records = agent_pair(table([('a', 13)]), table([('a', 6)]))
    records['B'].update(change)
    with pytest.raises(analysis.WorkbenchError):
        agent_comparison(records, 'B', 'A', 'new', [])


def test_reuse_key_picker_and_csv_stay_distinct_after_neutralizing_formula_labels():
    from tools.workbench_comparison import agent_comparison
    from tools.workbench_server import export_csv
    columns = [dict(key=k, label=label, type='string') for k, label in [
        ('a', '地区'), ('b', '地区'), ('c', '地区（a）'), ('d', '=地区'), ('e', "'=地区")]]
    columns.append(dict(key='n', label='金额', type='integer'))
    data = dict(table([]), columns=columns, rows=[
        dict(a='华东', b='杭州', c='商场', d=str(i), e='一楼', n=4) for i in range(2)])
    pair = agent_pair(data, data)
    choices = agent_comparison(pair, 'B', 'A', 'new', [])['key_labels']
    assert len(set(choices)) == len(columns) and choices[2] == '地区（a）'
    result = agent_comparison(pair, 'B', 'A', 'new', ['d', 'e'])
    text = export_csv(result).decode('utf-8-sig')
    reader = csv.DictReader(io.StringIO(text))
    assert len(set(reader.fieldnames)) == len(result['columns'])
    assert all(label.startswith("'=") for label in reader.fieldnames[:2])
    assert list(next(reader).values())[:2] == ['0', '一楼']


def test_single_row_reuse_does_not_silently_subtract_different_groups():
    from tools.workbench_comparison import agent_comparison
    from tools.workbench_server import InputError, export_csv

    records = agent_pair(table([('华东', 13)]), table([('华南', 6)]))
    result = agent_comparison(records, 'B', 'A', 'new', [])
    assert result['needs_keys'] and result['different_labels']
    assert 'rows' not in result
    with pytest.raises(InputError, match='导出'):
        export_csv(result)
    aligned = agent_comparison(records, 'B', 'A', 'new', ['g0'])
    assert [(r['key0'], r['presence'], r['delta0']) for r in aligned['rows']] == [
        ('华南', '仅本期', None), ('华东', '仅上期', None)]


def test_single_row_totals_require_explicit_choice_and_cannot_bypass_multi_row_keys():
    from tools.workbench_comparison import agent_comparison

    records = agent_pair(table([('三月', 13)]), table([('四月', 6)]))
    for invalid in (1, 'true', False):
        assert agent_comparison(records, 'B', 'A', 'new', [], as_total=invalid)['needs_keys']
    totals = agent_comparison(records, 'B', 'A', 'new', [], as_total=True)
    assert totals['rows'][0]['delta0'] == -7
    records['A']['result']['rows'].append(dict(g0='五月', d1=7))
    assert agent_comparison(records, 'B', 'A', 'new', [], as_total=True) == {'needs_keys': True}


def test_single_row_comparison_and_safe_csv():
    from tools.workbench_comparison import agent_comparison
    from tools.workbench_server import _wire, export_csv
    records = agent_pair(table([('a', 13)]), table([('a', 6)]))
    result = agent_comparison(records, 'B', 'A', 'new', [])
    assert result['rows'][0]['delta0'] == -7
    for record in records.values():
        record['result']['rows'][0]['g0'] = '=SUM(A1)'
    records['B']['result']['rows'][0]['d1'] = 2 ** 60
    result = agent_comparison(records, 'B', 'A', 'new', ['g0'])
    assert _wire(result)['rows'][0]['delta0'] == '1152921504606846963'
    raw = export_csv(result).decode('utf-8-sig')
    assert "'=SUM(A1)" in raw and '1152921504606846963' in raw


def test_composite_keys_allow_repeated_labels_but_not_empty_components():
    from tools.workbench_comparison import compare_tables
    previous = table([('North', 7), ('North', 9)])
    previous['columns'].append({'key': 'shop', 'label': '门店', 'type': 'integer'})
    for i, row in enumerate(previous['rows']):
        row['shop'] = i
    current = dict(previous, rows=[dict(row) for row in reversed(previous['rows'])])
    current['rows'][0]['d1'] = 10
    assert [r['delta0'] for r in compare_tables(previous, current, ['g0', 'shop'])['rows']] == [1, 0]
    current['rows'][0]['g0'] = ' '
    with pytest.raises(analysis.WorkbenchError, match='空值'):
        compare_tables(previous, current, ['g0', 'shop'])


@pytest.mark.skipif(os.name != 'nt', reason='Requires Windows execution supervisor and file locks')
def test_local_examples_after_reopening_store(tmp_path):
    from tools.workbench_server import Store
    from test_workbench_analysis import spec
    store = Store(tmp_path)
    plan = spec(group_by=['region'])
    for metric, field in zip(plan['metrics'], ['revenue', 'cost']):
        metric['column'] = field
    for name in ('example-a.csv', 'example-b.csv'):
        data = store.import_table({'name': name, 'text': (Path(__file__).parents[1] / name).read_text()})
        payload = dict(dataset_id=data['dataset_id'], spec=plan)
        result = store.run(dict(payload, confirmation=store.preview(payload)['confirmation']))
    comparison = Store(tmp_path).compare({'run_id': result['run_id']})
    assert {r['key0']: r['delta2'] for r in comparison['rows']} == {'North': 20, 'South': 45, 'East': 0}


def test_comparison_supplies_stable_exact_delta_order_before_json_conversion():
    from tools.workbench_comparison import agent_comparison
    from tools.workbench_server import _wire

    big = 2**60
    before = table([('A', 0), ('B', 0), ('C', 0), ('D', 0), ('E', 8), ('F', None), ('Old', 1)])
    after = table([('A', big), ('New', 99), ('B', -(big + 1)), ('C', big + 1),
                   ('F', 9), ('D', big), ('E', 8)])
    result = _wire(agent_comparison(agent_pair(before, after), 'B', 'A', 'new', ['g0']))
    assert result['rows'][0]['delta0'] == str(big)
    assert result['rows'][3]['delta0'] == str(big + 1)
    assert [row['key0'] for row in result['rows']] == ['A', 'New', 'B', 'C', 'F', 'D', 'E', 'Old']
    assert result['row_orders'][0] == {
        'absolute': [2, 3, 0, 5, 6, 1, 4, 7],
        'asc': [2, 6, 0, 5, 3, 1, 4, 7],
        'desc': [3, 0, 5, 6, 2, 1, 4, 7],
    }


def test_sorted_local_csv_applies_metric_and_group_without_changing_full_export(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from test_workbench_analysis import spec
    from test_workbench_history import gui
    from tools.workbench_server import Store

    if os.name != 'nt':
        monkeypatch.setattr('tools.local_synthetic_workflow._Writer', nullcontext)
    store = Store(tmp_path)
    before = table([('A', 12), ('B', 1), ('C', 5), ('D', 1)])
    after = table([('C', 4), ('A', 15), ('B', 2), ('D', 1)])
    saved = {}
    for day, result, units in [(1, before, [0, 0, 0, 0]), (2, after, [2, 1, 3, None])]:
        key = str(uuid.uuid4())
        meta = dict(id=key, name=str(day), spec=spec(), status='EXECUTED_UNVERIFIED',
                    created_at='2026-12-0%d' % day)
        (tmp_path / 'metadata' / (key + '.json')).write_text(json.dumps(meta))
        result['columns'].append({'key': 'm1', 'label': '件数', 'type': 'integer'})
        for row, count in zip(result['rows'], units):
            row['m1'] = count
        saved[key] = (dict(result, run_id=key), spec())
    monkeypatch.setattr(analysis, 'recover_with_spec', lambda path: saved[path.name])

    request = dict(run_id=key, previous_run_id=next(iter(saved)))
    with gui(store) as call:
        comparison = call('/api/compare', request)
        assert comparison['row_orders'][1]['desc'] == [2, 0, 1, 3]
        path = '/api/compare/export'
        full = call(path, request)
        assert [row[0] for row in list(csv.reader(io.StringIO(full)))[1:]] == ['C', 'A', 'B', 'D']
        for metric, group, order, expected in [
            (0, 'changed', 'absolute', ['A', 'C', 'B']),
            (0, 'up', 'asc', ['B', 'A']),
            (1, 'all', 'desc', ['B', 'C', 'A', 'D']),
            (1, 'all', 'original', ['C', 'A', 'B', 'D']),
            (1, 'down', 'absolute', []),
        ]:
            view = dict(metric=metric, group=group, sort=order)
            filtered = call(path, dict(request, view=view))
            header, *rows = csv.reader(io.StringIO(filtered))
            assert header[-1] == '变化额 · ' + ('件数' if metric else '净额')
            assert [row[0] for row in rows] == expected
        assert call(path, request) == full
        for bad in ['x', 'ASC', '', None, {}, [], False, 0]:
            payload = dict(request, view=dict(metric=0, group='all', sort=bad))
            assert call(path, payload, expected=400)['error']['code'] == 'invalid_view'
        view = dict(metric=0, group='changed', sort='absolute', query='B')
        header, row = csv.reader(io.StringIO(call(path, dict(request, view=view))))
        assert row[0] == 'B' and row[-1] == '1'
        for bad in [None, False, ['B'], 2, 'a' * 129, '😀' * 65]:
            invalid = dict(request, view=dict(view, query=bad))
            assert call(path, invalid, expected=400)['error']['code'] == 'invalid_view'
        assert call(path, request) == full


def test_group_query_matches_only_one_key_at_a_time_and_exports_all_pages():
    from tools.workbench_comparison import compare_tables, export_view

    def make_table(change):
        value = table([('华东[A]', 2000 + i * change) for i in range(205)])
        value['columns'].append(dict(key='store', label='门店', type='integer'))
        for i, row in enumerate(value['rows']):
            row['store'] = 2**60 + i
        return value

    result = compare_tables(make_table(0), make_table(1), ['g0', 'store'])
    assert result['key_search_text'][1] == ['华东[A]', str(2**60 + 1)]
    def filtered(query):
        view = dict(metric=0, group='up', sort='desc', query=query)
        return [row['key1'] for row in export_view(result, view)['rows']]
    assert filtered('华东[A]') == [2**60 + i for i in range(204, 0, -1)]
    assert filtered(str(2**60 + 1)) == [2**60 + 1]
    assert not filtered(']1')  # cannot match across dimensions
    assert not filtered('[a]')  # literal and case sensitive
    assert not filtered('2000')  # numeric metric is not a search dimension
    assert not filtered(str(2**60))  # excluded by the chosen change group


def test_group_query_is_unavailable_for_unkeyed_results():
    from tools.workbench_comparison import compare_tables, export_view

    result = compare_tables(table([('A', 2)]), table([('A', 5)]), [])
    assert result['key_search_text'] == []
    with pytest.raises(analysis.WorkbenchError, match='分组'):
        export_view(result, dict(metric=0, group='all', query='A'))


def test_agent_mixed_numeric_ties_keep_input_order_for_the_reported_delta():
    from tools.workbench_comparison import agent_comparison, export_view

    big = 2**60
    before = table([('A', 1.5), ('B', .5), ('C', .5)])
    after = table([('A', big), ('B', big), ('C', big + 512)])
    before['columns'][1]['type'] = after['columns'][1]['type'] = 'number'
    result = agent_comparison(agent_pair(before, after), 'B', 'A', 'new', ['g0'])
    ordered = export_view(result, dict(metric=0, group='up', sort='desc'))
    assert [row['delta0'] for row in ordered['rows']] == [float(big + 512), float(big), float(big)]
    assert [row['key0'] for row in ordered['rows']] == ['C', 'A', 'B']
