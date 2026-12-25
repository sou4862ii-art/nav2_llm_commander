# nav2_llm_commander

日本語の指示を LLM(Claude API または OpenAI API)で「場所の並び」に変換し、Nav2 でロボットを順に走らせる ROS 2 のデモです。
TurtleBot3 のシミュレーション(Gazebo)上で動きます。

![「柱5の周りを一周して」「台所へ行って」「入口に戻って」の実行画面](docs/demo.gif)

「柱5の周りを一周して」→ 登録にない「台所へ行って」は走らずに断る →「入口に戻って」。
上がコマンダー、左下が Gazebo、右下が RViz の画面です。待ち時間を省き、走行中は早送りにしています。

あいまいな指示には聞き返し、答えを受けて走ります。

```
指示> 一番北東の柱の外側へ行って
  一番北東の柱（柱3）の外側は、北側と東側のどちらですか？
指示> 北側
  柱3の北側へ向かいます。
  経路: 柱3の北  [openai:gpt-6-luna]
[1/1] 柱3の北 へ向かいます
    残り 0.57 m
    残り 0.32 m
    柱3の北 に到着しました
```

(シミュレーションでの実際の出力。ログの一部を省略)

## 構成

```
利用者の指示(日本語)
      │
      ▼
interpreter.py  ── LLM の API ──▶ {"route": ["north", "home"], "reply": "..."}
      │            (失敗時は文字列一致に切り替え)
      │  登録済みの場所 id かどうかを検証
      ▼
commander.py    ── Nav2 Simple Commander ──▶ NavigateToPose アクション
      │
      ▼
Nav2(経路計画・障害物回避) ──▶ /cmd_vel ──▶ Gazebo 上の TurtleBot3
```

| ファイル | 役割 |
|---|---|
| `config/places.yaml` | 行き先の定義(id、表示名、別名、座標、向き)と、柱の定義 |
| `nav2_llm_commander/interpreter.py` | 指示文を場所 id の並びに変換する。ROS に依存しない |
| `nav2_llm_commander/commander.py` | 対話型のノード。解釈結果を Nav2 に渡して順に走らせる |
| `nav2_llm_commander/go_to.py` | 場所 id を1つ指定して走らせる最小の例(LLM なし) |
| `nav2_llm_commander/places.py` | YAML の読み込みと PoseStamped への変換 |
| `try_interpret.py` | 解釈だけを試すスクリプト(ROS 不要) |
| `test/test_interpreter.py` | 解釈部分の単体テスト(ROS も通信も不要) |
| `test/test_places.py` | 柱の停止位置の生成と解釈のテスト |

## 設計上の考え方

- **LLM には行き先の選択だけを任せる。** 返させるのは登録済みの場所 id の並びだけで、座標や速度は扱わせない。経路計画と障害物回避は Nav2 が担当する。
- **LLM の出力は必ず検証する。** 未登録の id が1つでも混じれば全体を破棄し、走らずに理由を伝える。訪れる場所が上限(20か所)を超えるときも、途中で切らずに断る。
- **聞き返しに答えられる。** 直前3回分のやり取りを LLM に渡すので、LLM が「北側と東側のどちらですか?」と聞き返したとき、「北側」とだけ答えれば通じる。
- **LLM を差し替えられる。** Claude API と OpenAI API のどちらでも動く。API キーの種類で自動的に切り替わる。
- **Nav2 の起動の失敗から自動で復帰する。** 初期位置の設定が遅れてナビゲーション側の起動が打ち切られていた場合、ライフサイクルマネージャに RESET と STARTUP を送ってやり直す。
- **LLM がなくても動く。** API キーが未設定、または通信に失敗した場合は、文字列の一致による簡易な解釈に切り替える。
- **読み違えたまま走らせない。** 簡易な解釈では、登録されていない行き先(「倉庫に寄って」など)、存在しない柱の番号、「行かない」「以外」などの否定を含む指示を断る。
- **解釈部分を ROS から切り離す。** `interpreter.py` は単体でテストできる。

## 動作環境

- Ubuntu 24.04 / ROS 2 Jazzy
- Nav2、TurtleBot3 のシミュレーション(`nav2_bringup` の `tb3_simulation_launch.py`)
- 追加の Python パッケージは不要(LLM の API は標準ライブラリの `urllib` で呼び出す)

## セットアップ

```bash
sudo apt install ros-jazzy-navigation2 ros-jazzy-nav2-bringup "ros-jazzy-nav2-minimal-tb*" \
                 ros-jazzy-nav2-simple-commander -y

mkdir -p ~/ros2_ws/src
cd ~/ros2_ws/src
git clone https://github.com/sou4862ii-art/nav2_llm_commander.git

cd ~/ros2_ws
colcon build --symlink-install
source install/setup.bash
```

新しい端末を開くたびに `source ~/ros2_ws/install/setup.bash` が必要です。毎回打つのが面倒なら `~/.bashrc` に追記します。

## 実行

### 1. シミュレーションを起動する(端末1)

```bash
ros2 launch nav2_bringup tb3_simulation_launch.py headless:=False
```

### 2. コマンダーを起動する(端末2)

```bash
source ~/ros2_ws/install/setup.bash
ros2 run nav2_llm_commander commander
```

起動時にロボットの初期位置(x = -2.0、y = -0.5)を自動で設定するので、RViz2 の「2D Pose Estimate」は不要です。

「準備ができました。」と表示されたら、指示を入力します。

| 入力 | 動作 |
|---|---|
| `北側へ行ってから入口に戻って` | 北側 → 入口 の順に走る |
| `一覧` | 行ける場所を表示 |
| `終了` | コマンダーを終了(シミュレーションは動いたまま) |
| Ctrl + C(走行中) | 走行を中断 |

### 3. LLM を使う

API キーを環境変数に設定してから、コマンダーを起動します。Claude API と OpenAI API のどちらかを使えます。

```bash
# OpenAI API を使う場合(Claude API なら変数名を ANTHROPIC_API_KEY にする)
read -s OPENAI_API_KEY      # キーを貼り付けて Enter。画面には表示されない
export OPENAI_API_KEY

ros2 run nav2_llm_commander commander
```

- 両方設定されている場合は Claude API を使います。`--ros-args -p provider:=openai` で明示的に選べます。
- どちらの API も従量課金です。
- 実際の走行は OpenAI API(`gpt-6-luna`)で確認しています。Claude API は単体テストのみです。
- キーをソースコードやリポジトリに書かないでください。
- モデルは既定で自動選択です。利用できるモデルの一覧から、軽量なもの(Claude は Haiku 系、OpenAI は名前に mini / nano などを含むもの)の最新を選び、解釈のたびに使ったモデル名を表示します。指定する場合は次のようにします。

```bash
ros2 run nav2_llm_commander commander --ros-args -p model:=<モデルID>
```

### 指示の例

シミュレーションで走行を確認した指示です。

| 指示 | 経路 | LLM なし |
|---|---|---|
| 柱1の西、柱1の北、柱3の北、柱3の東、柱9の東、柱9の南、柱7の南、入口の順に回って | 指示どおり外側の7か所を回り、入口に戻る | ○ |
| 北と南を2往復して、入口に戻って | 北側 → 南側 → 北側 → 南側 → 入口 | ○ |
| 柱5の周りを一周して | 柱5の西 → 北 → 東 → 南 → 西 | ○ |
| 奥まで行って、真ん中に寄ってから帰ってきて | 東側 → 中央 → 入口 | ○ |
| 柱10の東へ行って | (走らずに、柱10がないことを伝える) | ○ |
| 台所へ行って | (走らずに断る) | ○ |
| 東側には行かず、北側だけ行って | 北側 | × |
| 一番北東の柱の外側へ行って | (聞き返しに「北側」と答えて)柱3の北 | × |

LLM なしでは、ほかに「奇数番の柱」「偶数番の柱」「全部の柱」「N周」も使えます。

ロボットを動かさずに、解釈だけを試すこともできます。ROS 2 は不要で、Windows でも動きます。

```bash
python3 try_interpret.py
```

### コマンダーを起動し直すとき

ロボットがすでに走った後に起動し直す場合は、初期位置の自動設定を止めます。止めないと、ロボットが入口にいるものとして位置を上書きしてしまいます。

```bash
ros2 run nav2_llm_commander commander --ros-args -p set_initial_pose:=false
```

### 最小の例(LLM なし)

初期位置を RViz2 で設定済みの状態で、場所 id を1つ指定して走らせます。

```bash
ros2 run nav2_llm_commander go_to east
```

## パラメータ

| 名前 | 既定値 | 内容 |
|---|---|---|
| `set_initial_pose` | `true` | 起動時に `places.yaml` の `initial_pose` を設定する |
| `sim` | `false` | ノードの時刻に `/clock` を使う(通常は不要) |
| `provider` | `auto` | 使う LLM。`auto` / `anthropic` / `openai` |
| `model` | `auto` | 使うモデル |
| `places_file` | (同梱の `places.yaml`) | 場所の定義ファイルのパス |

## 柱の番号と方角で指示する

9本の柱に番号を振り、「柱の番号 + 方角」で停止位置を指定できます。停止位置は柱の中心から 0.55 m 離れた点で、ロボットは柱の方を向いて止まります。

```
        北
    1   2   3
西  4   5   6  東
    7   8   9
        南
```

```
指示> 柱3の東へ行って
指示> 5番の柱の北側に寄ってから、柱9の南を通って入口に戻って
指示> 7番の柱へ行って            ← 方角を省略すると西側
```

停止位置は `config/places.yaml` の `pillars` から自動で作られます(9本 × 4方向 = 36か所)。柱の座標、柱からの距離(`offset`)、方角を省略したときの側(`default_side`)を変更できます。

## 行き先を変える

`config/places.yaml` を編集します。座標は map フレーム、単位は m、`yaw_deg` は到着時の向き(0 が +x 方向、反時計回りが正)です。
`--symlink-install` でビルドしていれば、編集後はコマンダーを起動し直すだけで反映されます。

到着できない場所がある場合は、壁や柱に近すぎる可能性があります。RViz2 のコストマップで色の薄い位置に座標をずらしてください。

## テスト

```bash
cd ~/ros2_ws/src/nav2_llm_commander
python3 test/test_interpreter.py
python3 test/test_places.py
```

## うまくいかないとき

| 症状 | 対処 |
|---|---|
| `Package 'nav2_llm_commander' not found` | `source ~/ros2_ws/install/setup.bash` を実行する |
| 「Nav2 が見つかりません」と表示される | 先にシミュレーションを起動する |
| 「ナビゲーションが起動していません。起動し直します」と表示される | 正常な動作。Nav2 は起動から 60 秒以内に初期位置が与えられないとナビゲーション側の起動を打ち切るため、コマンダーが起動し直している |
| 走り出さない、すぐ失敗する | 初期位置がずれている。シミュレーションごと起動し直すか、RViz2 で設定し直して `set_initial_pose:=false` で起動する |
| 「LLM を使えなかったため…」と表示される | 表示された理由(キーの誤り、通信、モデル名)を確認する。簡易な解釈で動作は続く |

## 今後の拡張案

- 音声入力(Whisper など)で指示する
- カメラ画像の物体検出(YOLO)と組み合わせ、「人のいる場所へ」といった指示に対応する
- 走行結果を LLM に返し、失敗時の代替案を提案させる
- ローカル LLM(llama.cpp など)への差し替え

## ライセンス

MIT
