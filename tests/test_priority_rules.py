"""The public explanation stays tied to the live score calculation."""
from itertools import product
from pathlib import Path
import re
import sqlite3

import pytest
from pydantic import TypeAdapter

import config
from app.schemas import PriorityModifier
from business_logic import calculate_priority


ROOT = Path(__file__).resolve().parents[1]
BASELINE = dict(available_sets=2, refill_count=0, priority_level='low')
RULE_INPUTS = {
    'all_in_sharpen': {'all_in_sharpen': True},
    'no_cabinet_with_active_set': {'no_cabinet_with_active_set': True, 'available_sets': 0},
    'no_sets_ready': {'available_sets': 0},
    'one_set_ready': {'available_sets': 1},
    'has_blocked_position': {'has_blocked_position': True},
    'refill_count': {'refill_count': 3},
}


def test_public_priority_rules_levels_and_modifier(client):
    response = client.get('/api/priority-rules')
    assert response.status_code == 200
    rules = response.json()
    assert rules['levels'] == [
        {'key': key, 'label': config.PRIORITY_LABELS[key], 'points': points}
        for key, points in sorted(config.PRIORITY_VALUES.items(), key=lambda item: item[1])
    ]
    constraint = TypeAdapter(PriorityModifier).json_schema()
    assert rules['modifier'] == {'min': 0, 'max': 100}
    assert rules['modifier'] == {'min': constraint['minimum'], 'max': constraint['maximum']}
    assert rules['mutually_exclusive'] == [['no_sets_ready', 'one_set_ready']]
    emergency_rules = [rule for rule in rules['boosts'] if rule['key'] in rules['emergency_keys']]
    assert len(emergency_rules) == 2
    assert {rule['points'] for rule in emergency_rules} == {rules['emergency_points']} == {1000}


@pytest.mark.parametrize('key', RULE_INPUTS)
def test_every_published_boost_fires_with_its_exact_points(client, key):
    rules = client.get('/api/priority-rules').json()
    assert {rule['key'] for rule in rules['boosts']} == set(RULE_INPUTS)
    rule = next(rule for rule in rules['boosts'] if rule['key'] == key)
    baseline_inputs = BASELINE | ({'available_sets': 0} if key == 'no_cabinet_with_active_set' else {})
    baseline = calculate_priority(**baseline_inputs)
    actual = calculate_priority(**(BASELINE | RULE_INPUTS[key]))
    assert actual[1] - baseline[1] == rule['points']
    expected = [{'label': rule['label'], 'points': rule['points']}] + baseline[3]['boosts']
    assert actual[3]['boosts'] == expected
    assert rule['condition']


def test_published_boosts_cover_every_calculated_label_and_set_pair_is_exclusive(client):
    rules = client.get('/api/priority-rules').json()
    labels = set()
    set_pair = {rule['label'] for rule in rules['boosts']
                if rule['key'] in rules['mutually_exclusive'][0]}
    for sets, refill, sharpen, no_cabinet, blocked in product(
            (0, 1, 2, 3), (0, 1, 2, 3, 4), (False, True), (False, True), (False, True)):
        breakdown = calculate_priority(sets, refill, 'low', sharpen, no_cabinet, blocked)[3]
        applied = {boost['label'] for boost in breakdown['boosts']}
        assert len(applied & set_pair) <= 1
        labels.update(applied)
    assert labels == {rule['label'] for rule in rules['boosts']}


def test_examples_recalculate_inputs_and_match_admin_text(client):
    examples = client.get('/api/priority-rules').json()['examples']
    assert len(examples) == 4
    for example in examples:
        _, score, _, breakdown = calculate_priority(**example['inputs'])
        assert example['name'] and example['description']
        assert example['score'] == score
        assert example['breakdown'] == breakdown
        parts = [f"{breakdown['level']} Priority Level", f"{breakdown['modifier']} Top 5 Modifier"]
        parts += [f'{boost["points"]} "{boost["label"]}"' for boost in breakdown['boosts']]
        assert example['text'] == ' + '.join(parts) + f' = {score}'
        assert example['text'] == ''.join(segment['text'] for segment in example['segments'])
    assert examples[1]['text'] == '0 Priority Level + 60 Top 5 Modifier + 1 "one set ready" = 61'


def test_breakdown_segments_mark_each_kind_of_term(client):
    examples = {example['name']: example for example in client.get('/api/priority-rules').json()['examples']}
    assert examples['Low, Top 5 Modifier']['segments'] == [
        {'kind': 'level', 'text': '0 Priority Level'}, {'kind': 'op', 'text': ' + '},
        {'kind': 'modifier', 'text': '60 Top 5 Modifier'}, {'kind': 'op', 'text': ' + '},
        {'kind': 'boost', 'text': '1 "one set ready"'}, {'kind': 'op', 'text': ' = '},
        {'kind': 'score', 'text': '61'}]
    blocked = examples['Urgent, blocked position']
    assert blocked['text'] == '3 Priority Level + 0 Top 5 Modifier + 2 "no sets ready" + 1000 "blocked cam position" = 1005'
    assert [segment['kind'] for segment in blocked['segments'] if segment['kind'] != 'op'] == [
        'level', 'modifier', 'boost', 'emergency', 'score']


def test_admin_rows_share_the_example_text_formatter(client, auth_headers, test_db_path):
    with sqlite3.connect(test_db_path) as db:
        job_id = db.execute("""INSERT INTO jobs (s_number, priority_level, priority_modifier)
                               VALUES ('9001', 'low', 60)""").lastrowid
        db.executemany("""INSERT INTO cam_items (job_id, set_no, cam_no, status_station)
                          VALUES (?, ?, 1, ?)""", [(job_id, 1, 'cabinet'), (job_id, 2, 'sharpen')])
    example = client.get('/api/priority-rules').json()['examples'][1]
    row = client.get('/api/top5', headers=auth_headers).json()['top5'][0]
    assert row['score_breakdown'] == example['breakdown']
    assert row['priority_score'] == example['score']
    assert row['score_breakdown_text'] == example['text']
    assert row['score_breakdown_segments'] == example['segments']


@pytest.mark.parametrize('inputs,expected', [
    ({}, (0, 0, 'Low', {'level': 0, 'modifier': 0, 'boosts': []})),
    ({'available_sets': 1, 'priority_level': 'medium'},
     (1, 2, 'Medium', {'level': 1, 'modifier': 0, 'boosts': [{'label': 'one set ready', 'points': 1}]})),
    ({'available_sets': 0, 'priority_level': 'high'},
     (2, 4, 'High', {'level': 2, 'modifier': 0, 'boosts': [{'label': 'no sets ready', 'points': 2}]})),
    ({'available_sets': 0, 'refill_count': 3, 'priority_level': 'top',
      'no_cabinet_with_active_set': True, 'priority_modifier': 100},
     (4, 109, 'Top', {'level': 4, 'modifier': 100, 'boosts': [
         {'label': 'no cabinet stock with active set', 'points': 2},
         {'label': 'no sets ready', 'points': 2}, {'label': '3 or more tools in Refill', 'points': 1}]})),
    ({'available_sets': 1, 'refill_count': 3, 'priority_level': 'urgent', 'priority_modifier': 7},
     (3, 12, 'Urgent', {'level': 3, 'modifier': 7, 'boosts': [
         {'label': 'one set ready', 'points': 1}, {'label': '3 or more tools in Refill', 'points': 1}]})),
    ({'refill_count': 2, 'priority_level': 'high', 'priority_modifier': 25},
     (2, 27, 'High', {'level': 2, 'modifier': 25, 'boosts': []})),
    ({'all_in_sharpen': True},
     (0, 1000, 'Low', {'level': 0, 'modifier': 0, 'boosts': [{'label': 'all tools in Sharpen', 'points': 1000}]})),
    ({'available_sets': 0, 'priority_level': 'urgent', 'has_blocked_position': True},
     (3, 1005, 'Urgent', {'level': 3, 'modifier': 0, 'boosts': [
         {'label': 'no sets ready', 'points': 2}, {'label': 'blocked cam position', 'points': 1000}]})),
    ({'available_sets': 0, 'refill_count': 3, 'priority_level': 'top', 'all_in_sharpen': True,
      'no_cabinet_with_active_set': True, 'has_blocked_position': True, 'priority_modifier': 100},
     (4, 2109, 'Top', {'level': 4, 'modifier': 100, 'boosts': [
         {'label': 'all tools in Sharpen', 'points': 1000},
         {'label': 'no cabinet stock with active set', 'points': 2},
         {'label': 'no sets ready', 'points': 2}, {'label': 'blocked cam position', 'points': 1000},
         {'label': '3 or more tools in Refill', 'points': 1}]})),
    ({'priority_level': 'unknown'}, (0, 0, 'Low', {'level': 0, 'modifier': 0, 'boosts': []})),
])
def test_priority_regression_literal_results(inputs, expected):
    assert calculate_priority(**(BASELINE | inputs)) == expected


def test_help_page_has_all_sections_and_no_hard_coded_emergency_points(client):
    response = client.get('/static/priority-help.html')
    assert response.status_code == 200
    ids = re.findall(r'<h2\b[^>]*\bid="([^"]+)"', response.text)
    assert ids == ['purpose', 'formula', 'level', 'modifier', 'boosts', 'emergencies', 'top5', 'examples', 'where']
    assert '1000' not in (ROOT / 'static/priority-help.html').read_text()


def test_hot_list_and_admin_link_to_priority_help():
    hot_list = (ROOT / 'static/hot-list.html').read_text()
    admin = (ROOT / 'static/admin.html').read_text()
    assert 'href="/static/priority-help.html"' in hot_list
    assert re.search(r'<a\b(?=[^>]*\bid="priorityHelpLink")(?=[^>]*\bhref="/static/priority-help.html")[^>]*>', admin)


def test_tour_uses_priority_rules_without_navigating_to_help():
    tour = (ROOT / 'static/js/tour.js').read_text()
    assert 'priority-help' not in tour
    assert '/api/priority-rules' not in tour
    assert 'API.priorityRules()' in tour


def test_color_key_has_one_home_and_shows_on_hot_list_top5_and_help():
    ui = (ROOT / 'static/js/ui.js').read_text()
    for kind, text in [('level', 'Priority Level'), ('modifier', 'Top 5 Modifier'),
                       ('boost', '"automatic boost rule"'), ('emergency', 'emergency boost'), ('score', 'Score')]:
        assert f"['{kind}', '{text}']" in ui
    pages = {name: (ROOT / f'static/{name}').read_text() for name in ('hot-list.html', 'admin.html', 'priority-help.html')}
    for name, html in pages.items():
        assert 'U.colorKey(' in html, name
        assert 'kw-legend' not in html, f'{name} copies the key markup instead of using UI.colorKey'
    hot = pages['hot-list.html']
    assert hot.index('id="hotListColorKey"') < hot.index('id="hotList"')
    assert 'U.colorKey({ withLink: true })' in hot
    admin = pages['admin.html']
    assert admin.index('id="top5ColorKey"') < admin.index('id="top5Table"')
