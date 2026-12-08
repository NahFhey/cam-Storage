"""Stopped lines, Top 5 ownership, migration history and deterministic ranking."""
import json
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
import sqlite3

import pytest

import config
from app.cache import cache
from business_logic import calculate_priority, generate_all_jobs_ranked, generate_hot_list
from database import SCHEMA_SQL, migrate_database
from seed_demo import JOBS, MODIFIERS, seed_demo


ROOT = Path(__file__).resolve().parents[1]
POPUP_MESSAGE = 'The Top 5 Modifier is set in the Set Top 5 popup on the admin Top 5 tab'


@pytest.fixture(autouse=True)
def isolated_cache():
    cache.invalidate()
    yield
    cache.invalidate()


def add_job(db, number, cams, level='low'):
    """Each tuple is (cam position, station, last station change)."""
    job = db.execute('INSERT INTO jobs (s_number, priority_level) VALUES (?, ?)', (number, level)).lastrowid
    db.executemany('''INSERT INTO cam_items
        (job_id, set_no, cam_no, status_station, status_updated_at) VALUES (?, ?, ?, ?, ?)''',
        [(job, set_no, position, station, at)
         for set_no, (position, station, at) in enumerate(cams, 1)])
    return job


def test_refill_only_stopped_line_is_hot_and_normal_no_sharpen_jobs_stay_off(client, test_db_path):
    at = '2026-12-01 08:00:00'
    with sqlite3.connect(test_db_path) as db:
        refill = add_job(db, '100', [(1, 'refill', at), (1, 'refill', at)])
        ordinary = add_job(db, '200', [(1, 'sharpen', at), (1, 'cabinet', at)], 'top')
        normal = add_job(db, '300', [(1, 'active', at), (1, 'cabinet', at)])
        cabinet = add_job(db, '400', [(1, 'cabinet', at), (1, 'cabinet', at)])
        blocked_sharpen = add_job(db, '500', [(1, 'sharpen', at), (1, 'refill', at)])
        empty = add_job(db, '600', [])
    response = client.get('/api/hot-list')
    assert response.status_code == 200
    rows = response.json()
    ids = [row['job_id'] for row in rows]
    assert ids.index(refill) < ids.index(ordinary)
    assert not {normal, cabinet, empty} & set(ids)
    row = next(row for row in rows if row['job_id'] == refill)
    assert row['has_blocked_position'] is True
    assert row['blocked_waiting_on_refill'] is True
    assert row['sharpen_count'] == 0 and row['sharpen_since'] is None
    assert row['base_priority'] < next(row for row in rows if row['job_id'] == ordinary)['base_priority']
    assert next(row for row in rows if row['job_id'] == blocked_sharpen)['blocked_waiting_on_refill'] is False


def test_refill_flag_is_per_blocked_position_and_job_is_not_duplicated(client, test_db_path):
    at = '2026-12-01 08:00:00'
    with sqlite3.connect(test_db_path) as db:
        job = add_job(db, '100', [(1, 'refill', at), (1, 'refill', at),
                                  (2, 'sharpen', at), (2, 'refill', at)])
    rows = client.get('/api/hot-list').json()
    assert len(rows) == 1 and rows[0]['job_id'] == job
    assert rows[0]['blocked_waiting_on_refill'] is True


def test_pages_render_refill_flag_readonly_modifier_and_pairing_from_rules():
    hot = (ROOT / 'static/hot-list.html').read_text()
    help_page = (ROOT / 'static/priority-help.html').read_text()
    admin = (ROOT / 'static/admin.html').read_text()
    api = (ROOT / 'static/js/api.js').read_text()
    assert 'blocked_waiting_on_refill' in hot and 'Blocked: waiting on Refill' in hot
    assert 'Every copy of a cam position is in Refill; nothing to sharpen' in hot
    assert 'data-modifier-job' not in admin
    assert 'modifierEditor' not in admin and 'bindModifierEditors' not in admin
    assert "U.keyword('modifier', j.priority_modifier || 0)" in admin
    assert 'setPriorityModifier' not in api and '/priority-modifier' not in api
    assert "migration: 'Migration'" in admin
    for page in (hot, help_page):
        assert 'API.priorityRules()' in page and 'rules.always_with.map' in page
        assert 'byKey[pair.key]' in page and 'byKey[pair.with]' in page
        assert "'+' + pair.points" in page
        assert '+4' not in page and '4 points' not in page
        assert 'stopped line' in page and 'nothing in Sharpen' in page
        assert 'Blocked: waiting on Refill' in page
    assert 'earliest time a current cam entered Sharpen' in help_page
    assert 'numeric when both are all digits' in help_page


def test_single_job_modifier_refusal_preserves_existing_history(client, auth_headers, test_db_path):
    job = client.post('/api/jobs', headers=auth_headers, json={'s_number': '100'}).json()['id']
    assert client.put('/api/top5', headers=auth_headers, json={
        'rows': [{'job_id': job, 'priority_modifier': 75}], 'reason': 'Customer schedule'}).status_code == 200
    with sqlite3.connect(test_db_path) as db:
        before = (db.execute('SELECT * FROM jobs').fetchall(), db.execute('SELECT * FROM priority_changes').fetchall())
    response = client.put(f'/api/jobs/{job}/priority-modifier', headers=auth_headers,
                          json={'priority_modifier': 0, 'reason': 'Try All Jobs'})
    assert response.status_code == 409 and response.json()['detail'] == POPUP_MESSAGE
    with sqlite3.connect(test_db_path) as db:
        assert before == (db.execute('SELECT * FROM jobs').fetchall(), db.execute('SELECT * FROM priority_changes').fetchall())


def build_old_modifier_database(path, stored_top5=True):
    """Literal old CHECK, non-default IDs, two admins and preexisting audit rows."""
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA_SQL)
        db.executescript('''
            DROP TABLE priority_changes;
            CREATE TABLE priority_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                changed_by_user_id INTEGER NOT NULL,
                changed_by_username TEXT NOT NULL,
                old_priority TEXT NOT NULL,
                new_priority TEXT NOT NULL,
                reason TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'all_jobs' CHECK(source IN ('all_jobs', 'top5')),
                kind TEXT NOT NULL DEFAULT 'level' CHECK(kind IN ('level', 'modifier')),
                changed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE,
                FOREIGN KEY (changed_by_user_id) REFERENCES users(id)
            );
            CREATE INDEX idx_priority_changes_job ON priority_changes(job_id);
            CREATE INDEX idx_priority_changes_time ON priority_changes(changed_at DESC);
            CREATE INDEX idx_priority_changes_user ON priority_changes(changed_by_user_id);
            INSERT INTO users (id, username, display_name, pin_hash, role) VALUES
                (1, 'worker', 'Worker', 'unused', 'user'),
                (2, 'first_admin', 'First admin', 'unused', 'admin'),
                (4, 'later_admin', 'Later admin', 'unused', 'admin');
            INSERT INTO jobs (id, s_number, priority_modifier) VALUES (1, '100', 75), (2, '200', 60), (3, '300', -8);
            INSERT INTO priority_changes
                (id, job_id, changed_by_user_id, changed_by_username, old_priority, new_priority, reason, source, kind, changed_at)
                VALUES (41, 1, 4, 'later_admin', 'low', 'top', 'Earlier level', 'all_jobs', 'level', '2026-11-01 08:00:00'),
                       (57, 2, 4, 'later_admin', '0', '60', 'Earlier modifier', 'top5', 'modifier', '2026-11-02 09:00:00');
        ''')
        if stored_top5 is not None:
            value = json.dumps({'job_ids': [1], 'set_by': 'First admin', 'set_at': '2026-12-01T08:00:00Z'}) if stored_top5 is True else stored_top5
            db.execute("INSERT INTO config (key, value) VALUES ('top5_list', ?)", (value,))
        return db.execute('SELECT * FROM priority_changes ORDER BY id').fetchall()


def test_old_check_migration_preserves_rows_ids_indexes_and_resets_only_strays(tmp_path):
    path = tmp_path / 'old.db'
    original = build_old_modifier_database(path)
    migrate_database(str(path))
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        assert [tuple(row) for row in db.execute('SELECT id, priority_modifier FROM jobs ORDER BY id')] == [(1, 75), (2, 0), (3, 0)]
        assert [tuple(row) for row in db.execute('SELECT * FROM priority_changes WHERE id <= 57 ORDER BY id')] == original
        history = [dict(row) for row in db.execute('SELECT * FROM priority_changes WHERE id > 57 ORDER BY id')]
        assert len(history) == 2
        for row, (job_id, old) in zip(history, [(2, '60'), (3, '-8')]):
            assert (row['job_id'], row['old_priority'], row['new_priority'], row['kind'], row['reason'],
                    row['source'], row['changed_by_user_id'], row['changed_by_username']) == (
                job_id, old, '0', 'modifier', 'Not in the Top 5', 'migration', 2, 'system')
            assert row['changed_at']
        assert {row['name'] for row in db.execute('PRAGMA index_list(priority_changes)')} == {
            'idx_priority_changes_job', 'idx_priority_changes_time', 'idx_priority_changes_user'}
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        table_sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'priority_changes'").fetchone()[0]
        assert "'migration'" in table_sql
        before = [tuple(row) for row in db.execute('SELECT * FROM priority_changes ORDER BY id')]
        # A second run must not rebuild the already migrated table.
        db.execute("CREATE TRIGGER preserve_table AFTER INSERT ON priority_changes BEGIN SELECT 1; END")
    migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT * FROM priority_changes ORDER BY id').fetchall() == before
        assert db.execute("SELECT name FROM sqlite_master WHERE name='preserve_table'").fetchone()
        assert db.execute('SELECT priority_modifier FROM jobs ORDER BY id').fetchall() == [(75,), (0,), (0,)]


@pytest.mark.parametrize('stored_top5', ['{broken', 'null', '[]', '{"job_ids": null}'])
def test_migration_unreadable_top5_resets_every_modifier(tmp_path, stored_top5):
    path = tmp_path / 'empty-top5.db'
    build_old_modifier_database(path, stored_top5)
    migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT priority_modifier FROM jobs ORDER BY id').fetchall() == [(0,), (0,), (0,)]
        assert db.execute("SELECT COUNT(*) FROM priority_changes WHERE source='migration'").fetchone()[0] == 3
        before = db.execute('SELECT * FROM priority_changes ORDER BY id').fetchall()
    migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT * FROM priority_changes ORDER BY id').fetchall() == before


def test_modifier_migration_without_users_resets_without_history(tmp_path):
    path = tmp_path / 'no-users.db'
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA_SQL)
        db.execute("INSERT INTO jobs (s_number, priority_modifier) VALUES ('100', 25)")
        db.execute("INSERT INTO config (key, value) VALUES ('top5_list', '{\"job_ids\": []}')")
    migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT changed_by_user_id, changed_by_username FROM priority_changes').fetchall() == []
        assert db.execute('SELECT priority_modifier FROM jobs').fetchone() == (0,)
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_migration_source_is_reported_by_history_and_analytics(client, auth_headers, test_db_path):
    with sqlite3.connect(test_db_path) as db:
        db.execute("INSERT INTO jobs (s_number, priority_modifier) VALUES ('100', 25)")
        db.execute("INSERT INTO config (key, value) VALUES ('top5_list', '{\"job_ids\": []}')")
    migrate_database(test_db_path)
    history = client.get('/api/priority-changes', headers=auth_headers).json()
    assert history['total'] == 1 and history['items'][0]['source'] == 'migration'
    analytics = client.get('/api/priority-changes/analytics', headers=auth_headers).json()
    assert analytics['by_source'] == [{'source': 'migration', 'count': 1}]
    assert analytics['total_changes'] == 1 and analytics['transitions'] == []


@pytest.mark.parametrize('ranker', [generate_hot_list, generate_all_jobs_ranked])
async def test_tie_order_uses_oldest_sharpen_cam_presence_and_numeric_s_number(test_db, ranker):
    old, early, later = '2020-01-01 08:00:00', '2026-12-01 08:00:00', '2026-12-05 08:00:00'
    # Insert in the opposite order. Refill timestamps must not decide the tie.
    for number, cams in [
        ('1', [(1, 'refill', old), (1, 'refill', old)]),
        ('2', [(1, 'sharpen', later), (1, 'refill', old)]),
        ('1000', [(1, 'sharpen', early), (1, 'refill', old)]),
        ('999', [(1, 'sharpen', early), (1, 'refill', early)]),
        ('9000', [(1, 'sharpen', early), (1, 'sharpen', old), (1, 'refill', later)]),
    ]:
        job = await test_db.execute('INSERT INTO jobs (s_number) VALUES (?)', (number,))
        await test_db.executemany('''INSERT INTO cam_items
            (job_id, set_no, cam_no, status_station, status_updated_at) VALUES (?, ?, ?, ?, ?)''',
            [(job.lastrowid, n, *cam) for n, cam in enumerate(cams, 1)])
    await test_db.commit()
    rows = await ranker(test_db)
    assert [row['s_number'] for row in rows] == ['9000', '999', '1000', '2', '1']
    assert {row['priority_score'] for row in rows} == {1002}
    assert {row['base_priority'] for row in rows} == {0}
    assert rows[0]['sharpen_since'] == old
    assert rows[1]['oldest_update'] > rows[2]['oldest_update']
    assert rows[-1]['sharpen_since'] is None


@pytest.mark.parametrize('ranker', [generate_hot_list, generate_all_jobs_ranked])
async def test_tied_non_numeric_s_numbers_use_string_order(test_db_path, test_db, ranker):
    at = '2026-12-01 08:00:00'
    with sqlite3.connect(test_db_path) as db:
        for number in ('B2', 'A2', 'A10', '9'):
            add_job(db, number, [(1, 'sharpen', at), (1, 'cabinet', at)])
    assert [row['s_number'] for row in await ranker(test_db)] == ['9', 'A10', 'A2', 'B2']


def test_sharpen_since_matches_latest_non_undone_move_after_real_moves_and_undo(client, auth_headers, test_db_path):
    job = client.post('/api/jobs', headers=auth_headers, json={'s_number': '100'}).json()['id']
    response = client.post('/api/cam-items/bulk', headers=auth_headers, json={
        'job_id': job, 'num_sets': 1, 'cams': [{'cam_no': 1}, {'cam_no': 2}]})
    assert response.status_code == 200, response.text
    cams = [cam['id'] for cam in response.json()['items']]

    def move(cam, station, **details):
        result = client.post('/api/moves', headers=auth_headers,
                             json={'cam_item_id': cam, 'to_station': station, **details})
        assert result.status_code == 200, result.text
        return result.json()

    def check():
        with sqlite3.connect(test_db_path) as db:
            current = db.execute("SELECT id, status_updated_at FROM cam_items WHERE status_station='sharpen'").fetchall()
            assert current
            for cam, at in current:
                latest = db.execute("""SELECT moved_at FROM moves WHERE cam_item_id=?
                    AND to_station='sharpen' AND undone=0 ORDER BY moved_at DESC, id DESC LIMIT 1""", (cam,)).fetchone()
                assert latest is not None and at == latest[0]
        cache.invalidate()
        row = client.get('/api/hot-list').json()[0]
        assert row['sharpen_since'] == min(at for _, at in current)

    for cam in cams:
        move(cam, 'active')
        move(cam, 'sharpen')
        check()
    move(cams[0], 'cabinet', material_removed=.015)
    move(cams[0], 'active')
    arrival = move(cams[0], 'sharpen')
    check()
    undo = client.post('/api/moves/undo-batch/' + arrival['batch_id'], headers=auth_headers)
    assert undo.status_code == 200, undo.text
    check()
    move(cams[0], 'sharpen')
    check()
    departure = move(cams[0], 'refill')
    check()
    undo = client.post('/api/moves/undo-batch/' + departure['batch_id'], headers=auth_headers)
    assert undo.status_code == 200, undo.text
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('SELECT undone FROM moves WHERE id=?', (departure['move_id'],)).fetchone()[0] == 1
    check()


def test_priority_rules_pairing_matches_rule_points_and_every_calculation(client):
    rules = client.get('/api/priority-rules').json()
    by_key = {rule['key']: rule for rule in rules['boosts']}
    assert rules['always_with'] == [{'key': 'no_cabinet_with_active_set', 'with': 'no_sets_ready',
                                    'points': by_key['no_cabinet_with_active_set']['points'] + by_key['no_sets_ready']['points']},
                                   {'key': 'all_in_sharpen', 'with': 'has_blocked_position', 'points': 2000}]
    fired = 0
    for sets, refill, level, sharpen, active, blocked, modifier in product(
            range(4), range(5), config.PRIORITY_VALUES, (False, True), (False, True), (False, True), (0, 50, 100)):
        if sharpen and not blocked:
            continue  # All tools in Sharpen necessarily blocks every cam position.
        breakdown = calculate_priority(sets, refill, level, sharpen, active, blocked, priority_modifier=modifier)[3]
        applied = {boost['label']: boost['points'] for boost in breakdown['boosts']}
        for pair in rules['always_with']:
            first, second = by_key[pair['key']]['label'], by_key[pair['with']]['label']
            if first in applied:
                fired += 1
                assert second in applied
                assert applied[first] + applied[second] == pair['points']
    assert fired > 0


def test_demo_seed_keeps_modifiers_in_stored_top5_and_includes_refill_only_line(client, test_db_path, monkeypatch):
    seed_demo(test_db_path, now=datetime(2026, 12, 8, 18, tzinfo=timezone.utc))
    migrate_database(test_db_path)
    with sqlite3.connect(test_db_path) as db:
        stored_text = db.execute("SELECT value FROM config WHERE key='top5_list'").fetchone()[0]
        stored = json.loads(stored_text)
        modified = db.execute('SELECT id, s_number FROM jobs WHERE priority_modifier != 0').fetchall()
        assert {number for _, number in modified} == set(MODIFIERS)
        assert {job for job, _ in modified} <= set(stored['job_ids'])
        assert len(stored['job_ids']) == 5 and stored['set_by'] == 'Demo visitor'
        datetime.fromisoformat(stored['set_at'])
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    login = client.post('/api/auth/demo-login')
    assert login.status_code == 200
    headers = {'Authorization': 'Bearer ' + login.json()['token']}
    response = client.get('/api/top5', headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert [row['job_id'] for row in data['top5']] == stored['job_ids']
    assert data['set_by'] == stored['set_by'] and data['set_at'] == stored['set_at']
    assert not any(row['all_in_sharpen'] or row['has_blocked_position'] for row in data['top5'])
    with sqlite3.connect(test_db_path) as db:
        assert db.execute("SELECT value FROM config WHERE key='top5_list'").fetchone()[0] == stored_text
        assert db.execute("SELECT COUNT(*) FROM priority_changes WHERE source='migration'").fetchone()[0] == 0
    rows = client.get('/api/hot-list').json()
    row = next(row for row in rows if row['s_number'] == JOBS[-1][0])
    assert row['job_id'] == len(JOBS)
    assert row['blocked_waiting_on_refill'] is True
    assert row['sharpen_count'] == 0 and row['sharpen_since'] is None
    assert row['has_blocked_position'] is True
    assert all(other['all_in_sharpen'] or other['has_blocked_position'] for other in rows[:rows.index(row)])
