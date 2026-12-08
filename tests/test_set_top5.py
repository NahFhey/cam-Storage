"""Stored Top 5 order, idempotent seeding, and atomic audited modifier saves."""
import json
import sqlite3
from datetime import datetime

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
                db.execute('SELECT * FROM priority_changes ORDER BY id').fetchall(),
                db.execute("SELECT * FROM config WHERE key = 'top5_list'").fetchall())


def current_rows(client, headers):
    return [{key: job[key] for key in ('job_id', 'priority_modifier')}
            for job in client.get('/api/top5', headers=headers).json()['top5']]


def test_first_get_seeds_non_emergency_ranking_once(client, auth_headers, shop, test_db_path):
    assert snapshot(test_db_path)[2] == []
    response = client.get('/api/top5', headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {'top5', 'candidates', 'set_by', 'set_at'}
    assert [job['job_id'] for job in data['top5']] == shop[:5]
    assert [job['priority_score'] for job in data['top5']] == [93, 83, 73, 63, 53]
    assert [job['slot'] for job in data['top5']] == [1, 2, 3, 4, 5]
    assert data['set_by'] is None and data['set_at'] is None
    saved = snapshot(test_db_path)
    assert json.loads(saved[2][0][1]) == {'job_ids': shop[:5], 'set_by': None, 'set_at': None}
    assert client.get('/api/top5', headers=auth_headers).json() == data
    assert snapshot(test_db_path) == saved  # Includes the byte-identical stored value and updated_at.
    assert [job['job_id'] for job in data['candidates']] == shop[7:] + shop[:7]
    assert all(set(job) == {'job_id', 's_number', 'title', 'priority_level', 'priority_modifier',
                            'priority_score', 'is_emergency'} for job in data['candidates'])
    assert {job['job_id'] for job in data['candidates'] if job['is_emergency']} == set(shop[7:])


def test_existing_empty_list_is_not_reseeded(client, auth_headers, shop, test_db_path):
    value = '{"job_ids": [], "set_by": "Previous admin", "set_at": "2026-01-01T12:00:00+00:00"}'
    with sqlite3.connect(test_db_path) as db:
        db.execute("INSERT INTO config (key, value) VALUES ('top5_list', ?)", (value,))
    before = snapshot(test_db_path)
    data = client.get('/api/top5', headers=auth_headers).json()
    assert data['top5'] == [] and data['set_by'] == 'Previous admin'
    assert snapshot(test_db_path) == before


def test_put_seeds_missing_list_and_derives_swapped_out_jobs(client, auth_headers, shop, test_db_path):
    assert snapshot(test_db_path)[2] == []
    response = client.put('/api/top5', headers=auth_headers,
                          json={'rows': [{'job_id': shop[6], 'priority_modifier': 0}], 'reason': 'New list'})
    assert response.status_code == 200
    assert {change['job_id'] for change in response.json()['changes']} == set(shop[:5])
    assert all(change['new'] == 0 for change in response.json()['changes'])
    assert [job['job_id'] for job in response.json()['top5']] == [shop[6]]
    assert json.loads(snapshot(test_db_path)[2][0][1])['job_ids'] == [shop[6]]


def test_get_keeps_stored_order_despite_higher_scores(client, auth_headers, shop):
    rows = current_rows(client, auth_headers)
    rows[0] = {'job_id': shop[6], 'priority_modifier': 0}
    result = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'Daily list'}).json()
    expected = [shop[6]] + shop[1:5]
    assert [job['job_id'] for job in result['top5']] == expected
    assert [job['slot'] for job in result['top5']] == [1, 2, 3, 4, 5]
    assert result['top5'][0]['priority_score'] < result['top5'][1]['priority_score']
    data = client.get('/api/top5', headers=auth_headers).json()
    assert data['top5'] == result['top5']
    assert [job['job_id'] for job in data['candidates'][:2]] == shop[7:]
    assert set(result) == {'success', 'changes', 'top5', 'set_by', 'set_at'}


@pytest.mark.parametrize('emergency_index', [7, 8])
def test_emergency_can_be_stored_and_stays_in_its_slot(client, auth_headers, shop, emergency_index):
    rows = current_rows(client, auth_headers)
    rows[3]['job_id'] = shop[emergency_index]
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'Stopped line'})
    assert response.status_code == 200
    item = response.json()['top5'][3]
    assert item['job_id'] == shop[emergency_index] and item['slot'] == 4
    assert item['all_in_sharpen'] if emergency_index == 7 else item['has_blocked_position']
    assert item['priority_score'] > 1000
    assert item['score_breakdown']['boosts']
    assert client.get('/api/top5', headers=auth_headers).json()['top5'][3] == item


def test_stored_job_becoming_emergency_does_not_move(client, auth_headers, shop, test_db_path):
    current_rows(client, auth_headers)
    with sqlite3.connect(test_db_path) as db:
        db.execute("UPDATE cam_items SET status_station = 'sharpen' WHERE job_id = ?", (shop[4],))
    data = client.get('/api/top5', headers=auth_headers).json()
    assert [job['job_id'] for job in data['top5']] == shop[:5]
    assert data['top5'][4]['all_in_sharpen'] and data['top5'][4]['priority_score'] > 1000


def test_hot_list_modifier_emergencies_and_independence_from_stored_order(client, auth_headers, shop):
    rows = current_rows(client, auth_headers)
    hot = client.get('/api/hot-list').json()
    assert [job['job_id'] for job in hot[:2]] == shop[7:]
    assert hot[0]['all_in_sharpen'] and hot[1]['has_blocked_position']
    assert all(job['priority_score'] > 1000 for job in hot[:2])
    assert next(job['priority_score'] for job in hot if job['job_id'] == shop[0]) == 93
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows[::-1]})
    assert response.status_code == 200 and response.json()['changes'] == []
    assert [job['job_id'] for job in response.json()['top5']] == shop[:5][::-1]
    assert client.get('/api/hot-list').json() == hot


def test_batch_swap_resets_dropped_job_and_audits_only_changes(client, auth_headers, shop, test_db_path):
    client.get('/api/hot-list')  # Populate the cache before the batch save.
    rows = current_rows(client, auth_headers)
    old_id = rows[4]['job_id']
    rows[4]['job_id'] = shop[5]
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': '  Assembly schedule  '})
    assert response.status_code == 200
    result = response.json()
    expected = [{'job_id': shop[5], 's_number': '9005', 'old': 10, 'new': 50},
                {'job_id': old_id, 's_number': '9004', 'old': 50, 'new': 0}]
    assert result['changes'] == expected
    assert result['top5'] == client.get('/api/top5', headers=auth_headers).json()['top5']
    assert [job['job_id'] for job in result['top5']] == shop[:4] + [shop[5]]
    with sqlite3.connect(test_db_path) as db:
        history = db.execute('SELECT job_id, old_priority, new_priority, reason, source, kind FROM priority_changes ORDER BY id').fetchall()
    assert history == [(change['job_id'], str(change['old']), str(change['new']), 'Assembly schedule', 'top5', 'modifier')
                       for change in expected]
    audit = client.get('/api/priority-changes', headers=auth_headers).json()
    assert audit['total'] == 2 and all(item['source'] == 'top5' for item in audit['items'])
    assert next(job for job in client.get('/api/hot-list').json() if job['job_id'] == shop[5])['priority_score'] == 53


def test_batch_edit_same_job_writes_one_history_row(client, auth_headers, shop, test_db_path):
    rows = current_rows(client, auth_headers)
    rows[0]['priority_modifier'] = 100
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'Expedite'})
    assert response.status_code == 200
    assert response.json()['changes'] == [{'job_id': shop[0], 's_number': '9000', 'old': 90, 'new': 100}]
    assert len(snapshot(test_db_path)[1]) == 1


def test_order_only_updates_metadata_without_history(client, auth_headers, shop, test_db_path):
    rows = current_rows(client, auth_headers)[::-1]
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows})
    assert response.status_code == 200
    data = response.json()
    assert data['changes'] == [] and data['set_by'] == 'Administrator'
    assert datetime.fromisoformat(data['set_at'])
    assert [job['job_id'] for job in data['top5']] == shop[:5][::-1]
    assert snapshot(test_db_path)[:2] == before[:2]
    stored = json.loads(snapshot(test_db_path)[2][0][1])
    assert stored == {'job_ids': shop[:5][::-1], 'set_by': data['set_by'], 'set_at': data['set_at']}


def test_membership_only_change_needs_no_reason_or_history(client, auth_headers, shop, test_db_path):
    rows = current_rows(client, auth_headers)
    with sqlite3.connect(test_db_path) as db:
        db.execute('UPDATE jobs SET priority_modifier = 0 WHERE id IN (?, ?)', (shop[4], shop[5]))
    rows[4] = {'job_id': shop[5], 'priority_modifier': 0}
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows})
    assert response.status_code == 200
    assert response.json()['changes'] == [] and response.json()['set_by'] == 'Administrator'
    assert snapshot(test_db_path)[:2] == before[:2]
    assert response.json()['top5'][-1]['job_id'] == shop[5]


def test_set_by_falls_back_to_username(client, auth_headers, shop, test_db_path):
    rows = current_rows(client, auth_headers)[::-1]
    with sqlite3.connect(test_db_path) as db:
        db.execute("UPDATE sessions SET display_name = '' WHERE username = 'admin'")
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows})
    assert response.status_code == 200 and response.json()['set_by'] == 'admin'


@pytest.mark.parametrize('already_set', [False, True])
def test_batch_no_changes_writes_nothing_and_preserves_metadata(client, auth_headers, shop, test_db_path, monkeypatch, already_set):
    rows = current_rows(client, auth_headers)
    if already_set:
        rows.reverse()
        assert client.put('/api/top5', headers=auth_headers, json={'rows': rows}).status_code == 200
    before = snapshot(test_db_path)
    data = client.get('/api/top5', headers=auth_headers).json()

    async def unexpected_write(*args, **kwargs):
        pytest.fail('No-op save attempted a write')

    monkeypatch.setattr(priority, '_write_top5', unexpected_write)
    monkeypatch.setattr(priority, 'record_priority_change', unexpected_write)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows})
    assert response.status_code == 200
    assert response.json() == {'success': True, 'changes': [], 'top5': data['top5'],
                               'set_by': data['set_by'], 'set_at': data['set_at']}
    assert snapshot(test_db_path) == before


def test_clearing_row_then_entire_list_resets_modifiers(client, auth_headers, shop, test_db_path):
    rows = current_rows(client, auth_headers)
    rows.pop(2)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'Clear row'})
    assert response.status_code == 200
    assert response.json()['changes'] == [{'job_id': shop[2], 's_number': '9002', 'old': 70, 'new': 0}]
    data = client.get('/api/top5', headers=auth_headers).json()
    assert [job['job_id'] for job in data['top5']] == shop[:2] + shop[3:5]
    assert [job['slot'] for job in data['top5']] == [1, 2, 3, 4]
    assert len(snapshot(test_db_path)[1]) == 1
    response = client.put('/api/top5', headers=auth_headers, json={'rows': [], 'reason': 'Clear list'})
    assert response.status_code == 200 and response.json()['top5'] == []
    assert len(response.json()['changes']) == 4 and all(change['new'] == 0 for change in response.json()['changes'])
    assert len(snapshot(test_db_path)[1]) == 5
    assert client.get('/api/top5', headers=auth_headers).json()['top5'] == []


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


def test_clearing_requires_reason_for_dropped_modifiers(client, auth_headers, shop, test_db_path):
    current_rows(client, auth_headers)
    before = snapshot(test_db_path)
    assert client.put('/api/top5', headers=auth_headers, json={'rows': []}).status_code == 400
    assert snapshot(test_db_path) == before


def test_empty_list_noop_needs_no_reason(client, auth_headers, shop, test_db_path):
    assert client.put('/api/top5', headers=auth_headers, json={'rows': [], 'reason': 'Clear'}).status_code == 200
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': []})
    assert response.status_code == 200
    assert response.json()['changes'] == [] and response.json()['top5'] == []
    assert snapshot(test_db_path) == before


def test_reason_length_limit_without_writes(client, auth_headers, shop, test_db_path):
    rows = current_rows(client, auth_headers)
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'x' * 501})
    assert response.status_code == 422 and snapshot(test_db_path) == before


@pytest.mark.parametrize('value', [-1, 101, 5.5, 5.0, '5', True, None])
def test_batch_rejects_invalid_modifier_without_writes(client, auth_headers, shop, test_db_path, value):
    current_rows(client, auth_headers)
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers,
                          json={'rows': [{'job_id': shop[0], 'priority_modifier': value}], 'reason': 'x'})
    assert response.status_code == 422
    assert snapshot(test_db_path) == before


def test_batch_rejects_six_rows_without_writes(client, auth_headers, shop, test_db_path):
    current_rows(client, auth_headers)
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers,
                          json={'rows': [{'job_id': job_id, 'priority_modifier': 0} for job_id in shop[:6]], 'reason': 'x'})
    assert response.status_code == 422
    assert snapshot(test_db_path) == before


@pytest.mark.parametrize('case,status,detail', [('unknown', 404, 'Job 99999 not found'),
                                              ('duplicate', 400, 'Duplicate job in Top 5')])
@pytest.mark.parametrize('seeded', [False, True])
def test_batch_rejects_invalid_jobs_before_writing(client, auth_headers, shop, test_db_path, case, status, detail, seeded):
    rows = [{'job_id': job_id, 'priority_modifier': 99} for job_id in shop[:5]]
    if seeded:
        current_rows(client, auth_headers)
    rows[-1]['job_id'] = 99999 if case == 'unknown' else rows[0]['job_id']
    before = snapshot(test_db_path)
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'x'})
    assert response.status_code == status and response.json() == {'detail': detail}
    assert snapshot(test_db_path) == before


def test_top5_get_and_batch_require_admin_without_writes(client, user_auth_headers, shop, test_db_path):
    before = snapshot(test_db_path)
    assert client.get('/api/top5', headers=user_auth_headers).status_code == 403
    response = client.put('/api/top5', headers=user_auth_headers,
                          json={'rows': [{'job_id': shop[0], 'priority_modifier': 100}], 'reason': 'x'})
    assert response.status_code == 403
    assert snapshot(test_db_path) == before


@pytest.mark.parametrize('seeded', [False, True])
def test_batch_rolls_back_first_write_when_second_fails(client, auth_headers, shop, test_db_path, monkeypatch, seeded):
    rows = [{'job_id': job_id, 'priority_modifier': 100} for job_id in shop[:5]]
    if seeded:
        current_rows(client, auth_headers)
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
    with pytest.raises(RuntimeError, match='Injected second write failure'):
        client.put('/api/top5', headers=auth_headers, json={'rows': rows, 'reason': 'x'})
    assert calls == 2 and snapshot(test_db_path) == before


def test_deleted_job_is_skipped_without_rewriting_and_next_save_compacts(client, auth_headers, shop, test_db_path):
    current_rows(client, auth_headers)
    with sqlite3.connect(test_db_path) as db:
        db.execute('PRAGMA foreign_keys = ON')
        db.execute('DELETE FROM jobs WHERE id = ?', (shop[2],))
    before = snapshot(test_db_path)
    response = client.get('/api/top5', headers=auth_headers)
    assert response.status_code == 200
    jobs = response.json()['top5']
    assert [job['job_id'] for job in jobs] == shop[:2] + shop[3:5]
    assert [job['slot'] for job in jobs] == [1, 2, 3, 4]
    assert snapshot(test_db_path) == before
    rows = [{key: job[key] for key in ('job_id', 'priority_modifier')} for job in jobs]
    response = client.put('/api/top5', headers=auth_headers, json={'rows': rows})
    assert response.status_code == 200 and response.json()['changes'] == []
    assert json.loads(snapshot(test_db_path)[2][0][1])['job_ids'] == shop[:2] + shop[3:5]
