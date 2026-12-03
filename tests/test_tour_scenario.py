"""The hands-on story uses real, currently available shop tooling."""
import sqlite3

import pytest

import config
from seed_demo import seed_demo


@pytest.fixture
def tour_shop(client, test_db_path, monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    seed_demo(test_db_path)
    scenario = client.get('/api/demo/tour-scenario').json()
    login = client.post('/api/auth/login', json={'pin': '6101'})
    assert login.status_code == 200
    assert login.json()['user']['display_name'] == 'Luis'
    assert login.json()['user']['role'] == 'user'
    return scenario, {'Authorization': 'Bearer ' + login.json()['token']}


def test_tour_scenario_fresh_seed_has_valid_pair_and_separate_sharpen_set(client, tour_shop, test_db_path):
    scenario, _ = tour_shop
    assert scenario['available']
    cam, whole = scenario['replacement'], scenario['sharpening_set']
    assert cam['job_id'] != whole['job_id']
    with sqlite3.connect(test_db_path) as db:
        original = db.execute('SELECT job_id, set_no, die_position, status_station FROM cam_items WHERE id = ?', (cam['id'],)).fetchone()
        paired = db.execute('SELECT job_id, set_no, die_position, status_station FROM cam_items WHERE id = ?', (cam['paired_cam_id'],)).fetchone()
        assert original[3] == 'cabinet' and paired[3] == 'active'
        assert original[0] == paired[0] and original[1] != paired[1] and original[2] == paired[2]
        assert db.execute("SELECT COUNT(*) FROM cam_items WHERE job_id = ? AND set_no = ? AND status_station = 'sharpen'", (whole['job_id'], whole['set_no'])).fetchone()[0] == len(whole['cam_ids']) > 0
    for item in (cam, whole):
        resolved = client.post('/api/resolve-entry', json={'entry': item['display_id']}).json()
        assert resolved['status'] == 'exact'
        assert resolved['cam_item']['job_id'] == item['job_id']


def test_tour_scenario_404_outside_demo(client, monkeypatch):
    monkeypatch.setattr(config, 'DEMO_MODE', False)
    assert client.get('/api/demo/tour-scenario').status_code == 404


def test_tour_scenario_replacement_api_move_auto_bumps(client, tour_shop, test_db_path):
    scenario, headers = tour_shop
    cam = scenario['replacement']
    result = client.post('/api/moves', headers=headers, json={'cam_item_id': cam['id'], 'to_station': 'active'})
    assert result.status_code == 200, result.text
    assert result.json()['auto_bumped']['cam_item_id'] == cam['paired_cam_id']
    with sqlite3.connect(test_db_path) as db:
        assert db.execute('SELECT status_station FROM cam_items WHERE id = ?', (cam['paired_cam_id'],)).fetchone()[0] == 'sharpen'


def test_tour_scenario_sharpen_set_to_cabinet_with_0015(client, tour_shop, test_db_path):
    scenario, headers = tour_shop
    whole = scenario['sharpening_set']
    result = client.post('/api/moves/set', headers=headers, json={
        'job_id': whole['job_id'], 'set_no': whole['set_no'], 'to_station': 'cabinet',
        'material_removed': {str(cid): .015 for cid in whole['cam_ids']}})
    assert result.status_code == 200, result.text
    assert len(result.json()['moved']) == len(whole['cam_ids'])
    with sqlite3.connect(test_db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM cam_items WHERE job_id = ? AND set_no = ? AND status_station = 'cabinet'", (whole['job_id'], whole['set_no'])).fetchone()[0] == len(whole['cam_ids'])
        assert db.execute("SELECT COUNT(*) FROM moves WHERE batch_id = ? AND material_removed = .015", (result.json()['batch_id'],)).fetchone()[0] == len(whole['cam_ids'])


def test_tour_scenario_missing_candidates_offers_reset(client, tour_shop, test_db_path):
    with sqlite3.connect(test_db_path) as db:
        db.execute("UPDATE cam_items SET status_station = 'refill'")
    assert client.get('/api/demo/tour-scenario').json()['available'] is False
    login = client.post('/api/auth/demo-login').json()
    assert client.post('/api/demo/reset', headers={'Authorization': 'Bearer ' + login['token']}).status_code == 200
    assert client.get('/api/demo/tour-scenario').json()['available'] is True
