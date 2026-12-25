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


def test_refuses_unknown_words_instead_of_skipping_them():
    _, places = load_places(YAML)
    for text, word in (('倉庫に寄ってから北側へ行って', '倉庫'), ('北側に寄ってから倉庫へ行って', '倉庫'),
                       ('台所と北側へ行って', '台所'), ('北側と台所へ行って', '台所'),
                       ('倉庫、北側の順に行って', '倉庫'), ('北側へ行ってから会議室まで行って', '会議室'),
                       ('だいどころへ寄って北側へ', 'だいどころ'), ('キッチンへ行って入口に戻って', 'キッチン'),
                       ('北東へ行って', '北東'), ('一番北東の柱の外側へ行って', '北東'),
                       ('柱5の隣へ行ってから入口へ', '隣')):
        route, reply = keyword_plan(text, places)
        assert route == [] and f'「{word}」' in reply, (text, route, reply)


def test_natural_phrases_are_not_refused():
    _, places = load_places(YAML)
    lap = [f'pillar5_{s}' for s in ('west', 'north', 'east', 'south', 'west')]
    for text, expected in (
            ('早めに北側へ行って', ['north']), ('まず北側へ、次に東側へ、最後に入口へ戻って', ['north', 'east', 'home']),
            ('急いで奥まで行って', ['east']), ('北側の方へ行って', ['north']), ('一番奥へ行って', ['east']),
            ('柱1の東、柱4の東、柱7の東の順に行って', ['pillar1_east', 'pillar4_east', 'pillar7_east']),
            ('奥まで行って、真ん中に寄ってから帰ってきて', ['east', 'center', 'home']),
            ('柱３の東側へ行ってから元の場所に戻って', ['pillar3_east', 'home']),
            ('南北を2往復して', ['south', 'north', 'south', 'north']),
            ('了解、北側へ行って', ['north']), ('先に北側に行って、それから中央まで来て', ['north', 'center']),
            ('柱5の周りへ行って', lap), ('番号順に行って、奇数番の柱へ', [f'pillar{n}_west' for n in (1, 3, 5, 7, 9)])):
        assert keyword_plan(text, places)[0] == expected, (text, keyword_plan(text, places))


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    for t in tests:
        t()
        print('ok ', t.__name__)
    print(f'{len(tests)} 件すべて成功')
