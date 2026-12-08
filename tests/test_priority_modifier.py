"""Admin score adjustments, initial Top 5 seeding, audit semantics and migration."""
import sqlite3

import pytest

from app.cache import cache
from business_logic import _rank_job, calculate_priority, generate_all_jobs_ranked
from database import migrate_database


@pytest.fixture(autouse=True)
def clear_priority_cache():
    cache.invalidate()
    yield
    cache.invalidate()


@pytest.fixture
def ranked_shop(client, test_db_path):
    # Two equally scored cabinet jobs prove Top 5 spans all jobs, with level
    # breaking the tie even though the lower-level job was inserted first.
    jobs = [('low', 90, False), ('high', 88, False), ('top', 60, True),
            ('urgent', 50, True), ('medium', 40, True), ('low', 30, True),
            ('low', 20, True), ('top', 0, False)]
    with sqlite3.connect(test_db_path) as db:
        ids = []
        for n, (level, modifier, hot) in enumerate(jobs, 1):
            job_id = db.execute("""INSERT INTO jobs (s_number, priority_level, priority_modifier)
                                   VALUES (?, ?, ?)""", (str(8000 + n), level, modifier)).lastrowid
            ids.append(job_id)
            db.executemany("""INSERT INTO cam_items (job_id, set_no, cam_no, status_station)
                              VALUES (?, ?, 1, ?)""",
                           [(job_id, 1, 'sharpen' if hot else 'cabinet'), (job_id, 2, 'cabinet')])
        # A stale saved list must have no effect on the ranking.
        db.execute("INSERT INTO config (key, value) VALUES ('top5_order', ?)", (str(ids[::-1]),))
    return ids


def assert_breakdown(item):
    b = item['score_breakdown']
    assert b['level'] + b['modifier'] + sum(boost['points'] for boost in b['boosts']) == item['priority_score']
    assert all(boost['label'] and boost['points'] > 0 for boost in b['boosts'])


def test_calculate_priority_modifier_and_breakdown():
    base, score, label, b = calculate_priority(0, 3, 'top',
                                              no_cabinet_with_active_set=True, priority_modifier=100)
    assert (base, score, label) == (4, 109, 'Top')
    assert b['level'] == 4 and b['modifier'] == 100
    assert len(b['boosts']) == 3
    assert_breakdown({'priority_score': score, 'score_breakdown': b})
    assert calculate_priority(2, 0, 'high', priority_modifier=25)[1] == 27
    assert calculate_priority(2, 0, 'low')[3]['boosts'] == []
    assert calculate_priority(1, 0, 'low')[3]['boosts'] == [{'label': 'one set ready', 'points': 1}]


@pytest.mark.parametrize('emergency', ['has_blocked_position', 'all_in_sharpen'])
def test_emergencies_outrank_maximum_non_emergency_score(emergency):
    maximum = calculate_priority(0, 3, 'top', no_cabinet_with_active_set=True, priority_modifier=100)[1]
    _, score, _, b = calculate_priority(2, 0, 'low', **{emergency: True})
    assert score == 1000 > maximum
    assert len(b['boosts']) == 1
    assert_breakdown({'priority_score': score, 'score_breakdown': b})


def test_rank_job_treats_null_modifier_as_zero():
    item = _rank_job(dict(id=1, s_number='1', title=None, priority_level='low', priority_modifier=None,
                         total_count=2, sharpen_count=0, cabinet_count=2, active_count=0, refill_count=0,
                         has_complete_active_set=0, has_blocked_position=0, available_sets=2, oldest_update=None))
    assert item['priority_modifier'] == 0
    assert_breakdown(item)


def test_top5_seed_highest_scores_ties_and_candidates(client, auth_headers, ranked_shop):
    response = client.get('/api/top5', headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    ids = ranked_shop
    assert [j['job_id'] for j in data['top5']] == [ids[1], ids[0], ids[2], ids[3], ids[4]]
    assert [j['priority_score'] for j in data['top5']] == [90, 90, 65, 54, 42]
    assert set(data) == {'top5', 'candidates', 'set_by', 'set_at'}
    assert data['set_by'] is None and data['set_at'] is None
    assert [j['job_id'] for j in data['candidates']] == [ids[1], ids[0], ids[2], ids[3], ids[4], ids[5], ids[6], ids[7]]
    for item in data['top5']:
        assert isinstance(item['priority_modifier'], int)
        assert_breakdown(item)


def test_top5_requires_admin(client, user_auth_headers):
    assert client.get('/api/top5', headers=user_auth_headers).status_code == 403


def test_hot_list_hides_modifier_and_breakdown(client, user_auth_headers, ranked_shop):
    public = client.get('/api/hot-list').json()
    assert public
    for headers in ({}, user_auth_headers):
        items = client.get('/api/hot-list', headers=headers).json()
        assert items == public
        assert all('priority_modifier' not in item and 'score_breakdown' not in item for item in items)


def test_modifier_requires_admin(client, user_auth_headers, ranked_shop):
    response = client.put(f'/api/jobs/{ranked_shop[0]}/priority-modifier',
                          headers=user_auth_headers, json={'priority_modifier': 20, 'reason': 'Expedite'})
    assert response.status_code == 403


@pytest.mark.parametrize('reason', [None, '', '   '])
def test_modifier_change_requires_reason(client, auth_headers, ranked_shop, reason):
    body = {'priority_modifier': 20}
    if reason is not None:
        body['reason'] = reason
    response = client.put(f'/api/jobs/{ranked_shop[-1]}/priority-modifier', headers=auth_headers, json=body)
    assert response.status_code == 400
    assert response.json() == {'detail': 'Reason is required when changing the priority modifier'}
    assert client.get(f'/api/jobs/{ranked_shop[-1]}').json()['job']['priority_modifier'] == 0
    assert client.get('/api/priority-changes', headers=auth_headers).json()['total'] == 0


@pytest.mark.parametrize('value', [-1, 101, 5.5, 5.0, '5', True, None])
def test_modifier_rejects_non_strict_or_out_of_range_values(client, auth_headers, ranked_shop, value):
    response = client.put(f'/api/jobs/{ranked_shop[-1]}/priority-modifier', headers=auth_headers,
                          json={'priority_modifier': value, 'reason': 'x'})
    assert response.status_code == 422
    assert client.get('/api/priority-changes', headers=auth_headers).json()['total'] == 0


def test_modifier_rejects_invalid_source(client, auth_headers, ranked_shop):
    for source in ('other', None):
        response = client.put(f'/api/jobs/{ranked_shop[-1]}/priority-modifier', headers=auth_headers,
                              json={'priority_modifier': 20, 'reason': 'x', 'source': source})
        assert response.status_code == 422


def test_modifier_unknown_job(client, auth_headers):
    response = client.put('/api/jobs/99999/priority-modifier', headers=auth_headers,
                          json={'priority_modifier': 20, 'reason': 'Expedite'})
    assert response.status_code == 404


@pytest.mark.parametrize('source', ['top5', 'all_jobs'])
def test_modifier_records_history_noop_and_changes_rank(client, auth_headers, ranked_shop, test_db_path, source):
    job = ranked_shop[5]
    stored = client.get('/api/top5', headers=auth_headers).json()['top5']
    before = client.get('/api/hot-list').json()
    response = client.put(f'/api/jobs/{job}/priority-modifier', headers=auth_headers,
                          json={'priority_modifier': 100, 'reason': '  Customer expedite  ', 'source': source})
    assert response.status_code == 200
    assert response.json() == {'success': True, 'changed': True, 'job_id': job, 'old': 30, 'new': 100}
    assert client.get(f'/api/jobs/{job}').json()['job']['priority_modifier'] == 100
    assert next(j for j in client.get('/api/jobs').json()['items'] if j['id'] == job)['priority_modifier'] == 100
    assert client.get('/api/top5', headers=auth_headers).json()['top5'] == stored
    after = client.get('/api/hot-list').json()
    assert after[0]['job_id'] == job and after != before
    assert 'priority_modifier' not in after[0] and 'score_breakdown' not in after[0]
    history = client.get('/api/priority-changes', headers=auth_headers).json()
    assert history['total'] == 1
    row = history['items'][0]
    assert (row['kind'], row['old_priority'], row['new_priority'], row['changed_by_username'], row['reason'], row['source']) == (
        'modifier', '30', '100', 'admin', 'Customer expedite', source)
    assert row['changed_at'] and row['changed_by_user_id']
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('SELECT kind, old_priority, new_priority FROM priority_changes').fetchall() == [('modifier', '30', '100')]
    response = client.put(f'/api/jobs/{job}/priority-modifier', headers=auth_headers, json={'priority_modifier': 100})
    assert response.status_code == 200 and response.json()['changed'] is False
    assert client.get('/api/priority-changes', headers=auth_headers).json()['total'] == 1
    # Both inclusive endpoints are valid, with the default source recorded.
    response = client.put(f'/api/jobs/{job}/priority-modifier', headers=auth_headers,
                          json={'priority_modifier': 0, 'reason': 'Schedule restored'})
    assert response.status_code == 200
    assert client.get('/api/priority-changes', headers=auth_headers).json()['items'][0]['source'] == 'all_jobs'


def test_history_kinds_and_analytics_only_level_transitions(client, auth_headers, ranked_shop):
    job = ranked_shop[5]
    assert client.patch(f'/api/jobs/{job}', headers=auth_headers,
                        json={'priority_level': 'top', 'reason': 'Customer expedite'}).status_code == 200
    assert client.put(f'/api/jobs/{job}/priority-modifier', headers=auth_headers,
                      json={'priority_modifier': 40, 'reason': 'Assembly slot', 'source': 'top5'}).status_code == 200
    history = client.get('/api/priority-changes', headers=auth_headers).json()
    assert {r['kind'] for r in history['items']} == {'level', 'modifier'}
    analytics = client.get('/api/priority-changes/analytics', headers=auth_headers).json()
    assert analytics['total_changes'] == 2
    assert sum(d['count'] for d in analytics['daily_counts']) == 2
    assert {s['source']: s['count'] for s in analytics['by_source']} == {'all_jobs': 1, 'top5': 1}
    assert analytics['transitions'] == [{'old_priority': 'low', 'new_priority': 'top', 'count': 1}]
    assert analytics['most_changed_jobs'][0]['change_count'] == 2
    assert analytics['most_changed_jobs'][0]['escalation_count'] == 1


def test_old_schema_migration_is_idempotent(tmp_path):
    path = tmp_path / 'legacy.db'
    # Literal pre-modifier schemas: migration must preserve their existing rows.
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                s_number TEXT NOT NULL UNIQUE,
                title TEXT,
                priority_level TEXT NOT NULL DEFAULT 'low' CHECK(priority_level IN ('low', 'medium', 'high', 'urgent', 'top')),
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                notes TEXT
            );
            CREATE TABLE priority_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                changed_by_user_id INTEGER NOT NULL,
                changed_by_username TEXT NOT NULL,
                old_priority TEXT NOT NULL,
                new_priority TEXT NOT NULL,
                reason TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'all_jobs' CHECK(source IN ('all_jobs', 'top5')),
                changed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE,
                FOREIGN KEY (changed_by_user_id) REFERENCES users(id)
            );
            INSERT INTO jobs (s_number, priority_level) VALUES ('8001', 'high');
            INSERT INTO priority_changes
                (job_id, changed_by_user_id, changed_by_username, old_priority, new_priority, reason)
                VALUES (1, 1, 'admin', 'low', 'high', 'Customer schedule');
        """)
    migrate_database(str(path))
    migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert [r[1] for r in db.execute('PRAGMA table_info(jobs)')].count('priority_modifier') == 1
        assert [r[1] for r in db.execute('PRAGMA table_info(priority_changes)')].count('kind') == 1
        assert db.execute('SELECT priority_level, priority_modifier FROM jobs').fetchall() == [('high', 0)]
        assert db.execute('SELECT kind, old_priority, new_priority FROM priority_changes').fetchall() == [('level', 'low', 'high')]


async def test_demo_modifiers_change_seed_ranking_and_match_history(test_db, test_db_path):
    from seed_demo import seed_demo

    seed_demo(test_db_path)
    ranked = await generate_all_jobs_ranked(test_db)
    eligible = [job for job in ranked if not (job['all_in_sharpen'] or job['has_blocked_position'])]
    top5 = [job['job_id'] for job in eligible[:5]]
    assert len(top5) == 5
    assert any(job['s_number'] == '1842' and (job['all_in_sharpen'] or job['has_blocked_position']) for job in ranked)
    modified = [job for job in ranked if job['priority_modifier']]
    assert len(modified) == 3
    assert any(job['priority_modifier'] for job in eligible[:5])
    for job in modified:
        row = await (await test_db.execute("""SELECT old_priority, new_priority, reason FROM priority_changes
            WHERE job_id = ? AND kind = 'modifier'""", (job['job_id'],))).fetchone()
        assert row['old_priority'] == '0' and row['new_priority'] == str(job['priority_modifier']) and row['reason']
        assert_breakdown(job)
    kinds = await (await test_db.execute('SELECT DISTINCT kind FROM priority_changes')).fetchall()
    assert {row['kind'] for row in kinds} == {'level', 'modifier'}
    await test_db.execute('UPDATE jobs SET priority_modifier = 0')
    eligible = [job for job in await generate_all_jobs_ranked(test_db)
                if not (job['all_in_sharpen'] or job['has_blocked_position'])]
    assert [job['job_id'] for job in eligible[:5]] != top5


@pytest.mark.parametrize('path', ['/api/top5/reorder', '/api/top5/set-priority'])
def test_removed_manual_top5_routes(client, auth_headers, path):
    assert client.post(path, headers=auth_headers, json={}).status_code in (404, 405)
