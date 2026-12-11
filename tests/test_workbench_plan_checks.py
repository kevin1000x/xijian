"""Changing the current table can affect suitability, never execution authority."""
import json
from unittest.mock import patch
import uuid

from test_workbench_history import gui, single_process_writer
from tools import workbench_analysis as analysis
from tools.workbench_server import Store


def save(store, dataset_id, **options):
    spec = dict(version=1, metrics=[dict(id='m1', column=None, op='count', label='数量')])
    spec.update(options)
    return store.save_plan(dict(name='报表', dataset_id=dataset_id, spec=spec))['id']


def test_batch_check_explains_column_changes_without_preview_or_execution(tmp_path):
    store = Store(tmp_path)
    original = store.import_table({'text': '地区,销售额,月份\n示例,2,1'})['dataset_id']
    total = save(store, original, metrics=[dict(id='m1', column='销售额', op='sum', label='合计')])
    groups = save(store, original, group_by=['地区'])
    filtered = save(store, original, filters=[dict(column='月份', op='gt', value=0)])
    count = save(store, original)
    ids = [groups, total, filtered, count]
    current = store.import_table({'text': '月份,销售额,额外\n一月,未公布,PRIVATE_VALUE'})['dataset_id']
    draft = store.preview(dict(dataset_id=current, spec=dict(version=1, metrics=[dict(id='m1', column=None, op='count', label='数量')])))
    before = dict(store.confirmations)
    with gui(store) as call:
        files = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
        with patch.object(analysis, '_frame', wraps=analysis._frame) as validation:
            result = call('/api/plans/check', dict(dataset_id=current, plan_ids=ids))
            assert validation.call_count == 1
        assert 'PRIVATE_VALUE' not in json.dumps(result)
        items = result['items']
        assert [item['id'] for item in items] == ids
        assert [item['compatible'] for item in items] == [False, False, False, True]
        for item, column in zip(items, ['地区', '销售额', '月份']):
            assert column in item['message']
            saved = next(plan for plan in store.plans() if plan['id'] == item['id'])
            error = call('/api/preview', dict(dataset_id=current, spec=saved['spec']), expected=400)
            assert item['code'] == error['error']['code']
        matching = call('/api/plans/check', dict(dataset_id=original, plan_ids=ids))
        assert all(item['compatible'] for item in matching['items'])
        assert store.confirmations == before and draft['confirmation'] in before
        assert files == {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


def test_missing_damaged_and_mismatched_plans_do_not_block_the_rest(tmp_path):
    store = Store(tmp_path)
    dataset = store.import_table({'text': '所在区,金额\n东区,42'})['dataset_id']
    broken, mismatch, invalid, other, valid = [save(store, dataset) for _ in range(5)]
    folder = tmp_path / 'plans'
    (folder / (broken + '.json')).write_bytes(b'{')
    (folder / (mismatch + '.json')).write_bytes((folder / (valid + '.json')).read_bytes())
    (folder / (invalid + '.json')).write_text(json.dumps(dict(id=invalid, name='x', spec={'version': 99})))
    (folder / (other + '.json')).write_text(json.dumps(dict(id=other, name='x', spec={
        'version': 1, 'metrics': [dict(id='m1', op=[], label='x', column=None)]})))
    ids = [str(uuid.uuid4()), broken, mismatch, invalid, other, valid]
    with gui(store) as call:
        items = call('/api/plans/check', dict(dataset_id=dataset, plan_ids=ids))['items']
        assert [item['id'] for item in items] == ids
        assert [item['compatible'] for item in items] == [False] * 5 + [True]
        assert all(item['message'] and item['code'] for item in items[:-1])
        assert all(set(item) == {'compatible', 'message', 'code', 'id'} for item in items)


def test_check_only_accepts_a_page_of_distinct_local_plan_ids(tmp_path):
    store = Store(tmp_path)
    dataset = store.import_table({'text': '金额\n7'})['dataset_id']
    valid = save(store, dataset)
    with gui(store) as call:
        for ids in [None, [], [valid, valid], [None], ['../not-an-id'], [dict(id=valid)],
                    [str(uuid.uuid4()) for _ in range(11)]]:
            call('/api/plans/check', dict(dataset_id=dataset, plan_ids=ids), expected=400)
        call('/api/plans/check', dict(dataset_id=dataset, plan_ids=[valid], spec={}), expected=400)
        error = call('/api/plans/check', dict(dataset_id=str(uuid.uuid4()), plan_ids=[valid]), expected=400)
        assert error['error']['code'] == 'dataset_missing'
    assert not store.confirmations


def test_check_respects_browser_integer_limits_without_changing_engine_rules(tmp_path):
    store = Store(tmp_path)
    source = store.import_table({'text': '金额\n1.25'})['dataset_id']
    target = store.import_table({'text': '金额\n5'})['dataset_id']
    ids = [save(store, source, filters=[dict(column='金额', op='gt', value=value)])
           for value in (1.5, 2.0, 2**53 - 1, 2**53)]
    with gui(store) as call:
        items = call('/api/plans/check', dict(dataset_id=target, plan_ids=ids))['items']
        assert [row['compatible'] for row in items] == [False, True, True, False]
        assert '金额' in items[0]['message'] and '整数' in items[0]['message']
        assert call('/api/plans/check', dict(dataset_id=source, plan_ids=ids[:1]))['items'][0]['compatible']
    _, frame = store.datasets[target]
    original = next(plan['spec'] for plan in store.plans() if plan['id'] == ids[0])
    assert analysis.validate_spec(frame, original) == original


def test_bad_unicode_in_one_saved_plan_cannot_block_the_list_or_check(tmp_path):
    store = Store(tmp_path)
    dataset = store.import_table({'text': '金额\n5'})['dataset_id']
    valid = save(store, dataset)
    broken = save(store, dataset)
    path = tmp_path / 'plans' / (broken + '.json')
    value = json.loads(path.read_bytes())
    value['spec']['group_by'] = ['\ud800']
    path.write_text(json.dumps(value))
    with gui(store) as call:
        items = call('/api/plans/check', dict(dataset_id=dataset, plan_ids=[broken, valid]))['items']
        assert [row['compatible'] for row in items] == [False, True]
        assert [row['id'] for row in call('/api/bootstrap')['plans']] == [valid]
