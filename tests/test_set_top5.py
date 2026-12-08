"""Atomic Top 5 modifier saves and emergency exclusion."""
import sqlite3

import pytest

from app.cache import cache
from app.routers import priority


@pytest.fixture
def shop(client, test_db_path):
    cache.invalidate()
    with sqlite3.connect(test_db_path) as db:
        ids = []
        for index, modifier in enumerate([90, 80, 70, 60, 50, 10, 0]):
            job_id = db.execute("""INSERT INTO jobs (s_number, title, priority_level, priority_modifier)
                VALUES (?, ?, 'high', ?)""", (str(9000 + index), f'Job {index}', modifier)).lastrowid
            ids.append(job_id)
            db.executemany("INSERT INTO cam_items (job_id, set_no, cam_no, status_station) VALUES (?, ?, 1, ?)",
                           [(job_id, 1, 'sharpen'), (job_id, 2, 'cabinet')])
        for number, stations in [('9900', ['sharpen', 'sharpen']), ('9901', ['sharpen', 'refill'])]:
            job_id = db.execute("""INSERT INTO jobs (s_number, priority_level, priority_modifier)
                VALUES (?, 'top', 100)""", (number,)).lastrowid
            ids.append(job_id)
            db.executemany("INSERT INTO cam_items (job_id, set_no, cam_no, status_station) VALUES (?, ?, 1, ?)",
                           [(job_id, n, station) for n, station in enumerate(stations, 1)])
    yield ids
    cache.invalidate()


def snapshot(path):
    with sqlite3.connect(path) as db:
        return (db.execute('SELECT id, priority_modifier FROM jobs ORDER BY id').fetchall(),
                db.execute('SELECT * FROM priority_changes ORDER BY id').fetchall())


def current_rows(client, headers):
    return [{key: job[key] for key in ('job_id', 'priority_modifier')}
            for job in client.get('/api/top5', headers=headers).json()['top5']]


def test_get_top5_excludes_emergencies_and_returns_all_candidates(client, auth_headers, shop):
    response = client.get('/api/top5', headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {'top5', 'candidates'}
    assert [job['job_id'] for job in data['top5']] == shop[:5]
    assert [job['priority_score'] for job in data['top5']] == [93, 83, 73, 63, 53]
    assert [job['job_id'] for job in data['candidates']] == shop[:7]
    assert all(set(job) == {'job_id', 's_number', 'title', 'priority_level', 'priority_modifier', 'priority_score'}
               for job in data['candidates'])
    assert all(not (job['all_in_sharpen'] or job['has_blocked_position']) for job in data['top5'])


def test_hot_list_still_ranks_both_emergencies_first(client, auth_headers, shop):
    hot = client.get('/api/hot-list').json()
    assert {job['job_id'] for job in hot[:2]} == set(shop[7:])
    assert hot[0]['all_in_sharpen'] and hot[1]['has_blocked_position']
    assert all(job['priority_score'] > 1000 for job in hot[:2])


def test_batch_swap_resets_removed_and_audits_only_changes(client, auth_headers, shop, test_db_path):
    client.get('/api/hot-list')  # Populate the cache before the batch save.
    rows = current_rows(client, auth_headers)
    old_id = rows[4]['job_id']
    rows[4]['job_id'] = shop[5]
    response = client.put('/api/top5', headers=auth_headers,
                          json={'rows': rows, 'removed': [old_id], 'reason': '  Assembly schedule  '})
    assert response.status_code == 200
    result = response.json()
    expected = [{'job_id': shop[5], 's_number': '9005', 'old': 10, 'new': 50},
                {'job_id': old_id, 's_number': '9004', 'old': 50, 'new': 0}]
    assert result['changes'] == expected
    assert result['top5'] == client.get('/api/top5', headers=auth_headers).json()['top5']
    assert [job['job_id'] for job in result['top5']] == shop[:4] + [shop[5]]
    assert result['displaced_by'] == []
    with sqlite3.connect(test_db_path) as db:
        history = db.execute('SELECT job_id, old_priority, new_priority, reason, source, kind FROM priority_changes ORDER BY id').fetchall()
    assert history == [(change['job_id'], str(change['old']), str(change['new']), 'Assembly schedule', 'top5', 'modifier')
                       for change in expected]
    audit = client.get('/api/priority-changes', headers=auth_headers).json()
    assert audit['total'] == 2 and all(item['source'] == 'top5' for item in audit['items'])
    # The cached hot list also reflects the committed changes.
    assert next(job for job in client.get('/api/hot-list').json() if job['job_id'] == shop[5])['priority_score'] == 53


def test_batch_edit_same_job_writes_one_history_row(client, auth_headers, shop, test_db_path):
    rows = current_rows(client, auth_headers)
    rows[0]['priority_modifier'] = 100
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'Expedite'})
    assert response.status_code == 200
    assert response.json()['changes'] == [{'job_id': shop[0], 's_number': '9000', 'old': 90, 'new': 100}]
    assert len(snapshot(test_db_path)[1]) == 1


def test_batch_no_changes_needs_no_reason_or_history(client, auth_headers, shop, test_db_path):
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': current_rows(client, auth_headers)})
    assert response.status_code == 200
    assert response.json() == {'success': True, 'changes': [],
                               'top5': client.get('/api/top5', headers=auth_headers).json()['top5'], 'displaced_by': []}
    assert snapshot(test_db_path) == before


@pytest.mark.parametrize('reason', [None, '', '   '])
def test_batch_change_requires_reason_without_writes(client, auth_headers, shop, test_db_path, reason):
    rows = current_rows(client, auth_headers)
    rows[0]['priority_modifier'] = 99
    body = {'rows': rows}
    if reason is not None:
        body['reason'] = reason
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers, json=body)
    assert response.status_code == 400
    assert response.json() == {'detail': 'Reason is required when changing the priority modifier'}
    assert snapshot(test_db_path) == before


@pytest.mark.parametrize('value', [-1, 101, 5.5, 5.0, '5', True, None])
def test_batch_rejects_invalid_modifier_without_writes(client, auth_headers, shop, test_db_path, value):
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers,
                          json={'rows': [{'job_id': shop[0], 'priority_modifier': value}], 'reason': 'x'})
    assert response.status_code == 422
    assert snapshot(test_db_path) == before


@pytest.mark.parametrize('count', [0, 6])
def test_batch_rejects_row_count_without_writes(client, auth_headers, shop, test_db_path, count):
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers,
                          json={'rows': [{'job_id': job_id, 'priority_modifier': 0} for job_id in shop[:count]], 'reason': 'x'})
    assert response.status_code == 422
    assert snapshot(test_db_path) == before


@pytest.mark.parametrize('case,status,detail', [
    ('unknown_row', 404, 'not found'), ('unknown_removed', 404, 'not found'),
    ('duplicate', 400, 'Duplicate job'), ('overlap', 400, 'Duplicate job'),
    ('all_sharpen', 400, 'stopped line'), ('blocked_position', 400, 'stopped line'),
])
def test_batch_rejects_invalid_jobs_before_writing(client, auth_headers, shop, test_db_path, case, status, detail):
    rows = current_rows(client, auth_headers)
    rows[0]['priority_modifier'] = 99  # A valid change must not be written before validation finishes.
    removed = []
    if case == 'unknown_row': rows[-1]['job_id'] = 99999
    elif case == 'unknown_removed': removed = [99999]
    elif case == 'duplicate': rows[-1]['job_id'] = rows[0]['job_id']
    elif case == 'overlap': removed = [rows[0]['job_id']]
    elif case == 'all_sharpen': rows[-1]['job_id'] = shop[7]
    elif case == 'blocked_position': rows[-1]['job_id'] = shop[8]
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'removed': removed, 'reason': 'x'})
    assert response.status_code == status
    assert detail in response.json()['detail']
    assert snapshot(test_db_path) == before


def test_top5_get_and_batch_require_admin_without_writes(client, user_auth_headers, shop, test_db_path):
    before = snapshot(test_db_path)
    assert client.get('/api/top5', headers=user_auth_headers).status_code == 403
    response = client.put('/api/top5', headers=user_auth_headers,
                          json={'rows': [{'job_id': shop[0], 'priority_modifier': 100}], 'reason': 'x'})
    assert response.status_code == 403
    assert snapshot(test_db_path) == before


def test_batch_rolls_back_first_write_when_second_fails(client, auth_headers, shop, test_db_path, monkeypatch):
    before = snapshot(test_db_path)
    calls = 0
    record = priority.record_priority_change

    async def fail_second(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError('Injected second write failure')
        await record(*args, **kwargs)

    monkeypatch.setattr(priority, 'record_priority_change', fail_second)
    rows = current_rows(client, auth_headers)
    rows[0]['priority_modifier'] = rows[1]['priority_modifier'] = 100
    with pytest.raises(RuntimeError, match='Injected second write failure'):
        client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'x'})
    assert calls == 2
    assert snapshot(test_db_path) == before


def test_batch_reports_jobs_that_displace_picks(client, auth_headers, shop):
    rows = current_rows(client, auth_headers)
    rows[-1] = {'job_id': shop[5], 'priority_modifier': 0}
    response = client.put('/api/top5', headers=auth_headers,
                          json={'rows': rows, 'removed': [shop[4]], 'reason': 'Lower adjustment'})
    assert response.status_code == 200
    result = response.json()
    assert result['displaced_by'] == [{'job_id': shop[4], 's_number': '9004'}]
    assert result['top5'] == client.get('/api/top5', headers=auth_headers).json()['top5']
