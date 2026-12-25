"""指示の解釈だけを試す確認用スクリプト(ROS 2 不要。Windows でも動く).

使い方: package.xml のあるフォルダで  python try_interpret.py
ロボットは動かない。解釈した経路と座標を表示するだけ。
"""
import os

from nav2_llm_commander.interpreter import interpret, resolve_llm
from nav2_llm_commander.places import load_places

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    _, places = load_places(os.path.join(HERE, 'config', 'places.yaml'))
    provider, api_key, note = resolve_llm()
    if note:
        print('注意:', note)
    print(f'場所 {len(places)} か所を読み込みました。解釈の方法: {provider or "簡易な文字列一致"}')
    history = []
    while True:
        try:
            text = input('指示(空のEnterで終了)> ').strip()
        except EOFError:
            break
        if not text:
            break
        r = interpret(text, places, provider, api_key, history=history)
        if r['note']:
            print('  (' + r['note'] + ')')
        if r['reply']:
            print('  ' + r['reply'])
        for i, pid in enumerate(r['route'], 1):
            p = places[pid]
            print(f'  {i}. {p["label"]}  ({pid}, x={p["x"]}, y={p["y"]})')
        print(f'  [{r["source"]}]')


if __name__ == '__main__':
    main()