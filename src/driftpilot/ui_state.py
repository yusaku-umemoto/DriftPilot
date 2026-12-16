"""窓の配置を覚えるファイル(ui-state.json)の読み書き(REQ-374。REQ-370 の置き場所の直し。REQ-381 で「ログを見る」の窓を足した)。

持つのは次の 8 つだけ。
- 比較の窓の AI の欄の境目の位置(compare_split_left。左の面の割合。0.3〜0.9)と、AI の欄を隠したか(compare_ai_hidden)
- 比較の窓の構造化比較のタブの見せ方(compare_structured_view。"list"=一覧と詳細・"table"=表。無い・使えない値は "list"。REQ-409)
- 比較の窓の構造化比較のタブの「一覧で見る」の、一覧と詳細の境目の位置(compare_structured_list_split。一覧の割合。0.2〜0.8。
  無い・使えない値は None=半分ずつ。REQ-430)
- 「ログを見る」の窓の左右の境目の位置(log_view_split_left。左の面の割合。0.15〜0.6)と、左の面の中の上下の境目の位置
  (log_view_lists_split。機器の一覧の割合。0.15〜0.85)
- 「ログを見る」の窓の、出力と AI の欄の境目の位置(log_view_ai_split。出力の側の割合。0.4〜0.9)と、AI の欄を隠したか
  (log_view_ai_hidden。REQ-382)
利用者ごとの設定ファイル(config.toml)の [gui] ではなく、同じフォルダーの別のファイルに置く(raw-compare.json・prompt-profiles.json と
同じ所)。設定の窓はこのファイルを読まず、書かない。設定の窓の保存の確かめ(ADR-0071 決定4。設定ファイルが読み込んだときから変わって
いないか)の対象にもならないので、比較の窓・「ログを見る」の窓で境目を動かしても、設定の窓の保存は断られない。
読むのも書くのも比較の窓(gui_web/compare_api.py)と「ログを見る」の窓(gui_web/log_view_api.py)だけ。

中身は {"schema_version": 1, "compare_split_left": 数, "compare_ai_hidden": 真偽値, "log_view_split_left": 数, "log_view_lists_split": 数}。
UTF-8・字下げ 2・最後に改行 1 つ(raw-compare.json と同じ)。

- 読む(load_compare_layout): 比較の窓を開くとき。ファイルが無い・読めない・UTF-8 や JSON として読めない・中身が表でない・
  schema_version が整数の 1 でないときは、2 つとも初めの値(境目は None=72%、隠した状態は偽=出す)。2 つの値は別々に確かめ、境目は
  数(真偽値を除く)で有限で 0.3〜0.9 の中のときだけ小数 3 桁に丸めて使い、隠した状態は真偽値のときだけ使う。使えない値だけが初めの値になる。
  知らないキーは無視する。例外は出さない。
- 読む(load_log_view_layout): 「ログを見る」の窓を開くとき。(左右の割合 または None, 上下の割合 または None)。読めない・形が違うときは
  (None, None)。2 つの値は別々に、数(真偽値を除く)で有限で、左右は 0.15〜0.6、上下は 0.15〜0.85 の中のときだけ小数 3 桁に丸めて使う。
  使えない値だけが None(初めの値)になる。例外は出さない。
- 書く(save_compare_layout・save_log_view_layout): 今のファイルを読み、渡した値だけを置き換えて全体を書く(窓を 2 つ開いていても、片方が
  書いた値をもう片方が消さない。比較の窓の鍵と「ログを見る」の窓の鍵も互いに消さない)。今のファイルが無い・形が違うときは新しく作る。
  読みが OSError で失敗したときは書かずに OSError を出す(ほかのキーを初めの値に戻さない)。読んで足して書くまではプロセスの中のロックの中。
  形が合っていれば知らないキーも残す(後の版で足したキーを消さない)。
  schema_version がこの版の知る値より新しい整数のファイル(後の版が書いた)は、上書きせずに黙って書かない(読むときは初めの値で動く。
  後の版の鍵を消さないため。2026-12 設計側の決定)。古い・壊れたファイルは今までどおり新しく作る。
  範囲に当てはめるのは読むときだけ。書くときは、数・真偽値であることだけを確かめる。同じフォルダーの一時ファイルに書いて fsync し、
  os.replace で置き換える(途中で落ちても壊れたファイルを残さない。失敗したら一時ファイルを消し、元のファイルを残す)。フォルダーが無ければ作る。
  書けなければ OSError をそのまま出す(呼ぶ側が捨てる)。書ける名前でない・値の形が違うときは ValueError(書かない)。
"""

import json
import math
import os
import tempfile
import threading
from collections.abc import Mapping
from pathlib import Path

from driftpilot.llm_settings import user_config_path

UI_STATE_NAME = "ui-state.json"
SCHEMA_VERSION = 1
# 比較の窓の左右の境目(左の面の割合。数。0.3〜0.9 の外・数でないときは使わない)と、AI の欄を隠したか(真偽値。書かれていなければ偽)
COMPARE_SPLIT_LEFT_KEY = "compare_split_left"
COMPARE_AI_HIDDEN_KEY = "compare_ai_hidden"
# 構造化比較のタブの見せ方(REQ-409 / ADR-0274 決定1)。文字の値。読むときも書くときも、この 2 つのどちらかだけ。既定は一覧
COMPARE_STRUCTURED_VIEW_KEY = "compare_structured_view"
STRUCTURED_VIEW_LIST = "list"
STRUCTURED_VIEW_TABLE = "table"
STRUCTURED_VIEWS = (STRUCTURED_VIEW_LIST, STRUCTURED_VIEW_TABLE)
# 「一覧で見る」の一覧と詳細の境目(一覧の割合。数。0.2〜0.8 の外・数でないときは使わない。REQ-430)。窓はこの範囲の外へ境目を動かさない
COMPARE_STRUCTURED_LIST_SPLIT_KEY = "compare_structured_list_split"
STRUCTURED_LIST_SPLIT_MIN = 0.2
STRUCTURED_LIST_SPLIT_MAX = 0.8
SPLIT_LEFT_MIN = 0.3
SPLIT_LEFT_MAX = 0.9
# 「ログを見る」の窓の左右の境目(左の面の割合。0.15〜0.6)と、左の面の中の上下の境目(機器の一覧の割合。0.15〜0.85)。
# どちらも数。範囲の外・数でないときは使わない(初めの値)。窓はこの範囲の外へ境目を動かさない(動かせる範囲 = 戻せる範囲)
LOG_VIEW_SPLIT_LEFT_KEY = "log_view_split_left"
LOG_VIEW_LISTS_SPLIT_KEY = "log_view_lists_split"
LOG_VIEW_SPLIT_LEFT_MIN = 0.15
LOG_VIEW_SPLIT_LEFT_MAX = 0.6
LOG_VIEW_LISTS_SPLIT_MIN = 0.15
LOG_VIEW_LISTS_SPLIT_MAX = 0.85
# 「ログを見る」の窓の、出力と AI の欄の境目(出力の側の割合。窓の左の端から境目までの幅 ÷ 窓の幅。0.4〜0.9)と、AI の欄を隠したか(真偽値。
# 書かれていなければ偽=出す)。REQ-382。範囲の外・数でないときの境目は使わない(初めの値 0.72=AI の欄が 28%)
LOG_VIEW_AI_SPLIT_KEY = "log_view_ai_split"
LOG_VIEW_AI_HIDDEN_KEY = "log_view_ai_hidden"
LOG_VIEW_AI_SPLIT_MIN = 0.4
LOG_VIEW_AI_SPLIT_MAX = 0.9
# 書く処理(読んで足して書く)をプロセスの中で 1 つずつにするロック
_WRITE_LOCK = threading.Lock()


def ui_state_path(
    *, platform: str | None = None, env: Mapping[str, str] | None = None, home: Path | None = None
) -> Path:
    """ui-state.json の場所(利用者ごとの設定ファイル・raw-compare.json と同じフォルダー)。"""
    return user_config_path(platform=platform, env=env, home=home).parent / UI_STATE_NAME


def _read_object(path: Path) -> dict[str, object] | None:
    """ファイルを読んで、形が合う(表で、schema_version が整数の 1)ときだけ中身を返す。それ以外は None。例外は出さない。"""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    return _parse_object(raw)


def _parse_object(raw: bytes) -> dict[str, object] | None:
    """読んだ中身が、形が合う(表で、schema_version が整数の 1)ときだけ中身を返す。それ以外は None。例外は出さない。"""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    version = data.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        return None
    return data


def _is_newer(raw: bytes) -> bool:
    """読んだ中身が、この版の知る値より新しい schema_version(整数)の表か。例外は出さない。"""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return False
    if not isinstance(data, dict):
        return False
    version = data.get("schema_version")
    return type(version) is int and version > SCHEMA_VERSION


def _is_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # float にできない大きさの整数(400 桁など)は使わない
        return False


def _ratio_in(value: object, low: float, high: float) -> float | None:
    """有限の数(真偽値を除く)で low〜high の中のときだけ、小数 3 桁に丸めた値。それ以外は None。"""
    if _is_number(value) and low <= value <= high:  # type: ignore[operator]
        return round(float(value), 3)  # type: ignore[arg-type]
    return None


def load_compare_layout(path: Path) -> tuple[float | None, bool]:
    """比較の窓を開くときの (左の面の割合または None, AI の欄を隠すか)。読めない・形が違うときは (None, False)。"""
    data = _read_object(path)
    if data is None:
        return None, False
    left = _ratio_in(data.get(COMPARE_SPLIT_LEFT_KEY), SPLIT_LEFT_MIN, SPLIT_LEFT_MAX)
    hidden = data.get(COMPARE_AI_HIDDEN_KEY)
    return left, hidden if isinstance(hidden, bool) else False


def load_compare_structured_view(path: Path) -> str:
    """比較の窓を開くときの構造化比較のタブの見せ方("list" か "table")。読めない・形が違う・使えない値は "list"(REQ-409)。例外は出さない。"""
    data = _read_object(path)
    if data is None:
        return STRUCTURED_VIEW_LIST
    value = data.get(COMPARE_STRUCTURED_VIEW_KEY)
    return value if isinstance(value, str) and value in STRUCTURED_VIEWS else STRUCTURED_VIEW_LIST


def load_compare_structured_list_split(path: Path) -> float | None:
    """比較の窓を開くときの「一覧で見る」の一覧の割合(小数 3 桁)。無い・読めない・数でない・0.2〜0.8 の外は None(半分ずつ。REQ-430)。例外は出さない。"""
    data = _read_object(path)
    if data is None:
        return None
    return _ratio_in(data.get(COMPARE_STRUCTURED_LIST_SPLIT_KEY), STRUCTURED_LIST_SPLIT_MIN, STRUCTURED_LIST_SPLIT_MAX)


def load_log_view_layout(path: Path) -> tuple[float | None, float | None]:
    """「ログを見る」の窓を開くときの (左の面の割合または None, 機器の一覧の割合または None)。

    読めない・形が違うときは (None, None)。2 つは別々に確かめ、使えない値だけが None(初めの値)になる。
    """
    data = _read_object(path)
    if data is None:
        return None, None
    return (
        _ratio_in(data.get(LOG_VIEW_SPLIT_LEFT_KEY), LOG_VIEW_SPLIT_LEFT_MIN, LOG_VIEW_SPLIT_LEFT_MAX),
        _ratio_in(data.get(LOG_VIEW_LISTS_SPLIT_KEY), LOG_VIEW_LISTS_SPLIT_MIN, LOG_VIEW_LISTS_SPLIT_MAX),
    )


def load_log_view_ai_layout(path: Path) -> tuple[float | None, bool]:
    """「ログを見る」の窓を開くときの (出力と AI の欄の境目の割合または None, AI の欄を隠すか)(REQ-382)。

    読めない・形が違うときは (None, False)。2 つは別々に確かめ、境目は数(真偽値を除く)で有限で 0.4〜0.9 の中のときだけ小数 3 桁に
    丸めて使い、隠した状態は真偽値のときだけ使う。使えない値だけが初めの値になる。例外は出さない。
    """
    data = _read_object(path)
    if data is None:
        return None, False
    split = _ratio_in(data.get(LOG_VIEW_AI_SPLIT_KEY), LOG_VIEW_AI_SPLIT_MIN, LOG_VIEW_AI_SPLIT_MAX)
    hidden = data.get(LOG_VIEW_AI_HIDDEN_KEY)
    return split, hidden if isinstance(hidden, bool) else False


def _write_layout(
    path: Path,
    values: Mapping[str, object],
    writable: set[str],
    booleans: set[str],
    choices: Mapping[str, tuple[str, ...]] | None = None,
) -> None:
    """values(writable のうち渡したもの)だけを置き換えて書く共通の部分。

    名前が writable の外・booleans の値が真偽値でない・choices の値が選べる文字のどれでもない・それ以外の値が有限の数でない(真偽値も)ときは
    ValueError(書かない)。
    書けないときは OSError(元のファイルは残り、一時ファイルは消える)。
    今のファイルが後の版の形(_is_newer)なら、何も書かずに戻る(後の版の鍵を消さない)。
    """
    unknown = sorted(set(values) - writable)
    if unknown:
        raise ValueError(f"not writable: {', '.join(unknown)}")
    for key, value in values.items():
        if key in booleans:
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
        elif choices is not None and key in choices:
            if not isinstance(value, str) or value not in choices[key]:
                raise ValueError(f"{key} must be one of {', '.join(choices[key])}")
        elif not _is_number(value):
            raise ValueError(f"{key} must be a finite number")
    # 読んで足して書くまでを、プロセスの中で 1 つずつにする(比較の窓と「ログを見る」の窓が同時に書いても、片方の値を消さない)
    with _WRITE_LOCK:
        # ファイルが無いときだけ新しく作る。読みが一時的に失敗した(OSError)ときは書かない(ほかのキーを初めの値に戻さない)
        try:
            raw: bytes | None = path.read_bytes()
        except FileNotFoundError:
            raw = None
        if raw is not None and _is_newer(raw):
            return  # 後の版が書いたファイル。上書きしない(この版は初めの配置で動いている)
        current = _parse_object(raw) if raw is not None else None
        data: dict[str, object] = dict(current or {"schema_version": SCHEMA_VERSION})
        data.update(values)
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        tmp: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", newline="\n", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
            ) as fh:
                tmp = Path(fh.name)
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            tmp = None
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)


def save_compare_layout(path: Path, values: Mapping[str, object]) -> None:
    """values(compare_split_left・compare_ai_hidden・compare_structured_view・compare_structured_list_split のうち渡したもの)だけを置き換えて書く。

    名前がこの 4 つ以外・隠した状態が真偽値でない・境目が有限の数でない(真偽値も)・見せ方が "list"・"table" 以外のときは ValueError(書かない)。
    範囲に当てはめるのは読むときだけ。
    書けないときは OSError(元のファイルは残り、一時ファイルは消える)。
    """
    _write_layout(
        path,
        values,
        {COMPARE_SPLIT_LEFT_KEY, COMPARE_AI_HIDDEN_KEY, COMPARE_STRUCTURED_VIEW_KEY, COMPARE_STRUCTURED_LIST_SPLIT_KEY},
        {COMPARE_AI_HIDDEN_KEY},
        {COMPARE_STRUCTURED_VIEW_KEY: STRUCTURED_VIEWS},
    )


def save_log_view_layout(path: Path, values: Mapping[str, object]) -> None:
    """values(log_view_split_left・log_view_lists_split・log_view_ai_split・log_view_ai_hidden のうち渡したもの)だけを置き換えて書く。

    名前がこの 4 つ以外・値の形が違う(隠した状態が真偽値でない・ほかが有限の数でない。真偽値も)ときは ValueError(書かない)。
    範囲に当てはめるのは読むときだけ。
    書けないときは OSError(元のファイルは残り、一時ファイルは消える)。比較の窓の鍵とほかの鍵は残す。
    """
    _write_layout(
        path,
        values,
        {LOG_VIEW_SPLIT_LEFT_KEY, LOG_VIEW_LISTS_SPLIT_KEY, LOG_VIEW_AI_SPLIT_KEY, LOG_VIEW_AI_HIDDEN_KEY},
        {LOG_VIEW_AI_HIDDEN_KEY},
    )
