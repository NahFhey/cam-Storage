"""Regression coverage for the confirmed review findings; all writes are temporary."""
import asyncio
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile

import pytest
from fastapi import HTTPException
import starlette.formparsers

import config
import database
from app.drawings import sniff_kind, STORED_NAME
from main import app
from seed_demo import seed_demo


ROOT = Path(__file__).resolve().parents[1]
LEGACY_PIN = ''.join(str(n) for n in range(1, 5))


def add_cam(path, number='1793', modifier=0, station='cabinet', level='low'):
    with sqlite3.connect(path) as db:
        job = db.execute('INSERT INTO jobs (s_number, priority_modifier, priority_level) VALUES (?, ?, ?)',
                         (number, modifier, level)).lastrowid
        db.execute('INSERT INTO cam_items (job_id, set_no, cam_no, status_station) VALUES (?, 1, 1, ?)', (job, station))
    return job


def record_spools(monkeypatch, tmp_path):
    spools = []
    real = tempfile.SpooledTemporaryFile

    def spool(*args, **kwargs):
        kwargs['dir'] = tmp_path
        result = real(*args, **kwargs)
        spools.append(result)
        return result

    monkeypatch.setattr(starlette.formparsers, 'SpooledTemporaryFile', spool)
    return spools


def multipart_chunks(size):
    yield b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="sample.bin"\r\nContent-Type: application/octet-stream\r\n\r\n'
    for _ in range(size // 1024):
        yield b'x' * 1024
    yield b'\r\n--boundary--\r\n'


async def asgi_upload(path, chunks, method='POST', extra_headers=()):
    """Keep receive boundaries intact (TestClient coalesces generator bodies)."""
    iterator = iter(chunks)
    calls = 0
    messages = []

    async def receive():
        nonlocal calls
        calls += 1
        chunk = next(iterator, None)
        return {'type': 'http.request', 'body': chunk or b'', 'more_body': chunk is not None}

    async def send(message):
        messages.append(message)

    await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
               'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
               'root_path': '', 'query_string': b'', 'server': ('testserver', 80), 'client': ('testclient', 0),
               'headers': [(b'content-type', b'multipart/form-data; boundary=boundary'), *extra_headers]}, receive, send)
    start = next(m for m in messages if m['type'] == 'http.response.start')
    body = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    return start['status'], json.loads(body), calls


@pytest.mark.parametrize('method,path', [('PUT', '/api/jobs/1/drawings/1'), ('POST', '/api/import/database')])
def test_upload_length_rejected_before_any_body_or_spool(client, monkeypatch, tmp_path, method, path):
    monkeypatch.setattr(config, 'MAX_DRAWING_BYTES', 16)
    monkeypatch.setattr(config, 'MAX_DB_IMPORT_BYTES', 16)
    monkeypatch.setattr(config, 'MAX_ZIP_IMPORT_BYTES', 32)
    spools = record_spools(monkeypatch, tmp_path)
    status, body, calls = asyncio.run(asgi_upload(path, multipart_chunks(1024), method,
                                                 [(b'content-length', b'40000000')]))
    assert status == 413 and body['detail'].startswith('Request body too large (limit ')
    assert calls == 0 and spools == [] and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('method,path', [('PUT', '/api/jobs/1/drawings/1'), ('POST', '/api/import/database')])
def test_chunked_upload_stops_and_closes_rolled_spool(client, auth_headers, monkeypatch, tmp_path, method, path):
    monkeypatch.setattr(config, 'MAX_DRAWING_BYTES', 1100 * 1024)
    monkeypatch.setattr(config, 'MAX_DB_IMPORT_BYTES', 1100 * 1024)
    monkeypatch.setattr(config, 'MAX_ZIP_IMPORT_BYTES', 1200 * 1024)
    monkeypatch.setattr(config, 'MULTIPART_OVERHEAD_BYTES', 0, raising=False)
    spools = record_spools(monkeypatch, tmp_path)
    auth = [(b'authorization', auth_headers['Authorization'].encode())]
    # A generator with no Content-Length: enough accepted chunks to roll to disk.
    status, body, calls = asyncio.run(asgi_upload(path, multipart_chunks(1400 * 1024), method, auth))
    assert status == 413, body
    assert calls < 1400 and spools and any(s._rolled for s in spools)
    assert all(s.closed for s in spools) and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('method,path', [('PUT', '/api/jobs/1/drawings/1'), ('POST', '/api/import/database')])
@pytest.mark.parametrize('token', [None, 'not-a-session', 'user'])
def test_unauthorised_upload_refused_before_any_body_is_read(client, user_auth_headers, monkeypatch, tmp_path,
                                                             method, path, token):
    """Review gap: an unsigned-in caller must not be able to make the server spool an upload."""
    spools = record_spools(monkeypatch, tmp_path)
    if token == 'user':
        headers = [(b'authorization', user_auth_headers['Authorization'].encode())]
    elif token:
        headers = [(b'authorization', b'Bearer ' + token.encode())]
    else:
        headers = []
    status, body, calls = asyncio.run(asgi_upload(path, multipart_chunks(1400 * 1024), method, headers))
    assert status == (403 if token == 'user' else 401), body
    assert calls == 0 and spools == [] and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('length', ['oops', '-1', '1.2', '+1', ''])
def test_malformed_length_is_400(client, length):
    response = client.post('/api/import/database', content=b'x', headers={'Content-Length': length})
    assert response.status_code == 400
    assert response.json() == {'detail': 'Invalid Content-Length'}


def test_upload_under_limit_and_import_zip_limit_and_unrelated_body(client, auth_headers, test_db_path, monkeypatch):
    job = add_cam(test_db_path)
    monkeypatch.setattr(config, 'MAX_DRAWING_BYTES', 256)
    monkeypatch.setattr(config, 'MAX_DB_IMPORT_BYTES', 16)
    monkeypatch.setattr(config, 'MAX_ZIP_IMPORT_BYTES', 512)
    monkeypatch.setattr(config, 'MULTIPART_OVERHEAD_BYTES', 0, raising=False)
    response = client.put(f'/api/jobs/{job}/drawings/1', files={'file': ('a.pdf', b'%PDF-sample')}, headers=auth_headers)
    assert response.status_code == 200, response.text
    # Larger than the DB cap, below the ZIP cap: auth runs after parsing.
    response = client.post('/api/import/database', files={'file': ('a.zip', b'x' * 100)})
    assert response.status_code == 401
    response = client.post('/api/auth/logout', content=b'x' * 1024)
    assert response.status_code == 200
    # The same body on the guarded route must be stopped.
    assert client.post('/api/import/database', content=b'x' * 1024).status_code == 413


@pytest.mark.parametrize('method,path', [('PUT', '/api/jobs/1/drawings/1'), ('POST', '/api/import/database')])
def test_demo_upload_small_limit_is_read_per_request(client, monkeypatch, method, path):
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    response = client.request(method, path, content=b'x' * (64 * 1024 + 1))
    assert response.status_code == 413
    assert response.json() == {'detail': 'Request body too large (limit 0.0625 MB)'}
    monkeypatch.setattr(config, 'DEMO_MODE', False)
    assert client.request(method, path, content=b'x' * (64 * 1024 + 1)).status_code != 413


def first_pin(caplog):
    return re.findall(r'First-run admin PIN: ([0-9]{6})', caplog.text)[-1]


def test_first_run_pin_random_hashed_warning_once(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    pins = []
    for name in ('one.db', 'two.db'):
        path = tmp_path / name
        database.init_database(str(path))
        pins.append(first_pin(caplog))
        database.init_database(str(path))
        with sqlite3.connect(path) as db:
            stored, flag = db.execute('SELECT pin_hash, must_change_pin FROM users').fetchone()
        assert database.verify_pin(pins[-1], stored) and pins[-1] not in stored and flag == 1
    records = [r for r in caplog.records if 'First-run admin PIN:' in r.message]
    assert len(records) == 2 and all(r.levelno == logging.WARNING for r in records)
    assert pins[0] != pins[1] and all(re.fullmatch(r'[0-9]{6}', p) and p != LEGACY_PIN for p in pins)


def test_pin_enforcement_change_rules_and_session_refresh(client, test_db_path, caplog):
    caplog.set_level(logging.WARNING)
    with sqlite3.connect(test_db_path) as db:
        db.execute('DELETE FROM users')
        database.ensure_default_admin(db)
    pin = first_pin(caplog)
    assert client.post('/api/auth/login', json={'pin': LEGACY_PIN}).status_code == 401
    login = client.post('/api/auth/login', json={'pin': pin}).json()
    assert login['user']['must_change_pin'] is True
    headers = {'Authorization': 'Bearer ' + login['token']}
    denied = client.get('/api/users', headers=headers)
    assert denied.status_code == 403 and denied.json() == {'detail': 'PIN change required'}
    assert client.get('/api/auth/me', headers=headers).json()['must_change_pin'] is True
    with sqlite3.connect(test_db_path) as db:
        db.execute("INSERT INTO users (username, display_name, pin_hash) VALUES ('other', 'Other', ?)", (database.hash_pin('753190'),))
    for new_pin, status in [(pin, 400), ('753190', 409), ('abcd', 422), ('123', 422), ('1' * 21, 422)]:
        response = client.post('/api/auth/change-pin', json={'new_pin': new_pin}, headers=headers)
        assert response.status_code == status, response.text
    new_pin = '975318' if pin != '975318' else '975319'
    changed = client.post('/api/auth/change-pin', json={'new_pin': new_pin}, headers=headers)
    assert changed.status_code == 200 and changed.json()['must_change_pin'] is False
    assert client.get('/api/auth/me', headers=headers).json()['must_change_pin'] is False
    assert client.get('/api/users', headers=headers).status_code == 200
    assert client.post('/api/auth/login', json={'pin': pin}).status_code == 401
    assert client.post('/api/auth/login', json={'pin': new_pin}).json()['user']['must_change_pin'] is False
    # The dependency reads the current row even for an already issued token.
    with sqlite3.connect(test_db_path) as db:
        db.execute("UPDATE users SET must_change_pin = 1 WHERE username = 'admin'")
    assert client.get('/api/users', headers=headers).status_code == 403
    assert client.post('/api/auth/logout', headers=headers).status_code == 200


def test_legacy_pin_flagged_only_when_column_added(tmp_path):
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as db:
        db.executescript(database.SCHEMA_SQL.replace('    must_change_pin INTEGER NOT NULL DEFAULT 0,\n', ''))
        for name, active, pin in [('old', 1, LEGACY_PIN), ('inactive', 0, LEGACY_PIN), ('safe', 1, '629470')]:
            db.execute('INSERT INTO users (username, display_name, pin_hash, active) VALUES (?, ?, ?, ?)',
                       (name, name, database.hash_pin(pin), active))
    database.migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT must_change_pin FROM users ORDER BY id').fetchall() == [(1,), (0,), (0,)]
        db.execute('UPDATE users SET must_change_pin = 0')
    database.migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT SUM(must_change_pin) FROM users').fetchone() == (0,)


def test_demo_login_is_unflagged_and_can_use_admin_endpoint(client, test_db_path, monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    for seeded in (False, True):
        if seeded:
            seed_demo(test_db_path)
        result = client.post('/api/auth/demo-login').json()
        assert result['user']['must_change_pin'] is False
        assert client.get('/api/users', headers={'Authorization': 'Bearer ' + result['token']}).status_code == 200


def test_missing_top5_seeds_exact_ranking_shared_with_router(client, auth_headers, test_db_path):
    # Scores: 9,9,21,15,11,8,10003,10003. Tie is broken by numeric S-number.
    ids = [add_cam(test_db_path, number, modifier, station, level) for number, modifier, station, level in [
        ('20', 8, 'cabinet', 'low'), ('3', 8, 'cabinet', 'low'), ('30', 20, 'cabinet', 'low'),
        ('40', 10, 'cabinet', 'top'), ('50', 10, 'cabinet', 'low'), ('60', 7, 'cabinet', 'low'),
        ('70', 8000, 'sharpen', 'medium'), ('80', 9000, 'refill', 'medium')]]
    expected = [ids[2], ids[3], ids[4], ids[1], ids[0]]
    database.migrate_database(test_db_path)
    with sqlite3.connect(test_db_path) as db:
        stored = json.loads(db.execute("SELECT value FROM config WHERE key='top5_list'").fetchone()[0])
        assert stored == {'job_ids': expected, 'set_by': None, 'set_at': None}
        modifiers = dict(db.execute('SELECT id, priority_modifier FROM jobs'))
        assert [modifiers[i] for i in expected] == [20, 10, 10, 8, 8]
        assert all(modifiers[i] == 0 for i in ids if i not in expected)
        # Restore identical input before asking the async router to seed.
        for job, modifier in zip(ids, [8, 8, 20, 10, 10, 7, 8000, 9000]):
            db.execute('UPDATE jobs SET priority_modifier=? WHERE id=?', (modifier, job))
        db.execute("DELETE FROM config WHERE key='top5_list'")
    response = client.get('/api/top5', headers=auth_headers)
    assert response.status_code == 200, response.text
    assert [j['job_id'] for j in response.json()['top5']] == expected


@pytest.mark.parametrize('value', ['{broken', 'null', '[]', '{"job_ids": null}', '{"job_ids": ["1"]}'])
def test_bad_top5_warns_and_resets_all(test_db_path, caplog, value):
    add_cam(test_db_path, modifier=10)
    with sqlite3.connect(test_db_path) as db:
        db.execute("INSERT INTO config (key,value) VALUES ('top5_list',?)", (value,))
    with caplog.at_level(logging.WARNING):
        database.migrate_database(test_db_path)
    assert any('top5_list' in r.message and r.levelno == logging.WARNING for r in caplog.records)
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('SELECT priority_modifier FROM jobs').fetchone() == (0,)


@pytest.mark.parametrize('users', [0, 1])
def test_modifier_migration_without_admin_uses_worker_or_skips_history(tmp_path, users):
    path = tmp_path / 'no-admin.db'
    with sqlite3.connect(path) as db:
        db.executescript(database.SCHEMA_SQL)
        db.execute("INSERT INTO jobs (s_number, priority_modifier) VALUES ('1793', 25)")
        db.execute("INSERT INTO config (key,value) VALUES ('top5_list', ?)", (json.dumps({'job_ids': []}),))
        if users:
            db.execute("INSERT INTO users (id,username,display_name,pin_hash,role) VALUES (9,'worker','Worker','unused','user')")
    database.migrate_database(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT priority_modifier FROM jobs').fetchone() == (0,)
        assert db.execute('SELECT changed_by_user_id FROM priority_changes').fetchall() == ([(9,)] if users else [])
        assert db.execute('SELECT COUNT(*) FROM users').fetchone() == (users,)


SVG_CASES = [
    ('<use href="java&#115;cript:alert(1)"/>', 'scheme'),
    ('<use href="&#106;avascript:alert(1)"/>', 'scheme'),
    ('<use href="javascript&#58;alert(1)"/>', 'scheme'),
    ('<foreignObject/>', 'foreignobject'), ('<FOREIGNOBJECT/>', 'foreignobject'),
    ('<x:script xmlns:x="urn:svg"/>', 'script'),
    ('<use href="http://example.com/a"/>', 'href'), ('<use href="//example.com/a"/>', 'href'),
    ('<use href="relative.svg"/>', 'href'), ('<use href="file:/tmp/a"/>', 'href'),
    ('<use xlink:href="https://example.com/a"/>', 'href'),
    ('<use xlink:href="//example.com/a"/>', 'href'), ('<use xlink:href="a.svg"/>', 'href'),
    ('<style>@import "https://example.com/a";</style>', '@import'),
    ('<style>rect{fill:url(https://example.com/a)}</style>', 'url'),
    ('<rect style="fill:url(//example.com/a)"/>', 'url'),
    ('<rect onLoad="alert(1)"/>', 'event'), ('<rect fill="vbs&#99;ript:msgbox(1)"/>', 'scheme'),
    ('<rect fill="data:text/html,hi"/>', 'scheme'),
]

def test_svg_parsed_bypasses_rejected_and_safe_references_work():
    for payload, reason in SVG_CASES:
        xml = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">' + payload + '</svg>'
        with pytest.raises(HTTPException) as exc:
            sniff_kind(xml.encode(), 'a.svg')
        assert exc.value.status_code == 400 and reason in exc.value.detail.lower()
    for safe in ['', '<use href="#a"/>', '<image href="data:image/png;base64,aGVsbG8="/>',
                 '<style>rect{fill:url(#a)}</style>', '<rect style="fill:url(data:image/png;base64,aA==)"/>']:
        assert sniff_kind(('<svg xmlns="http://www.w3.org/2000/svg">' + safe + '</svg>').encode(), 'a.svg') == 'svg'


def test_svg_upload_headers_are_pinned_and_encoded_href_rejected(client, auth_headers, test_db_path):
    job = add_cam(test_db_path)
    path = f'/api/jobs/{job}/drawings/1'
    bad = client.put(path, files={'file': ('a.svg', b'<svg><use href="java&#115;cript:alert(1)"/></svg>')}, headers=auth_headers)
    assert bad.status_code == 400
    uploaded = client.put(path, files={'file': ('a.svg', b'<svg xmlns="http://www.w3.org/2000/svg"><path/></svg>')}, headers=auth_headers)
    assert uploaded.status_code == 200, uploaded.text
    served = client.get(uploaded.json()['url'])
    assert served.status_code == 200
    assert served.headers['Content-Security-Policy'] == "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
    assert served.headers['X-Content-Type-Options'] == 'nosniff'


def test_tour_ranking_from_rules_and_both_always_with_pairs(client):
    source = (ROOT / 'static/js/tour.js').read_text()
    assert 'Low 0 to Top 4' not in source and '+1000' not in source
    assert 'API.priorityRules()' in source and "'How ranking works', rankingText, {ranking:true}" in source
    assert all(key in source for key in ('low.label', 'low.points', 'high.label', 'high.points', 'rules.emergency_points', 'rules.boosts'))
    assert client.get('/api/priority-rules').json()['always_with'] == [
        {'key': 'no_cabinet_with_active_set', 'with': 'no_sets_ready', 'points': 4},
        {'key': 'all_in_sharpen', 'with': 'has_blocked_position', 'points': 2000}]


def test_demo_reset_failure_preserves_old_rows_files_then_success_cleans(test_db_path, monkeypatch, tmp_path):
    directory = tmp_path / 'drawings'
    monkeypatch.setenv('CAM_DRAWINGS_DIR', str(directory))
    seed_demo(test_db_path)
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    with sqlite3.connect(test_db_path) as db:
        old_rows = db.execute('SELECT * FROM cam_drawings').fetchall()
        db.execute("CREATE TRIGGER fail_reset BEFORE INSERT ON cam_drawings BEGIN SELECT RAISE(ABORT, 'test failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match='test failure'):
        seed_demo(test_db_path)
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('SELECT * FROM cam_drawings').fetchall() == old_rows
        db.execute('DROP TRIGGER fail_reset')
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before
    seed_demo(test_db_path)
    with sqlite3.connect(test_db_path) as db:
        new_names = {row[0] for row in db.execute('SELECT stored_name FROM cam_drawings')}
    assert new_names == {p.name for p in directory.iterdir()} and new_names.isdisjoint(before)
    assert all(STORED_NAME.fullmatch(name) for name in new_names)


@pytest.mark.parametrize('force_fallback', [False, True])
def test_backup_links_only_previous_unchanged_files_and_prunes(tmp_path, force_fallback):
    path, drawings, backups = tmp_path / 'test.db', tmp_path / 'live', tmp_path / 'backups'
    drawings.mkdir()
    database.init_database(str(path))
    (drawings / 'unchanged.png').write_bytes(b'unchanged')
    (drawings / 'changed.png').write_bytes(b'old')
    env = dict(os.environ, CAM_DB_PATH=str(path), CAM_DRAWINGS_DIR=str(drawings), BACKUP_DIR=str(backups), KEEP='30')
    if force_fallback:
        bin_dir = tmp_path / 'bin'
        bin_dir.mkdir()
        for command in ('bash', 'dirname', 'date', 'find', 'sort', 'head', 'cut', 'mkdir', 'python3', 'tail', 'rm'):
            (bin_dir / command).symlink_to(shutil.which(command))
        env['PATH'] = str(bin_dir)
    run = lambda: subprocess.run(['bash', str(ROOT / 'backup_db.sh')], env=env, check=True, capture_output=True, text=True)
    run()
    first = next(backups.glob('*.drawings'))
    old_stat = (drawings / 'changed.png').stat()
    (drawings / 'changed.png').write_bytes(b'new')
    os.utime(drawings / 'changed.png', ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
    (drawings / 'new.png').write_bytes(b'new drawing')
    run()
    second, = set(backups.glob('*.drawings')) - {first}
    assert (first / 'unchanged.png').stat().st_ino == (second / 'unchanged.png').stat().st_ino
    assert (drawings / 'unchanged.png').stat().st_ino != (second / 'unchanged.png').stat().st_ino
    assert (first / 'changed.png').read_bytes() == b'old' and (second / 'changed.png').read_bytes() == b'new'
    assert len({(p / 'changed.png').stat().st_ino for p in (drawings, first, second)}) == 3
    assert (drawings / 'new.png').stat().st_ino != (second / 'new.png').stat().st_ino
    env['KEEP'] = '1'
    run()
    remaining = list(backups.glob('*.drawings'))
    assert len(remaining) == len(list(backups.glob('*.db'))) == 1
    assert {p.name for p in remaining[0].iterdir()} == {'unchanged.png', 'changed.png', 'new.png'}
    assert (remaining[0] / 'unchanged.png').read_bytes() == b'unchanged'
    with sqlite3.connect(next(backups.glob('*.db'))) as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)


def test_overlong_entry_is_400_and_search_still_200(client, test_db_path):
    add_cam(test_db_path)
    entry = '1793-99999999999999999999-1'
    response = client.post('/api/resolve-entry', json={'entry': entry})
    assert response.status_code == 400 and 'SQLite integer limit' in response.json()['detail']
    assert client.get('/api/search', params={'q': entry}).status_code == 200
