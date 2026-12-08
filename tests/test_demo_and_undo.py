"""Demo boundaries and complete-operation undo; every database is temporary."""
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import config
from app.cache import cache
from database import ConnectionPool, SCHEMA_SQL, migrate_database


@pytest.fixture(autouse=True)
def isolate_mode_and_cache(monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', False, raising=False)
    cache.invalidate()
    yield
    cache.invalidate()


def make_tools(client, headers, sets=1):
    job = client.post('/api/jobs', json={'s_number': '9901', 'title': 'Undo test'}, headers=headers).json()
    response = client.post('/api/cam-items/bulk', json={
        'job_id': job['id'], 'num_sets': sets,
        'cams': [{'cam_no': n, 'die_position': 'upper' if n % 2 else 'lower'} for n in range(1, 5)]
    }, headers=headers)
    assert response.status_code == 200, response.text
    return job['id'], response.json()['items']


def move_set(client, headers, job, set_no, station, **details):
    r = client.post('/api/moves/set', json={'job_id': job, 'set_no': set_no, 'to_station': station, **details}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def stations(client, cams):
    return [client.get(f"/api/cam-items/{c['id']}").json()['cam_item']['status_station'] for c in cams]


def snapshot(path):
    with sqlite3.connect(path) as db:
        return {table: db.execute(f'SELECT * FROM {table} ORDER BY id').fetchall()
                for table in ('cam_items', 'moves', 'tool_lifespans')}


def insert_legacy_move(path, from_station, to_station, material_removed=None):
    """Insert the old kiosk's rows directly, without batch IDs or snapshots."""
    with sqlite3.connect(path) as db:
        job = db.execute("INSERT INTO jobs (s_number) VALUES ('9901')").lastrowid
        cam = db.execute('''INSERT INTO cam_items (job_id, set_no, cam_no, status_station)
                            VALUES (?, 1, 1, ?)''', (job, to_station)).lastrowid
        move = db.execute('''INSERT INTO moves
            (cam_item_id, from_station, to_station, material_removed, batch_id, undo_state)
            VALUES (?, ?, ?, ?, NULL, NULL)''',
            (cam, from_station, to_station, material_removed)).lastrowid
        assert db.execute('SELECT batch_id, undo_state, undone FROM moves WHERE id = ?',
                          (move,)).fetchone() == (None, None, 0)
    return cam, move


def test_legacy_single_cam_undo_through_api(client, auth_headers, test_db_path):
    cam, move = insert_legacy_move(test_db_path, 'cabinet', 'active')
    response = client.post(f'/api/moves/undo/{cam}', headers=auth_headers)
    assert response.status_code == 200, response.text
    assert response.json()['undone_move_id'] == move
    assert response.json()['reverted_to_station'] == 'cabinet'
    assert stations(client, [{'id': cam}]) == ['cabinet']
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('SELECT id, cam_item_id, undone FROM moves').fetchall() == [(move, cam, 1)]
        assert db.execute('SELECT * FROM tool_lifespans').fetchall() == []


@pytest.mark.parametrize('origin', ['sharpen', 'refill'])
def test_legacy_cabinet_undo_restores_lifespan(client, auth_headers, test_db_path, origin):
    cam, move = insert_legacy_move(test_db_path, origin, 'cabinet', .012 if origin == 'sharpen' else None)
    with sqlite3.connect(test_db_path) as db:
        if origin == 'sharpen':
            db.execute('''INSERT INTO tool_lifespans
                (cam_item_id, lifespan_number, total_material_removed, sharpen_count)
                VALUES (?, 1, .072, 6)''', (cam,))
            expected = [(1, None, .06, 5, 0)]
        else:
            # Entering Refill closed #1; returning to Cabinet opened empty #2.
            db.execute('''INSERT INTO tool_lifespans
                (cam_item_id, lifespan_number, ended_at, total_material_removed, sharpen_count, exclude_from_avg)
                VALUES (?, 1, '2026-01-01 12:00:00', .360, 24, 1)''', (cam,))
            db.execute('INSERT INTO tool_lifespans (cam_item_id, lifespan_number) VALUES (?, 2)', (cam,))
            expected = [(1, None, .36, 24, 0)]
    response = client.post(f'/api/moves/undo/{cam}', headers=auth_headers)
    assert response.status_code == 200, response.text
    assert response.json()['undone_move_id'] == move
    assert stations(client, [{'id': cam}]) == [origin]
    with sqlite3.connect(test_db_path) as db:
        lifespans = db.execute('''SELECT lifespan_number, ended_at, total_material_removed,
            sharpen_count, exclude_from_avg FROM tool_lifespans WHERE cam_item_id = ?''', (cam,)).fetchall()
        assert lifespans == expected
        assert db.execute('SELECT undone FROM moves WHERE id = ?', (move,)).fetchone() == (1,)


def test_legacy_refill_undo_reopens_closed_lifespan(client, auth_headers, test_db_path):
    cam, move = insert_legacy_move(test_db_path, 'cabinet', 'refill')
    with sqlite3.connect(test_db_path) as db:
        db.execute('''INSERT INTO tool_lifespans
            (cam_item_id, ended_at, total_material_removed, sharpen_count, exclude_from_avg)
            VALUES (?, '2026-01-01 12:00:00', .360, 24, 1)''', (cam,))
    response = client.post(f'/api/moves/undo/{cam}', headers=auth_headers)
    assert response.status_code == 200, response.text
    assert response.json()['undone_move_id'] == move
    assert stations(client, [{'id': cam}]) == ['cabinet']
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('''SELECT ended_at, total_material_removed, sharpen_count, exclude_from_avg
            FROM tool_lifespans WHERE cam_item_id = ?''', (cam,)).fetchall() == [(None, .36, 24, 0)]


def test_legacy_cabinet_undo_rolls_back_on_lifespan_error(client, auth_headers, test_db_path):
    cam, _ = insert_legacy_move(test_db_path, 'sharpen', 'cabinet', .012)
    with sqlite3.connect(test_db_path) as db:
        db.execute('''INSERT INTO tool_lifespans (cam_item_id, total_material_removed, sharpen_count)
                      VALUES (?, .072, 6)''', (cam,))
        db.execute('''CREATE TRIGGER fail_legacy_lifespan BEFORE UPDATE ON tool_lifespans
                      BEGIN SELECT RAISE(ABORT, 'forced legacy lifespan failure'); END''')
    before = snapshot(test_db_path)
    with pytest.raises(sqlite3.IntegrityError, match='forced legacy lifespan failure'):
        client.post(f'/api/moves/undo/{cam}', headers=auth_headers)
    assert snapshot(test_db_path) == before


async def test_pool_release_rolls_back_open_transaction_before_next_move(test_db_path):
    from business_logic import move_cam_to_station

    cam, _ = insert_legacy_move(test_db_path, 'new', 'cabinet')
    pool = ConnectionPool(test_db_path, max_size=1)
    try:
        conn = await pool.acquire()
        await conn.execute('BEGIN IMMEDIATE')
        await conn.execute("UPDATE cam_items SET notes = 'Uncommitted' WHERE id = ?", (cam,))
        assert conn.in_transaction
        await pool.release(conn)
        reused = await pool.acquire()
        try:
            assert reused is conn
            result = await move_cam_to_station(reused, cam, 'active', auto_bump=False)
            assert result['success'] and result['to_station'] == 'active'
            row = await (await reused.execute('SELECT status_station, notes FROM cam_items WHERE id = ?', (cam,))).fetchone()
            assert tuple(row) == ('active', None)
            assert not reused.in_transaction
        finally:
            await pool.release(reused)
    finally:
        await pool.close_all()


def test_set_undo_reverts_every_cam(client, auth_headers):
    """Regression: the old cam undo endpoint reverted only the selected member."""
    job, cams = make_tools(client, auth_headers)
    move_set(client, auth_headers, job, 1, 'sharpen')
    response = client.post(f"/api/moves/undo/{cams[0]['id']}", headers=auth_headers)
    assert response.status_code == 200, response.text
    assert stations(client, cams) == ['cabinet'] * 4


def test_set_undo_restores_material_and_timestamps(client, auth_headers, test_db_path):
    job, cams = make_tools(client, auth_headers)
    move_set(client, auth_headers, job, 1, 'sharpen')
    before = snapshot(test_db_path)
    result = move_set(client, auth_headers, job, 1, 'cabinet', material_removed={c['id']: .012+n*.001 for n,c in enumerate(cams)})
    response = client.post('/api/moves/undo-batch/' + result['batch_id'], headers=auth_headers)
    assert response.status_code == 200
    assert response.json()['undone_count'] == 4
    after = snapshot(test_db_path)
    assert before['cam_items'] == after['cam_items']
    assert before['tool_lifespans'] == after['tool_lifespans']
    history_response = client.get('/api/moves')
    assert history_response.status_code == 200
    history = history_response.json()
    assert isinstance(history, list)
    undone_moves = [m for m in history if m['batch_id'] == result['batch_id']]
    assert len(undone_moves) == 4
    assert {m['cam_item_id'] for m in undone_moves} == {c['id'] for c in cams}
    assert all(m['undone'] for m in undone_moves)
    assert not any(m['undone'] for m in history if m['batch_id'] != result['batch_id'])


@pytest.mark.parametrize('kind', ['set', 'auto_bump'])
def test_undo_rolls_back_on_mid_transaction_failure(kind, client, auth_headers, test_db_path):
    job, cams = make_tools(client, auth_headers, sets=2)
    if kind == 'set':
        result = move_set(client, auth_headers, job, 1, 'sharpen')
        fail_cam = cams[0]['id']  # undone last, after the other restores have executed
    else:
        first = cams[0]
        second = next(c for c in cams if c['set_no'] == 2 and c['cam_no'] == first['cam_no'])
        for cam in (first, second):
            r = client.post('/api/moves', json={'cam_item_id': cam['id'], 'to_station': 'active', 'auto_bump': True}, headers=auth_headers)
            assert r.status_code == 200, r.text
        result = r.json()
        assert result['auto_bumped']['cam_item_id'] == first['id']
        fail_cam = first['id']  # original destination is restored before the bumped cam
    before = snapshot(test_db_path)
    with sqlite3.connect(test_db_path) as db:
        db.execute(f'''CREATE TRIGGER fail_undo BEFORE UPDATE OF undone ON moves
            WHEN NEW.undone = 1 AND NEW.cam_item_id = {int(fail_cam)}
            BEGIN SELECT RAISE(ABORT, 'forced undo failure'); END''')
    with pytest.raises(sqlite3.IntegrityError, match='forced undo failure'):
        client.post('/api/moves/undo-batch/' + result['batch_id'], headers=auth_headers)
    assert snapshot(test_db_path) == before


def test_auto_bump_undo_reverts_both_cams(client, auth_headers):
    job, cams = make_tools(client, auth_headers, sets=2)
    first, second = cams[0], next(c for c in cams if c['set_no'] == 2 and c['cam_no'] == 1)
    for cam in (first, second):
        result = client.post('/api/moves', json={'cam_item_id': cam['id'], 'to_station': 'active', 'auto_bump': True}, headers=auth_headers)
        assert result.status_code == 200
    assert stations(client, [first, second]) == ['sharpen', 'active']
    r = client.post('/api/moves/undo-batch/' + result.json()['batch_id'], headers=auth_headers)
    assert r.status_code == 200
    assert stations(client, [first, second]) == ['active', 'cabinet']


def test_set_undo_includes_auto_bumped_set_and_skips_unchanged_cams(client, auth_headers):
    job, cams = make_tools(client, auth_headers, sets=2)
    move_set(client, auth_headers, job, 1, 'active')
    set2 = [c for c in cams if c['set_no'] == 2]
    client.post('/api/moves', json={'cam_item_id':set2[0]['id'], 'to_station':'active', 'auto_bump':False}, headers=auth_headers)
    before = stations(client, cams)
    result = move_set(client, auth_headers, job, 2, 'active')
    assert len(result['moved']) == 3 and len(result['bumped']) == 4
    r = client.post('/api/moves/undo-batch/' + result['batch_id'], headers=auth_headers)
    assert r.status_code == 200 and r.json()['undone_count'] == 7
    assert stations(client, cams) == before


def test_stale_batch_undo_rejects_every_cam(client, auth_headers, test_db_path):
    job, cams = make_tools(client, auth_headers)
    result = move_set(client, auth_headers, job, 1, 'sharpen')
    client.post('/api/moves', json={'cam_item_id':cams[-1]['id'], 'to_station':'active'}, headers=auth_headers)
    before = snapshot(test_db_path)
    r = client.post('/api/moves/undo-batch/' + result['batch_id'], headers=auth_headers)
    assert r.status_code == 400 and 'moved again' in r.text
    assert snapshot(test_db_path) == before


def test_profile_params_old_schema_migration_is_idempotent(tmp_path):
    path = tmp_path / 'legacy.db'
    old_schema = SCHEMA_SQL.replace('    profile_params TEXT,\n', '').replace('    batch_id TEXT,\n', '').replace('    undo_state TEXT,\n', '')
    with sqlite3.connect(path) as db:
        db.executescript(old_schema)
        db.execute("INSERT INTO jobs (s_number) VALUES ('6789')")
        db.execute("INSERT INTO cam_items (job_id,set_no,cam_no,status_station) VALUES (1,1,1,'cabinet')")
    migrate_database(str(path))
    migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT profile_params, status_station FROM cam_items').fetchall() == [(None, 'cabinet')]
        assert {'batch_id','undo_state'} <= {r[1] for r in db.execute('PRAGMA table_info(moves)')}


def test_demo_login_and_reset_off_are_404(client):
    assert client.post('/api/auth/demo-login').status_code == 404
    assert client.post('/api/demo/reset').status_code == 404


def test_demo_login_on_is_admin(client, monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    r = client.post('/api/auth/demo-login')
    assert r.status_code == 200, r.text
    assert r.json()['user']['role'] == 'admin'
    h = {'Authorization':'Bearer '+r.json()['token']}
    assert client.get('/api/users', headers=h).status_code == 200


@pytest.mark.parametrize('action', ['import', 'export', 'create_user', 'delete_user', 'pin', 'config'])
@pytest.mark.parametrize('demo', [False, True])
def test_demo_blocked_actions_and_production_access(action, demo, client, auth_headers, test_db_path, monkeypatch):
    # Prepare valid requests; the demo body cap rejects a full DB before parsing.
    u = client.post('/api/users', headers=auth_headers, json={'username':'second', 'display_name':'Second', 'pin':'6789'}).json()
    backup = open(test_db_path, 'rb').read() if action == 'import' else None
    monkeypatch.setattr(config, 'DEMO_MODE', demo)
    if action == 'import':
        r = client.post('/api/import/database', headers=auth_headers, files={'file':('backup.db',backup,'application/octet-stream')})
    elif action == 'export':
        r = client.get('/api/export/database', headers=auth_headers)
    elif action == 'create_user':
        r = client.post('/api/users', headers=auth_headers, json={'username':'third','display_name':'Third','pin':'7890'})
    elif action == 'delete_user':
        r = client.delete('/api/users/'+str(u['id']), headers=auth_headers)
    elif action == 'pin':
        r = client.patch('/api/users/'+str(u['id']), headers=auth_headers, json={'pin':'7890'})
    else:
        r = client.patch('/api/config', headers=auth_headers, json={'default_material_life':.4, 'auto_bump_enabled':False})
    expected = 413 if demo and action == 'import' else (403 if demo else 200)
    assert r.status_code == expected, r.text
    if demo:
        assert r.json()['detail'] == ('Request body too large (limit 0.0625 MB)' if action == 'import' else 'Disabled in the demo')
        if action == 'config':
            assert client.get('/api/config').json()['default_material_life'] == .375


def test_auto_bump_config_allowed_in_demo(client, auth_headers, monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    r = client.patch('/api/config', headers=auth_headers, json={'auto_bump_enabled':False})
    assert r.status_code == 200 and r.json()['auto_bump_enabled'] is False


@pytest.mark.parametrize('changes', [{'role': 'admin'}, {'role': 'user'}, {'active': False}, {'active': True}])
@pytest.mark.parametrize('demo', [False, True])
def test_demo_user_role_and_active_changes_blocked(changes, demo, client, auth_headers, test_db_path, monkeypatch):
    response = client.post('/api/users', headers=auth_headers,
                           json={'username': 'second', 'display_name': 'Second', 'pin': '6789'})
    assert response.status_code == 200, response.text
    user = response.json()
    # Exercise reactivation as well as deactivation with an actual state change.
    if changes.get('active') is True:
        with sqlite3.connect(test_db_path) as db:
            db.execute('UPDATE users SET active = 0 WHERE id = ?', (user['id'],))
    if changes.get('role') == 'user':
        with sqlite3.connect(test_db_path) as db:
            db.execute("UPDATE users SET role = 'admin' WHERE id = ?", (user['id'],))
    with sqlite3.connect(test_db_path) as db:
        before = db.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
    monkeypatch.setattr(config, 'DEMO_MODE', demo)
    response = client.patch(f"/api/users/{user['id']}", headers=auth_headers,
                            json={**changes, 'display_name': 'Changed'})
    assert response.status_code == (403 if demo else 200), response.text
    if demo:
        assert response.json()['detail'] == 'Disabled in the demo'
        with sqlite3.connect(test_db_path) as db:
            assert db.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone() == before
    else:
        assert response.json()['display_name'] == 'Changed'
        for field, value in changes.items():
            assert response.json()[field] == value


@pytest.mark.parametrize('asset', ['js/tour.js', 'js/ui.js', 'css/styles.css'])
def test_static_assets_revalidate_with_etag(client, asset):
    response = client.get('/static/' + asset)
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-cache'
    etag = response.headers['etag']
    cached = client.get('/static/' + asset, headers={'If-None-Match': etag})
    assert cached.status_code == 304
    assert cached.headers['cache-control'] == 'no-cache'
    assert cached.headers['etag'] == etag
    assert cached.content == b''


@pytest.mark.parametrize('local_now', [
    *(datetime(2026, 12, 3, 0, 30) + timedelta(days=n) for n in range(7)),
    datetime(2026, 3, 10, 0, 30),  # First shifts after the spring clock change.
    datetime(2026, 11, 3, 0, 30),  # First shifts after the fall clock change.
])
def test_demo_history_follows_shop_cycle_and_working_shifts(test_db_path, local_now):
    from seed_demo import seed_demo

    shop_timezone = ZoneInfo('America/New_York')
    now = local_now.replace(tzinfo=shop_timezone)
    seed_demo(test_db_path, now=now)
    with sqlite3.connect(test_db_path) as db:
        cams = db.execute('SELECT id, status_station, created_at, status_updated_at FROM cam_items').fetchall()
        moves = db.execute('''SELECT cam_item_id, from_station, to_station, moved_at, material_removed
                              FROM moves ORDER BY moved_at, id''').fetchall()

    allowed = {
        ('active', 'sharpen'), ('sharpen', 'cabinet'), ('cabinet', 'active'),
        ('sharpen', 'refill'), ('active', 'refill'), ('refill', 'cabinet'),
    }
    previous, first_times, last_times, active_dates, refilled = {}, {}, {}, {}, set()
    recent = Counter()
    start = now.date() - timedelta(days=30)
    for cid, origin, destination, moved_at, removal in moves:
        at = datetime.fromisoformat(moved_at).replace(tzinfo=timezone.utc).astimezone(shop_timezone)
        assert at < now
        assert at.weekday() != 6
        assert 6 <= at.hour < 16
        if cid not in previous:
            assert (origin, destination) == ('new', 'cabinet')
            first_times[cid] = moved_at
        else:
            assert origin == previous[cid], (cid, origin, previous[cid])
            assert (origin, destination) in allowed
            assert moved_at > last_times[cid]
        previous[cid], last_times[cid] = destination, moved_at
        if (origin, destination) == ('sharpen', 'cabinet'):
            assert .010 <= removal <= .020
        else:
            assert removal is None
        if destination == 'refill':
            refilled.add(cid)
        if destination == 'active':
            if cid in active_dates and cid not in refilled:
                last_active = active_dates[cid]
                working_days = sum((last_active + timedelta(days=n)).weekday() < 5
                                   for n in range((at.date() - last_active).days))
                assert 4 <= working_days <= 8
            active_dates[cid] = at.date()
            refilled.discard(cid)
        if start <= at.date() < now.date():
            recent[at.date()] += 1

    assert len(cams) == len(previous) == 141
    for cid, station, created_at, updated_at in cams:
        assert previous[cid] == station
        assert first_times[cid] == created_at
        assert last_times[cid] == updated_at
    weekdays = [start + timedelta(days=n) for n in range(30)
                if (start + timedelta(days=n)).weekday() < 5]
    average = sum(recent[day] for day in weekdays) / len(weekdays)
    assert 40 <= average <= 90, average  # Include weekdays with zero moves.
    saturday_moves = sum(count for day, count in recent.items() if day.weekday() == 5)
    assert 0 < saturday_moves < sum(recent.values()) * .05


def test_demo_lifespans_match_recorded_history(test_db_path):
    from seed_demo import seed_demo

    seed_demo(test_db_path)
    with sqlite3.connect(test_db_path) as db:
        db.row_factory = sqlite3.Row
        lifespans = db.execute('SELECT * FROM tool_lifespans ORDER BY cam_item_id, lifespan_number').fetchall()
        for life in lifespans:
            sharpenings = db.execute('''SELECT material_removed FROM moves WHERE cam_item_id = ?
                AND from_station = 'sharpen' AND to_station = 'cabinet'
                AND moved_at >= ? AND (? IS NULL OR moved_at <= ?)''',
                (life['cam_item_id'], life['started_at'], life['ended_at'], life['ended_at'])).fetchall()
            assert life['sharpen_count'] == len(sharpenings)
            assert life['total_material_removed'] == pytest.approx(sum(r[0] for r in sharpenings))
            assert 0 <= life['total_material_removed'] <= life['max_material_life']
            start_move = db.execute('SELECT from_station, to_station FROM moves WHERE cam_item_id = ? AND moved_at = ?',
                                    (life['cam_item_id'], life['started_at'])).fetchone()
            assert tuple(start_move) in {('new', 'cabinet'), ('refill', 'cabinet')}
            if life['ended_at']:
                assert life['total_material_removed'] >= .9 * life['max_material_life']
                assert db.execute('SELECT to_station FROM moves WHERE cam_item_id = ? AND moved_at = ?',
                                  (life['cam_item_id'], life['ended_at'])).fetchone()[0] == 'refill'
                assert not life['exclude_from_avg']
            else:
                assert db.execute('SELECT status_station FROM cam_items WHERE id = ?',
                                  (life['cam_item_id'],)).fetchone()[0] != 'refill'
            completed = db.execute('''SELECT total_material_removed FROM tool_lifespans
                WHERE cam_item_id = ? AND lifespan_number < ? AND ended_at IS NOT NULL
                ORDER BY lifespan_number DESC LIMIT 3''', (life['cam_item_id'], life['lifespan_number'])).fetchall()
            expected = round((sum(row[0] for row in completed) + .375 * (3 - len(completed))) / 3, 4)
            assert life['max_material_life'] == expected
        assert db.execute('''SELECT COUNT(*) FROM cam_items c WHERE status_station != 'refill' AND
            (SELECT COUNT(*) FROM tool_lifespans WHERE cam_item_id = c.id AND ended_at IS NULL) != 1''').fetchone()[0] == 0


def test_demo_reset_and_seed_analytics(client, auth_headers, test_db_path, monkeypatch):
    from seed_demo import seed_demo
    seed_demo(test_db_path)
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    login = client.post('/api/auth/demo-login').json()
    headers = {'Authorization':'Bearer '+login['token']}
    assert len(client.get('/api/jobs?limit=100').json()['items']) == 9
    hot = client.get('/api/hot-list').json()
    assert len(hot) == 9
    assert sum(j['has_blocked_position'] for j in hot) == 2
    assert sum(j['all_in_sharpen'] for j in hot) == 1
    forecast = client.get('/api/analytics/refill-forecast').json()
    assert any(c['percent_used'] > 90 for c in forecast)
    counts = {row['station']: row['count'] for row in client.get('/api/analytics/station-counts').json()}
    assert len(counts) == 4
    total = sum(counts.values())
    assert counts['active'] + counts['cabinet'] > total / 2
    assert .15 <= counts['sharpen'] / total <= .20
    assert 0 < counts['refill'] / total < .10
    life = client.get('/api/analytics/lifespan-stats').json()
    assert life['active']['avg_percent_used'] > 0
    assert life['completed']['completed_lifespans'] > 0
    trends = client.get('/api/analytics/material-trends').json()
    assert any(day['total_material_removed'] > 0 for day in trends)
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('SELECT COUNT(DISTINCT priority_level) FROM jobs').fetchone()[0] == 5
        assert db.execute('SELECT COUNT(DISTINCT operator) FROM moves').fetchone()[0] == 5
        assert db.execute("SELECT COUNT(*) FROM moves WHERE moved_at > datetime('now')").fetchone()[0] == 0
    r = client.post('/api/jobs', headers=headers, json={'s_number':'9999','title':'Remove me'})
    assert r.status_code == 200
    assert client.post('/api/demo/reset', headers=headers).status_code == 200
    assert len(client.get('/api/jobs?limit=100').json()['items']) == 9
    assert not any(j['s_number'] == '9999' for j in client.get('/api/jobs?limit=100').json()['items'])
    assert client.get('/api/users',headers=headers).status_code == 401  # sessions were wiped
    assert client.post('/api/auth/demo-login').status_code == 200


def test_demo_startup_seeds_only_empty_database(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    path = tmp_path / 'startup.db'
    monkeypatch.setattr(config,'DATABASE_PATH',str(path))
    monkeypatch.setattr(config,'DEMO_MODE',True)
    with TestClient(app) as client:
        assert len(client.get('/api/jobs').json()['items']) == 9
    with sqlite3.connect(path) as db:
        db.execute("UPDATE jobs SET title = 'Keep this change' WHERE s_number = '1793'")
    with TestClient(app) as client:
        assert any(j['title'] == 'Keep this change' for j in client.get('/api/jobs').json()['items'])


def test_profile_api_rejects_bad_json(client, auth_headers):
    job, cams = make_tools(client, auth_headers)
    r = client.patch(f"/api/cam-items/{cams[0]['id']}", headers=auth_headers, json={'profile_params':'{bad'})
    assert r.status_code == 422 and 'profile_params must be valid JSON' in r.text
    r = client.patch(f"/api/cam-items/{cams[0]['id']}", headers=auth_headers, json={'profile_params':'{"length":120,"unknown":true}'})
    assert r.status_code == 200 and r.json()['profile_params']
    assert client.get('/api/jobs/'+str(job)).json()['cam_items'][0]['profile_params']
    assert client.post('/api/resolve-entry', json={'entry':'9901-1-1'}).json()['cam_item']['profile_params']
    assert client.patch(f"/api/cam-items/{cams[0]['id']}", headers=auth_headers, json={'profile_params':None}).json()['profile_params'] is None
