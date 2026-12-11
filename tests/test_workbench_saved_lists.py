"""Local run and plan lists use saved display names, never execution recovery."""
import json
import os
import uuid

from test_workbench_history import gui, single_process_writer
from tools.workbench_server import Store


def test_old_local_run_is_searchable_beyond_bootstrap_without_loading_results(tmp_path):
    Store(tmp_path)
    records = []
    for i in range(35):
        key = str(uuid.uuid4())
        record = dict(id=key, name=('Archive ' if i < 12 else 'Recent ') + str(i),
                      created_at='2026-01-01 12:00:%02d' % i, status='EXECUTED_UNVERIFIED')
        path = tmp_path / 'metadata' / (key + '.json')
        path.write_text(json.dumps(dict(record, spec={'private': 'PRIVATE_SPEC'})))
        os.utime(path, (1000000000 + i, 1000000000 + i))
        records.append(record)

    with gui(Store(tmp_path)) as call:
        assert len(call('/api/bootstrap')['runs']) == 30
        first = call('/api/runs')
        assert first['items'] == records[34:24:-1]
        assert first['page'] == 1 and first['page_size'] == 10 and first['total'] == 35
        old = call('/api/runs?q=ARCHIVE&page=2')
        assert old['items'] == [records[1], records[0]]
        assert old['total'] == 12 and old['page'] == 2
        assert call('/api/runs?q=PRIVATE_SPEC')['total'] == 0
        assert call('/api/runs?page=4')['items'] == records[4::-1]
        call('/api/runs?page=0', expected=400)


def test_malformed_run_time_cannot_break_other_saved_lists(tmp_path):
    store = Store(tmp_path)
    for stamp in ['2026-06-01 10:00:00', {'private': 'broken'}]:
        key = str(uuid.uuid4())
        path = tmp_path / 'metadata' / (key + '.json')
        path.write_text(json.dumps(dict(id=key, name='same', created_at=stamp,
                                        status='EXECUTED_UNVERIFIED')))
    with gui(store) as call:
        rows = call('/api/bootstrap')['runs']
        assert len(rows) == 1
        good = rows[0]
        assert good['created_at'] == '2026-06-01 10:00:00'
        assert call('/api/runs?q=same')['items'] == [good]


def test_unreadable_metadata_does_not_hide_valid_older_runs(tmp_path, monkeypatch):
    store = Store(tmp_path)
    folder = tmp_path / 'metadata'
    key = str(uuid.uuid4())
    record = dict(id=key, name='可用', status='EXECUTED_UNVERIFIED', created_at='2026-01-10')
    oldest = folder / (key + '.json')
    oldest.write_text(json.dumps(record))
    os.utime(oldest, (1000000000, 1000000000))
    for _ in range(30):
        (folder / (str(uuid.uuid4()) + '.json')).write_text('{')
    assert store.history() == [record]

    vanished = folder / (str(uuid.uuid4()) + '.json')
    vanished.touch()
    original = type(vanished).lstat
    def read_stat(path):
        if path == vanished:
            raise FileNotFoundError()
        return original(path)
    monkeypatch.setattr(type(vanished), 'lstat', read_stat)
    assert store.saved_page('runs', '', 1)['items'] == [record]


def test_plan_search_reaches_oldest_plan_and_preserves_its_saved_definition(tmp_path):
    store = Store(tmp_path)
    data = store.import_table({'text': '金额\n7\n9'})
    spec = {'version': 1, 'metrics': [{'id': 'm1', 'column': '金额', 'op': 'sum', 'label': 'PRIVATE_METRIC'}]}
    plans = []
    for i in range(105):
        plan = store.save_plan({'dataset_id': data['dataset_id'], 'name': '旧方案' if i == 0 else 'Plan %d' % i,
                                'spec': spec})
        path = tmp_path / 'plans' / (plan['id'] + '.json')
        os.utime(path, (1000000000 + i, 1000000000 + i))
        plans.append(plan)

    with gui(Store(tmp_path)) as call:
        assert len(call('/api/bootstrap')['plans']) == 100
        assert call('/api/plans')['items'] == plans[104:94:-1]
        assert call('/api/plans?page=11')['items'] == plans[4::-1]
        assert call('/api/plans?q=%E6%97%A7%E6%96%B9%E6%A1%88')['items'] == [plans[0]]
        assert call('/api/plans?q=PRIVATE_METRIC')['total'] == 0
