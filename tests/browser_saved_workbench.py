"""Opt-in browser regression from the repository root (requires Playwright).

    python -m playwright install chromium
    python -m pytest -q tests/browser_saved_workbench.py

Set XIJIAN_CHROMIUM to a system Chromium executable to skip the browser install.
Each test uses a fresh profile and temporary Store. Only ledger recovery and,
outside Windows, the OS writer lock are substituted. No worker or model is used.
"""
from contextlib import contextmanager
import csv
from datetime import date, timedelta
import json
import os
import uuid

from playwright.sync_api import expect, sync_playwright

from test_result_comparison import table
from test_workbench_analysis import spec
from test_workbench_history import gui, single_process_writer
from tools import workbench_analysis as analysis
from tools.workbench_server import Store


@contextmanager
def workbench(store):
    with gui(store), sync_playwright() as pw:
        allowed = {store.server_url + 'api/' + path
                   for path in ('import', 'plans/check', 'compare', 'compare/export')}
        errors = []

        def local_only(route):
            request = route.request
            if request.url.startswith(store.server_url) and (request.method == 'GET' or request.url in allowed):
                return route.continue_()
            errors.append((request.method, request.url))
            route.abort()

        with pw.chromium.launch(executable_path=os.getenv('XIJIAN_CHROMIUM')) as browser:
            page = browser.new_page()
            page.set_default_timeout(5000)
            page.on('pageerror', lambda error: errors.append(error))
            page.route('**/*', local_only)
            page.goto(store.server_url)
            yield page
            assert not errors
            assert not store.confirmations


def test_plan_hints_follow_imported_columns(tmp_path):
    store = Store(tmp_path)
    source = '地区,收入,支出\n东区,100,30'
    original = store.import_table({'text': source})
    store.save_plan(dict(name='月报', dataset_id=original['dataset_id'], spec=spec()))
    with workbench(store) as page:
        expect(page.locator('#plan-list button')).to_contain_text('月报')
        hint = page.locator('#plan-list .plan-compatibility')
        for text, expected in [(source, '字段匹配'), ('地区,收入\n东区,100', '支出'),
                               ('地区,收入,支出\n东区,待核对,30', '收入'), (source, '字段匹配')]:
            page.locator('#file-input').set_input_files(
                dict(name='月报.csv', mimeType='text/csv', buffer=text.encode()))
            expect(hint).to_contain_text(expected)
            if expected != '字段匹配':
                expect(hint).to_contain_text('需调整')


def saved_periods(store, monkeypatch, names, periods=('上期', '本期')):
    plan = spec()
    saved = {}
    for period, name in enumerate(periods):
        key = str(uuid.uuid4())
        result = table([(region, 220 + period * i) for i, region in enumerate(names)])
        result['columns'][1:1] = [dict(key=m['id'], label=m['label'], type='integer') for m in plan['metrics']]
        for row in result['rows']:
            row.update(m1=row['d1'] + 80, m2=80)
        saved[key] = (dict(result, source='local_deterministic', run_id=key), plan)
        (store.root / 'runs' / key).mkdir()
        stamp = date(2026, 1, 1) + timedelta(days=period)
        meta = dict(id=key, name=name, spec=plan, status=result['status'], created_at=stamp.isoformat())
        path = store.root / 'metadata' / (key + '.json')
        path.write_text(json.dumps(meta))
        os.utime(path, (1000000000 + period, 1000000000 + period))
    monkeypatch.setattr(analysis, 'recover_with_spec', lambda path: saved[path.name])


def download_csv(page, selector):
    with page.expect_download() as download:
        page.locator(selector).click()
    with download.value.path().open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.reader(stream))


def test_find_earlier_baseline_beyond_recent_runs(tmp_path, monkeypatch):
    store = Store(tmp_path)
    periods = ['一月 Archive'] + [f'日报 {i}' for i in range(33)] + ['上期', '本期']
    saved_periods(store, monkeypatch, ['甲', '乙'], periods)
    with workbench(store) as page:
        requests = []
        page.on('request', lambda req: requests.append(req.post_data_json) if req.url.endswith('/api/compare') else None)
        page.locator('.recent-runs summary').click()
        page.locator('#run-list button').filter(has_text='本期').click()
        page.locator('#compare-tab').click()
        previous = page.get_by_role('combobox', name='上期结果')
        options = previous.locator('option')
        expect(options).to_have_count(35)
        selected = previous.input_value()
        query = page.get_by_role('searchbox', name='查找上期')
        query.fill('archive')
        expect(options).to_have_count(2)
        expect(previous).to_have_value(selected)
        query.fill('无此日期')
        expect(options).to_have_count(1)
        expect(previous).to_have_value(selected)
        expect(page.locator('#compare-previous-count')).to_contain_text('没有匹配')
        query.fill('2026-01-01')
        expect(options).to_have_count(2)
        expect(options.last).to_contain_text('一月 Archive')
        assert len(requests) == 1
        previous.select_option(index=1)
        expect(page.locator('#compare-table tbody tr').last).to_contain_text('+35')
        expect(previous.locator('option:checked')).to_contain_text('一月 Archive')
        assert len(requests) == 2 and requests[-1]['previous_run_id'] == previous.input_value()
        page.set_viewport_size(dict(width=375, height=940))
        page.locator('#compare-previous-clear').click()
        expect(query).to_be_focused()
        expect(options).to_have_count(35)
        expect(previous.locator('option:checked')).to_contain_text('一月 Archive')
        assert page.evaluate('document.documentElement.scrollWidth') == 375


def test_comparison_pages_and_csv_exports(tmp_path, monkeypatch):
    store = Store(tmp_path)
    names = [f'区域-{i:03}' if i < 206 else f'门店-{i:03}' for i in range(225)]
    saved_periods(store, monkeypatch, names)
    with workbench(store) as page:
        page.locator('.recent-runs summary').click()
        page.locator('#run-list button').filter(has_text='本期').click()
        page.locator('#compare-tab').click()
        rows = page.locator('#compare-table tbody tr')
        expect(rows).to_have_count(100)
        page.locator('#compare-sort').select_option('desc')
        search = page.locator('#compare-query')
        search.fill('区域')
        page.locator('#compare-filters').get_by_text('增加 205', exact=True).click()
        for index, (first, count) in enumerate([(205, 100), (105, 100), (5, 5)]):
            if index:
                page.locator('#compare-next').click()
            expect(rows).to_have_count(count)
            expect(rows.first).to_contain_text(f'区域-{first:03}')

        header, *filtered = download_csv(page, '#compare-export-view')
        assert len(header) == 5 and header[-1] == '变化额 · 净额'
        assert [row[0] for row in filtered] == names[205:0:-1]
        assert [int(row[-1]) for row in filtered] == list(range(205, 0, -1))
        header, *complete = download_csv(page, '#compare-export')
        assert len(header) == 11
        assert [row[0] for row in complete] == names

        search.fill('无此分组')
        expect(page.locator('#compare-count')).to_contain_text('没有匹配')
        expect(page.locator('#compare-export-view')).to_be_hidden()
        page.locator('#compare-clear').click()
        expect(search).to_be_focused()
        expect(rows).to_have_count(100)
        page.set_viewport_size(dict(width=375, height=940))
        search.fill('门店-22')
        expect(rows).to_have_count(5)
        assert page.evaluate('document.documentElement.scrollWidth') == 375
