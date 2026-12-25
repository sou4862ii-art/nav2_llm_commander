"""日本語の指示を受け取り、Nav2 でロボットを順に走らせる対話型のノード.

使い方: ros2 run nav2_llm_commander commander
パラメータ:
  set_initial_pose (bool, 既定 true)  起動時に places.yaml の initial_pose を設定する
  sim              (bool, 既定 false) ノードの時刻に /clock を使う(通常は不要)
  provider         (string, 既定 auto) 使う LLM。auto / anthropic / openai
  model            (string, 既定 auto) 使うモデル。auto なら軽量なものを自動選択
  places_file      (string)            場所の定義ファイル。省略時は同梱の places.yaml
環境変数:
  ANTHROPIC_API_KEY  Claude API のキー(sk-ant- で始まる)
  OPENAI_API_KEY     OpenAI API のキー
  どちらかが設定されていれば LLM で解釈する。なければ簡易な文字列一致で動く
"""
import time

import rclpy
from lifecycle_msgs.srv import GetState
from nav2_msgs.srv import ManageLifecycleNodes
from nav2_simple_commander.robot_navigator import BasicNavigator, TaskResult
from rclpy.parameter import Parameter

from .interpreter import ANTHROPIC, interpret, resolve_llm
from .places import default_places_file, load_places, make_pose


def _node_state(nav, node, timeout=2.0):
    """ノードのライフサイクル状態を返す。動いていなければ None、返事がなければ unknown."""
    client = nav.create_client(GetState, f'{node}/get_state')
    try:
        if not client.wait_for_service(timeout_sec=timeout):
            return None
        future = client.call_async(GetState.Request())
        rclpy.spin_until_future_complete(nav, future, timeout_sec=timeout)
        result = future.result()
        return result.current_state.label if result else 'unknown'
    finally:
        nav.destroy_client(client)


def _set_initial_pose(nav, pose, timeout=90.0):
    """初期位置を、位置推定(AMCL)に届いたと確認できるまで送る.

    起動の直後は、送った初期位置や状態の問い合わせの返事が失われることがある。
    1回ごとに時間を区切り、届くまでやり直す。
    """
    deadline = time.monotonic() + timeout
    state = None
    while time.monotonic() < deadline:
        state = _node_state(nav, 'amcl')
        if state != 'active':
            time.sleep(1.0)
            continue
        nav.setInitialPose(pose)
        resend = time.monotonic() + 3.0
        while time.monotonic() < resend:
            rclpy.spin_once(nav, timeout_sec=0.2)
            if nav.initial_pose_received:
                return True
    if state is None:
        print('Nav2 が見つかりません。先にシミュレーションを起動してください。')
    else:
        print(f'初期位置を設定できませんでした(位置推定の状態: {state})。'
              'シミュレーションごと起動し直してください。')
    return False


def _manage_navigation(nav, command, timeout=120.0):
    """ナビゲーション側のライフサイクルマネージャに命令を送る."""
    client = nav.create_client(ManageLifecycleNodes,
                               'lifecycle_manager_navigation/manage_nodes')
    try:
        if not client.wait_for_service(timeout_sec=5.0):
            return False
        request = ManageLifecycleNodes.Request()
        request.command = command
        future = client.call_async(request)
        rclpy.spin_until_future_complete(nav, future, timeout_sec=timeout)
        result = future.result()
        return bool(result and result.success)
    finally:
        nav.destroy_client(client)


def _wait_navigation_active(nav, patience=20.0):
    """ナビゲーションが使える状態になるまで待つ。必要なら起動し直す.

    Nav2 は、起動から一定時間(既定 60 秒)のうちに初期位置が与えられないと、
    ナビゲーション側の起動を打ち切る。その場合は RESET → STARTUP でやり直す。
    """
    deadline = time.monotonic() + patience
    state = None
    while time.monotonic() < deadline:
        state = _node_state(nav, 'bt_navigator')
        if state == 'active':
            return True
        time.sleep(1.0)
    if state is None:
        print('Nav2 が見つかりません。先にシミュレーションを起動してください。')
        return False
    print(f'ナビゲーションが起動していません(状態: {state})。起動し直します...')
    _manage_navigation(nav, ManageLifecycleNodes.Request.RESET)
    if not _manage_navigation(nav, ManageLifecycleNodes.Request.STARTUP):
        print('ナビゲーションを起動できませんでした。シミュレーションごと起動し直してください。')
        return False
    for _ in range(30):
        if _node_state(nav, 'bt_navigator') == 'active':
            return True
        time.sleep(1.0)
    print('ナビゲーションが有効になりません。シミュレーションごと起動し直してください。')
    return False


def _show_places(places):
    print('行ける場所:')
    pillars = set()
    for pid, p in places.items():
        if p.get('group') == 'pillar':
            pillars.add(pid.split('_')[0].replace('pillar', ''))
            continue
        print(f'  {p.get("label", pid)}  (id: {pid}, x={p["x"]}, y={p["y"]})')
    if pillars:
        numbers = '、'.join(sorted(pillars, key=int))
        print(f'  柱 {numbers} の 西・東・北・南  (例: 柱3の東、5番の柱の北側)')


def _drive(nav, cfg, places, route):
    """場所を順に訪れる。途中で失敗したら残りは中止する."""
    frame = cfg.get('frame_id', 'map')
    for i, pid in enumerate(route, 1):
        p = places[pid]
        label = p.get('label', pid)
        print(f'[{i}/{len(route)}] {label} へ向かいます')
        goal = make_pose(p['x'], p['y'], p.get('yaw_deg', 0.0), frame,
                         nav.get_clock().now().to_msg())
        nav.goToPose(goal)
        last = 0.0
        try:
            while not nav.isTaskComplete():
                fb = nav.getFeedback()
                if fb is not None and time.monotonic() - last > 2.0:
                    print(f'    残り {fb.distance_remaining:.2f} m')
                    last = time.monotonic()
        except KeyboardInterrupt:
            nav.cancelTask()
            print('    中断しました')
            return False
        result = nav.getResult()
        if result == TaskResult.SUCCEEDED:
            print(f'    {label} に到着しました')
        else:
            reason = '取り消されました' if result == TaskResult.CANCELED else '到着できませんでした'
            print(f'    {label} には{reason}。残りの移動を中止します')
            return False
    return True


def main():
    rclpy.init()
    nav = BasicNavigator()
    nav.declare_parameter('set_initial_pose', True)
    nav.declare_parameter('sim', False)
    nav.declare_parameter('provider', 'auto')
    nav.declare_parameter('model', 'auto')
    nav.declare_parameter('places_file', '')
    if nav.get_parameter('sim').value:
        nav.set_parameters([Parameter('use_sim_time', Parameter.Type.BOOL, True)])

    path = nav.get_parameter('places_file').value or default_places_file()
    cfg, places = load_places(path)
    model = nav.get_parameter('model').value
    provider, api_key, llm_note = resolve_llm(provider=nav.get_parameter('provider').value)

    if nav.get_parameter('set_initial_pose').value:
        ip = cfg.get('initial_pose', {'x': 0.0, 'y': 0.0, 'yaw_deg': 0.0})
        pose = make_pose(ip['x'], ip['y'], ip.get('yaw_deg', 0.0),
                         cfg.get('frame_id', 'map'), nav.get_clock().now().to_msg())
        print('位置推定の起動を待ち、初期位置を設定しています...')
        if not _set_initial_pose(nav, pose):
            nav.destroy_node()
            rclpy.shutdown()
            return
    else:
        print('初期位置は設定済みとして扱います。')
    print('ナビゲーションの起動を待っています...')
    if not _wait_navigation_active(nav):
        nav.destroy_node()
        rclpy.shutdown()
        return

    print('準備ができました。')
    if llm_note:
        print('注意: ' + llm_note)
    if provider:
        name = 'Claude API' if provider == ANTHROPIC else 'OpenAI API'
        print(f'解釈の方法: LLM({name}、モデル: {model})')
    else:
        print('解釈の方法: 簡易な文字列一致(API キーが未設定)')
    _show_places(places)
    print('指示の例: 「柱3の東へ行ってから入口に戻って」  「一覧」で場所を表示、「終了」で終わります。')

    history = []  # LLM とのやり取り。聞き返しに答えられるように渡す
    try:
        while True:
            try:
                text = input('指示> ').strip()
            except EOFError:
                break
            if not text:
                continue
            if text in ('終了', 'exit', 'quit', 'q'):
                break
            if text in ('一覧', 'list'):
                _show_places(places)
                continue
            result = interpret(text, places, provider, api_key, model, history=history)
            if result['note']:
                print('  (' + result['note'] + ')')
            if result['reply']:
                print('  ' + result['reply'])
            route = result['route']
            if not route:
                continue
            labels = ' → '.join(places[r].get('label', r) for r in route)
            print(f'  経路: {labels}  [{result["source"]}]')
            _drive(nav, cfg, places, route)
    except KeyboardInterrupt:
        print()
    finally:
        # Nav2 本体は止めない(nav.lifecycleShutdown() は呼ばない)
        nav.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
