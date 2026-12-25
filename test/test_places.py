"""places.py と、柱の番号 + 方角の解釈のテスト(ROS 不要).

実行: python3 test/test_places.py  または  pytest test/
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from nav2_llm_commander.interpreter import interpret, keyword_plan, keyword_route  # noqa: E402
from nav2_llm_commander.places import expand_pillars, load_places  # noqa: E402

YAML = os.path.join(os.path.dirname(__file__), '..', 'config', 'places.yaml')


def test_expand_positions_and_heading():
    places = expand_pillars({'offset': 0.5, 'centers': {3: [1.0, 2.0]}})
    assert len(places) == 4
    east, north = places['pillar3_east'], places['pillar3_north']
    assert (east['x'], east['y'], east['yaw_deg']) == (1.5, 2.0, 180.0)   # 東側から西(柱)を向く
    assert (north['x'], north['y'], north['yaw_deg']) == (1.0, 2.5, -90.0)
    assert places['pillar3_west']['yaw_deg'] == 0.0 and places['pillar3_south']['yaw_deg'] == 90.0


def test_yaml_has_all_pillar_places():
    _, places = load_places(YAML)
    assert sum(1 for p in places.values() if p.get('group') == 'pillar') == 36
    assert {'home', 'east', 'north', 'south', 'center'} <= set(places)
    p = places['pillar1_west']
    assert (p['x'], p['y']) == (-1.65, 1.1)


def test_keyword_pillar_with_side():
    _, places = load_places(YAML)
    assert keyword_route('柱3の東へ行って', places) == ['pillar3_east']
    assert keyword_route('5番の柱の北側に行ってから、柱９の南、最後に入口', places) == [
        'pillar5_north', 'pillar9_south', 'home']


def test_keyword_pillar_without_side_uses_default():
    _, places = load_places(YAML)
    assert keyword_route('7番の柱へ', places) == ['pillar7_west']


def test_keyword_plain_direction_still_works():
    _, places = load_places(YAML)
    assert keyword_route('東側へ行って北側へ', places) == ['east', 'north']


def test_round_trips():
    _, places = load_places(YAML)
    assert keyword_route('北と南を2往復して、入口に戻って', places) == [
        'north', 'south', 'north', 'south', 'home']
    assert keyword_route('入口に寄ってから東と中央を三往復', places) == ['home'] + ['east', 'center'] * 3
    assert keyword_route('北側まで２往復', places) == ['north', 'home', 'north', 'home']


def test_pillar_groups():
    _, places = load_places(YAML)
    assert keyword_route('奇数番の柱を番号順に回って', places) == [
        f'pillar{n}_west' for n in (1, 3, 5, 7, 9)]
    assert keyword_route('偶数番の柱を回って入口へ', places) == [
        f'pillar{n}_west' for n in (2, 4, 6, 8)] + ['home']
    assert len(keyword_route('全部の柱を回って', places)) == 9


def test_around_pillar():
    _, places = load_places(YAML)
    lap = [f'pillar5_{s}' for s in ('west', 'north', 'east', 'south', 'west')]
    assert keyword_route('柱5の周りを一周して', places) == lap
    assert keyword_route('5番の柱の周りを2周して入口へ', places) == lap + lap[1:] + ['home']


def test_laps_of_places():
    _, places = load_places(YAML)
    assert keyword_route('北側、東側、南側を2周して', places) == ['north', 'east', 'south'] * 2


def test_refuses_unknown_pillar_negative_and_too_long():
    _, places = load_places(YAML)
    for text in ('柱10へ行って', '柱10の東へ行って', '15番の柱へ', '東側には行かず、北側だけ行って',
                 '北と南を50往復して'):
        route, reply = keyword_plan(text, places)
        assert route == [] and reply, text
    assert '柱10' in interpret('柱10の東へ行って', places)['reply']


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    for t in tests:
        t()
        print('ok ', t.__name__)
    print(f'{len(tests)} 件すべて成功')
