"""interpreter.py の単体テスト(ROS も通信も不要).

実行: python3 test/test_interpreter.py  または  pytest test/
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from nav2_llm_commander import interpreter as itp  # noqa: E402
from nav2_llm_commander.interpreter import (  # noqa: E402
    ANTHROPIC, OPENAI, InterpretError, interpret, keyword_route, llm_route, resolve_llm)

PLACES = {
    'home': {'label': '入口', 'aliases': ['入口', 'スタート', '西側', '西'], 'x': -2.0, 'y': -0.5},
    'east': {'label': '東側', 'aliases': ['東側', '東'], 'x': 2.0, 'y': -0.5},
    'north': {'label': '北側', 'aliases': ['北側', '北'], 'x': 0.55, 'y': 1.6},
}


def fake_anthropic(reply_text):
    def http(url, payload, headers):
        assert headers['x-api-key'] == 'sk-ant-test'
        if payload is None:
            return {'data': [{'id': 'claude-big-1'}, {'id': 'claude-haiku-9'}]}
        assert 'anthropic.com' in url and payload['model'] == 'claude-haiku-9'
        return {'content': [{'type': 'text', 'text': reply_text}]}
    return http


def fake_openai(reply_text):
    def http(url, payload, headers):
        assert headers['Authorization'] == 'Bearer sk-proj-test'
        if payload is None:
            return {'data': [
                {'id': 'gpt-9-astra', 'created': 300},
                {'id': 'gpt-8-mini', 'created': 100},
                {'id': 'gpt-9-mini', 'created': 200},
                {'id': 'gpt-9-mini-transcribe', 'created': 400},
                {'id': 'gpt-9-mini-healthcare', 'created': 450},
                {'id': 'gpt-9-mini-2026-01-01', 'created': 460},
                {'id': 'text-embedding-9', 'created': 500},
            ]}
        assert 'openai.com' in url and payload['model'] == 'gpt-9-mini'
        assert payload['messages'][0]['role'] == 'system'
        return {'choices': [{'message': {'content': reply_text}}]}
    return http


def setup_function(_=None):
    itp._model_cache.clear()


def test_keyword_order_and_repeat():
    assert keyword_route('北側へ行ってから入口に戻って、また北へ', PLACES) == ['north', 'home', 'north']


def test_keyword_prefers_longer_alias():
    assert keyword_route('東側へ', PLACES) == ['east']


def test_keyword_no_match():
    assert keyword_route('こんにちは', PLACES) == []


def test_resolve_prefers_anthropic_when_both():
    env = {'ANTHROPIC_API_KEY': 'sk-ant-x', 'OPENAI_API_KEY': 'sk-proj-y'}
    assert resolve_llm(env)[:2] == (ANTHROPIC, 'sk-ant-x')
    assert resolve_llm(env, provider=OPENAI)[:2] == (OPENAI, 'sk-proj-y')


def test_resolve_openai_key_in_anthropic_variable():
    provider, key, note = resolve_llm({'ANTHROPIC_API_KEY': 'sk-proj-y'})
    assert (provider, key) == (OPENAI, 'sk-proj-y') and note


def test_resolve_none():
    assert resolve_llm({})[0] is None


def test_anthropic_ok_with_auto_model():
    http = fake_anthropic('{"route": ["east", "home"], "reply": "東側のあと入口に戻ります"}')
    route, reply, model = llm_route('奥まで行って帰ってきて', PLACES, ANTHROPIC, 'sk-ant-test', http=http)
    assert route == ['east', 'home'] and model == 'claude-haiku-9' and reply


def test_openai_ok_with_auto_model():
    http = fake_openai('```json\n{"route": ["north"], "reply": "北側へ向かいます"}\n```')
    route, reply, model = llm_route('上のほうへ', PLACES, OPENAI, 'sk-proj-test', http=http)
    assert route == ['north'] and model == 'gpt-9-mini' and reply


def test_llm_rejects_unknown_place():
    http = fake_anthropic('{"route": ["kitchen"], "reply": ""}')
    try:
        llm_route('台所へ', PLACES, ANTHROPIC, 'sk-ant-test', http=http)
    except InterpretError:
        return
    raise AssertionError('未登録の場所が通ってしまった')


def test_unknown_place_does_not_fall_back_to_keyword():
    # 「倉庫」が未登録のとき、簡易な解釈に切り替えて北側だけへ走り出さないこと
    http = fake_openai('{"route": ["warehouse", "north"], "reply": "倉庫のあと北側へ行きます"}')
    history = []
    result = interpret('倉庫に寄ってから北側へ行って', PLACES, OPENAI, 'sk-proj-test', http=http,
                       history=history)
    assert result['route'] == [] and result['source'] == 'openai:gpt-9-mini'
    assert 'warehouse' in result['reply'] and '倉庫のあと' not in result['reply']
    assert history == [('倉庫に寄ってから北側へ行って', [], result['reply'])]


def test_too_long_route_is_refused_not_cut():
    def reply(n):
        ids = ', '.join(['"north"', '"east"'][i % 2] for i in range(n))
        return fake_openai('{"route": [' + ids + '], "reply": "往復します"}')

    ok = interpret('10往復', PLACES, OPENAI, 'sk-proj-test', http=reply(20))
    assert len(ok['route']) == 20
    ng = interpret('10往復半', PLACES, OPENAI, 'sk-proj-test', http=reply(21))
    assert ng['route'] == [] and '21' in ng['reply'] and '上限' in ng['reply']


def test_interpret_falls_back_to_keyword():
    http = fake_openai('')
    result = interpret('北へ', PLACES, OPENAI, 'sk-proj-test', http=http)
    assert result['route'] == ['north'] and result['source'] == 'keyword' and result['note']


def test_interpret_without_key():
    result = interpret('東へ行って', PLACES)
    assert result['route'] == ['east'] and result['source'] == 'keyword'


def test_answer_to_question_is_sent_with_history():
    sent = []

    def http(url, payload, headers):
        sent.append(payload['messages'])
        if len(sent) == 1:
            out = '{"route": [], "reply": "北側と東側のどちらですか?"}'
        else:
            out = '{"route": ["north"], "reply": ""}'
        return {'choices': [{'message': {'content': out}}]}

    history = []
    for text in ('北東の柱の外側へ', '北側', '東側', '北側', '東側'):
        interpret(text, PLACES, OPENAI, 'sk-proj-test', 'm', http, history=history)
    second = sent[1]
    assert [m['role'] for m in second] == ['system', 'user', 'assistant', 'user']
    assert second[1]['content'] == '北東の柱の外側へ' and 'どちら' in second[2]['content']
    assert second[3]['content'] == '北側'
    assert len(history) == 3 and len(sent[4]) == 1 + 3 * 2 + 1  # 直前の3回分だけ渡す


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    for t in tests:
        setup_function()
        t()
        print('ok ', t.__name__)
    print(f'{len(tests)} 件すべて成功')
