"""自然文の指示を、登録済みの場所 id の並びに変換する.

ROS には依存しない。LLM を使う方法(Claude API または OpenAI API)と、別名の文字列一致に
よる簡易な方法を持つ。API キーがない、または通信に失敗した場合は簡易版に切り替える。

安全のための設計:
- LLM に返させるのは「登録済みの場所 id の並び」だけで、座標や速度は扱わせない。
- 返ってきた id は必ず登録済みの一覧と照合し、未登録のものが混じれば全体を破棄する。
- 破棄した指示と、上限を超える指示では走らせない。簡易版に切り替えて一部だけ走ることも避ける。
"""
import json
import os
import re
import unicodedata
import urllib.error
import urllib.request

MAX_ROUTE = 20
MAX_HISTORY = 3  # LLM に渡す直前のやり取りの数
MAX_OUTPUT_TOKENS = 2000

ANTHROPIC = 'anthropic'
OPENAI = 'openai'

_ANTHROPIC_MESSAGES = 'https://api.anthropic.com/v1/messages'
_ANTHROPIC_MODELS = 'https://api.anthropic.com/v1/models'
_ANTHROPIC_VERSION = '2023-06-01'
_OPENAI_CHAT = 'https://api.openai.com/v1/chat/completions'
_OPENAI_MODELS = 'https://api.openai.com/v1/models'

# OpenAI のモデル一覧から、文章生成以外の用途のものを除くための目印
_OPENAI_SKIP = ('audio', 'realtime', 'transcribe', 'tts', 'whisper', 'image', 'embedding',
                'moderation', 'search', 'codex', 'computer', 'dall', 'sora', 'cyber')
_OPENAI_SMALL = ('mini', 'nano', 'luna')
# 汎用モデルの名前の形(例: gpt-5.4-mini、gpt-6-luna)。用途特化版や日付付きの版を除く
_OPENAI_PLAIN = re.compile(r'^gpt-[0-9.]+(-[a-z]+)?$')

_model_cache = {}


class InterpretError(Exception):
    """指示を場所の並びに変換できなかった."""


class RouteRejected(InterpretError):
    """LLM は答えたが、その並びでは走らせられない(未登録の場所、上限超え)."""

    def __init__(self, message, model):
        super().__init__(message)
        self.model = model


def _too_long(count):
    return f'訪れる場所が {count} か所になり、上限の {MAX_ROUTE} か所を超えています。'


# ---------------------------------------------------------------- 簡易版(LLM なし)

def _normalize(text):
    """全角の英数字を半角にし、小文字にそろえる(「柱３」と「柱3」を同じに扱う)."""
    return unicodedata.normalize('NFKC', text).lower()


def _names(pid, place):
    names = [pid, place.get('label', '')] + list(place.get('aliases', []))
    return [n for n in names if n]


def _cuts_number(text, start, end):
    """一致した範囲が数字の途中で切れているか(「柱10」の中の「柱1」など)."""
    left = start > 0 and text[start - 1].isdigit() and text[start].isdigit()
    right = end < len(text) and text[end - 1].isdigit() and text[end].isdigit()
    return left or right


_NUM = r'([0-9]+|[一二三四五六七八九十])'
_KANJI = {c: i for i, c in enumerate('一二三四五六七八九十', 1)}
_PILLAR = r'(?:柱([0-9]+)|([0-9]+)番の?柱)'
_RE_PILLAR = re.compile(_PILLAR)
_RE_AROUND = re.compile(_PILLAR + r'の(?:周り|まわり|回り|周囲)')
_RE_GROUP = re.compile(r'(奇数|偶数|全部|全て|すべて)(?:番号?)?の?柱|柱を?(全部|全て|すべて)')
_RE_ROUND_TRIP = re.compile(_NUM + r'往復')
_RE_LAP = re.compile(_NUM + r'周')
_RE_NEGATIVE = re.compile(r'(?:行か|寄ら|通ら)(?:ず|ない|なく)|避けて|除いて|以外')
# 登録されていない行き先を見つけるための形。「倉庫に寄って」「台所へ」「倉庫と北側」など
_WORD = r'[々〆一-龥ァ-ヶーa-z0-9]+'
_RE_TO = re.compile(r'へ(?![んや])')
_RE_NI = re.compile(r'(?:に(?=寄|立ち寄|行|向|戻|帰|移動|来|いっ|いく|よっ|よる|もど|むか|かえ)|まで)')
_RE_AND = re.compile(r'(?:と|や|、)')
_RE_VAGUE_END = re.compile(r'の?(?:方向|方|ほう|近く|付近|辺り|あたり|場所|所|ところ|位置)$')
_RE_DIAGONAL = re.compile(r'[東西][南北]|[南北][東西]')
# 行き先ではない言葉(「番号順に行って」「最後に戻って」など)
_NOT_PLACES = re.compile(r'(?:.*順|順番|順序|先|次|最初|最後|一気|直接|交互|慎重|安全|同時|一緒|連続|今度|'
                         r'今|今日|絶対|了解|承知|完了|到着|出発|帰|戻|行|.*回|.*周|.*往復|.*度|.*番目)')
_AROUND_ORDER = ('west', 'north', 'east', 'south', 'west')


def _count(token):
    return _KANJI.get(token) or int(token)


def _pillar_defaults(places):
    """柱の番号 -> 方角を省略したときの場所 id."""
    result = {}
    for pid, place in places.items():
        m = re.match(r'pillar([0-9]+)_', pid)
        if m and f'柱{m.group(1)}' in place.get('aliases', []):
            result[int(m.group(1))] = pid
    return result


def _find_stops(text, places, defaults):
    """文中の行き先を (開始, 終了, 種類, [場所 id, ...]) の一覧にして、出てくる順に返す."""
    found = []
    for pid, place in places.items():
        for name in _names(pid, place):
            key = _normalize(name)
            start = text.find(key)
            while start >= 0:
                end = start + len(key)
                if not _cuts_number(text, start, end):
                    found.append((start, end, 'place', [pid]))
                start = text.find(key, start + 1)
    for m in _RE_AROUND.finditer(text):
        n = int(m.group(1) or m.group(2))
        ids = [f'pillar{n}_{side}' for side in _AROUND_ORDER]
        if all(i in places for i in ids):
            found.append((m.start(), m.end(), 'around', ids))
    for m in _RE_GROUP.finditer(text):
        word = m.group(1) or m.group(2)
        keep = {'奇数': (1,), '偶数': (0,)}.get(word, (0, 1))
        ids = [defaults[n] for n in sorted(defaults) if n % 2 in keep]
        if ids:
            found.append((m.start(), m.end(), 'group', ids))
    found.sort(key=lambda f: (f[0], -f[1]))
    stops, covered_until = [], -1
    for f in found:
        if f[0] >= covered_until:  # より長い一致に含まれるものは捨てる
            stops.append(f)
            covered_until = f[1]
    return stops


def _unknown_word(text, stops):
    """登録されていない行き先らしい言葉を1つ返す。なければ None.

    簡易な解釈は知っている名前を拾うだけなので、知らない言葉を読み飛ばすと、
    指示の一部だけで走り出してしまう。それを避けるために調べる。
    """
    ends = {s[1] for s in stops}
    starts = {s[0] for s in stops}

    def word_before(pos):
        m = re.search(_WORD + '$', text[:pos])
        return m.group() if m else ''

    def known(pos):
        if pos in ends:
            return True
        m = _RE_VAGUE_END.search(text[:pos])  # 「北側の方へ」は北側とみなす
        return bool(m) and m.start() in ends

    diagonal = _RE_DIAGONAL.search(text.replace('東西南北', '    '))
    if diagonal:  # 「北東」を「北」と「東」に分けて走らない
        return diagonal.group()
    for m in _RE_TO.finditer(text):
        before = text[:m.start()]
        if before and not known(m.start()):
            word = word_before(m.start()) or re.split(r'[\s、。]', before)[-1]
            if word:
                return word
    for m in _RE_NI.finditer(text):
        word = word_before(m.start())
        if word and not known(m.start()) and not _NOT_PLACES.fullmatch(word):
            return word
    for m in _RE_AND.finditer(text):  # すぐ後ろが登録済みの場所なら、手前も行き先のはず
        word = word_before(m.start())
        if (word and m.end() in starts and not known(m.start())
                and not _NOT_PLACES.fullmatch(word)):
            return word
    return None


def keyword_plan(text, places):
    """LLM を使わない簡易な解釈。(場所 id の並び, 返事) を返す.

    扱えるもの: 場所の名前、柱の番号と方角、「N往復」「N周」「柱Nの周り」
    「奇数番/偶数番/全部の柱」。
    読み違えて走らないよう、否定を含む指示、存在しない柱の番号、登録されていない行き先らしい
    言葉を含む指示は断る。
    """
    text = _normalize(text)
    if _RE_NEGATIVE.search(text):
        return [], '「行かない」「以外」などを含む指示は、LLM なしでは解釈できません。'
    defaults = _pillar_defaults(places)
    if defaults:
        numbers = {int(m.group(1) or m.group(2)) for m in _RE_PILLAR.finditer(text)}
        unknown = sorted(numbers - set(defaults))
        if unknown:
            return [], '柱' + '、柱'.join(map(str, unknown)) + ' はありません。'

    found = _find_stops(text, places, defaults)
    word = _unknown_word(text, found)
    if word:
        return [], f'「{word}」は登録されていない行き先です。「一覧」で行ける場所を確認できます。'
    events = [(f[0], f[2], f[3]) for f in found]
    events += [(m.start(), 'round_trip', _count(m.group(1))) for m in _RE_ROUND_TRIP.finditer(text)]
    events += [(m.start(), 'lap', _count(m.group(1))) for m in _RE_LAP.finditer(text)]
    events.sort(key=lambda e: e[0])

    stops = []  # (種類, [場所 id, ...])
    for _, kind, value in events:
        if kind == 'round_trip':
            pair = stops[-2:]
            if len(pair) == 1 and 'home' in places:  # 「北側まで2往復」は入口との往復とみなす
                pair.append(('place', ['home']))
            stops = stops[:-2] + pair * min(value, MAX_ROUTE)
        elif kind == 'lap':
            if stops and stops[-1][0] == 'around':
                stops += [stops[-1]] * (min(value, MAX_ROUTE) - 1)
            else:
                stops = stops * min(value, MAX_ROUTE)
        else:
            stops.append((kind, value))

    route = []
    for _, ids in stops:
        for pid in ids:
            if not route or route[-1] != pid:
                route.append(pid)
    if not route:
        return [], '行き先を読み取れませんでした。「一覧」で行ける場所を確認できます。'
    if len(route) > MAX_ROUTE:
        return [], _too_long(len(route))
    return route, ''


def keyword_route(text, places):
    """簡易な解釈の、場所 id の並びだけを返す."""
    return keyword_plan(text, places)[0]


# ---------------------------------------------------------------- LLM の選択

def resolve_llm(env=None, provider='auto'):
    """環境変数から、使う LLM を決める.

    戻り値は (provider, api_key, note)。使える LLM がなければ provider は None。
    キーの種類は先頭の文字列で見分ける(Claude は sk-ant-、OpenAI はそれ以外の sk-)。
    """
    env = os.environ if env is None else env
    a_key = env.get('ANTHROPIC_API_KEY', '').strip()
    o_key = env.get('OPENAI_API_KEY', '').strip()
    note = ''
    if a_key and not a_key.startswith('sk-ant-'):
        if a_key.startswith('sk-') and not o_key:
            o_key = a_key
            note = 'ANTHROPIC_API_KEY に OpenAI 形式のキーが入っていたため、OpenAI として扱います'
        else:
            note = 'ANTHROPIC_API_KEY の形式が正しくないため無視します(sk-ant- で始まるはずです)'
        a_key = ''
    if provider == ANTHROPIC:
        return (ANTHROPIC, a_key, note) if a_key else (None, '', note or 'ANTHROPIC_API_KEY が未設定です')
    if provider == OPENAI:
        return (OPENAI, o_key, note) if o_key else (None, '', note or 'OPENAI_API_KEY が未設定です')
    if a_key:
        return ANTHROPIC, a_key, note
    if o_key:
        return OPENAI, o_key, note
    return None, '', note


# ---------------------------------------------------------------- 通信

def _http_json(url, payload, headers, timeout=60):
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=data, method='GET' if data is None else 'POST')
    req.add_header('content-type', 'application/json')
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', errors='replace')[:300]
        raise InterpretError(f'API エラー {e.code}: {detail}') from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise InterpretError(f'API に接続できません: {e}') from e


def _headers(provider, api_key):
    if provider == ANTHROPIC:
        return {'x-api-key': api_key, 'anthropic-version': _ANTHROPIC_VERSION}
    return {'Authorization': 'Bearer ' + api_key}


def pick_model(provider, api_key, http=_http_json):
    """利用できるモデルの一覧から、軽量なものを選ぶ(結果は使い回す)."""
    if provider in _model_cache:
        return _model_cache[provider]
    url = _ANTHROPIC_MODELS if provider == ANTHROPIC else _OPENAI_MODELS
    models = http(url, None, _headers(provider, api_key)).get('data', [])
    if not models:
        raise InterpretError('利用できるモデルが見つかりません')
    if provider == ANTHROPIC:
        ids = [m.get('id', '') for m in models]  # 新しいモデルが先頭に並ぶ
        chosen = next((i for i in ids if 'haiku' in i), ids[0])
    else:
        chat = [m for m in models
                if m.get('id', '').startswith('gpt-')
                and not any(s in m['id'] for s in _OPENAI_SKIP)]
        if not chat:
            raise InterpretError('文章生成に使える OpenAI のモデルが見つかりません。model で指定してください')
        plain = [m for m in chat if _OPENAI_PLAIN.match(m['id'])] or chat
        small = [m for m in plain if any(s in m['id'] for s in _OPENAI_SMALL)]
        chosen = max(small or plain, key=lambda m: m.get('created', 0))['id']
    _model_cache[provider] = chosen
    return chosen


# ---------------------------------------------------------------- LLM による解釈

def _system_prompt(places):
    lines = []
    for pid, place in places.items():
        label = place.get('label', pid)
        pos = f'x={place["x"]}, y={place["y"]}'
        if place.get('group') == 'pillar':
            lines.append(f'- {pid}: {label}({pos})')
        else:
            alias = '、'.join(place.get('aliases', []))
            lines.append(f'- {pid}: {label}({pos}、別名: {alias})')
    return (
        'あなたは移動ロボットの行き先を決める係です。'
        '利用者の日本語の指示を読み、訪れる場所を順番に並べてください。\n'
        '行き先にできるのは次の一覧にある場所だけです。\n'
        + '\n'.join(lines) + '\n\n'
        '座標は地図上の位置(単位 m)で、x が大きいほど東、y が大きいほど北です。\n'
        'pillar<番号>_<方角> は、その番号の柱の西(west)・東(east)・北(north)・南(south)側の'
        '停止位置です。柱の番号だけで方角の指定がない場合は、west を使ってください。\n\n'
        '出力は次の形式の JSON だけにしてください。前後に文章を付けないでください。\n'
        '{"route": ["場所のid", ...], "reply": "利用者への短い返事"}\n'
        '規則:\n'
        '- route には一覧にある id だけを、訪れる順に入れる。\n'
        '- 一覧にない場所を求められた場合や、移動の指示でない場合は route を空にし、'
        'reply で理由と行ける場所を伝える。\n'
        '- 「AとBを2往復」は A, B, A, B のように、回数分だけ並べて書く。\n'
        '- 「柱5の周りを一周」は pillar5_west, pillar5_north, pillar5_east, pillar5_south, '
        'pillar5_west の順にする。\n'
        '- 自分が直前に聞き返していた場合は、利用者の返事をその質問への答えとして解釈する。'
        '例: 柱3の北側か東側かを聞いた後の「北側」は pillar3_north。\n'
        '- 「行かない」「以外」など、避けるよう言われた場所は route に入れない。\n'
        f'- route は最大 {MAX_ROUTE} 件。超える場合は途中で切らず、route を空にして reply で伝える。\n'
        '- 座標、速度、その他の制御値は出力しない。'
    )


def _ask(provider, api_key, model, system, messages, http):
    """LLM に問い合わせ、返ってきた文章を返す."""
    headers = _headers(provider, api_key)
    if provider == ANTHROPIC:
        payload = {'model': model, 'max_tokens': MAX_OUTPUT_TOKENS, 'system': system,
                   'messages': messages}
        data = http(_ANTHROPIC_MESSAGES, payload, headers)
        return ''.join(b.get('text', '') for b in data.get('content', [])
                       if b.get('type') == 'text')
    payload = {'model': model, 'max_completion_tokens': MAX_OUTPUT_TOKENS,
               'messages': [{'role': 'system', 'content': system}] + messages}
    data = http(_OPENAI_CHAT, payload, headers)
    choices = data.get('choices') or [{}]
    return (choices[0].get('message') or {}).get('content') or ''


def _history_messages(history):
    """直前のやり取りを、LLM に渡す会話の形にする."""
    messages = []
    for text, route, reply in (history or [])[-MAX_HISTORY:]:
        answer = json.dumps({'route': route, 'reply': reply}, ensure_ascii=False)
        messages += [{'role': 'user', 'content': text},
                     {'role': 'assistant', 'content': answer}]
    return messages


def llm_route(text, places, provider, api_key, model='auto', http=_http_json, history=None):
    """LLM に指示を渡し、(場所 id の並び, 返事, 使ったモデル) を返す.

    並びに未登録の場所が混じる場合と、上限を超える場合は RouteRejected を送出する。
    """
    if model in ('', 'auto', None):
        model = pick_model(provider, api_key, http)
    messages = _history_messages(history) + [{'role': 'user', 'content': text}]
    out = _ask(provider, api_key, model, _system_prompt(places), messages, http)
    start, end = out.find('{'), out.rfind('}')
    if start < 0 or end <= start:
        raise InterpretError(f'LLM の出力が JSON ではありません: {out[:100]!r}')
    try:
        obj = json.loads(out[start:end + 1])
    except json.JSONDecodeError as e:
        raise InterpretError(f'LLM の出力を JSON として読めません: {e}') from e
    route = obj.get('route', [])
    if not isinstance(route, list) or not all(isinstance(r, str) for r in route):
        raise InterpretError('route が文字列のリストではありません')
    unknown = [r for r in route if r not in places]
    if unknown:
        names = '、'.join(dict.fromkeys(unknown))
        raise RouteRejected(f'登録されていない場所({names})が含まれていたため、走行しません。'
                            '「一覧」で行ける場所を確認できます。', model)
    if len(route) > MAX_ROUTE:
        raise RouteRejected(_too_long(len(route)), model)
    return route, str(obj.get('reply', '')), model


def interpret(text, places, provider=None, api_key='', model='auto', http=_http_json,
              history=None):
    """指示を場所の並びに変換する.

    history にリストを渡すと、直前のやり取りを踏まえて解釈し、今回の分を書き足す
    (LLM を使うときだけ)。LLM が聞き返したときに、続けて答えられるようにするため。

    簡易版に切り替えるのは、LLM から使える答えを得られなかったときだけ。LLM の答えを
    安全のために退けたとき(RouteRejected)は、切り替えずに理由を返す。

    戻り値は {'route': [...], 'reply': str, 'source': str, 'note': str} の辞書。
    source は '<provider>:<モデル名>' または 'keyword'。
    """
    note = ''
    if provider and api_key:
        try:
            try:
                route, reply, used = llm_route(
                    text, places, provider, api_key, model, http, history)
            except RouteRejected as e:
                route, reply, used = [], str(e), e.model
            if history is not None:
                history.append((text, route, reply))
                del history[:-MAX_HISTORY]
            return {'route': route, 'reply': reply, 'source': f'{provider}:{used}', 'note': ''}
        except InterpretError as e:
            note = f'LLM を使えなかったため、簡易な文字列一致に切り替えました({e})'
    route, reply = keyword_plan(text, places)
    return {'route': route, 'reply': reply, 'source': 'keyword', 'note': note}
