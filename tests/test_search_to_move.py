"""Search formats, suggestions, and the links into Entry's move workflow."""
import json
from pathlib import Path
import re
import sqlite3
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def search_job(client, test_db_path):
    """Seed only the client's temporary database."""
    with sqlite3.connect(test_db_path) as db:
        job_id = db.execute(
            "INSERT INTO jobs (s_number, title, priority_modifier) VALUES ('1793', ?, 15)",
            ('Door reinforcement bracket',),
        ).lastrowid
        db.executemany(
            "INSERT INTO jobs (s_number, title) VALUES (?, ?)",
            [('1842', 'Seat rail mounting plate'), ('2301', 'Latch striker plate')],
        )
        for set_no in (1, 2):
            for cam_no in (1, 2):
                db.execute(
                    "INSERT INTO cam_items (job_id, set_no, cam_no, status_station) VALUES (?, ?, ?, 'cabinet')",
                    (job_id, set_no, cam_no),
                )
    return job_id


def search(client, query):
    response = client.get('/api/search', params={'q': query})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['query'] == query
    return data


@pytest.mark.parametrize('query', [
    '1793-1-2', 'S1793 SET1 CAM2', 'S1793-C2-SET1', '1793 1 2',
])
def test_entry_formats_return_exact_tool_and_job_once(client, search_job, query):
    data = search(client, query)
    assert [job['id'] for job in data['jobs']] == [search_job]
    assert data['jobs'][0]['priority_modifier'] == 15
    assert [(cam['job_id'], cam['s_number'], cam['set_no'], cam['cam_no'])
            for cam in data['cam_items']] == [(search_job, '1793', 1, 2)]
    assert data['suggestions'] == []


@pytest.mark.parametrize('query', ['1793', 'S1793'])
def test_whole_job_returns_job_once_and_all_tools(client, search_job, query):
    data = search(client, query)
    assert [job['id'] for job in data['jobs']] == [search_job]
    assert [(cam['set_no'], cam['cam_no']) for cam in data['cam_items']] == [
        (1, 1), (1, 2), (2, 1), (2, 2),
    ]
    assert all(cam['s_number'] == '1793' for cam in data['cam_items'])
    assert data['suggestions'] == []


def test_resolved_job_keeps_other_title_matches(client, search_job, test_db_path):
    with sqlite3.connect(test_db_path) as db:
        other_id = db.execute(
            "INSERT INTO jobs (s_number, title) VALUES ('6000', 'S1793 SET1 CAM2 fixture')"
        ).lastrowid
    data = search(client, 'S1793 SET1 CAM2')
    assert [job['id'] for job in data['jobs']] == [search_job, other_id]


def test_resolved_job_without_tools_is_still_a_result(client, test_db_path):
    with sqlite3.connect(test_db_path) as db:
        job_id = db.execute("INSERT INTO jobs (s_number) VALUES ('4800')").lastrowid
    data = search(client, 'S4800 SET1 CAM2')
    assert [job['id'] for job in data['jobs']] == [job_id]
    assert data['cam_items'] == data['suggestions'] == []


@pytest.mark.parametrize('query', ['S1794', 's193', 'S1973'],
                         ids=['digit-changed', 'digit-dropped', 'transposition'])
def test_near_miss_s_number_suggests_closest_job_first(client, search_job, query):
    data = search(client, query)
    assert data['jobs'] == data['cam_items'] == []
    assert data['suggestions'][0] == {
        'id': search_job, 's_number': '1793', 'title': 'Door reinforcement bracket',
    }


@pytest.mark.parametrize('query', ['brakket', 'BRAKKET', 'doot', 'door brack'])
def test_title_typo_or_word_prefix_suggests_job(client, search_job, query):
    data = search(client, query)
    assert data['jobs'] == data['cam_items'] == []
    assert data['suggestions'][0]['id'] == search_job


@pytest.mark.parametrize('query', ['zzzz', '99999999', 'dxxr'])
def test_unrelated_query_has_no_suggestions(client, search_job, query):
    data = search(client, query)
    assert data['jobs'] == data['cam_items'] == data['suggestions'] == []


@pytest.mark.parametrize('query', ['bracket', '1793', '1793-1-2'])
def test_existing_results_suppress_suggestions(client, search_job, query):
    data = search(client, query)
    assert data['jobs'] or data['cam_items']
    assert data['suggestions'] == []


def test_suggestions_are_capped_and_ranked_by_distance(client, test_db_path):
    with sqlite3.connect(test_db_path) as db:
        db.executemany("INSERT INTO jobs (s_number) VALUES (?)",
                       [(str(number),) for number in range(1000, 1010)])
    data = search(client, 'S1099')
    assert data['jobs'] == data['cam_items'] == []
    assert len(data['suggestions']) == 5
    assert data['suggestions'][0]['s_number'] == '1009'
    assert len({job['id'] for job in data['suggestions']}) == 5


def test_three_digit_shared_prefix_allows_longer_number(client, test_db_path):
    with sqlite3.connect(test_db_path) as db:
        db.execute("INSERT INTO jobs (s_number) VALUES ('17900000')")
    data = search(client, 'S179999')
    assert [job['s_number'] for job in data['suggestions']] == ['17900000']


@pytest.mark.parametrize('query', ['', '  ', 'S', '--1--', 'x' * 500])
def test_malformed_queries_return_search_response(client, search_job, query):
    data = search(client, query)
    assert set(data) == {'query', 'jobs', 'cam_items', 'suggestions'}


# Run the actual inline script with a minimal DOM to inspect rendered actions
# and exercise clicks without adding a browser or JavaScript dependency.
RENDER_SEARCH = r"""
const fs = require('fs');
const vm = require('vm');
const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
const queries = [];
const listeners = {};
const esc = value => String(value).replace(/[&<>"']/g, c =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const input = {value:'', addEventListener(){}, focus(){}};
const results = {innerHTML:'', querySelectorAll(selector) {
    return [{dataset:{search:payload.data.suggestions[0]?.s_number},
        addEventListener(type, fn) { listeners[selector] = fn; }}];
}};
const context = {
    UI: {esc, debounce: fn => fn, icon: () => '',
        emptyState: (icon, title, text) => '<strong>'+esc(title)+'</strong><span>'+esc(text)+'</span>',
        toolId: (s, set, cam) => '<span class="tool-id">'+esc([s,set,cam].filter(x => x != null).join('-'))+'</span>',
        priorityBadge: esc, stationBadge: esc, formatDate: esc,
        formatDateTime: esc, timeAgo: esc},
    document: {getElementById(id) {
        return id === 'searchInput' ? input : id === 'results' ? results : {addEventListener(){}};
    }},
    location: {search:'?q=initial', pathname:'/static/search.html'},
    history: {replaceState(){}}, URLSearchParams,
    API: {async search(q) { queries.push(q); return payload.data; }},
    Auth: {onReady(fn) { fn(); }}
};
(async function () {
    vm.runInNewContext(payload.script, context);
    await new Promise(setImmediate);
    const html = results.innerHTML;
    let stopped = false;
    if (payload.click) {
        listeners[payload.click]({stopPropagation(){stopped = true;}});
        await new Promise(setImmediate);
    }
    process.stdout.write(JSON.stringify({html, queries, stopped}));
})();
"""


def render_search(data, click=None):
    page = (ROOT / 'static/search.html').read_text()
    script, = re.findall(r'<script>(.*?)</script>', page, re.S)
    result = subprocess.run(
        ['node', '-e', RENDER_SEARCH],
        input=json.dumps({'script': script, 'data': data, 'click': click}),
        text=True, capture_output=True, check=True,
    )
    return json.loads(result.stdout)


def test_result_actions_link_each_tool_and_job_to_entry(client, search_job):
    data = search(client, '1793')
    # Include another job's tool so a reused job number cannot pass this check.
    data['cam_items'].append({**data['cam_items'][0], 's_number': '1842', 'set_no': 3,
                              'cam_no': 7, 'job_id': 99})
    rendered = render_search(data, click='td a')
    html = rendered['html']
    for cam in data['cam_items']:
        assert f'href="/static/index.html?q={cam["s_number"]}-{cam["set_no"]}-{cam["cam_no"]}">Move</a>' in html
    assert 'href="/static/index.html?q=1793">Move tools</a>' in html
    assert f'href="/static/job-detail.html?id={search_job}">Open job</a>' in html
    assert f'data-href="/static/job-detail.html?id={search_job}"' in html
    assert 'Priority Level' in html
    assert 'btn-sm' not in html
    assert rendered['stopped'] is True
    page = (ROOT / 'static/search.html').read_text()
    assert "c.s_number + '-' + c.set_no + '-' + c.cam_no" in page
    assert 'encodeURIComponent(entry)' in page
    assert 'encodeURIComponent(j.s_number)' in page
    assert 'encodeURIComponent(j.id)' in page
    assert 'btn-sm' not in page
    css = (ROOT / 'static/css/styles.css').read_text()
    assert re.search(r'\.btn\s*\{[^}]*min-height: 48px', css, re.S)
    assert re.search(r'\.btn-lg\s*\{[^}]*min-height: var\(--tap\)', css, re.S)
    assert '--tap: 56px' in css


def test_suggestion_button_searches_s_number_and_escapes_title():
    rendered = render_search({
        'query': '<script>bad</script>', 'jobs': [], 'cam_items': [],
        'suggestions': [{'id': 1, 's_number': '1793', 'title': '<img src=x onerror=bad>'}],
    }, click='[data-search]')
    html = rendered['html']
    assert html.index('No matches for') < html.index('Did you mean')
    assert 'class="btn btn-lg" data-search="1793"' in html
    assert 'class="tool-id"' in html
    assert '&lt;img src=x onerror=bad&gt;' in html
    assert '<img ' not in html and '<script>' not in html
    assert rendered['queries'] == ['initial', '1793']
    assert rendered['stopped'] is True


def test_entry_deep_link_uses_typed_lookup_and_exact_tool_opens_move():
    entry = (ROOT / 'static/js/entry.js').read_text()
    assert re.search(r"form\.addEventListener\('submit'.*?lookup\(entryInput\.value\.trim\(\)\)", entry, re.S)
    assert re.search(r"var q = new URLSearchParams\(location\.search\)\.get\('q'\);\s*if \(q\) \{[^}]*lookup\(q\)", entry)
    assert re.search(r"var result = await API\.resolveEntry\(entry\);\s*if \(result\.status === 'exact'\) \{\s*await showMove\(result\.cam_item, result\.job\)", entry)
    assert re.search(r"else if \(result\.status === 'multiple'\) \{\s*showPicker\(result\.candidates, result\.job\)", entry)
