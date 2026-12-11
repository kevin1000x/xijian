"""GUI-only collaboration history and compatibility checks, using local doubles."""
from contextlib import contextmanager, nullcontext
import os
import json
import threading
import uuid

import pytest

from test_workbench_agent import ExternalDouble, InternalDouble, draft_grant
from test_workbench_server import request
from tools.workbench_server import Store, make_server


@pytest.fixture(autouse=True)
def single_process_writer(monkeypatch):
    # Only the OS file lock is Windows-specific. Each test has its own store.
    if os.name != 'nt':
        monkeypatch.setattr('tools.local_synthetic_workflow._Writer', nullcontext)


@contextmanager
def gui(store):
    server = make_server(store, port=0)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()

    def call(path, payload=None, expected=200):
        headers = {'Content-Type': 'application/json', 'X-Workbench-Token': store.token}
        route = path if path.startswith('/api/') else '/api/agent/' + path
        status, _, raw = request(server, 'GET' if payload is None else 'POST', route,
                                 None if payload is None else json.dumps(payload), headers)
        assert status == expected, raw
        if route == '/api/compare/export' and status == 200:
            return raw.decode('utf-8-sig')
        return json.loads(raw)

    try:
        yield call
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def draft(store, dataset_id):
    return store.agent_action('draft', {'dataset_id': dataset_id, 'task': 'PRIVATE_TASK_X',
                                        **draft_grant(store)})


def test_gui_filters_all_tasks_before_paging_and_reopens_old_record(tmp_path):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X,PRIVATE_COLUMN\n12345678,PRIVATE_CELL'})
    first = draft(store, data['dataset_id'])
    store.agent.publish(first['id'], first['proposal_sha256'])
    os.utime(tmp_path / 'agent' / 'tasks' / first['id'] / 'record.json', (1000000000, 1000000000))
    for _ in range(34):
        draft(store, data['dataset_id'])

    with gui(Store(tmp_path)) as call:
        assert len(call('tasks')) == 30  # original endpoint keeps its bounded array
        page = call('history')
        assert page['total'] == 35 and page['page'] == 1 and len(page['tasks']) == 20
        second = call('history?page=2')['tasks']
        assert len(second) == 15 and len({r['proposal_id'] for r in page['tasks'] + second}) == 35
        old = second[-1]
        assert old['proposal_id'] == first['id']
        assert old['updated_at'] and not old['alias'] and not old['reusable']
        assert call('history?status=PUBLISHED')['tasks'] == [old]
        assert call('history?q=' + first['id'][:12].upper())['tasks'] == [old]
        assert call('history?q=PRIVATE')['total'] == 0
        assert call('history?q=12345678')['total'] == 0
        assert 'PRIVATE' not in json.dumps(page['tasks'] + second)
        assert call('tasks/' + old['proposal_id'])['proposal_sha256'] == first['proposal_sha256']
        call('alias', {'proposal_id': first['id'], 'alias': 'Archive'})
        found, = call('history?q=archive&status=PUBLISHED')['tasks']
        assert found['proposal_id'] == first['id']
        assert call('history?page=2')['tasks'][-1] == found


def test_alias_persists_locally_without_changing_task_or_shared_history(tmp_path):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n2'})
    proposal = draft(store, data['dataset_id'])
    key = proposal['id']
    with gui(store) as call:
        before = call('tasks/' + key)
        assert call('alias', {'proposal_id': key, 'alias': '  季报 Q1  '})['alias'] == '季报 Q1'
        assert call('tasks/' + key) == before
        assert 'alias' not in call('tasks')[0]
        assert 'alias' not in store.agent.history()[0]

    with gui(Store(tmp_path)) as call:
        assert call('history?q=q1&status=AWAITING_PUBLICATION_APPROVAL')['tasks'][0]['alias'] == '季报 Q1'
        assert call('history?q=q1&status=PUBLISHED')['total'] == 0
        call('alias', {'proposal_id': key, 'alias': 'x' * 81}, expected=400)
        call('alias', {'proposal_id': key, 'alias': ['wrong']}, expected=400)
        call('alias', {'proposal_id': '../other', 'alias': 'wrong'}, expected=400)
        call('alias', {'proposal_id': '00000000-0000-0000-0000-000000000000', 'alias': 'wrong'}, expected=400)
        assert call('history?q=q1')['total'] == 1
        call('alias', {'proposal_id': key, 'alias': ''})
        assert call('history?q=q1')['total'] == 0
        assert not call('history')['tasks'][0]['alias']


@pytest.fixture
def local_worker(monkeypatch):
    """Stand in only for candidate execution and the Windows ledger reader."""
    from runtime.mvp_binding import bind_records, public_schema
    from tools import workbench_analysis as analysis
    from tools.workbench_agent import digest, storage

    outcomes = {}

    def run(frame, candidate, contract, binding, root, *, source, bundle_sha256):
        records, receipt = bind_records(frame, binding, public_schema(binding),
                                        analysis.NAMESPACE, analysis.SCOPE,
                                        expected_binding_digest=binding['digest'])
        manifest = dict(run_id=root.name, source=source, candidate_sha256=storage._hash(candidate),
                        contract_sha256=digest(contract), bundle_sha256=bundle_sha256,
                        binding_sha256=digest(binding),
                        request_sha256=digest(dict(records=records, binding_receipt=receipt)))
        root.mkdir()
        (root / 'manifest.json').write_bytes(storage._bytes(manifest))
        result = dict(status='EXECUTED_UNVERIFIED', correctness='NOT_EVALUATED', run_id=root.name,
                      source=source, binding_digest=binding['digest'], bundle_sha256=bundle_sha256,
                      candidate_sha256=manifest['candidate_sha256'], columns=contract['columns'],
                      rows=[{'squared': sum(r['COL_0001'] ** 2 for r in records)}])
        outcomes[root] = result
        return result

    monkeypatch.setattr(analysis, 'run_candidate', run)
    monkeypatch.setattr(analysis, 'recover_candidate', outcomes.__getitem__)


def execute(store, proposal):
    agent, key = store.agent, proposal['id']
    agent.publish(key, proposal['proposal_sha256'])
    candidate = agent.generate(key, proposal['bundle_sha256'])
    agent.run(key, candidate['candidate_sha256'])
    return key


def test_history_marks_saved_success_as_reusable_until_cancelled(tmp_path, local_worker):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n7\n9'})
    key = execute(store, draft(store, data['dataset_id']))
    with gui(Store(tmp_path)) as call:
        row, = call('history')['tasks']
        assert row['proposal_id'] == key and row['reusable'] is True
        assert 'rows' not in row and 'result' not in row
        assert call('tasks/' + key)['result']['rows'] == [{'squared': 130}]
        call('cancel-task', {'proposal_id': key})
        cancelled, = call('history?status=CANCELLED')['tasks']
        assert not cancelled['reusable']


def test_reusable_filter_finds_older_success_before_paging_and_composes_with_search(tmp_path, local_worker):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n7\n9'})
    old = execute(store, draft(store, data['dataset_id']))
    os.utime(tmp_path / 'agent' / 'tasks' / old / 'record.json', (1000000000, 1000000000))
    for _ in range(33):
        pending = draft(store, data['dataset_id'])
    recent = execute(store, draft(store, data['dataset_id']))
    with gui(store) as call:
        for key in [old, pending['id']]:
            call('alias', {'proposal_id': key, 'alias': 'Archive'})

    with gui(Store(tmp_path)) as call:
        page = call('history?reusable=1')
        assert page['total'] == 2 and [r['proposal_id'] for r in page['tasks']] == [recent, old]
        found = call('history?q=archive&status=EXECUTED_UNVERIFIED&reusable=1&page=1')
        assert found['total'] == 1 and found['tasks'][0]['proposal_id'] == old
        assert call('history?q=archive&status=AWAITING_PUBLICATION_APPROVAL&reusable=1')['total'] == 0
        assert call('history?q=archive')['total'] == 2
        assert call('history?reusable=0')['total'] == 35
        call('history?reusable=unexpected', expected=400)


def test_history_checks_public_receipts_without_recovering_runs(tmp_path, local_worker, monkeypatch):
    from tools.workbench_analysis import PUBLIC_AGENT_TASK
    from tools.workbench_agent import storage

    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n7\n9'})
    keys = {}
    # Public testing can happen after a successful private execution. Simulate
    # the saved claim and terminal receipt, including an unfinished attempt.
    for outcome in ['SUCCESS', 'FAILED', 'UNKNOWN', 'FOREIGN', 'NO_MANIFEST', 'OTHER_TASK']:
        key = execute(store, draft(store, data['dataset_id']))
        keys[outcome] = key
        task = store.agent.get(key)
        run_id = str(uuid.uuid4())
        claim = dict(proposal_id=key, owner_id=key, run_id=run_id,
                     candidate_sha256=task['candidate_sha256'], bundle_sha256=task['bundle_sha256'])
        root = tmp_path / 'agent'
        (root / 'claims' / ('public-test-' + key + '.json')).write_bytes(storage._bytes(claim))
        if outcome != 'UNKNOWN':
            ledger = root / 'public-tests' / run_id / 'ledger'
            ledger.mkdir(parents=True)
            if outcome != 'NO_MANIFEST':
                manifest = dict(claim, task=PUBLIC_AGENT_TASK)
                del manifest['proposal_id']
                if outcome == 'OTHER_TASK':
                    manifest['owner_id'] = str(uuid.uuid4())
                (ledger.parent / 'manifest.json').write_bytes(storage._bytes(manifest))
            owner = str(uuid.uuid4()) if outcome == 'FOREIGN' else run_id
            terminal = dict(kind='terminal', ledger_id='synthetic-' + owner, version=1,
                            prev='0' * 64, status='FAILED' if outcome == 'FAILED' else 'SUCCESS')
            (ledger / 'terminal.json').write_bytes(storage._bytes(terminal))

    def unexpected_recovery(*args, **kwargs):
        pytest.fail('listing tasks must not recover execution or public-test ledgers')

    monkeypatch.setattr('tools.workbench_analysis.recover_candidate', unexpected_recovery)
    monkeypatch.setattr('tools.workbench_analysis._recover_agent_locked', unexpected_recovery)
    with gui(Store(tmp_path)) as call:
        rows = call('history')['tasks']
        assert len(rows) == len(keys)
        assert [item['proposal_id'] for item in rows if item['reusable']] == [keys['SUCCESS']]
        assert call('history?reusable=1')['total'] == 1


def test_active_unknown_and_cancelled_tasks_never_match_reuse_filter(tmp_path, local_worker):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n8'})
    key = execute(store, draft(store, data['dataset_id']))
    with gui(store) as call:
        store.lifecycle.begin(key, 'public_test')
        assert call('history')['tasks'][0]['status'] == 'RUNNING'
        assert call('history?reusable=1')['total'] == 0
    with gui(Store(tmp_path)) as call:
        assert call('history')['tasks'][0]['status'] == 'UNKNOWN_BLOCKED'
        assert call('history?reusable=1')['total'] == 0
        call('cancel-task', {'proposal_id': key})
        assert call('history?reusable=1')['total'] == 0


def test_history_reads_each_lifecycle_once_per_request_for_a_reuse_chain(tmp_path, local_worker, monkeypatch):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n8'})
    root = key = execute(store, draft(store, data['dataset_id']))
    with gui(store) as call:
        for _ in range(5):
            key = call('reuse', {'proposal_id': key, 'dataset_id': data['dataset_id']})['proposal_id']
        reads = []
        view = store.lifecycle.view

        def observe(task_id):
            reads.append(task_id)
            return view(task_id)

        monkeypatch.setattr(store.lifecycle, 'view', observe)
        assert call('history?reusable=1')['total'] == 6
        assert len(reads) == 6
        call('cancel-task', {'proposal_id': root})
        assert call('history?reusable=1&q=' + key)['total'] == 0


def test_reuse_hint_excludes_missing_evidence_and_cancelled_lineage(tmp_path, local_worker):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n8'})
    key = execute(store, draft(store, data['dataset_id']))
    with gui(store) as call:
        child = call('reuse', {'proposal_id': key, 'dataset_id': data['dataset_id']})
        assert call('history?reusable=1')['total'] == 2
        folder = tmp_path / 'agent' / 'runs' / child['run_id']
        moved = folder.rename(tmp_path / child['run_id'])
        try:
            assert call('history?reusable=1')['total'] == 1
        finally:
            moved.rename(folder)
        call('cancel-task', {'proposal_id': key})
        assert call('history?reusable=1')['total'] == 0
        assert call('history')['total'] == 2


def test_check_only_reads_then_explicit_reuse_runs_exact_program(tmp_path, local_worker, monkeypatch):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    first = store.import_table({'text': 'PRIVATE_AMOUNT_X,UNUSED\n7,original\n9,intact'})
    key = execute(store, draft(store, first['dataset_id']))
    reopened = Store(tmp_path)  # no model connections
    current = reopened.import_table({'text': 'EXTRA,PRIVATE_AMOUNT_X\nSECRET_NEW,2\nSECOND,3'})
    request = {'proposal_id': key, 'dataset_id': current['dataset_id']}

    def files():
        return {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}

    with gui(reopened) as call:
        original = call('tasks/' + key)
        before = files()
        with monkeypatch.context() as no_worker:
            no_worker.setattr('tools.workbench_analysis.run_candidate', lambda *a, **k: pytest.fail('executed'))
            check = call('reuse-check', request)
        assert check['compatible'] is True and check['legacy'] is False and check['execution_authorized']
        assert check['proposal_id'] == key and check['dataset_id'] == current['dataset_id']
        assert check['fields'] == [{'column': 'PRIVATE_AMOUNT_X', 'expected': 'int64',
                                    'actual': 'int64', 'issue': None}]
        assert check['ignored_columns'] == ['EXTRA']
        assert 'SECRET_NEW' not in json.dumps(check) and 'UNUSED' not in json.dumps(check)
        assert files() == before
        result = call('reuse', request)
        assert result['candidate_sha256'] == original['candidate_sha256']
        assert result['proposal_id'] != key and result['reused_from'] == key
        assert result['result']['rows'] == [{'squared': 13}]
        assert result['result']['run_id'] != original['result']['run_id']


def test_compare_and_export_revalidate_saved_reuse_after_restart(tmp_path, local_worker):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    first = store.import_table({'text': 'PRIVATE_AMOUNT_X\n2\n3'})
    key = execute(store, draft(store, first['dataset_id']))
    current = store.import_table({'text': 'PRIVATE_AMOUNT_X\n1\n2\n1'})
    with gui(store) as call:
        child = call('reuse', {'proposal_id': key, 'dataset_id': current['dataset_id']})
    payload = {'run_id': child['result']['run_id'], 'proposal_id': child['proposal_id'],
               'previous_proposal_id': key}
    with gui(Store(tmp_path)) as call:
        row, = call('/api/compare', payload)['rows']
        assert (row['before0'], row['after0'], row['delta0']) == (13, 6, -7)
        assert call('/api/compare/export', payload).splitlines()[-1].endswith(',13,6,-7')
        for task_id in (key, child['proposal_id']):
            run_id = call('tasks/' + task_id)['result']['run_id']
            folder = tmp_path / 'agent' / 'runs' / run_id
            moved = folder.rename(tmp_path / run_id)
            try:
                for path in ['/api/compare', '/api/compare/export']:
                    assert call(path, payload, expected=400)['error']['code'] == 'run_missing'
            finally:
                moved.rename(folder)
        call('cancel-task', {'proposal_id': key})
        for path in ['/api/compare', '/api/compare/export']:
            call(path, payload, expected=400)


class AllColumns(InternalDouble):
    def call(self, payload):
        proposal = super().call(payload)
        proposal['roles'] = [{'column': item['symbol'], 'meaning': 'input'}
                             for item in payload['internal_schema']]
        return proposal


def test_reuse_check_lists_all_incompatible_fields_without_values(tmp_path, local_worker):
    store = Store(tmp_path, agent_internal=AllColumns(), agent_external=ExternalDouble())
    first = store.import_table({'text': 'MEASURE,OTHER,GROUP,REQUIRED\n7,4,SECRET_ORIGINAL,1.5'})
    p = store.agent_action('draft', {'dataset_id': first['dataset_id'], 'task': 'PRIVATE_TASK_X',
        'input_scope': {'columns': ['MEASURE', 'OTHER', 'GROUP', 'REQUIRED']},
        'input_recipient': store.agent.readiness()['input_recipient']})
    key = execute(store, p)
    second = store.import_table({'text': 'MEASURE,OTHER,GROUP,EXTRA\n2.5,SECRET_TEXT,SECRET_NEW,SECRET_EXTRA'})
    payload = {'proposal_id': key, 'dataset_id': second['dataset_id']}
    with gui(store) as call:
        check = call('reuse-check', payload)
        assert check['compatible'] is False and check['ignored_columns'] == ['EXTRA']
        assert 'SECRET' not in json.dumps(check) and 'PRIVATE_TASK' not in json.dumps(check)
        assert check['fields'] == [
            {'column': 'MEASURE', 'expected': 'int64', 'actual': 'float64', 'issue': 'dtype_widening'},
            {'column': 'OTHER', 'expected': 'int64', 'actual': 'object', 'issue': 'dtype_mismatch'},
            {'column': 'GROUP', 'expected': 'object', 'actual': 'object', 'issue': 'unknown_enum_value'},
            {'column': 'REQUIRED', 'expected': 'float64', 'actual': None, 'issue': 'missing_declared_column'}]
        assert call('reuse', payload, expected=400)['error']['code'] == 'reuse_input_incompatible'
        assert call('history')['total'] == 1
        assert len(store.agent.external.calls) == 1


def test_legacy_history_checks_the_original_full_binding_and_rejects_extras(tmp_path, local_worker):
    from tools.workbench_agent import digest, storage

    store = Store(tmp_path, agent_internal=AllColumns(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'MEASURE,GROUP\n7,SECRET_ORIGINAL'})
    p = store.agent_action('draft', {'dataset_id': data['dataset_id'], 'task': 'PRIVATE_TASK_X',
        'input_scope': {'columns': ['MEASURE', 'GROUP']},
        'input_recipient': store.agent.readiness()['input_recipient']})
    # Pre-scope tasks could list a single role but bind every column.
    path = tmp_path / 'agent' / 'tasks' / p['id'] / 'record.json'
    legacy = json.loads(path.read_bytes())
    del legacy['task_binding_sha256']
    legacy['public_bundle']['roles'].pop()
    legacy['bundle_sha256'] = digest(legacy['public_bundle'])
    legacy['proposal_sha256'] = digest({'bundle': legacy['public_bundle'], 'route': legacy['external_route'],
        'private_sha256': legacy['private_sha256'], 'internal_route': legacy['internal_route']})
    path.write_bytes(storage._bytes(legacy))
    key = execute(store, legacy)
    with gui(store) as call:
        check = call('reuse-check', {'proposal_id': key, 'dataset_id': data['dataset_id']})
        assert check['compatible'] and check['legacy']
        assert [f['column'] for f in check['fields']] == ['MEASURE', 'GROUP']
        for csv, issue in [('MEASURE\n9', 'missing_declared_column'),
                           ('MEASURE,GROUP\n9,SECRET_NEW', 'unknown_enum_value'),
                           ('MEASURE,GROUP,EXTRA\n9,SECRET_ORIGINAL,99', 'extra_column')]:
            new_id = store.import_table({'text': csv})['dataset_id']
            payload = {'proposal_id': key, 'dataset_id': new_id}
            report = call('reuse-check', payload)
            assert report['legacy'] and not report['compatible'] and not report['ignored_columns']
            assert issue in [f['issue'] for f in report['fields']]
            assert 'SECRET' not in json.dumps(report)
            assert call('reuse', payload, expected=400)['error']['code'] == 'reuse_input_incompatible'
        assert call('history')['total'] == 1


def test_reuse_check_never_approves_a_changed_candidate_or_cancelled_task(tmp_path, local_worker):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n8'})
    key = execute(store, draft(store, data['dataset_id']))
    payload = {'proposal_id': key, 'dataset_id': data['dataset_id']}
    with gui(store) as call:
        assert call('reuse-check', payload)['compatible']
        candidate = tmp_path / 'agent' / 'tasks' / key / 'candidate.py'
        original = candidate.read_bytes()
        candidate.write_bytes(b'# changed')
        for action in ['reuse-check', 'reuse']:
            assert call(action, payload, expected=400)['error']['code'] == 'candidate_changed'
        candidate.write_bytes(original)
        call('cancel-task', {'proposal_id': key})
        for action in ['reuse-check', 'reuse']:
            assert call(action, payload, expected=400)['error']['code'] == 'task_cancelled'
        assert call('history')['total'] == 1


def test_bad_alias_does_not_hide_or_expose_other_records(tmp_path):
    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n2'})
    p = draft(store, data['dataset_id'])
    key = p['id']
    with gui(store) as call:
        payload = {'proposal_id': key, 'alias': '本机'}
        call('alias', payload)
        call('alias', dict(payload, alias='\ud800'), expected=400)
        assert call('history')['tasks'][0]['alias'] == '本机'
        (tmp_path / 'agent' / 'aliases' / (key + '.json')).write_bytes(b'incomplete')
        row, = call('history')['tasks']
        assert not row['alias'] and row['proposal_id'] == key and row['updated_at']


def test_unrelated_damaged_history_record_does_not_block_good_task(tmp_path):
    from tools.workbench_agent import storage

    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=ExternalDouble())
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n3'})
    good = draft(store, data['dataset_id'])
    broken = draft(store, data['dataset_id'])
    (tmp_path / 'agent' / 'tasks' / broken['id'] / 'record.json').write_bytes(b'incomplete')
    path = tmp_path / 'agent' / 'tasks' / good['id'] / 'record.json'
    saved = json.loads(path.read_bytes())
    saved['events'][-1]['at'] = {'task': 'PRIVATE_TASK_X'}
    path.write_bytes(storage._bytes(saved))
    with gui(store) as call:
        page = call('history')
        assert page['unreadable'] == 1
        item, = page['tasks']
        assert item['proposal_id'] == good['id']
        assert isinstance(item['updated_at'], str) and 'PRIVATE_TASK_X' not in json.dumps(item)
        assert call('tasks/' + item['proposal_id'])['proposal_sha256'] == good['proposal_sha256']


def test_offline_diagnosis_cannot_grant_execution_after_restart(tmp_path, local_worker):
    class RecordedHTTP(ExternalDouble):
        source = 'external_http'

    store = Store(tmp_path, agent_internal=InternalDouble(), agent_external=RecordedHTTP(),
                  agent_execution_authorization={'authorized': True, 'data_scope': 'synthetic_only',
                      'risk_acknowledgement': 'existing_supervisor_not_hostile_isolation'})
    data = store.import_table({'text': 'PRIVATE_AMOUNT_X\n8'})
    key = execute(store, draft(store, data['dataset_id']))
    reopened = Store(tmp_path)
    current = reopened.import_table({'text': 'PRIVATE_AMOUNT_X\n7'})
    payload = {'proposal_id': key, 'dataset_id': current['dataset_id']}
    with gui(reopened) as call:
        report = call('reuse-check', payload)
        assert report['compatible'] and not report['execution_authorized']
        assert call('reuse', payload, expected=400)['error']['code'] == 'synthetic_execution_authorization_required'
        assert call('history')['total'] == 1
