"""places.yaml の読み込みと、座標から PoseStamped への変換."""
import math
import os

import yaml


def default_places_file():
    """インストール先の config/places.yaml のパスを返す."""
    from ament_index_python.packages import get_package_share_directory
    return os.path.join(
        get_package_share_directory('nav2_llm_commander'), 'config', 'places.yaml')


# 柱のどちら側に止まるか: 名前 -> (表示名, x方向, y方向, 柱を向く向き[度])
SIDES = {
    'west': ('西', -1.0, 0.0, 0.0),
    'east': ('東', 1.0, 0.0, 180.0),
    'north': ('北', 0.0, 1.0, -90.0),
    'south': ('南', 0.0, -1.0, 90.0),
}


def expand_pillars(pillars):
    """柱の定義から、「柱の番号 + 方角」の停止位置を作る.

    柱 n の中心 (cx, cy) に対し、中心から offset だけ離れた東西南北の4点を、
    pillar<n>_<side> という id の場所として返す。向きは柱の方を向く。
    """
    if not pillars:
        return {}
    offset = float(pillars.get('offset', 0.55))
    default_side = pillars.get('default_side', 'west')
    if default_side not in SIDES:
        raise ValueError(f'pillars.default_side は {list(SIDES)} のいずれかにしてください')
    result = {}
    for number, center in (pillars.get('centers') or {}).items():
        n = int(number)
        cx, cy = float(center[0]), float(center[1])
        for side, (name, dx, dy, yaw) in SIDES.items():
            aliases = [f'柱{n}の{name}側', f'柱{n}の{name}', f'{n}番の柱の{name}側',
                       f'{n}番の柱の{name}', f'{n}番柱の{name}', f'柱{n}{name}']
            if side == default_side:  # 方角を省略した指示はこの側として扱う
                aliases += [f'{n}番の柱', f'{n}番柱', f'柱{n}']
            result[f'pillar{n}_{side}'] = {
                'label': f'柱{n}の{name}',
                'aliases': aliases,
                'x': round(cx + dx * offset, 3),
                'y': round(cy + dy * offset, 3),
                'yaw_deg': yaw,
                'group': 'pillar',
            }
    return result


def load_places(path):
    """YAML を読み、(設定全体, 場所の辞書) を返す."""
    with open(path, encoding='utf-8') as f:
        cfg = yaml.safe_load(f)
    places = dict(cfg.get('places') or {})
    for pid, place in expand_pillars(cfg.get('pillars')).items():
        places.setdefault(pid, place)  # places に同じ id があれば、そちらを優先する
    if not places:
        raise ValueError(f'{path} に places がありません')
    for pid, p in places.items():
        for key in ('x', 'y'):
            if key not in p:
                raise ValueError(f'場所 {pid} に {key} がありません')
    return cfg, places


def make_pose(x, y, yaw_deg, frame_id, stamp):
    """平面上の位置と向きから PoseStamped を作る."""
    from geometry_msgs.msg import PoseStamped
    yaw = math.radians(float(yaw_deg))
    pose = PoseStamped()
    pose.header.frame_id = frame_id
    pose.header.stamp = stamp
    pose.pose.position.x = float(x)
    pose.pose.position.y = float(y)
    pose.pose.orientation.z = math.sin(yaw / 2.0)
    pose.pose.orientation.w = math.cos(yaw / 2.0)
    return pose
