"""Position drawings, hostile uploads, archive restores and demo lifecycle."""
import base64
import hashlib
import io
import sqlite3
import stat
import zipfile
from pathlib import Path

import pytest

import config
from app.drawings import (CONTENT_TYPES, STORED_NAME, SVG_CSP, drawings_dir,
                          sanitize_filename, content_disposition)
from database import migrate_database
from seed_demo import seed_demo

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9p0AAAAASUVORK5CYII=')
JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00test\xff\xd9'
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><text>Customer drawing</text></svg>'
PDF = b'%PDF-1.4\n%%EOF\n'
DXF = b'0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n'


@pytest.fixture
def shop(client, auth_headers):
    job = client.post('/api/jobs', headers=auth_headers, json={'s_number': '9901'}).json()['id']
    response = client.post('/api/cam-items/bulk', headers=auth_headers, json={
        'job_id': job, 'num_sets': 3, 'cams': [{'cam_no': 1}, {'cam_no': 2}]})
    assert response.status_code == 200, response.text
    return job


def upload(client, headers, job, filename='drawing.png', data=PNG, cam=2):
    return client.put(f'/api/jobs/{job}/drawings/{cam}', headers=headers,
                      files={'file': (filename, data, 'text/html')})


def rows(path):
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute('SELECT * FROM cam_drawings ORDER BY cam_no')]


@pytest.mark.parametrize('filename,data,kind', [
    ('tool.png', PNG, 'png'), ('tool.jpeg', JPEG, 'jpeg'), ('tool.svg', SVG, 'svg'),
    ('tool.pdf', PDF, 'pdf'), ('tool.dxf', DXF, 'other')])
def test_upload_formats_and_serving_headers(client, auth_headers, shop, test_db_path, filename, data, kind):
    response = upload(client, auth_headers, shop, filename, data)
    assert response.status_code == 200, response.text
    drawing = response.json()
    assert drawing['kind'] == kind and drawing['size_bytes'] == len(data)
    assert not drawing['file_missing']
    record = rows(test_db_path)[0]
    assert record['content_type'] == CONTENT_TYPES[kind]
    assert record['sha256'] == hashlib.sha256(data).hexdigest()
    assert record['uploaded_by_user_id'] is not None
    served = client.get(drawing['url'])  # Public reads, even with no session.
    assert served.status_code == 200 and served.content == data
    assert served.headers['content-type'] == CONTENT_TYPES[kind]
    assert served.headers['x-content-type-options'] == 'nosniff'
    disposition = served.headers['content-disposition']
    assert disposition.startswith('attachment;' if kind == 'other' else 'inline;')
    assert f'filename="{filename}"' in disposition and "filename*=UTF-8''" in disposition
    if kind == 'svg':
        assert served.headers['content-security-policy'] == SVG_CSP and 'sandbox' in SVG_CSP
    assert client.get(f'/api/jobs/{shop}/drawings').json() == [drawing]


def test_position_shared_across_sets_and_refill(client, auth_headers, shop):
    drawing = upload(client, auth_headers, shop).json()
    cams = client.get(f'/api/jobs/{shop}').json()['cam_items']
    for cam in cams:
        expected = drawing if cam['cam_no'] == 2 else None
        assert cam['drawing'] == expected
        resolved = client.post('/api/resolve-entry', json={'entry': f"9901-{cam['set_no']}-{cam['cam_no']}"})
        assert resolved.json()['cam_item']['drawing'] == expected
        assert client.get(f"/api/cam-items/{cam['id']}").json()['cam_item']['drawing'] == expected
    listed = client.get('/api/cam-items', params={'job_id': shop}).json()['items']
    assert all(c['drawing'] == drawing for c in listed if c['cam_no'] == 2)
    cam = next(c for c in cams if c['cam_no'] == 2 and c['set_no'] == 1)
    for station in ('refill', 'cabinet'):
        moved = client.post('/api/moves', headers=auth_headers, json={
            'cam_item_id': cam['id'], 'to_station': station, 'notes': 'New steels'})
        assert moved.status_code == 200, moved.text
        assert client.get(f"/api/cam-items/{cam['id']}").json()['cam_item']['drawing'] == drawing


def test_replace_commits_one_row_and_removes_old_file(client, auth_headers, shop, test_db_path):
    first = upload(client, auth_headers, shop).json()
    old = drawings_dir() / rows(test_db_path)[0]['stored_name']
    second = upload(client, auth_headers, shop, 'replacement.svg', SVG).json()
    assert second['kind'] == 'svg' and second['url'] == first['url']
    assert not old.exists() and len(rows(test_db_path)) == 1
    assert len(list(drawings_dir().iterdir())) == 1
    assert client.get(second['url']).content == SVG
    failed = upload(client, auth_headers, shop, 'invalid.png', b'<html>bad</html>')
    assert failed.status_code == 400
    assert client.get(second['url']).content == SVG


@pytest.mark.parametrize('filename,data,reason', [
    ('bad.png', b'\xef\xbb\xbf \n<html>evil</html>', 'HTML'),
    ('bad.pdf', PNG, 'mismatch'), ('bad.png', JPEG, 'mismatch'),
    ('bad.svg', b'<not-svg/>', 'mismatch'), ('bad.svg', b'\xff', 'mismatch'),
    ('bad.svg', b'<svg', 'mismatch'), ('bad.html', PNG, 'HTML'),
    ('bad.htm', DXF, 'HTML'), ('bad.xhtml', DXF, 'HTML'),
    ('bad.js', DXF, 'JavaScript'), ('bad.mjs', DXF, 'JavaScript'),
    ('bad.bin', b' \n<!doctype html><html/>', 'HTML'),
    ('bad.bin', b'\n<script>alert(1)</script>', 'HTML'),
    ('bad.svg', b'<svg><script>alert(1)</script></svg>', 'script'),
    ('bad.svg', b'<svg onload="alert(1)"/>', 'event'),
    ('bad.svg', b'<svg><a href="javascript:alert(1)"/></svg>', 'javascript:'),
    ('bad.svg', b'<!DOCTYPE svg><svg/>', 'DOCTYPE'),
    ('bad.svg', b'<!ENTITY x "evil"><svg/>', 'ENTITY')])
def test_security_rejects_mismatches_and_active_content(client, auth_headers, shop, filename, data, reason):
    response = upload(client, auth_headers, shop, filename, data)
    assert response.status_code == 400, response.text
    assert reason in response.json()['detail']
    assert not list(drawings_dir().iterdir())


@pytest.mark.parametrize('filename,data,kind', [('content.bin', PNG, 'png'), ('noextension', SVG, 'svg'),
                                               ('content.bin', PDF, 'pdf'), ('content.bin', JPEG, 'jpeg')])
def test_sniffs_viewable_content_with_unknown_extension(client, auth_headers, shop, filename, data, kind):
    response = upload(client, auth_headers, shop, filename, data)
    assert response.status_code == 200 and response.json()['kind'] == kind


@pytest.mark.parametrize('filename,expected', [('../../etc/passwd.png', 'passwd.png'), ('..\\x.png', 'x.png')])
def test_safe_names_and_generated_storage(client, auth_headers, shop, test_db_path, filename, expected):
    response = upload(client, auth_headers, shop, filename)
    assert response.status_code == 200, response.text
    assert response.json()['original_filename'] == expected
    record = rows(test_db_path)[0]
    assert STORED_NAME.fullmatch(record['stored_name'])
    path = (drawings_dir() / record['stored_name']).resolve()
    assert path.parent == drawings_dir() and path.read_bytes() == PNG


def test_sanitized_unicode_filename_disposition(client, auth_headers, shop):
    response = upload(client, auth_headers, shop, 'café customer.dxf', DXF)
    served = client.get(response.json()['url'])
    assert 'filename="caf customer.dxf"' in served.headers['content-disposition']
    assert "filename*=UTF-8''caf%C3%A9%20customer.dxf" in served.headers['content-disposition']
    assert 'filename="caf _customer_.dxf"' in content_disposition('other', 'café "customer".dxf')
    assert sanitize_filename('\x00\x01') == 'drawing'
    assert len(sanitize_filename('x' * 300)) == 200


def test_size_cap_empty_and_cleanup(client, auth_headers, shop, test_db_path):
    large = upload(client, auth_headers, shop, 'large.dxf', b'x' * (20 * 1024 * 1024 + 1))
    assert large.status_code == 413 and '20 MB' in large.json()['detail']
    empty = upload(client, auth_headers, shop, 'empty.dxf', b'')
    assert empty.status_code == 400 and 'empty' in empty.json()['detail']
    assert rows(test_db_path) == [] and list(drawings_dir().iterdir()) == []


def test_upload_authorization_and_unknown_positions(client, auth_headers, user_auth_headers, shop):
    assert upload(client, {}, shop).status_code == 401
    assert upload(client, user_auth_headers, shop).status_code == 403
    assert upload(client, auth_headers, 987654).status_code == 404
    assert upload(client, auth_headers, shop, cam=777).status_code == 404
    assert client.get('/api/jobs/987654/drawings').status_code == 404
    assert client.get('/api/drawings/987654/file').status_code == 404


def test_missing_file_and_untrusted_stored_path(client, auth_headers, shop, test_db_path, tmp_path):
    drawing = upload(client, auth_headers, shop).json()
    (drawings_dir() / rows(test_db_path)[0]['stored_name']).unlink()
    assert client.get(f'/api/jobs/{shop}/drawings').json()[0]['file_missing']
    assert client.get(f'/api/jobs/{shop}').json()['cam_items'][1]['drawing']['file_missing']
    assert client.get(drawing['url']).status_code == 404
    outside = tmp_path / 'outside.png'
    outside.write_bytes(PNG)
    with sqlite3.connect(test_db_path) as db:
        db.execute('UPDATE cam_drawings SET stored_name=?', (str(outside),))
    assert client.get(drawing['url']).status_code == 404
    assert client.delete(f'/api/jobs/{shop}', headers=auth_headers).status_code == 200
    assert outside.read_bytes() == PNG


def test_zip_backup_roundtrip_bytes_and_rows(client, auth_headers, shop, test_db_path, monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', False)
    upload(client, auth_headers, shop, 'first.svg', SVG, cam=1)
    upload(client, auth_headers, shop, 'second.png', PNG)
    before = rows(test_db_path)
    exported = client.get('/api/export/database', headers=auth_headers)
    assert exported.status_code == 200 and exported.headers['content-type'] == 'application/zip'
    assert 'cam_tracking_backup.zip' in exported.headers['content-disposition']
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        assert set(archive.namelist()) == {'cam_tracking.db', *('drawings/' + r['stored_name'] for r in before)}
        for row in before:
            assert hashlib.sha256(archive.read('drawings/' + row['stored_name'])).hexdigest() == row['sha256']
    upload(client, auth_headers, shop, 'changed.dxf', DXF)
    response = client.post('/api/import/database', headers=auth_headers,
                           files={'file': ('backup.zip', exported.content)})
    assert response.status_code == 200, response.text
    assert response.json()['drawings_restored'] == 2 and response.json()['drawings_missing'] == 0
    assert Path(response.json()['backup_created']).exists()
    assert list(drawings_dir().parent.glob('drawings.backup.*'))
    assert rows(test_db_path) == before
    for row in before:
        assert hashlib.sha256((drawings_dir() / row['stored_name']).read_bytes()).hexdigest() == row['sha256']
    assert len(list(drawings_dir().iterdir())) == 2


@pytest.mark.parametrize('attack', ['traversal', 'absolute', 'unexpected', 'missing-db', 'oversize',
                                   'duplicate', 'symlink', 'directory', 'invalid-db', 'backslash'])
def test_rejects_malicious_zips_without_changes(client, auth_headers, shop, test_db_path, monkeypatch, attack):
    monkeypatch.setattr(config, 'DEMO_MODE', False)
    drawing = upload(client, auth_headers, shop).json()
    before = rows(test_db_path)
    exported = client.get('/api/export/database', headers=auth_headers)
    with zipfile.ZipFile(io.BytesIO(exported.content)) as original:
        db_bytes = original.read('cam_tracking.db')
    output = io.BytesIO()
    name = 'drawings/1-2-' + 'a' * 32 + '.png'
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        if attack != 'missing-db':
            archive.writestr('cam_tracking.db', b'not SQLite' if attack == 'invalid-db' else db_bytes)
        if attack == 'traversal': archive.writestr('../evil.png', PNG)
        elif attack == 'absolute': archive.writestr('/evil.png', PNG)
        elif attack == 'unexpected': archive.writestr('evil.png', PNG)
        elif attack == 'oversize': archive.writestr(name, b'x' * (20 * 1024 * 1024 + 1))
        elif attack == 'duplicate':
            archive.writestr(name, PNG)
            with pytest.warns(UserWarning): archive.writestr(name, PNG)
        elif attack == 'symlink':
            member = zipfile.ZipInfo(name)
            member.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(member, '../../outside')
        elif attack == 'directory': archive.writestr('drawings/nested/', '')
        elif attack == 'backslash': archive.writestr('drawings\\evil.png', PNG)
    response = client.post('/api/import/database', headers=auth_headers, files={'file': ('bad.zip', output.getvalue())})
    assert response.status_code == 400, response.text
    assert rows(test_db_path) == before and client.get(drawing['url']).content == PNG
    assert not list(drawings_dir().parent.glob('*.backup.*'))
    assert list(drawings_dir().iterdir()) == [drawings_dir() / before[0]['stored_name']]


def test_bare_database_restore_preserves_drawings_and_reports_missing(client, auth_headers, shop, test_db_path, monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', False)
    upload(client, auth_headers, shop)
    exported = client.get('/api/export/database', headers=auth_headers)
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        database = archive.read('cam_tracking.db')
    path = drawings_dir() / rows(test_db_path)[0]['stored_name']
    sentinel = drawings_dir() / 'keep.txt'
    sentinel.write_text('keep')
    for present in (True, False):
        if not present: path.unlink()
        response = client.post('/api/import/database', headers=auth_headers, files={'file': ('old.sqlite3', database)})
        assert response.status_code == 200, response.text
        assert response.json()['drawings_missing'] == (0 if present else 1)
        assert response.json()['drawings_restored'] == 0
        assert sentinel.read_text() == 'keep' and path.exists() == present
        assert client.get(f'/api/jobs/{shop}/drawings').json()[0]['file_missing'] == (not present)


def test_import_stream_caps(client, auth_headers, shop, monkeypatch):
    import app.routers.system as system
    monkeypatch.setattr(config, 'DEMO_MODE', False)
    monkeypatch.setattr(system, 'MAX_IMPORT_BYTES', 100)
    monkeypatch.setattr(config, 'MAX_ZIP_IMPORT_BYTES', 100)
    for suffix in ('db', 'zip'):
        response = client.post('/api/import/database', headers=auth_headers, files={'file': ('large.' + suffix, b'x' * 101)})
        assert response.status_code == 413


def test_migration_creates_drawings_idempotently(test_db_path):
    with sqlite3.connect(test_db_path) as db:
        db.execute('DROP TABLE cam_drawings')
    migrate_database(test_db_path)
    migrate_database(test_db_path)
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('SELECT COUNT(*) FROM cam_drawings').fetchone()[0] == 0
        assert len(db.execute('PRAGMA table_info(cam_drawings)').fetchall()) == 11


def test_demo_drawings_seed_and_reset_cleanup(client, test_db_path, monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    seed_demo(test_db_path)
    seeded = rows(test_db_path)
    assert {row['kind'] for row in seeded} == {'svg', 'png', 'pdf'}
    assert all((drawings_dir() / row['stored_name']).is_file() for row in seeded)
    scenario = client.get('/api/demo/tour-scenario').json()['replacement']
    resolved = client.post('/api/resolve-entry', json={'entry': scenario['display_id']}).json()['cam_item']
    assert resolved['drawing'] is not None
    cams = client.get(f"/api/jobs/{scenario['job_id']}").json()['cam_items']
    assert any(c['drawing'] is None for c in cams)
    innocent = drawings_dir() / 'keep.txt'
    innocent.write_text('not a drawing')
    stray = drawings_dir() / ('1-1-' + 'f' * 32 + '.bin')
    stray.write_bytes(DXF)
    for reset in (False, True):
        if reset:
            token = client.post('/api/auth/demo-login').json()['token']
            assert client.post('/api/demo/reset', headers={'Authorization': 'Bearer ' + token}).status_code == 200
        else:
            seed_demo(test_db_path)
        current = rows(test_db_path)
        assert len(current) == 3 and len({r['stored_name'] for r in current}) == 3
        assert {p.name for p in drawings_dir().iterdir()} == {'keep.txt', *(r['stored_name'] for r in current)}
        assert not stray.exists() and innocent.read_text() == 'not a drawing'


def test_job_deletion_removes_only_its_drawings(client, auth_headers, shop, test_db_path):
    upload(client, auth_headers, shop)
    old = drawings_dir() / rows(test_db_path)[0]['stored_name']
    other = client.post('/api/jobs', headers=auth_headers, json={'s_number': '9902'}).json()['id']
    client.post('/api/cam-items/bulk', headers=auth_headers, json={'job_id': other, 'num_sets': 1, 'cams': [{'cam_no': 1}]})
    second = upload(client, auth_headers, other, cam=1).json()
    assert client.delete(f'/api/jobs/{shop}', headers=auth_headers).status_code == 200
    assert not old.exists() and len(rows(test_db_path)) == 1
    assert client.get(second['url']).content == PNG


def test_drawings_directory_resolves_at_call_time(monkeypatch, tmp_path):
    monkeypatch.delenv('CAM_DRAWINGS_DIR', raising=False)
    monkeypatch.setattr(config, 'DATABASE_PATH', str(tmp_path / 'first' / 'data.db'))
    assert drawings_dir() == tmp_path / 'first' / 'drawings'
    monkeypatch.setattr(config, 'DATABASE_PATH', str(tmp_path / 'second' / 'data.db'))
    assert drawings_dir() == tmp_path / 'second' / 'drawings'
    monkeypatch.setenv('CAM_DRAWINGS_DIR', str(tmp_path / 'custom'))
    assert drawings_dir() == tmp_path / 'custom'


def test_zip_restore_accepts_database_larger_than_drawing_cap(client, auth_headers, shop, test_db_path, monkeypatch):
    """The 20 MB cap is per drawing; the archived database has the 100 MB database cap."""
    monkeypatch.setattr(config, 'DEMO_MODE', False)
    upload(client, auth_headers, shop)
    with sqlite3.connect(test_db_path) as db:
        db.execute('CREATE TABLE padding (blob BLOB)')
        db.execute('INSERT INTO padding VALUES (zeroblob(?))', (21 * 1024 * 1024,))
    exported = client.get('/api/export/database', headers=auth_headers)
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        assert archive.getinfo('cam_tracking.db').file_size > config.MAX_DRAWING_BYTES
    response = client.post('/api/import/database', headers=auth_headers,
                           files={'file': ('backup.zip', exported.content)})
    assert response.status_code == 200, response.text
    assert response.json()['drawings_restored'] == 1



def test_upload_refused_in_demo_mode(client, auth_headers, shop, monkeypatch):
    """Public demo: every visitor gets an admin session, so uploads must be off."""
    import config
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    response = upload(client, auth_headers, shop)
    assert response.status_code == 403
    monkeypatch.setattr(config, 'DEMO_MODE', False)
    assert upload(client, auth_headers, shop).status_code == 200
