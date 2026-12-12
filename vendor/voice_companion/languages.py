#!/usr/bin/env python3
"""Which language a text is written in, and the few words each one needs.

Detection looks only at the text: the writing system first, then common
function words for languages that share the Latin alphabet. It is local and
deterministic; nothing is sent anywhere and no model is asked.

A language pack holds the handful of phrases the renderer has to say itself,
for example when it replaces a table. A language without a pack still works:
the renderer says nothing of its own there and leaves a pause instead, because
an English phrase read by a Japanese voice helps nobody.
"""
import re

DEFAULT = "en"

_CODE = re.compile(r"```.*?```|~~~.*?~~~|`[^`\n]*`", re.S)
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
# A whole word: the letters of y_i, 0ce76ce1 or en_GB are no word of any language.
_WORD = re.compile(r"(?<!\w)[^\W\d_]+(?!\w)", re.UNICODE)

# (name, language, ranges). Checked after Japanese, Korean and Chinese.
_SCRIPTS = (
    ("cyrillic", "ru", ((0x0400, 0x04FF),)),
    ("arabic", "ar", ((0x0600, 0x06FF), (0x0750, 0x077F))),
    ("hebrew", "he", ((0x0590, 0x05FF),)),
    ("thai", "th", ((0x0E00, 0x0E7F),)),
    ("devanagari", "hi", ((0x0900, 0x097F),)),
    ("greek", "el", ((0x0370, 0x03FF),)),
)
_SCRIPT_SHARE = 0.3
_CJK_SHARE = 0.2

# Characters written differently in Simplified and Traditional Chinese.
_SIMPLIFIED = set("这们个说国时为对开关后发东车门问间见长书报电话语请谢让还进过边远样种学习题应该实现")
_TRADITIONAL = set("這們個說國時為對開關後發東車門問間見長書報電話語請謝讓還進過邊遠樣種學習題應該實現")

# Function words. Small on purpose: enough to tell a paragraph apart, and
# easy to read and correct.
_FUNCTION_WORDS = {
    "en": "the and is are was were of to that it for with this on be as not you have from by at".split(),
    "es": "el los las del que y en una es por con para se su al lo como más pero está son este esta".split(),
    "fr": "le les des et est une que dans pour pas qui sur au avec ce il elle nous vous sont cette aux".split(),
    "de": "der die das und ist nicht ein eine zu den mit von für auf dem sich auch im wird sind".split(),
    "pt": "os uma é para com não por se mais como mas foi são do da dos das ao pelo pela você".split(),
    "it": "il lo gli di che è per con non sono come più ma del della dei delle nel alla questo".split(),
    "nl": "de het een en van is dat niet voor met zijn op aan ook als maar wordt deze naar bij".split(),
}
# Letters that point at one language even in a short sentence.
_LETTER_HINTS = (
    ("es", "ñ¿¡"), ("pt", "ãõ"), ("de", "ßäöü"), ("fr", "œêèàùâîôûë"), ("it", "ìò"),
)
_MIN_FUNCTION_WORDS = 3
# A short text has too few words for that: "Le test est vert." holds two. Two different
# function words of one language and none of English's decide it, so a single word (Los
# Angeles), a word said twice (Come, come.) or a letter (Müller's) never takes an English
# sentence to another language.
_MIN_SHORT_TEXT_WORDS = 2


def _prose(text):
    return _URL.sub(" ", _CODE.sub(" ", text or ""))


def _in(code, ranges):
    return any(low <= code <= high for low, high in ranges)


def _latin(prose):
    words = [word.lower() for word in _WORD.findall(prose)]
    if not words:
        return DEFAULT
    found = {language: 0 for language in _FUNCTION_WORDS}  # function words only
    different = {language: set() for language in _FUNCTION_WORDS}  # each one once
    for word in words:
        for language, known in _FUNCTION_WORDS.items():
            if word in known:
                found[language] += 1
                different[language].add(word)
    scores = dict(found)
    lowered = prose.lower()
    for language, letters in _LETTER_HINTS:
        hits = sum(lowered.count(letter) for letter in letters)
        if hits:
            scores[language] += min(hits, 3) + 1
    best = max(scores, key=lambda language: (scores[language], language == DEFAULT))
    if best != DEFAULT and scores[best] >= _MIN_FUNCTION_WORDS and scores[best] > scores[DEFAULT]:
        return best
    if not found[DEFAULT]:
        short = [language for language in different if len(different[language]) >= _MIN_SHORT_TEXT_WORDS]
        if short:
            return max(short, key=lambda language: scores[language])
    return DEFAULT


def detect(text):
    """Return a language tag such as "en", "ja", "zh", "zh-Hant" or "es"."""
    prose = _prose(text)
    letters = [ch for ch in prose if ch.isalpha()]
    if not letters:
        return DEFAULT
    total = float(len(letters))
    kana = han = hangul = 0
    others = {name: 0 for name, _language, _ranges in _SCRIPTS}
    for ch in letters:
        code = ord(ch)
        if 0x3040 <= code <= 0x30FF:
            kana += 1
        elif 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
            han += 1
        elif 0xAC00 <= code <= 0xD7AF:
            hangul += 1
        else:
            for name, _language, ranges in _SCRIPTS:
                if _in(code, ranges):
                    others[name] += 1
                    break
    if kana and (kana + han) / total >= _CJK_SHARE:
        return "ja"
    if hangul / total >= _CJK_SHARE:
        return "ko"
    if han / total >= _CJK_SHARE:
        simplified = sum(1 for ch in letters if ch in _SIMPLIFIED)
        traditional = sum(1 for ch in letters if ch in _TRADITIONAL)
        return "zh-Hant" if traditional > simplified else "zh"
    for name, language, _ranges in _SCRIPTS:
        if others[name] / total >= _SCRIPT_SHARE:
            return language
    return _latin(prose)


def base(language):
    """The primary part of a tag: "zh-Hant" -> "zh"."""
    return (language or DEFAULT).split("-")[0].lower()


def is_english(language):
    return base(language) == "en"


# --- language packs ----------------------------------------------------------
# code      the one line said for a text that is nothing but code
# table     the same for a text that is nothing but a table
# diagram   the same for a diagram
# formula_block  the same for a block of mathematics
# formula   what is said in place of a formula inside a sentence: "a formula"
# minus     the word for a minus sign before a figure
# done      the start of a list of what is done: "Done:"
# todo      the start of a list of what is still to do: "To do:"
# this      what is said for something that cannot be read as words: a path, an address,
#           code. One word, and a short pause after it. Empty where the language has none.
# these     the same for several of them in a row
# stop      the full stop that ends a line
# sentence  characters that end a sentence. Japanese and Chinese end one with
#           "。"; a "." there is a decimal point, a list number or part of a
#           name, never the end of a sentence.
# comma     the mark between two parts of a sentence
# caveat    words that make an aside in brackets a warning, which is never
#           dropped; a pattern. Wide on purpose: a word too many only means
#           that an aside is read. Without one, no aside is dropped at all.
# warning   the word said for a warning sign, ⚠; empty where a pause will do
# numbered  a numbered item is said as its number, and a pause follows it
# range     the word said between two figures or two words: 3〜5, 東京〜大阪. In
#           Chinese it is said between two figures only: 3〜5 is 3到5.
# about     the word said for a tilde right before a figure: ~3, ~5秒; empty
#           where the language has none, and the tilde is left to the voice
# point     the word said between the parts of a number with two or more points: v2点4点1.
#           Empty where a number may be written with points (Spanish 1.234.567).
# counter   a count in brackets after a number, which is content: 4.2（123件）
# forms     short forms in brackets that are content, said as their words
# dated     short forms that are content only right after a date: 11/19(木)
# signs     (pattern, words) pairs for signs a voice skips, names, or misreads
# words     IT words said in the language's script, in a plain literal in code
#           marks and, for Japanese, in the prose too: npm install, `npm test`
#           を実行. A lowercase entry matches its word in any case; one with
#           capitals, such as JSON, matches as written.
_NEUTRAL = {
    "code": "", "table": "", "diagram": "", "formula_block": "", "formula": "", "minus": "",
    "done": "", "todo": "",
    "this": "", "these": "",
    "stop": ".", "sentence": ".!?", "comma": ", ", "caveat": None,
    "warning": "", "numbered": False, "range": None, "about": "", "point": "", "joins": (), "articles": {}, "counter": None, "forms": {}, "dated": {},
    "signs": (), "words": {},
}
_CHINESE_CAVEAT = "不|没|沒|无|無|未|勿|别|別|禁止|注意|警告|小心|危险|危險|仅|僅|只|除|必须|必須|务必|務必"
PACKS = {
    "ja": {
        "code": "コードがあります。",
        "table": "表があります。",
        "diagram": "図があります。",
        "formula_block": "数式があります。",
        "formula": "数式",
        "minus": "マイナス",
        "done": "完了：",
        "todo": "未完了：",
        "this": "これ",
        "these": "これら",
        "stop": "。",
        "sentence": "。！？!?",
        "comma": "、",
        "caveat": "ない|なく|なけれ|ません|せず|不可|禁止|注意|警告|危険|のみ|だけ|しか|除く|除き|以外|必ず|必須|厳禁|ただし|但し|未",
        "warning": "注意",
        "numbered": True,
        "range": "から",
        "about": "約",
        "joins": ("と", "や", "か", "または", "及び", "あるいは"),
        "point": "点",
        "counter": r"[約ほぼ]?\s*[0-9０-９][0-9０-９.,，．]*\s*(?:件|人|名|点|円|個|台|回|本|枚|位|分|秒|時間|週間|日|年|月)",
        "forms": {
            "株": "株式会社", "有": "有限会社", "税込": "税込", "税抜": "税抜", "税別": "税別",
            "送料込": "送料込", "送料別": "送料別", "有料": "有料", "無料": "無料", "予定": "予定",
            "仮": "仮", "暫定": "暫定", "速報": "速報", "確定": "確定", "最新": "最新",
            "見込み": "見込み", "中止": "中止", "延期": "延期", "改訂": "改訂", "再掲": "再掲",
            "一部": "一部", "終了": "終了", "限定": "限定", "要予約": "要予約",
        },
        "dated": {
            "月": "月曜日", "火": "火曜日", "水": "水曜日", "木": "木曜日", "金": "金曜日",
            "土": "土曜日", "日": "日曜日", "祝": "祝日", "祝日": "祝日",
        },
        "signs": (
            (r"[¥￥]\s*([0-9,，.]+)", r"\1円"),
            (r"\$\s*([0-9,.]+)", r"\1ドル"),
            (r"€\s*([0-9,.]+)", r"\1ユーロ"),
            (r"£\s*([0-9,.]+)", r"\1ポンド"),
            (r"(?<=[0-9])\s*ms\b", "ミリ秒"),
            (r"(?<=[\w）)])\s*[+＋]\s*(?=[\w（(])", "プラス"),
            # A triangle that touches a figure is the minus of accounts and
            # statistics (▲3.2%), unless the figure is a date or a place in a list.
            (r"[▲△](?=[0-9０-９][0-9０-９,，.．]*(?![0-9０-９,，.．年月日時章節条項号位番]))", "マイナス"),
            ("℃", "度"),
            ("㈱", "株式会社"), ("㈲", "有限会社"), ("℡", "電話"), ("№", "番号"),
            ("㎏", "キログラム"), ("㎎", "ミリグラム"), ("㎖", "ミリリットル"),
            ("㎜", "ミリメートル"), ("㎡", "平方メートル"), ("㎥", "立方メートル"),
        ),
        # The IT words of agent replies, said in katakana where a Japanese
        # listener would clearly hear the Latin wrong. The lowercase entries
        # match in any case; the acronyms at the end match as written.
        "words": {
            "access": "アクセス",
            "app": "アプリ",
            "backup": "バックアップ", "branch": "ブランチ", "browser": "ブラウザー",
            "bug": "バグ", "build": "ビルド",
            "cache": "キャッシュ", "check": "チェック", "client": "クライアント",
            "code": "コード", "column": "カラム", "command": "コマンド",
            "commit": "コミット", "config": "コンフィグ",
            "data": "データ", "database": "データベース", "debug": "デバッグ",
            "default": "デフォルト", "delete": "デリート", "deploy": "デプロイ",
            "docker": "ドッカー", "download": "ダウンロード",
            "email": "メール", "error": "エラー",
            "file": "ファイル", "fix": "フィックス",
            "framework": "フレームワーク",
            "git": "ギット", "github": "ギットハブ",
            "hash": "ハッシュ",
            "image": "イメージ", "index": "インデックス",
            "install": "インストール", "issue": "イシュー",
            "job": "ジョブ",
            "key": "キー", "kubernetes": "クーバネティス",
            "library": "ライブラリ", "link": "リンク", "list": "リスト",
            "load": "ロード", "local": "ローカル", "log": "ログ",
            "login": "ログイン",
            "memory": "メモリ", "merge": "マージ",
            "message": "メッセージ",
            "network": "ネットワーク", "node": "ノード", "npm": "エヌピーエム",
            "option": "オプション",
            "package": "パッケージ", "password": "パスワード", "patch": "パッチ",
            "path": "パス", "permission": "パーミッション",
            "plugin": "プラグイン", "port": "ポート",
            "process": "プロセス", "proxy": "プロキシ", "pull": "プル",
            "push": "プッシュ",
            "query": "クエリ", "queue": "キュー",
            "release": "リリース", "remote": "リモート",
            "repository": "リポジトリ", "request": "リクエスト",
            "response": "レスポンス", "retry": "リトライ", "review": "レビュー",
            "schema": "スキーマ", "script": "スクリプト", "search": "サーチ",
            "security": "セキュリティ", "server": "サーバー",
            "service": "サービス", "session": "セッション", "setup": "セットアップ",
            "shell": "シェル", "status": "ステータス", "storage": "ストレージ",
            "system": "システム",
            "table": "テーブル", "task": "タスク",
            "terminal": "ターミナル", "test": "テスト", "tests": "テスト",
            "text": "テキスト", "thread": "スレッド", "timeout": "タイムアウト",
            "token": "トークン",
            "update": "アップデート", "upload": "アップロード", "user": "ユーザー",
            "value": "バリュー", "version": "バージョン",
            "warning": "ワーニング",
            # The acronyms, said letter by letter in katakana, matched as written.
            "API": "エーピーアイ", "CPU": "シーピーユー", "CSS": "シーエスエス",
            "DNS": "ディーエヌエス", "GPU": "ジーピーユー",
            "HTML": "エイチティーエムエル", "HTTP": "エイチティーピー",
            "HTTPS": "エイチティーピーエス", "ID": "アイディー", "IP": "アイピー",
            "JSON": "ジェイソン", "OS": "オーエス", "RAM": "ラム",
            "SQL": "エスキューエル", "SSH": "エスエスエイチ",
            "TCP": "ティーシーピー", "UDP": "ユーディーピー", "UI": "ユーアイ",
            "URL": "ユーアールエル", "UX": "ユーエックス",
            "XML": "エックスエムエル", "YAML": "ヤムル",
        },
    },
    "zh": {
        "code": "这里有一段代码。",
        "table": "这里有一个表格。",
        "diagram": "这里有一张图。",
        "formula_block": "这里有一个公式。",
        "formula": "公式",
        "minus": "负",
        "done": "已完成：",
        "todo": "待办：",
        "this": "这个",
        "these": "这些",
        "stop": "。",
        "sentence": "。！？!?",
        "comma": "，",
        "caveat": _CHINESE_CAVEAT,
        "warning": "注意",
        "range": "到",
        "about": "约",
        "joins": ("和", "与", "或", "或者"),
        "point": "点",
    },
    "zh-Hant": {
        "code": "這裡有一段程式碼。",
        "table": "這裡有一個表格。",
        "diagram": "這裡有一張圖。",
        "formula_block": "這裡有一個公式。",
        "formula": "公式",
        "minus": "負",
        "done": "已完成：",
        "todo": "待辦：",
        "this": "這個",
        "these": "這些",
        "stop": "。",
        "sentence": "。！？!?",
        "comma": "，",
        "caveat": _CHINESE_CAVEAT,
        "warning": "注意",
        "range": "到",
        "about": "約",
        "joins": ("和", "與", "或", "或者"),
        "point": "點",
    },
    "ko": {
        "code": "코드가 있습니다.",
        "table": "표가 있습니다.",
        "diagram": "다이어그램이 있습니다.",
        "formula_block": "수식이 있습니다.",
        "formula": "수식",
        "minus": "마이너스",
        "done": "완료:",
        "todo": "할 일:",
        "this": "이것",
        "joins": ("와", "과", "또는", "나", "이나"),
        "these": "이것들",
        "stop": ".",
        "sentence": ".!?",
        "caveat": "않|없|안 |못|말아|말고|금지|주의|경고|위험|만 |뿐|제외|반드시|필수|아니",
        "warning": "주의",
    },
    "es": {
        "code": "Aquí hay un bloque de código.",
        "table": "Aquí hay una tabla.",
        "diagram": "Aquí hay un diagrama.",
        "formula_block": "Aquí hay una fórmula.",
        "formula": "una fórmula",
        "minus": "menos",
        "done": "Hecho:",
        "todo": "Pendiente:",
        "this": "esto",
        "these": "estos",
        "stop": ".",
        "sentence": ".!?",
        "caveat": r"\b(?:no|nunca|jamás|ni|tampoco|sin|excepto|salvo|solo|sólo|únicamente|aviso|advertencia|cuidado|atención|deben?)\b",
        "warning": "Atención",
        "about": "aproximadamente",
        "joins": ("y", "e", "o", "u"),
        # Spanish puts the noun first: "el archivo `x`" is "este archivo", the article's own
        # form giving the demonstrative's gender and number. Without a noun, the article
        # gives way and "esto" stands alone.
        "articles": {"el": "este", "la": "esta", "los": "estos", "las": "estas",
                     "del": "de este", "al": "a este"},
    },
    "fr": {
        "code": "Voici un bloc de code.",
        "table": "Voici un tableau.",
        "diagram": "Voici un schéma.",
        "formula_block": "Voici une formule.",
        "formula": "une formule",
        "minus": "moins",
        "done": "Fait :",
        "todo": "À faire :",
        "this": "ceci",
        "joins": ("et", "ou"),
        "these": "ceux-ci",
        "stop": ".",
        "sentence": ".!?",
        "caveat": r"\b(?:ne|pas|jamais|sans|sauf|seulement|uniquement|attention|avertissement|doit|doivent|aucune?|ni)\b|\bn['’]",
        "warning": "Attention",
    },
    "de": {
        "code": "Hier steht ein Codeblock.",
        "table": "Hier steht eine Tabelle.",
        "diagram": "Hier steht ein Diagramm.",
        "formula_block": "Hier steht eine Formel.",
        "formula": "eine Formel",
        "minus": "minus",
        "done": "Erledigt:",
        "todo": "Offen:",
        "this": "dies",
        "joins": ("und", "oder"),
        "these": "diese",
        "stop": ".",
        "sentence": ".!?",
        "caveat": r"\b(?:nicht|nie|niemals|kein\w*|ohne|außer|ausser|nur|warnung|achtung|vorsicht|muss|müssen|darf|dürfen)\b",
        "warning": "Achtung",
    },
    "pt": {
        "code": "Aqui há um bloco de código.",
        "table": "Aqui há uma tabela.",
        "diagram": "Aqui há um diagrama.",
        "formula_block": "Aqui há uma fórmula.",
        "formula": "uma fórmula",
        "minus": "menos",
        "done": "Feito:",
        "todo": "A fazer:",
        "this": "isto",
        "joins": ("e", "ou"),
        "these": "estes",
        "stop": ".",
        "sentence": ".!?",
        "caveat": r"\b(?:não|nunca|jamais|nem|sem|exceto|salvo|só|apenas|somente|aviso|cuidado|atenção|devem?)\b",
        "warning": "Atenção",
    },
    "it": {
        "code": "Qui c'è un blocco di codice.",
        "table": "Qui c'è una tabella.",
        "diagram": "Qui c'è un diagramma.",
        "formula_block": "Qui c'è una formula.",
        "formula": "una formula",
        "minus": "meno",
        "done": "Fatto:",
        "todo": "Da fare:",
        "this": "questo",
        "joins": ("e", "o"),
        "these": "questi",
        "stop": ".",
        "sentence": ".!?",
        "caveat": r"\b(?:non|mai|né|senza|eccetto|tranne|solo|soltanto|attenzione|avviso|deve|devono|nessun\w*)\b",
        "warning": "Attenzione",
    },
}


def pack(language):
    """The phrases for a language; an unknown language gets silent ones."""
    found = PACKS.get(language) or PACKS.get(base(language))
    merged = dict(_NEUTRAL)
    if found:
        merged.update(found)
    return merged


def supported():
    """Languages that have their own phrases, besides English."""
    return sorted(PACKS)


WIDE_ENDS = "。！？"  # end a sentence in any text, with or without a space after


def narrow_ends(language):
    """The ASCII marks that end a sentence in a language when a space follows."""
    return "".join(mark for mark in pack(language)["sentence"] if mark in ".!?")
