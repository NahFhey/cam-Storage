"""Current analytics exceptions; databases, logs and subprocess output stay temporary."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

import pytest

import config
from seed_demo import seed_demo


ROOT = Path(__file__).resolve().parents[1]

# The pre-callouts endpoint query, kept literally to guard fields, rounding,
# eligibility, ordering and limits when moving it into the shared function.
OLD_FORECAST_SQL = """
        SELECT tl.cam_item_id, tl.total_material_removed, tl.sharpen_count, tl.max_material_life,
               tl.started_at, c.set_no, c.cam_no, c.status_station, c.job_id, j.s_number, j.title,
               ROUND((tl.total_material_removed / tl.max_material_life) * 100, 1) as percent_used,
               ROUND(tl.max_material_life - tl.total_material_removed, 3) as material_remaining
        FROM tool_lifespans tl
        JOIN cam_items c ON tl.cam_item_id = c.id
        JOIN jobs j ON c.job_id = j.id
        WHERE tl.ended_at IS NULL AND tl.max_material_life > 0 AND tl.sharpen_count > 0
        ORDER BY percent_used DESC
        LIMIT ?"""


@pytest.fixture(autouse=True)
def default_wait_threshold(monkeypatch):
    monkeypatch.setattr(config, 'SHARPEN_LONG_WAIT_HOURS', 24)


def needs(client):
    response = client.get('/api/analytics/needs-action')
    assert response.status_code == 200, response.text
    return response.json()


def add_tool(db, job, cam_no, *, station='cabinet', hours=0, percent=None,
             sharpen_count=1, ended_at=None, max_life=1):
    stamp = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    cam = db.execute('''INSERT INTO cam_items
        (job_id, set_no, cam_no, status_station, status_updated_at)
        VALUES (?, 1, ?, ?, ?)''', (job, cam_no, station, stamp)).lastrowid
    if percent is not None:
        db.execute('''INSERT INTO tool_lifespans
            (cam_item_id, total_material_removed, max_material_life, sharpen_count, ended_at)
            VALUES (?, ?, ?, ?, ?)''',
            (cam, percent / 100, max_life, sharpen_count, ended_at))
    return cam


def test_seeded_counts_match_independent_cam_items_and_forecast(client, test_db_path):
    seed_demo(test_db_path)
    data = needs(client)
    with sqlite3.connect(test_db_path) as db:
        db.row_factory = sqlite3.Row
        cams = [dict(row) for row in db.execute('SELECT * FROM cam_items')]
        now = datetime.fromisoformat(db.execute("SELECT datetime('now')").fetchone()[0])

    by_job = defaultdict(list)
    for cam in cams:
        by_job[cam['job_id']].append(cam)
    expected_flags = {}
    for job, tools in by_job.items():
        positions = defaultdict(list)
        for tool in tools:
            positions[tool['cam_no']].append(tool['status_station'])
        all_sharpen = all(tool['status_station'] == 'sharpen' for tool in tools)
        blocked = any(all(station in ('sharpen', 'refill') for station in copies)
                      for copies in positions.values())
        refill_only = any(all(station == 'refill' for station in copies)
                          for copies in positions.values())
        if all_sharpen or blocked:
            expected_flags[job] = (all_sharpen, blocked, refill_only)
    stopped = data['stopped_lines']
    assert stopped['count'] == len(stopped['jobs']) == len(expected_flags) > 0
    assert {job['job_id']: (job['all_in_sharpen'], job['has_blocked_position'],
                            job['blocked_waiting_on_refill'])
            for job in stopped['jobs']} == expected_flags
    hot = client.get('/api/hot-list').json()
    assert [job['job_id'] for job in stopped['jobs']] == [
        job['job_id'] for job in hot if job['all_in_sharpen'] or job['has_blocked_position']]
    assert all(set(job) == {'job_id', 's_number', 'title', 'all_in_sharpen',
                            'has_blocked_position', 'blocked_waiting_on_refill'}
               for job in stopped['jobs'])

    forecast = client.get('/api/analytics/refill-forecast?limit=-1').json()
    expected_eol = [tool for tool in forecast if tool['percent_used'] >= 90]
    assert data['near_end_of_life'] == {
        'count': len(expected_eol), 'threshold_percent': 90, 'tools': expected_eol}
    assert expected_eol
    expected_waits = {cam['id'] for cam in cams
                      if cam['status_station'] == 'sharpen'
                      and now - datetime.fromisoformat(cam['status_updated_at']) > timedelta(hours=24)}
    waits = data['long_sharpen_waits']
    assert waits['threshold_hours'] == 24
    assert waits['count'] == len(waits['tools']) == len(expected_waits) > 0
    assert {tool['cam_item_id'] for tool in waits['tools']} == expected_waits
    assert [tool['hours_in_sharpen'] for tool in waits['tools']] == sorted(
        (tool['hours_in_sharpen'] for tool in waits['tools']), reverse=True)
    for tool in waits['tools']:
        assert set(tool) == {'cam_item_id', 'job_id', 's_number', 'title', 'set_no',
                             'cam_no', 'status_updated_at', 'hours_in_sharpen'}
        assert tool['hours_in_sharpen'] > 24


def test_life_and_sharpen_boundaries_and_config_override(client, test_db_path, monkeypatch):
    with sqlite3.connect(test_db_path) as db:
        job = db.execute("INSERT INTO jobs (s_number, title) VALUES ('100', 'Boundary tools')").lastrowid
        below = add_tool(db, job, 1, percent=89.9)
        at = add_tool(db, job, 2, percent=90.0)
        above = add_tool(db, job, 3, percent=95)
        recent = add_tool(db, job, 4, station='sharpen', hours=23)
        old = add_tool(db, job, 5, station='sharpen', hours=25)
        oldest = add_tool(db, job, 6, station='sharpen', hours=40)
        add_tool(db, job, 7, hours=100)  # Old Cabinet dwell is irrelevant.
        add_tool(db, job, 8, percent=100, ended_at='2026-01-01 00:00:00')
        add_tool(db, job, 9, percent=100, sharpen_count=0)
        add_tool(db, job, 10, percent=100, max_life=0)
    data = needs(client)
    assert data['near_end_of_life']['count'] == 2
    assert [row['cam_item_id'] for row in data['near_end_of_life']['tools']] == [above, at]
    assert below not in {row['cam_item_id'] for row in data['near_end_of_life']['tools']}
    assert data['long_sharpen_waits']['count'] == 2
    assert [row['cam_item_id'] for row in data['long_sharpen_waits']['tools']] == [oldest, old]
    assert recent not in {row['cam_item_id'] for row in data['long_sharpen_waits']['tools']}
    monkeypatch.setattr(config, 'SHARPEN_LONG_WAIT_HOURS', 30)
    changed = needs(client)['long_sharpen_waits']
    assert changed['threshold_hours'] == 30 and changed['count'] == 1
    assert [row['cam_item_id'] for row in changed['tools']] == [oldest]
    monkeypatch.setattr(config, 'SHARPEN_LONG_WAIT_HOURS', 22)
    assert needs(client)['long_sharpen_waits']['count'] == 3


@pytest.mark.parametrize('with_tools', [False, True])
def test_nothing_to_act_on_returns_three_zeros_and_empty_lists(client, test_db_path, with_tools):
    if with_tools:
        with sqlite3.connect(test_db_path) as db:
            job = db.execute("INSERT INTO jobs (s_number) VALUES ('100')").lastrowid
            add_tool(db, job, 1, percent=89.9)
            add_tool(db, job, 2, hours=100)
    assert needs(client) == {
        'stopped_lines': {'count': 0, 'jobs': []},
        'near_end_of_life': {'count': 0, 'threshold_percent': 90, 'tools': []},
        'long_sharpen_waits': {'count': 0, 'threshold_hours': 24, 'tools': []},
    }


def test_counts_and_lists_are_not_capped_by_forecast_default(client, test_db_path):
    with sqlite3.connect(test_db_path) as db:
        job = db.execute("INSERT INTO jobs (s_number) VALUES ('100')").lastrowid
        for cam_no in range(1, 61):
            add_tool(db, job, cam_no, percent=90 + cam_no / 10,
                     station='sharpen', hours=25 + cam_no)
    data = needs(client)
    assert len(client.get('/api/analytics/refill-forecast').json()) == 50
    for key in ('near_end_of_life', 'long_sharpen_waits'):
        assert data[key]['count'] == len(data[key]['tools']) == 60
        assert [row['cam_no'] for row in data[key]['tools']] == list(range(60, 0, -1))
    assert data['stopped_lines']['count'] == 1  # Both flags still count once.


@pytest.mark.parametrize('limit', [None, 1, 15, 50, 0, -1])
def test_forecast_matches_literal_old_query(client, test_db_path, limit):
    seed_demo(test_db_path)
    with sqlite3.connect(test_db_path) as db:
        db.row_factory = sqlite3.Row
        expected = [dict(row) for row in db.execute(OLD_FORECAST_SQL, (50 if limit is None else limit,))]
    suffix = '' if limit is None else f'?limit={limit}'
    response = client.get('/api/analytics/refill-forecast' + suffix)
    assert response.status_code == 200
    assert response.json() == expected


@pytest.mark.parametrize('value', ['abc', '-5', '0', '1.5'])
def test_invalid_wait_environment_fails_loudly_at_import(tmp_path, value):
    result = subprocess.run([sys.executable, '-c', 'import config'], cwd=tmp_path,
                            env={**os.environ, 'PYTHONPATH': str(ROOT),
                                 'PYTHONDONTWRITEBYTECODE': '1',
                                 'SHARPEN_LONG_WAIT_HOURS': value},
                            capture_output=True, text=True)
    assert result.returncode != 0
    assert 'SHARPEN_LONG_WAIT_HOURS must be a positive integer' in result.stderr


@pytest.mark.parametrize('value,expected', [(None, 24), ('12', 12)])
def test_valid_wait_environment_and_default(tmp_path, value, expected):
    env = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}
    env.pop('SHARPEN_LONG_WAIT_HOURS', None)
    if value is not None:
        env['SHARPEN_LONG_WAIT_HOURS'] = value
    result = subprocess.run([sys.executable, '-c', 'import config; print(config.SHARPEN_LONG_WAIT_HOURS)'],
                            cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert int(result.stdout.strip()) == expected


class Elements(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.by_id = {}
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.by_id[attrs['id']] = (tag, attrs)


def test_tap_through_markup_filters_and_job_links():
    analytics = (ROOT / 'static/analytics.html').read_text()
    hot = (ROOT / 'static/hot-list.html').read_text()
    tags = Elements(analytics).by_id
    assert tags['needsStopped'][0] == 'a'
    assert tags['needsStopped'][1]['href'] == '/static/hot-list.html?filter=stopped'
    for card, hash_name in [('needsEol', 'needs-eol'), ('needsSharpen', 'needs-sharpen')]:
        tag, attrs = tags[card]
        assert tag == 'button' and attrs['type'] == 'button'
        assert attrs['data-needs'] == hash_name
        assert attrs['aria-controls'] == 'needsPanel' and attrs['aria-expanded'] == 'false'
    assert analytics.index('id="needsCards"') < analytics.index('id="needsPanel"') < analytics.index('id="kpis"')
    assert "new URLSearchParams(location.search).get('filter') === 'stopped'" in hot
    assert 'if (stoppedOnly) list = list.filter(function (j) { return j.all_in_sharpen || j.has_blocked_position; });' in hot
    assert 'Showing stopped lines only · Show all' in hot
    assert "showAllUrl.searchParams.delete('filter')" in hot
    assert Elements(hot).by_id['showAll'][1]['class'] == 'btn'
    for page in (analytics, hot):
        assert '/static/job-detail.html?id=' in page
    assert 'U.toolId(tool.s_number, tool.set_no, tool.cam_no)' in analytics
    assert 'U.esc(tool.title' in analytics and 'U.stationBadge(' in analytics
    assert 'U.meter(tool.percent_used)' in analytics and 'U.hoursLabel(tool.hours_in_sharpen)' in analytics
    assert "section('needsError', loadNeedsAction)" in analytics


def test_panels_toggle_deep_link_zero_state_and_escape_data(tmp_path):
    """Execute the actual panel/card handlers with a small DOM and real UI helpers."""
    source = (ROOT / 'static/analytics.html').read_text()
    script = re.findall(r'<script>(.*?)</script>', source, re.S)[0]
    script = script.split('        // ========== Chart builders ==========')[0] + '\n})();'
    harness = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const elements = {};
function element(id) {
    return elements[id] ||= {innerHTML: '', hidden: true, dataset: {}, attrs: {}, handlers: {},
        setAttribute(k, v) { this.attrs[k] = v; },
        addEventListener(k, fn) { this.handlers[k] = fn; },
        focus() { this.focused = true; }};
}
const buttons = ['needsEol', 'needsSharpen'].map(element);
buttons[0].dataset.needs = 'needs-eol';
buttons[1].dataset.needs = 'needs-sharpen';
const location = {pathname: '/static/analytics.html', search: '?test=1', hash: '#needs-eol'};
const listeners = {};
let response = {
    stopped_lines: {count: 1},
    near_end_of_life: {count: 1, threshold_percent: 93, tools: [{job_id: 7, s_number: '<script>',
        title: '<img src=x onerror=bad()>', set_no: 1, cam_no: 2, status_station: 'cabinet', percent_used: 96}]},
    long_sharpen_waits: {count: 1, threshold_hours: 30, tools: [{job_id: 8, s_number: '101',
        title: 'Another job', set_no: 2, cam_no: 3, hours_in_sharpen: 31}]}
};
const context = vm.createContext({console, Date, URLSearchParams, location,
    document: {getElementById: element, querySelectorAll: () => buttons},
    window: {addEventListener(k, fn) { listeners[k] = fn; }},
    history: {pushState(state, unused, url) { location.hash = url.includes('#') ? '#' + url.split('#')[1] : ''; }},
    API: {analytics: async () => response}});
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), context);
context.UI = context.window.UI;
vm.runInContext(process.argv[3], context);
(async () => {
    // A hash supplied on initial navigation opens the matching panel.
    assert.equal(element('needsPanel').hidden, false);
    assert.equal(buttons[0].attrs['aria-expanded'], 'true');
    // Run loadNeedsAction by appending its invocation inside the same closure.
    await context.loaded;
    assert.match(element('needsEol').innerHTML, /93% or more/);
    assert.match(element('needsSharpen').innerHTML, /30 hours/);
    assert.match(element('needsTools').innerHTML, /job-detail.html\?id=7/);
    assert.match(element('needsTools').innerHTML, /&lt;img/);
    assert.doesNotMatch(element('needsTools').innerHTML, /<img|<script>/);
    assert.match(element('needsTools').innerHTML, /Life used/);
    buttons[0].handlers.click();
    assert.equal(location.hash, '');
    assert.equal(element('needsPanel').hidden, true);
    buttons[1].handlers.click();
    assert.equal(location.hash, '#needs-sharpen');
    assert.match(element('needsTools').innerHTML, /Time in Sharpen/);
    assert.match(element('needsTools').innerHTML, /job-detail.html\?id=8/);
    element('closeNeeds').handlers.click();
    assert.equal(location.hash, '');
    assert.equal(buttons[1].focused, true);
    location.hash = '#needs-eol';
    listeners.hashchange();
    assert.equal(element('needsPanel').hidden, false);
    location.hash = '';
    listeners.popstate();
    assert.equal(element('needsPanel').hidden, true);
    response = {stopped_lines: {count: 0}, near_end_of_life: {count: 0, threshold_percent: 90, tools: []},
        long_sharpen_waits: {count: 0, threshold_hours: 24, tools: []}};
    // Evaluate a fresh page with the zero response.
    vm.runInContext(process.argv[3], context);
    await context.loaded;
    ['needsStopped', 'needsEol', 'needsSharpen'].forEach(id => {
        assert.match(element(id).innerHTML, /stat-value">0</);
        assert.match(element(id).innerHTML, /None right now/);
        assert.match(element(id).className, /is-clear/);
        assert.doesNotMatch(element(id).className, /is-danger|is-warning/);
    });
    buttons[0].handlers.click();
    assert.match(element('needsTools').innerHTML, /None right now/);
    console.log('Panel links, toggles, history, thresholds, escaping and zero states passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
    # Expose only the completion promise, leaving production functions private.
    script = script.rsplit('})();', 1)[0] + 'globalThis.loaded = loadNeedsAction();\n})();'
    path = tmp_path / 'panels.cjs'
    path.write_text(harness)
    result = subprocess.run(['node', str(path), str(ROOT / 'static/js/ui.js'), script],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
