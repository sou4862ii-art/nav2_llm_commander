"""場所 id を1つ指定して、そこまで走らせる最小の例(LLM なし).

使い方: ros2 run nav2_llm_commander go_to east
ロボットの初期位置は、あらかじめ RViz2 の 2D Pose Estimate で設定しておく。
"""
import sys

import rclpy
from nav2_simple_commander.robot_navigator import BasicNavigator, TaskResult

from .places import default_places_file, load_places, make_pose


def main():
    cfg, places = load_places(default_places_file())
    if len(sys.argv) < 2 or sys.argv[1] not in places:
        print('使い方: ros2 run nav2_llm_commander go_to <場所id>')
        print('場所id: ' + ', '.join(places))
        return 1
    place = places[sys.argv[1]]

    rclpy.init()
    nav = BasicNavigator()
    nav.waitUntilNav2Active(localizer='bt_navigator')  # 初期位置の再設定はしない

    goal = make_pose(place['x'], place['y'], place.get('yaw_deg', 0.0),
                     cfg.get('frame_id', 'map'), nav.get_clock().now().to_msg())
    nav.goToPose(goal)
    while not nav.isTaskComplete():
        pass
    ok = nav.getResult() == TaskResult.SUCCEEDED
    print('到着しました' if ok else '到着できませんでした')
    nav.destroy_node()
    rclpy.shutdown()
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
