"""比較結果の保存と読み込み(ADR-0017 / REQ-14)。

保存は明示的な操作で、run_compare は保存しない(比較は副作用の無い処理のまま)。
入口は build_record で中身を組み立て、save で書く。REQ-15 の JSON Lines の1行は build_record の返り値の後ろに
最上位の job(JobMeta)を足したもの(docs/notes/req-15-batch.md)。
マスキングはしない(決定4)。保存ファイルは入力と同じ機密度(社外秘)として扱う。
形と全キーの意味は docs/notes/req-14-storage.md。
"""

import copy
import dataclasses
import functools
import hashlib
import json
import os
import re
import types
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, TypedDict, Union, get_args, get_origin, get_type_hints, is_typeddict

import driftpilot
if TYPE_CHECKING:
    from driftpilot.config_parser import registry
    from driftpilot.diff_engine import NormalizationRule
from driftpilot.compare_parts import diff_engine_first
from driftpilot.platform_names import AUTO_PLATFORM
from driftpilot.core import SCHEMA_VERSION, CompareOutcome, CompareRequest
from driftpilot.core.types import SIDES, Conversation, KindChoice, Mode, bind_diff_types
from driftpilot.llm_analyzer.types import SentCompare
from driftpilot.coverage_report import FOLD_VERSION
from driftpilot.messages import STORE_TEXTS as _T
from driftpilot.raw_keys import RawOptionsError, options_from_plain, options_to_plain
from driftpilot.segmentation import Exposure
from driftpilot.storage.files import write_new_atomic

# 最上位のキー。読み込みでは全部があることを確かめる(欠けたものを「無い」と読まない)
RECORD_KEYS = ("schema_version", "saved_at", "inputs", "settings", "tools", "contains_config_values", "result")
# 一括比較の1行だけが持つ最上位のキー(REQ-15)。あれば JobMeta として検査する。無いのが1件の比較
JOB_KEY = "job"
# REQ-269 で足した job の項目。比較の窓で手で組にした行だけ true を書く(自動の組の行・今の保存は今と1文字も変えない)。
# 版を据え置いたため、無い保存も読む(あれば true か false だけ受け取る)
PAIRED_BY_HAND_KEY = "paired_by_hand"
# REQ-444 で足した job の項目。複数の機器のログをまとめて比べた行だけ {"before": 名前|null, "after": 名前|null} を書く(ADR-0295 決定6)。
# 版を据え置いたため、無い保存も読む(あれば before と after の両方がそろい、どちらも文字列か null のものだけ受け取る)
DEVICES_KEY = "devices"
# REQ-16 で足した result の項目。版を据え置いたため、これが無い保存(REQ-16 より前)も読む(docs/notes/req-14-storage.md)
LLM_KEY = "llm"
# REQ-22 で足した result の項目。同じく版を据え置いたため、これが無い保存(REQ-22 より前)も空のリストとして読む
EXCLUSIONS_KEY = "exclusions"
# REQ-179 で足した result.segmentation.<側>.split の項目。同じく版を据え置いたため、これが無い保存(REQ-179 より前)も 0 として読む
PAGER_MARKS_KEY = "pager_marks"
# REQ-209 で足した項目。機種を自動にして config と決まったときだけ書く(自動でない保存は今と1文字も変えない)。
# 版を据え置いたため、無い保存も読む(result.auto_platform は None、settings.platform_used は無いまま)
AUTO_PLATFORM_KEY = "auto_platform"
PLATFORM_USED_KEY = "platform_used"
# REQ-227 で足した項目。単純比較の設定が既定でないときだけ書く(既定の保存は今と1文字も変えない)。
# 版を据え置いたため、無い保存も読む(result.raw.options・result.show.raw.options は None、settings.raw_options は無いまま)
RAW_OPTIONS_KEY = "raw_options"
RESULT_RAW_OPTIONS_KEY = "options"
# REQ-242 で足した result の項目(ADR-0179 決定2)。AI の答えがあり、やり取りのどれかに値があるときだけ書く
# (答えが無い保存・やり取りの無い保存は今と1文字も変えない)。版を据え置いたため、無い保存も読む(None)
CONVERSATION_KEY = "conversation"
# 別の比較を足した件の印とタブの一覧、最初の送信で足した件の欄(REQ-449)。0.2.17 は知らないキーとして読み飛ばす
FIRST_ADDED_KEY = "first_added"
OTHER_COMPARE_KEY = "other_compare"
COMPARES_KEY = "compares"
# 保存の turns の中の、会話に足した差分の件の種類(REQ-434 / ADR-0285 決定8)。kind の無い件は今までの {question, answer}
ADDED_DIFF_KIND = "added_diff"
# REQ-281 で足した result.show の項目(ADR-0200)。表で比べたときも単純比較を流し、説明できなかった行の数を持つ。
# 版を据え置いたため、これが無い保存(REQ-281 より前)も 0 として読む(show の組は method が structured か raw のまま)
SHOW_UNEXPLAINED_KEY = "unexplained_lines"
# REQ-358 で足した result.show の項目(ADR-0239 決定4)。置き換えで同じとみなした表の列の値の数。1 以上のときだけ書く
# (0 の保存は今と 1 文字も変えない)。版を据え置いたため、無い保存も 0 として読む
SHOW_REPLACED_SAME_KEY = "replaced_same"
# REQ-367 で足した result.show の項目。比べない列(この窓だけの設定)のうち表に出てきた列の名前。空のときは書かない
# (空の保存は今と 1 文字も変えない)。版を据え置いたため、無い保存も空として読む
SHOW_SKIPPED_COLUMNS_KEY = "skipped_columns"
# REQ-418 で足した result.llm の項目(ADR-0281 決定3)。秘密語を伏せずに送った解析(偽)のときだけ書く
# (伏せて送った保存・解析しない保存は今と 1 文字も変えない)。版を据え置いたため、無い保存も真(伏せて送った)として読む
LLM_MASK_SECRETS_KEY = "mask_secrets"
# REQ-423 で足した result.llm の項目(ADR-0276 の追記 2026-12-12)。伏せていない添付を付けて送った解析(真)のときだけ書く
# (添付なしの保存は今と 1 文字も変えない)。版を据え置いたため、無い保存も偽として読む。真偽だけで、添付の名前・数・SHA-256 は書かない
LLM_ATTACHMENTS_SENT_KEY = "attachments_sent"
RULE_HITS_KEY = "rule_hits"  # result.raw.options.rule_hits(ルールごとの当たった行の数。REQ-359。ルールが 0 個なら書かない)
LINE_HITS_KEY = "line_hits"  # result.raw.options.line_hits(行ごとに当たったルールの番号。REQ-366。ルールが 0 個なら書かない)
DEFAULT_LABEL = "compare"
_UNSAFE_LABEL = re.compile(r"[^A-Za-z0-9._-]")
_MISSING = object()
# 保存の形の版(2026-12 設計側の決定)。SCHEMA_VERSION("1")は 0.2.16 までの公開した版が読める形。
# "2" は、"1" しか知らない公開済みの版(0.2.16 以前)が形の誤りで断る物を含む保存だけに書く(required_schema_version)。
# 今の版は両方を読み、ほかの値("3" 以上・無い・文字でない)は版の違いとして断る(ADR-0017 決定5)
EXTENDED_SCHEMA_VERSION = "2"
READABLE_SCHEMA_VERSIONS = (SCHEMA_VERSION, EXTENDED_SCHEMA_VERSION)


# メタ情報の形。読み込みでは result と同じく型ヒントに従って検査し、欠けた項目・型の違いを拒否する。
# build_record が書くキーとの一致はテストで検査している
class InputMeta(TypedDict):
    name: str
    path: str | None
    # null は入力を読めなかった側だけ(result.error.stage が read_input で、error.detail.sides にある側。REQ-15)。
    # それ以外の null は拒否する
    sha256: str | None
    line_count: int | None
    command: str | None
    default_exposure: Exposure | None


class InputsMeta(TypedDict):
    before: InputMeta
    after: InputMeta


class SettingsMeta(TypedDict):
    mode: Mode
    kind: KindChoice
    platform: str | None
    show_command: str | None
    enabled_rule_ids: list[str] | None
    effective_rule_ids: list[str] | None
    rules_fingerprint: str | None


class ToolsMeta(TypedDict):
    driftpilot: str
    hier_config: str | None
    patterns_fingerprint: str
    patterns_count: int
    fold_version: str


class RecordMeta(TypedDict):
    schema_version: str
    saved_at: str
    inputs: InputsMeta
    settings: SettingsMeta
    tools: ToolsMeta
    contains_config_values: Literal[True]


class SelectionSourceMeta(TypedDict):
    before: Literal["job", "defaults"] | None
    after: Literal["job", "defaults"] | None


class JobMeta(TypedDict):
    """一括比較(REQ-15)の1行だけが持つ最上位の job。1件の比較(compare --save)には無い。"""

    id: str
    label: str | None
    index: int
    selection_source: SelectionSourceMeta


class StorageError(Exception):
    """保存・読み込みの失敗。入口は利用者向けのエラーとして扱う。"""


class StorageFormatError(StorageError):
    """版は合っているが、中身が保存の形になっていない(項目の欠け、型の違い)。"""


class UnsupportedSchemaVersion(StorageError):
    """版が今の版の読める版(READABLE_SCHEMA_VERSIONS)でない。変換せずに拒否する(決定5)。"""

    def __init__(self, where: str, found: Any) -> None:
        self.where = where
        self.found = found
        self.expected = SCHEMA_VERSION  # 今の版が "1" で書く形の版(読める版の全部は readable)
        self.readable = READABLE_SCHEMA_VERSIONS
        shown = _T["none_label"] if found is _MISSING else repr(found)
        expected = ", ".join(repr(v) for v in READABLE_SCHEMA_VERSIONS)
        super().__init__(_T["version_mismatch"].format(where=where, shown=shown, expected=expected))


class StoredRecord(NamedTuple):
    """読み込んだ保存ファイル。meta は result 以外の最上位の項目、outcome は組み立て直した結果。"""

    meta: dict[str, Any]
    outcome: CompareOutcome


# --- 組み立て ---


def to_plain(value: Any) -> Any:
    """JSON にできる形へ変える。dataclass は項目名をそのままキーにする(asdict 相当)。

    タプルはリスト、IPv4Interface などは文字列にする。None はキーを残して null にする。
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        # metadata の saved が False の欄(見せるためだけに持つ値。REQ-380 の元の行)は書かない
        return {f.name: to_plain(getattr(value, f.name)) for f in dataclasses.fields(value) if f.metadata.get("saved", True)}
    if isinstance(value, dict):
        return {str(k): to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def rules_fingerprint(rules: list[NormalizationRule] | None) -> str | None:
    """読み込んだ正規化ルールの指紋。読み込み順に依存しないよう id 順に並べる。ルールなしは None。

    flags を含めるのは、core はコンパイル済みの正規表現を受け取れるため、re.IGNORECASE などの違いが
    正規表現の文字列だけでは見えないから。platform / exclusion_reason は値があるときだけ含める
    (REQ-22 より前のルールの指紋を動かさない)。
    """
    if not rules:
        return None
    items = []
    for r in sorted(rules, key=lambda r: r.id):
        item: dict[str, Any] = {
            "id": r.id,
            "scope": r.scope,
            "pattern": r.pattern.pattern,
            "flags": r.pattern.flags,
            "replacement": r.replacement,
            "default_enabled": r.default_enabled,
        }
        if r.platform is not None:
            item["platform"] = r.platform
        if r.exclusion_reason is not None:
            item["exclusion_reason"] = r.exclusion_reason
        items.append(item)
    text = json.dumps(items, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _effective_rule_ids(request: CompareRequest, outcome: CompareOutcome) -> list[str] | None:
    """kind が決まっていれば、select_rules で選ばれるルールの ID。決まる前に止まったときは None。

    ルールは core と同じく、要求に無ければ同梱の機種のルール。config では --platform を機種として渡す(REQ-22)。
    """
    diff_engine_first()
    from driftpilot.diff_engine.normalization import select_rules
    from driftpilot.core.compare import effective_rules
    if outcome.kind is None:
        return None
    platform = _used_platform(request, outcome) if outcome.kind == "config" else None
    try:
        return [r.id for r in select_rules(effective_rules(request), outcome.kind, request.enabled_rule_ids, platform)]
    except ValueError:  # 指定の誤り。raw を実行しない mode では比較が止まらないため、ここに来うる
        return None


def _rules_fingerprint(request: CompareRequest, effective_ids: list[str] | None) -> str | None:
    """要求のルールの指紋。要求に無いときは、同梱のルールが選ばれたときだけ同梱のルールの指紋(A型・B型は None のまま)。"""
    diff_engine_first()
    from driftpilot.diff_engine.normalization import builtin_rules
    if request.rules is not None:
        return rules_fingerprint(request.rules)
    return rules_fingerprint(builtin_rules()) if effective_ids else None


def _unread_sides(outcome: CompareOutcome) -> set[str]:
    """結果が「読めなかった」と言っている側。sha256 / line_count を null にしてよいのは、この側だけ。

    入力を読む前に止まった結果(error.stage が read_input)の error.detail.sides に書かれた側。それ以外は空。
    """
    error = outcome.error
    if outcome.status != "error" or error is None or error.stage != "read_input":
        return set()
    sides = error.detail.get("sides")
    if not isinstance(sides, list):
        return set()
    return {side for side in sides if side in SIDES}


def _config_platform(request: CompareRequest, outcome: CompareOutcome) -> str | None:
    """指紋を取る表の機種。config として比べた(または比べようとした)ときだけ --platform を系統として読む(REQ-21)。

    show と判定された結果や、種類が決まる前に止まった auto の結果は A型の表(今までどおり)。
    表が無い機種(fujitsu_srs)はエラーの結果なので、A型の表にする。
    """
    from driftpilot.config_parser import platforms
    kind = outcome.kind or (request.kind if request.kind != "auto" else None)
    platform = _used_platform(request, outcome)
    if kind != "config" or platform not in platforms.FLAT_PLATFORMS:
        return None
    return platform


def _used_platform(request: CompareRequest, outcome: CompareOutcome) -> str | None:
    """config の系統として読む名前。機種が自動なら判定で使った系統(ADR-0151 決定4)、ほかは --platform のまま。"""
    if request.platform != AUTO_PLATFORM:
        return request.platform
    return outcome.auto_platform.used if outcome.auto_platform is not None else None


def _package_version(name: str) -> str | None:
    """入っているパッケージの版。無ければ None。

    プロセスの中で変わらないので、名前ごとに 1 回だけ読む(一括比較では保存の 1 行ごとに呼ばれ、メタデータを
    探す時間が積もるため)。覚える鍵に読む関数(metadata.version)も入れるので、テストが差し替えれば読み直す。
    """
    return _read_package_version(name, metadata.version)


@functools.lru_cache(maxsize=32)
def _read_package_version(name: str, read: Callable[[str], str]) -> str | None:
    try:
        return read(name)
    except metadata.PackageNotFoundError:
        return None


# 表の指紋の覚え。機種の名前 → ((その機種の表, A型の表), 指紋)。表は同梱のもので、利用者の設定や環境変数では変わらない
_FINGERPRINTS: dict[str | None, tuple[tuple[object, object], registry.PatternsFingerprint]] = {}


def _patterns_fingerprint(platform: str | None) -> registry.PatternsFingerprint:
    """platforms.patterns_fingerprint(platform) と同じ値。表が同じものの間は 1 回だけ計算して覚える。

    指紋は platforms.FLAT_PLATFORMS のその機種の表(B型以降)か registry.ALL_PATTERNS(A型)だけから決まる。
    覚えるときにその 2 つを持ち、同じもの(is)のときだけ覚えた値を返す。テストが表を差し替えれば計算し直す
    (持っている間は差し替える前の表が消えないので、別の表を同じものと取り違えない)。
    """
    from driftpilot.config_parser import platforms, registry
    tables = (platforms.FLAT_PLATFORMS.get(platform or ""), registry.ALL_PATTERNS)
    hit = _FINGERPRINTS.get(platform)
    if hit is not None and hit[0][0] is tables[0] and hit[0][1] is tables[1]:
        return hit[1]
    value = platforms.patterns_fingerprint(platform)
    _FINGERPRINTS[platform] = (tables, value)
    return value


def _path(source_paths: Mapping[str, str | os.PathLike[str] | None], side: str) -> str | None:
    value = source_paths.get(side)
    if value is None:
        return None
    text = os.fspath(value)
    if not text:
        raise ValueError(_T["source_path_empty"].format(side=side))
    return text


def build_record(
    request: CompareRequest,
    outcome: CompareOutcome,
    *,
    source_paths: Mapping[str, str | os.PathLike[str] | None],
    saved_at: datetime | None = None,
    unread_sides: Iterable[str] = (),
) -> dict[str, Any]:
    """保存する中身を組み立てる。source_paths は入口が渡す入力のパス(貼り付けなどパスが無い側は None)。

    unread_sides は入力を読めなかった側(REQ-15)。その側の sha256 / line_count は null にする
    (空のテキストのハッシュを書くと「空の入力だった」と読めてしまうため)。結果が読めなかったと言っている側
    (error.stage が read_input の error.detail.sides)と一致させる。
    """
    unknown = set(source_paths) - set(SIDES)
    if unknown:
        raise ValueError(_T["source_paths_keys"].format(names=sorted(unknown)))
    unread = set(unread_sides)
    if unread - set(SIDES):
        raise ValueError(_T["unread_sides_keys"].format(names=sorted(unread - set(SIDES))))
    if unread != _unread_sides(outcome):
        raise ValueError(
            _T["unread_sides_mismatch"].format(unread=sorted(unread), declared=sorted(_unread_sides(outcome)))
        )
    if saved_at is None:
        saved_at = datetime.now(timezone.utc).astimezone()
    elif saved_at.tzinfo is None or saved_at.utcoffset() is None:
        raise ValueError(_T["saved_at_timezone"])

    sides = {"before": request.before, "after": request.after}
    inputs: dict[str, Any] = {}
    for side in SIDES:
        text = sides[side].text
        seg = outcome.segmentation[side] if outcome.segmentation else None
        exposure = outcome.default_exposure[side] if outcome.default_exposure else None
        read = side not in unread
        inputs[side] = {
            "name": sides[side].name,
            "path": _path(source_paths, side),
            "sha256": hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest() if read else None,
            "line_count": len(text.splitlines()) if read else None,
            "command": seg.selected.command if seg and seg.selected else None,
            "default_exposure": exposure.state if exposure else None,
        }
    fp = _patterns_fingerprint(_config_platform(request, outcome))
    effective_ids = _effective_rule_ids(request, outcome)
    settings: dict[str, Any] = {
        "mode": request.mode,
        "kind": request.kind,
        "platform": request.platform,
        "show_command": request.show_command,
        "enabled_rule_ids": list(request.enabled_rule_ids) if request.enabled_rule_ids is not None else None,
        "effective_rule_ids": effective_ids,
        "rules_fingerprint": _rules_fingerprint(request, effective_ids),
    }
    result = to_plain(outcome)
    if outcome.auto_platform is not None:
        settings[PLATFORM_USED_KEY] = outcome.auto_platform.used
    else:
        del result[AUTO_PLATFORM_KEY]
    if not request.raw_options.is_default():
        settings[RAW_OPTIONS_KEY] = options_to_plain(request.raw_options)
    for raw in _raw_dicts(result):
        if raw.get(RESULT_RAW_OPTIONS_KEY, _MISSING) is None:
            del raw[RESULT_RAW_OPTIONS_KEY]
        elif isinstance(record := raw.get(RESULT_RAW_OPTIONS_KEY), dict):
            for key in (RULE_HITS_KEY, LINE_HITS_KEY):
                if record.get(key, _MISSING) is None:
                    del record[key]  # ルールが 0 個のときは書かない(今と 1 文字も変えない。REQ-359・REQ-366)
    if isinstance(show := result.get("show"), dict) and not show.get(SHOW_REPLACED_SAME_KEY):
        show.pop(SHOW_REPLACED_SAME_KEY, None)  # 0 のときは書かない(今と 1 文字も変えない。REQ-358)
    if isinstance(show := result.get("show"), dict) and not show.get(SHOW_SKIPPED_COLUMNS_KEY):
        show.pop(SHOW_SKIPPED_COLUMNS_KEY, None)  # 空のときは書かない(今と 1 文字も変えない。REQ-367)
    if isinstance(llm := result.get(LLM_KEY), dict) and llm.get(LLM_MASK_SECRETS_KEY) is True:
        del llm[LLM_MASK_SECRETS_KEY]  # 伏せて送ったときは書かない(今と 1 文字も変えない。REQ-418)
    if isinstance(llm := result.get(LLM_KEY), dict) and llm.get(LLM_ATTACHMENTS_SENT_KEY) is False:
        del llm[LLM_ATTACHMENTS_SENT_KEY]  # 伏せていない添付を付けていないときは書かない(今と 1 文字も変えない。REQ-423)
    conversation = conversation_plain(outcome)
    if conversation is None:
        del result[CONVERSATION_KEY]  # 答えが無い・やり取りの無い保存は今と1文字も変えない(auto_platform と同じ)
    else:
        result[CONVERSATION_KEY] = conversation
    record = {
        "schema_version": SCHEMA_VERSION,
        "saved_at": saved_at.isoformat(timespec="seconds"),
        "inputs": inputs,
        "settings": settings,
        "tools": {
            "driftpilot": driftpilot.__version__,
            "hier_config": _package_version("hier-config"),
            "patterns_fingerprint": fp.digest,
            "patterns_count": fp.count,
            "fold_version": FOLD_VERSION,
        },
        "contains_config_values": True,
        "result": result,
    }
    _stamp_schema_version(record)
    return record


def required_schema_version(record: Mapping[str, Any]) -> str:
    """保存(build_record の形の dict。一括比較の行も同じ)を書くときの schema_version。

    "1" しか知らない公開済みの版(0.2.16 以前)が形の誤りで断る物を含むときだけ EXTENDED_SCHEMA_VERSION("2")。
    含まなければ SCHEMA_VERSION("1")のまま(古い版でも開ける保存を、開けなくしない)。
    今その物に当たるのは、result.conversation.turns の種類のある件(足した差分 added_diff。REQ-434)と、
    最初の送信で足した別の比較 result.conversation.first_added(REQ-449)だけ。

    0.2.16 の読み方が断る形を足したら、ここに足す。断るのは、0.2.16 の型に無い Literal の値・0.2.16 が必須として読む欄の欠けや型の違い・
    settings.raw_options の知らないキー・turns の question と answer の無い件など(知らないキーは、ほかの所では読み飛ばす)。
    tests/test_saved_record_versions.py が、0.2.16 が読める形の一覧(tests/saved_record_v1.py)の外の物を "1" で書くと落ちる。
    """
    result = record.get("result")
    conversation = result.get(CONVERSATION_KEY) if isinstance(result, Mapping) else None
    turns = conversation.get("turns") if isinstance(conversation, Mapping) else None
    if isinstance(turns, list) and any(isinstance(turn, Mapping) and "kind" in turn for turn in turns):
        return EXTENDED_SCHEMA_VERSION
    if isinstance(conversation, Mapping) and conversation.get(FIRST_ADDED_KEY) is not None:
        return EXTENDED_SCHEMA_VERSION
    return SCHEMA_VERSION


def _stamp_schema_version(record: dict[str, Any]) -> None:
    """最上位と result の schema_version を、中身に合う版(required_schema_version)にする。キーの並びは変えない。"""
    version = required_schema_version(record)
    record["schema_version"] = version
    if isinstance(result := record.get("result"), dict) and "schema_version" in result:
        result["schema_version"] = version


def conversation_plain(outcome: CompareOutcome) -> dict[str, Any] | None:
    """保存の result.conversation に書く形(ADR-0179 決定2)。書かないときは None。

    書くのは、AI の答えがあり(llm の状態が done で、答えが文字)、最初の依頼・送り先の名前・やり取りのどれかに値があるときだけ。
    形は {"first_request", "profile", "turns": [{"question", "answer"}, …]}。
    """
    llm = outcome.llm
    answered = llm is not None and llm.status == "done" and isinstance(llm.answer, str)
    return _plain_conversation(outcome.conversation, answered)


def _plain_conversation(conversation: Conversation | None, answered: bool) -> dict[str, Any] | None:
    """conversation_plain の本体(答えがあるかは呼ぶ側が決める)。"""
    if conversation is None or not answered:
        return None
    if (
        conversation.first_request is None
        and conversation.profile is None
        and not conversation.turns
        and conversation.first_added is None
    ):
        return None
    # 足した差分(REQ-434)は、その質問の件の直前に種類 added_diff の 1 件として入れる。足した差分が無ければ今と同じバイト
    added: dict[int, list[tuple[str, str]]] = {}
    for position, title, text in conversation.added:
        added.setdefault(position, []).append((title, text))
    turns: list[dict[str, Any]] = []
    compares = dict(conversation.added_compares)
    for index, (question, answer) in enumerate(conversation.turns):
        for title, text in added.get(index, ()):
            entry = {"kind": ADDED_DIFF_KIND, "title": title, "text": text}
            if index in compares:
                entry.update(_compares_plain(compares[index]))  # 別の比較を足した件(REQ-449)。ほかの件は今と同じバイト
            turns.append(entry)
        turns.append({"question": question, "answer": answer})
    plain: dict[str, Any] = {
        "first_request": conversation.first_request,
        "profile": conversation.profile,
        "turns": turns,
    }
    if (first := conversation.first_added) is not None:
        plain[FIRST_ADDED_KEY] = {
            "kind": ADDED_DIFF_KIND,
            "title": first.title,
            "text": first.text,
            **_compares_plain(first.compares),
        }
    return plain


def _compares_plain(compares: tuple[SentCompare, ...]) -> dict[str, Any]:
    """別の比較を足した件に足す印とタブの一覧(送った形の名前・件数・全文の有無。REQ-449)。"""
    return {
        OTHER_COMPARE_KEY: True,
        COMPARES_KEY: [{"name": item.name, "diffs": item.diffs, "full": item.full} for item in compares],
    }


def resaved_record(
    record: Mapping[str, Any], conversation: Conversation | None, saved_at: datetime, *, attachments_sent: bool = False
) -> dict[str, Any]:
    """開いた保存(読み込んだ dict)を保存し直す中身(REQ-242 §4)。元の dict は変えずに写しを返す。

    替えるのは最上位の saved_at(同じ場所に入れる)と result.conversation(conversation_plain と同じ決まりで、置き換えるか、
    足すか、消す)と、それに合わせた schema_version(required_schema_version)だけ。ほかのキー・値・並びはそのまま残す。
    答えがあるかは保存の result.llm で決める。
    attachments_sent が真(開いた後の続けての質問でファイルのままの添付を渡した。REQ-423)なら、result.llm に
    attachments_sent: true を足す(真偽だけ。偽のときは足さず、開いた保存の印はそのまま残る)。
    """
    if saved_at.tzinfo is None or saved_at.utcoffset() is None:
        raise ValueError(_T["saved_at_timezone"])
    copied = copy.deepcopy(dict(record))
    copied["saved_at"] = saved_at.isoformat(timespec="seconds")
    result = copied["result"]
    llm = result.get(LLM_KEY)
    answered = isinstance(llm, dict) and llm.get("status") == "done" and isinstance(llm.get("answer"), str)
    if attachments_sent and isinstance(llm, dict):
        llm[LLM_ATTACHMENTS_SENT_KEY] = True
    plain = _plain_conversation(conversation, answered)
    if plain is None:
        result.pop(CONVERSATION_KEY, None)
    else:
        result[CONVERSATION_KEY] = plain
    # 版は替えた中身に合わせ直す(足した差分を足せば "2"、無くなれば "1")。今の版が読めた保存は、ほかの所に 0.2.16 が断る物を持たない
    _stamp_schema_version(copied)
    return copied


# --- 書き出し ---


def default_filename(record: Mapping[str, Any], label: str | None = None) -> str:
    """`<saved_at の YYYYMMDD-HHMMSS>_<ラベル>.json`。ラベルの記号は `_` に置き換える。"""
    stamp = datetime.fromisoformat(record["saved_at"]).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}_{_UNSAFE_LABEL.sub('_', label or DEFAULT_LABEL)}.json"


def save(record: Mapping[str, Any], path: str | os.PathLike[str], *, label: str | None = None) -> Path:
    """record を UTF-8 の JSON で書き、書いたパスを返す。path が既存のディレクトリなら名前を自動で付ける。

    既にあるファイルは上書きしない(排他作成)。親ディレクトリも自動では作らない(決定3)。
    """
    target = Path(path)
    if target.is_dir():
        target = target / default_filename(record, label)
    text = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    try:
        data = text.encode("utf-8")  # 孤立サロゲートなど UTF-8 にできない文字は、書く前に断る
        write_new_atomic(target, lambda fh: fh.write(data))
    except UnicodeEncodeError as exc:
        raise StorageError(_T["cannot_write"].format(target=target, reason=type(exc).__name__)) from exc
    except FileExistsError as exc:
        raise StorageError(_T["exists"].format(target=target)) from exc
    except FileNotFoundError as exc:
        raise StorageError(_T["no_folder"].format(target=target)) from exc
    except OSError as exc:
        raise StorageError(_T["cannot_write"].format(target=target, reason=exc.strerror or exc)) from exc
    return target


# --- 読み込み ---


def load(path: str | os.PathLike[str]) -> StoredRecord:
    """保存ファイルを読む。版が違えば UnsupportedSchemaVersion、形が違えば StorageFormatError。"""
    return load_raw(path)[1]


def load_raw(path: str | os.PathLike[str]) -> tuple[Any, StoredRecord]:
    """load と同じ決まりで読み、読み込んだ JSON の値(dict)も返す(開いた保存を保存し直すため。REQ-242 §4)。"""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")  # BOM 付きの UTF-8 も読む
    except UnicodeDecodeError as exc:
        raise StorageFormatError(_T["not_utf8"].format(path=path)) from exc
    except OSError as exc:
        raise StorageError(_T["cannot_read"].format(path=path, reason=exc.strerror or exc)) from exc
    try:
        record = json.loads(text)
    except json.JSONDecodeError as exc:
        raise StorageFormatError(_T["not_json"].format(path=path, error=exc)) from exc
    except (RecursionError, ValueError) as exc:  # 深すぎる入れ子・桁の多すぎる整数
        raise StorageFormatError(_T["not_json"].format(path=path, error=type(exc).__name__)) from exc
    return record, from_record(record)


def from_record(record: Any) -> StoredRecord:
    """build_record の形の dict を読む。版を最初に確かめ、違えば組み立てずに拒否する。"""
    # 結果の型の注釈(差分の部品の型)は TYPE_CHECKING の下にある。組み立てで実行時に読み解くので、先に結び付ける(ADR-0290)。
    # 保存した結果を組み立てる入口はここだけ(load・load_raw もここを通る)
    bind_diff_types()
    if not isinstance(record, dict):
        raise StorageFormatError(_T["file_not_object"])
    found = record.get("schema_version", _MISSING)
    if type(found) is not str or found not in READABLE_SCHEMA_VERSIONS:
        raise UnsupportedSchemaVersion("schema_version", found)
    result = record.get("result")
    if isinstance(result, dict):
        found = result.get("schema_version", _MISSING)
        if type(found) is not str or found not in READABLE_SCHEMA_VERSIONS:
            raise UnsupportedSchemaVersion("result.schema_version", found)
        # "2" は保存の印(0.2.16 以前の版に断らせるため)。組み立てる結果は今の版の結果の形なので、結果の版は SCHEMA_VERSION にする
        result = {**result, "schema_version": SCHEMA_VERSION}
    missing = [k for k in RECORD_KEYS if k not in record]
    if missing:
        raise StorageFormatError(_T["file_missing_items"].format(names=", ".join(missing)))
    # 再現に必要な情報(ハッシュ・指紋・版)が欠けたファイルを、正常な保存結果として受け取らない
    meta = _build(RecordMeta, {k: v for k, v in record.items() if k != "result"}, "")
    try:
        saved_at = datetime.fromisoformat(meta["saved_at"])
    except ValueError as exc:
        raise _fail("saved_at", _T["date_unreadable"].format(value=meta["saved_at"])) from exc
    if saved_at.utcoffset() is None:
        raise _fail("saved_at", _T["no_timezone"])
    if isinstance(result, dict) and LLM_KEY not in result:
        # REQ-16 より前の保存には result.llm が無い。欠けを受け入れるのはこの項目と下の exclusions・pager_marks だけで、
        # None(未記録)として読む
        result = {**result, LLM_KEY: None}
    if isinstance(result, dict) and EXCLUSIONS_KEY not in result:
        # REQ-22 より前の保存には result.exclusions が無い。その頃は比較から外す仕組みが無かったので、空として読む
        result = {**result, EXCLUSIONS_KEY: []}
    if isinstance(result, dict) and AUTO_PLATFORM_KEY not in result:
        # 機種が自動でない保存と REQ-209 より前の保存には result.auto_platform が無い。None(自動でない)として読む
        result = {**result, AUTO_PLATFORM_KEY: None}
    if isinstance(result, dict):
        result = _fill_llm_mask_secrets(result)
        result = _fill_llm_attachments_sent(result)
        result = _fill_pager_marks(result)
        result = _fill_raw_options(result)
        result = _fill_show_unexplained(result)
        result = _fill_show_replaced_same(result)
        result = _fill_show_skipped_columns(result)
        # REQ-242 より前の保存・答えが無い保存・やり取りの無い保存には result.conversation が無い。None として読む
        # (auto_platform と同じ扱い)。あれば形を確かめてから、(質問, 回答) の並びに直して組み立てる
        result = {**result, CONVERSATION_KEY: _read_conversation(result.get(CONVERSATION_KEY))}
    outcome = _build(CompareOutcome, result, "result")
    declared = _unread_sides(outcome)
    for side in SIDES:
        side_meta = meta["inputs"][side]
        unread = side_meta["sha256"] is None
        if unread != (side_meta["line_count"] is None):
            raise _fail(f"inputs.{side}", _T["sha_line_both"])
        # 再現に必要なハッシュの欠けを許すのは、結果が読めなかったと言っている側だけ。逆に、読めなかった側に値があるのも形の違い
        if unread and side not in declared:
            raise _fail(
                f"inputs.{side}.sha256",
                _T["null_only_unread"],
            )
        if not unread and side in declared:
            raise _fail(f"inputs.{side}.sha256", _T["hash_on_unread"])
    settings = record["settings"]
    if PLATFORM_USED_KEY in settings:
        # SettingsMeta には無いキー(今のキーを固定するため)。あれば str か null だけを受け取る
        used = settings[PLATFORM_USED_KEY]
        if used is not None and not isinstance(used, str):
            raise _fail(f"settings.{PLATFORM_USED_KEY}", _T["str_or_null"].format(value=used))
        meta["settings"][PLATFORM_USED_KEY] = used
    if RAW_OPTIONS_KEY in settings:
        # SettingsMeta には無いキー(platform_used と同じ扱い)。形と中身を設定の決まりで確かめる(文に式は入れない)
        try:
            options_from_plain(settings[RAW_OPTIONS_KEY])
        except RawOptionsError:
            raise _fail(f"settings.{RAW_OPTIONS_KEY}", _T["raw_options_bad"]) from None
        meta["settings"][RAW_OPTIONS_KEY] = settings[RAW_OPTIONS_KEY]
    if JOB_KEY in record:
        meta[JOB_KEY] = _build(JobMeta, record[JOB_KEY], JOB_KEY)
        job = record[JOB_KEY]
        if PAIRED_BY_HAND_KEY in job:
            # JobMeta には無いキー(platform_used と同じ扱い)。あれば真偽値だけを受け取る(REQ-269 §4)
            meta[JOB_KEY][PAIRED_BY_HAND_KEY] = _build(bool, job[PAIRED_BY_HAND_KEY], f"{JOB_KEY}.{PAIRED_BY_HAND_KEY}")
        if DEVICES_KEY in job:
            # JobMeta には無いキー(paired_by_hand と同じ扱い)。あれば前と後の名前(文字列か null)だけを受け取る(REQ-444 §6)
            meta[JOB_KEY][DEVICES_KEY] = _read_devices(job[DEVICES_KEY])
    return StoredRecord(meta, outcome)


def _read_devices(value: Any) -> dict[str, str | None]:
    """job.devices の値を確かめる。before と after がそろったオブジェクトで、値が文字列か null のときだけ受ける(知らないキーは無視する)。"""
    where = f"{JOB_KEY}.{DEVICES_KEY}"
    if not isinstance(value, dict):
        raise _fail(where, _T["not_object"])
    out: dict[str, str | None] = {}
    for side in SIDES:
        if side not in value:
            raise _fail(f"{where}.{side}", _T["missing_items"].format(names=side))
        item = value[side]
        if item is not None and not isinstance(item, str):
            raise _fail(f"{where}.{side}", _T["str_or_null"].format(value=item))
        out[side] = item
    return out


def _read_conversation(value: Any) -> Any:
    """result.conversation の値を、組み立て(_build)が読む形に直す。無い・null は None。

    turns は [{"question", "answer"}, …] の並びで、各要素はオブジェクトでなければ断る(StorageFormatError)。
    質問と回答は [質問, 回答] に直し、型(文字列か)と first_request・profile の型と欠けは組み立てで確かめる。知らないキーは無視する。
    """
    where = f"result.{CONVERSATION_KEY}"
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _fail(where, _T["not_object"])
    turns = value.get("turns", _MISSING)
    if turns is _MISSING:
        raise _fail(where, _T["missing_turns"])
    if not isinstance(turns, list):
        raise _fail(f"{where}.turns", _T["not_array"])
    pairs = []
    added: list[list[Any]] = []
    compares: list[list[Any]] = []
    waiting: list[Any] | None = None  # 直前に読んだ足した差分の件。直後に質問の件が来るときだけ受ける
    for index, turn in enumerate(turns):
        if not isinstance(turn, dict):
            raise _fail(f"{where}.turns[{index}]", _T["not_object"])
        if "kind" in turn:
            # 足した差分の件(REQ-434)。ほかの種類は形の誤り。題と文は文字で、直後が質問の件のときだけ受ける
            if turn["kind"] != ADDED_DIFF_KIND:
                raise _fail(f"{where}.turns[{index}].kind", _T["unexpected_value"].format(value=turn["kind"]))
            if waiting is not None:
                raise _fail(f"{where}.turns[{index}]", _T["unexpected_value"].format(value=ADDED_DIFF_KIND))
            absent = [name for name in ("title", "text") if name not in turn]
            if absent:
                raise _fail(f"{where}.turns[{index}]", _T["missing_items"].format(names=", ".join(absent)))
            if not isinstance(turn["title"], str) or not isinstance(turn["text"], str):
                raise _fail(f"{where}.turns[{index}]", _T["not_str"])
            waiting = [len(pairs), turn["title"], turn["text"]]
            if OTHER_COMPARE_KEY in turn:
                compares.append([len(pairs), _read_compares(turn, f"{where}.turns[{index}]")])
            continue
        absent = [name for name in ("question", "answer") if name not in turn]
        if absent:
            raise _fail(f"{where}.turns[{index}]", _T["missing_items"].format(names=", ".join(absent)))
        if waiting is not None:
            added.append(waiting)
            waiting = None
        pairs.append([turn["question"], turn["answer"]])
    if waiting is not None:
        raise _fail(f"{where}.turns[{len(turns) - 1}]", _T["missing_items"].format(names="question"))
    first = value.get(FIRST_ADDED_KEY)
    if first is not None:
        spot = f"{where}.{FIRST_ADDED_KEY}"
        if not isinstance(first, dict):
            raise _fail(spot, _T["not_object"])
        absent = [name for name in ("kind", "title", "text", OTHER_COMPARE_KEY) if name not in first]
        if absent:
            raise _fail(spot, _T["missing_items"].format(names=", ".join(absent)))
        if first["kind"] != ADDED_DIFF_KIND:
            raise _fail(f"{spot}.kind", _T["unexpected_value"].format(value=first["kind"]))
        if not isinstance(first["title"], str) or not isinstance(first["text"], str):
            raise _fail(spot, _T["not_str"])
        first = {"title": first["title"], "text": first["text"], "compares": _read_compares(first, spot)}
    return {**value, "turns": pairs, "added": added, "added_compares": compares, "first_added": first}


def _read_compares(entry: Mapping[str, Any], where: str) -> list[dict[str, Any]]:
    """別の比較を足した件の印とタブの一覧を確かめる(REQ-449)。形が違えば断る。知らないキーは無視する。"""
    if entry[OTHER_COMPARE_KEY] is not True:
        raise _fail(f"{where}.{OTHER_COMPARE_KEY}", _T["unexpected_value"].format(value=entry[OTHER_COMPARE_KEY]))
    if COMPARES_KEY not in entry:
        raise _fail(where, _T["missing_items"].format(names=COMPARES_KEY))
    items = entry[COMPARES_KEY]
    if not isinstance(items, list):
        raise _fail(f"{where}.{COMPARES_KEY}", _T["not_array"])
    found = []
    for index, item in enumerate(items):
        spot = f"{where}.{COMPARES_KEY}[{index}]"
        built = _build(SentCompare, item, spot)
        found.append({"name": built.name, "diffs": built.diffs, "full": built.full})
    return found


def _fill_llm_mask_secrets(result: dict[str, Any]) -> dict[str, Any]:
    """伏せて送った保存と REQ-418 より前の保存には result.llm.mask_secrets が無い。真(伏せて送った)として読む。
    元の dict は変えずに写しを返す。llm が辞書でなければ何もしない(形の違いは組み立てで断る)。
    """
    llm = result.get(LLM_KEY)
    if isinstance(llm, dict) and LLM_MASK_SECRETS_KEY not in llm:
        return {**result, LLM_KEY: {**llm, LLM_MASK_SECRETS_KEY: True}}
    return result


def _fill_llm_attachments_sent(result: dict[str, Any]) -> dict[str, Any]:
    """添付なしの保存と REQ-423 より前の保存には result.llm.attachments_sent が無い。偽(添付を付けていない)として読む。
    元の dict は変えずに写しを返す。llm が辞書でなければ何もしない(形の違いは組み立てで断る)。
    """
    llm = result.get(LLM_KEY)
    if isinstance(llm, dict) and LLM_ATTACHMENTS_SENT_KEY not in llm:
        return {**result, LLM_KEY: {**llm, LLM_ATTACHMENTS_SENT_KEY: False}}
    return result


def _fill_pager_marks(result: dict[str, Any]) -> dict[str, Any]:
    """REQ-179 より前の保存には result.segmentation.<側>.split.pager_marks が無い。その頃は印を外す仕組みが無かったので、
    0 として読む。元の dict は変えずに写しを返す。形の違い(split が無いなど)はここでは扱わず、後の検査に任せる。
    """
    segmentation = result.get("segmentation")
    if not isinstance(segmentation, dict):
        return result
    filled = dict(segmentation)
    for side in SIDES:
        seg = filled.get(side)
        if isinstance(seg, dict) and isinstance(split := seg.get("split"), dict) and PAGER_MARKS_KEY not in split:
            filled[side] = {**seg, "split": {**split, PAGER_MARKS_KEY: 0}}
    return {**result, "segmentation": filled}


def _raw_dicts(result: dict[str, Any]) -> list[dict[str, Any]]:
    """result.raw と result.show.raw のうち、辞書のもの。"""
    found = []
    if isinstance(raw := result.get("raw"), dict):
        found.append(raw)
    if isinstance(show := result.get("show"), dict) and isinstance(raw := show.get("raw"), dict):
        found.append(raw)
    return found


def _fill_raw_options(result: dict[str, Any]) -> dict[str, Any]:
    """REQ-227 より前の保存と既定の設定の保存には result.raw.options(と result.show.raw.options)が無い。None として読む。
    元の dict は変えずに写しを返す(_fill_pager_marks と同じ書き方)。

    REQ-227 の形の保存には、REQ-228 で足した項目が無い。options の中の detect_moves・algorithm は False・"standard"、
    moves・moves_skipped・algorithm_used は []・False・options.algorithm(それも無ければ "standard")を入れてから組み立てる。
    REQ-359: rule_hits(ルールごとの当たった行の数)が無い保存は None として読む。
    REQ-366: line_hits(行ごとに当たったルールの番号)が無い保存も None として読む。
    """
    filled = dict(result)
    if isinstance(raw := filled.get("raw"), dict):
        filled["raw"] = _fill_raw_dict(raw)
    show = filled.get("show")
    if isinstance(show, dict) and isinstance(raw := show.get("raw"), dict):
        filled["show"] = {**show, "raw": _fill_raw_dict(raw)}
    return filled


def _fill_show_unexplained(result: dict[str, Any]) -> dict[str, Any]:
    """REQ-281 より前の保存には result.show.unexplained_lines が無い。0 として読む。
    元の dict は変えずに写しを返す(_fill_pager_marks・_fill_raw_options と同じ書き方)。show が辞書でなければ何もしない。
    """
    show = result.get("show")
    if isinstance(show, dict) and SHOW_UNEXPLAINED_KEY not in show:
        return {**result, "show": {**show, SHOW_UNEXPLAINED_KEY: 0}}
    return result


def _fill_show_replaced_same(result: dict[str, Any]) -> dict[str, Any]:
    """0 のときは result.show.replaced_same を書かない(REQ-358)。無ければ 0 として読む(_fill_show_unexplained と同じ書き方)。"""
    show = result.get("show")
    if isinstance(show, dict) and SHOW_REPLACED_SAME_KEY not in show:
        return {**result, "show": {**show, SHOW_REPLACED_SAME_KEY: 0}}
    return result


def _fill_show_skipped_columns(result: dict[str, Any]) -> dict[str, Any]:
    """空のときは result.show.skipped_columns を書かない(REQ-367)。無ければ空として読む。"""
    show = result.get("show")
    if isinstance(show, dict) and SHOW_SKIPPED_COLUMNS_KEY not in show:
        return {**result, "show": {**show, SHOW_SKIPPED_COLUMNS_KEY: []}}
    return result


def _fill_raw_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """result.raw(か result.show.raw)の写しに、無い項目を入れる(_fill_raw_options)。"""
    if RESULT_RAW_OPTIONS_KEY not in raw:
        return {**raw, RESULT_RAW_OPTIONS_KEY: None}
    record = raw[RESULT_RAW_OPTIONS_KEY]
    if not isinstance(record, dict):
        return raw  # 形の誤りは組み立てで断る
    plain = record.get("options")
    if isinstance(plain, dict):
        plain = {"detect_moves": False, "algorithm": "standard", **plain}
    algorithm = plain.get("algorithm", "standard") if isinstance(plain, dict) else "standard"
    filled = {"moves": [], "moves_skipped": False, "algorithm_used": algorithm, RULE_HITS_KEY: None, LINE_HITS_KEY: None, **record}
    if isinstance(plain, dict):
        filled["options"] = plain
    return {**raw, RESULT_RAW_OPTIONS_KEY: filled}


def _fail(where: str, message: str) -> StorageFormatError:
    return StorageFormatError(f"{where or _T['top_level']}: {message}")


def _build(tp: Any, value: Any, where: str) -> Any:
    """型ヒントに従って JSON の値を組み立て直す。Any は JSON の値のまま返す。"""
    if tp is Any:
        return value
    origin = get_origin(tp)
    if origin is Literal:
        # 型も比べる(1 == True のため、`in` だけでは Literal[True] に 1 が通る)
        if not any(type(value) is type(arg) and value == arg for arg in get_args(tp)):
            raise _fail(where, _T["unexpected_value"].format(value=value))
        return value
    if origin in (Union, types.UnionType):
        args = get_args(tp)
        if value is None and type(None) in args:
            return None
        for arg in (a for a in args if a is not type(None)):
            try:
                return _build(arg, value, where)
            except StorageFormatError:
                continue
        raise _fail(where, _T["no_type_matches"].format(value=value))
    if dataclasses.is_dataclass(tp) or is_typeddict(tp):
        if not isinstance(value, dict):
            raise _fail(where, _T["not_object"])
        hints = get_type_hints(tp)
        # 保存しない欄(metadata の saved が False)は読まない。組み立てるときは既定値のまま
        names = (
            [f.name for f in dataclasses.fields(tp) if f.metadata.get("saved", True)]
            if dataclasses.is_dataclass(tp)
            else list(hints)
        )
        # 欠けた項目を既定値で補わない(欠けは「無い」ではなく、形が違うことを意味する)。知らないキーは無視する
        absent = [n for n in names if n not in value]
        if absent:
            raise _fail(where, _T["missing_items"].format(names=", ".join(absent)))
        built = {n: _build(hints[n], value[n], f"{where}.{n}" if where else n) for n in names}
        return tp(**built) if dataclasses.is_dataclass(tp) else built
    if origin is list:
        if not isinstance(value, list):
            raise _fail(where, _T["not_array"])
        (item,) = get_args(tp)
        return [_build(item, v, f"{where}[{i}]") for i, v in enumerate(value)]
    if origin is tuple:
        if not isinstance(value, list):
            raise _fail(where, _T["not_array"])
        args = get_args(tp)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_build(args[0], v, f"{where}[{i}]") for i, v in enumerate(value))
        if len(args) != len(value):
            raise _fail(where, _T["count_differs"].format(actual=len(value), expected=len(args)))
        return tuple(_build(a, v, f"{where}[{i}]") for i, (a, v) in enumerate(zip(args, value)))
    if origin is dict:
        if not isinstance(value, dict):
            raise _fail(where, _T["not_object"])
        key_tp, value_tp = get_args(tp)
        return {_build(key_tp, k, f"{where}.{k}"): _build(value_tp, v, f"{where}.{k}") for k, v in value.items()}
    if tp is bool:
        if not isinstance(value, bool):
            raise _fail(where, _T["not_bool"])
        return value
    if tp is int:
        if not isinstance(value, int) or isinstance(value, bool):
            raise _fail(where, _T["not_int"])
        return value
    if tp is str:
        if not isinstance(value, str):
            raise _fail(where, _T["not_str"])
        return value
    raise _fail(where, _T["unsupported_type"].format(tp=tp))
