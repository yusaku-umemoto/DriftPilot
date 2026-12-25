"""まとめて比べた show から、ポート・隣接・経路の状態の変化だけを取り出す(ADR-0266 決定1〜4・REQ-406)。

比較(compare_show・compare_all)とは別に、要約のためだけに ntc-templates で読み直す。比較の結果・差分の数・全体の状態・
AI に送る文・保存・出力・CLI・一括比較には影響しない(比べる処理からは呼ばない。呼ぶのは比較の窓の画面だけ)。

- read_pair: 1 組(変更前と変更後の本文)を読み、状態が変わった対象を返す。読めない・決まらないときは「要約できなかった」
- read_pairs: 結果の組ごとに read_pair を呼ぶ。区間の番号の組で引ける(組の番号は選び直しで振り直されるが、区間の番号は変わらない)
- build_summary: 組ごとの読みから全体の要約を作る。読み直さないので、組の選び直し・外すときはこれだけを作り直せる

文面は持たない(画面が決める)。想定していない例外が出た組だけ「要約できなかった」にし、文面に本文を入れない。
"""

import ipaddress
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal


from driftpilot.compare_parts import diff_engine_first
from driftpilot.core.compare_all import MultiCompareOutcome, PairResult, pair_devices
from driftpilot.raw_keys import (
    DEFAULT_RAW_OPTIONS,
    CompiledReplacements,
    RawOptions,
    apply_replacements,
    compile_replacements,
    require_valid,
)
from driftpilot.segmentation import command_key

Kind = Literal["port", "neighbor", "route"]
Direction = Literal["added", "removed", "changed"]
PairKey = tuple[int, int]  # (変更前の区間の番号, 変更後の区間の番号)
_Devices = tuple[str | None, str | None] | None  # 組の機器の名前(変更前, 変更後)。1 台以下は None

# 行の並びの順(ポート → 隣接 → 経路)
KIND_ORDER: tuple[Kind, ...] = ("port", "neighbor", "route")


@dataclass(frozen=True)
class TargetSpec:
    """対象のコマンド 1 つ。key は組の名前(command_key の形)。read は読み方を固定するときの (機種, コマンド)。"""

    key: str
    kind: Kind
    read: tuple[str, str] | None = None


def _specs(kind: Kind, *keys: str) -> tuple[TargetSpec, ...]:
    return tuple(TargetSpec(key, kind) for key in keys)


# 対象のコマンドの表(ADR-0266 決定2)。後で足せるように 1 つの定数に置く。設定にはしない。
# get router info ospf neighbor は ntc-templates に無いので、同じ形の IOS の show ip ospf neighbor で読む
TARGETS: dict[str, TargetSpec] = {
    spec.key: spec
    for spec in (
        *_specs(
            "port",
            "show interfaces status",
            "show ip interfaces brief",
            "show interfaces description",
            "show interfaces brief",
            "get system interface physical",
        ),
        *_specs(
            "neighbor",
            "show ip ospf neighbor",
            "show ip bgp summary",
            "show bgp summary",
            "show ip eigrp neighbors",
            "get router info bgp summary",
        ),
        TargetSpec("get router info ospf neighbors", "neighbor", read=("cisco_ios", "show ip ospf neighbor")),
        *_specs("route", "show ip route", "show route", "get router info routing-table all"),
    )
}

# 機種を決められないときに試す順(ADR-0266 決定3)
PLATFORMS: tuple[str, ...] = (
    "cisco_ios",
    "cisco_nxos",
    "cisco_xr",
    "arista_eos",
    "cisco_asa",
    "fortinet",
    "fsas_sir",
)

# 列の候補(導入済みの ntc-templates 9.3.0 の列の名前を見て決めた。依頼書の候補に足したものは完了報告に書く)
# ポートの見出し: 表にある列のうち先頭を使う。status・description の表は PORT と説明の NAME を持つので port が先
PORT_NAME_COLUMNS = ("port", "interface", "name")
# ポートの状態: 表にある列を全部、この順で使う
PORT_STATE_COLUMNS = (
    "status",
    "link_status",
    "intf_state",
    "link",
    "proto",
    "protocol",
    "protocol_status",
    "linep_state",
)
# 隣接の見出し: 表にある列のうち先頭(ip_address は EIGRP の、番号が無いとき用)
NEIGHBOR_NAME_COLUMNS = ("bgp_neighbor", "bgp_neigh", "neighbor_id", "neighbor", "neighbor_ip", "ip_address")
NEIGHBOR_ADDRESS_COLUMN = "ip_address"
# 隣接の状態: 表にある列のうち先頭(EOS は STATE と数だけの STATE_PFXRCD の両方を持つので state が先)
NEIGHBOR_STATE_COLUMNS = ("state", "state_or_prefixes_received", "state_pfxrcd")
VRF_COLUMN = "vrf"
ADDRESS_FAMILY_COLUMN = "address_family"
# 経路の宛先と長さ
ROUTE_NETWORK_COLUMNS = ("network", "destination", "prefix")
ROUTE_LENGTH_COLUMNS = ("prefix_length", "mask", "netmask")
# 経路の次の宛先: 行ごとに、表にある列のうち最初に空でない値を使う
ROUTE_NEXT_COLUMNS = (
    "nexthop_ip",
    "next_hop",
    "nexthopip",
    "gateway",
    "nexthop_if",
    "nexthopif",
    "interface",
)

DEFAULT_VRF = "default"
_DIRECT_TEXT = "is directly connected"  # FortiGate の gateway の列に入る文(次の宛先ではない)
_CONNECTED = "connected"  # EOS の next_hop のリストに入る語(直結。同じ位置の interface を使う)
_CONNECTED_TOKEN = "<connected>"  # 数だけの BGP の状態(受けた経路の数)をそろえる印
_VRF_SUFFIX = re.compile(r"\s+vrf\s+\S+$", re.IGNORECASE)
_FIRST_DIGIT = re.compile(r"\d")

# 読みの誤りの理由の符号(本文は入れない)
REASON_UNREADABLE = "unreadable"
REASON_MISMATCH = "mismatch"
REASON_ERROR = "error"


@dataclass(frozen=True)
class StateChange:
    """1 つの対象の変化。before・after は、ポートと隣接は文字、経路は次の宛先の並び。無い側は None。

    key は機種の違いに左右されない鍵(ポートは名前、隣接は VRF と相手の番号、経路は VRF と宛先/長さ。置き換えを当てた後の文字)。
    """

    key: tuple[str, ...]
    direction: Direction
    target: str
    before: "str | tuple[str, ...] | None"
    after: "str | tuple[str, ...] | None"


@dataclass(frozen=True)
class PairReading:
    """1 組の読み。status は read か failed。failed のときは reason に短い符号だけを持つ(本文は入れない)。

    port_names はポートのとき、両側の表に出てきた全部の名前(同じポートのまとめで、当たる相手が 1 つかを調べるのに使う)。
    """

    status: Literal["read", "failed"]
    kind: Kind | None = None
    changes: tuple[StateChange, ...] = ()
    port_names: tuple[str, ...] = ()
    reason: str | None = None


@dataclass(frozen=True)
class StateRow:
    """要約の 1 行。merged は同じポートとしてまとめた他のコマンドの数、pair_index は元の組の番号(PairResult.index)。"""

    kind: Kind
    target: str
    before: "str | tuple[str, ...] | None"
    after: "str | tuple[str, ...] | None"
    command: str | None
    merged: int
    pair_index: int
    # 組の両側の機器の名前(変更前, 変更後)。複数の機器のログのときだけ入る(ADR-0295。REQ-445)。1 台以下は None
    devices: tuple[str | None, str | None] | None = None


@dataclass(frozen=True)
class StateSummary:
    """全体の要約。other_commands は要約に入らない違いのある show の組のコマンドの名前(出てきた順。同じ名前は 1 回)。

    複数の機器のログでは、(機器, コマンドの名前)ごとに 1 回で、other_devices が other_commands と同じ並びで機器の名前を持つ
    (1 台以下は空のまま。REQ-445)。
    """

    rows: tuple[StateRow, ...]
    read_count: int
    other_commands: tuple[str, ...]
    other_devices: tuple[tuple[str | None, str | None], ...] = ()


_FAILED_UNREADABLE = PairReading("failed", reason=REASON_UNREADABLE)
_FAILED_MISMATCH = PairReading("failed", reason=REASON_MISMATCH)
_FAILED_ERROR = PairReading("failed", reason=REASON_ERROR)


# --- 対象のコマンド ---


def target_kind(command: str | None) -> TargetSpec | None:
    """元のコマンドの文から、表の種類と読み方を返す。対象外は None。

    `|` を含めば対象外。後ろの `vrf 名前` を外してから command_key に通して表を引く
    (先に通すと `show ip ospf neighbor vrf X` が `neighbors` になって表に当たらない)。
    """
    if not command or "|" in command:
        return None
    text = _VRF_SUFFIX.sub("", " ".join(command.split()))
    return TARGETS.get(command_key(text))


# --- 1 組の読み ---


def _parse_rows(platform: str, command: str, text: str) -> list[dict[str, Any]]:
    """ntc-templates で表に読む(誤りは ParsingException・CliTableError・TextFSMError)。差し替えて確かめるための 1 か所。

    比較と同じ parse_template_rows(parse_output と同じ結果。テンプレートの解釈を使い回す)で読む。
    """
    diff_engine_first()
    from driftpilot.diff_engine.show import parse_template_rows
    return parse_template_rows(platform, command, text)


@lru_cache(maxsize=1)
def _template_index() -> Any:
    from textfsm import clitable
    from ntc_templates.parse import _get_template_dir
    return clitable.CliTable("index", _get_template_dir()).index


def _has_template(platform: str, command: str) -> bool:
    """ntc-templates の索引に、この機種とコマンドの組があるか。"""
    return bool(_template_index().GetRowMatch({"Command": command, "Platform": platform}))


def _candidates(spec: TargetSpec, command: str, platform: str | None) -> list[tuple[str, str]]:
    """試す (機種, コマンド)。機種の指定がその名前で読める(索引に組がある)ならそれだけ。ほかは決まった順に全部。"""
    if spec.read is not None:
        return [spec.read]
    if platform and platform != "auto" and _has_template(platform, command):
        return [(platform, command)]
    return [(name, command) for name in PLATFORMS]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(str(v) for v in value)
    return str(value)


def _values(value: Any) -> list[str]:
    """列の値から空でない文字を取り出す(リストは要素ごと)。"""
    items = value if isinstance(value, list) else [value]
    return [s for s in (_text(v) for v in items if v is not None) if s.strip()]


@dataclass(frozen=True)
class _Entry:
    """表の 1 つの対象。key は突き合わせの鍵、cross は機種に左右されない鍵(どちらも置き換えを当てた後の文字)。"""

    key: tuple[str, ...]
    cross: tuple[str, ...]
    label: str  # 対象の文(元の文字。VRF・アドレスファミリーを前に付けた形)
    address: str  # 隣接の相手のアドレス(元の文字。無ければ空)
    shown: "str | tuple[str, ...]"  # 表に出す値(元の文字)
    compared: "str | tuple[str, ...]"  # 比べる値(置き換えを当て、状態はそろえた形)
    name: str = ""  # ポートの名前(元の文字)


def _columns(*sides: list[dict[str, Any]]) -> set[str]:
    return {column for rows in sides for row in rows for column in row}


def _first(candidates: tuple[str, ...], columns: set[str]) -> str | None:
    return next((c for c in candidates if c in columns), None)


def _vrf_of(row: dict[str, Any], columns: set[str]) -> str:
    """VRF の文字。default は空と同じ。"""
    if VRF_COLUMN not in columns:
        return ""
    vrf = _text(row.get(VRF_COLUMN)).strip()
    return "" if vrf.lower() == DEFAULT_VRF else vrf


def _rep(text: str, replacements: CompiledReplacements) -> str:
    return apply_replacements(text, replacements) if text and replacements else text


def _label(*parts: str) -> str:
    return " / ".join(p for p in parts if p)


def _port_entries(rows: list[dict[str, Any]], columns: set[str], replacements: CompiledReplacements) -> list[_Entry] | None:
    name_column = _first(PORT_NAME_COLUMNS, columns)
    if name_column is None:
        return None
    state_columns = [c for c in PORT_STATE_COLUMNS if c in columns]
    if not state_columns:
        # 状態を見ていないのに「変わっていない」と数えない(NX-OS の show interface description など)
        return None
    entries: list[_Entry] = []
    for row in rows:
        name = _text(row.get(name_column)).strip()
        if not name:
            return None
        states = [_text(row.get(c)).strip() for c in state_columns]
        shown = " / ".join(dict.fromkeys(s for s in states if s))
        compared = " / ".join(dict.fromkeys(s for s in (_rep(s, replacements) for s in states) if s))
        key = _rep(name, replacements)
        entries.append(_Entry((key,), (key,), name, "", shown, compared, name=name))
    return entries


def _neighbor_state(text: str) -> str:
    """隣接の状態を比べる形にする。`/` の前だけを大文字小文字を分けずに。数だけの値(受けた経路の数)は全部つながっている印。"""
    head = text.split("/")[0].strip().lower()
    return _CONNECTED_TOKEN if head.isdigit() else head


def _neighbor_entries(
    rows: list[dict[str, Any]], columns: set[str], replacements: CompiledReplacements
) -> list[_Entry] | None:
    name_column = _first(NEIGHBOR_NAME_COLUMNS, columns)
    if name_column is None:
        return None
    address_column = NEIGHBOR_ADDRESS_COLUMN if NEIGHBOR_ADDRESS_COLUMN in columns and name_column != NEIGHBOR_ADDRESS_COLUMN else None
    state_column = _first(NEIGHBOR_STATE_COLUMNS, columns)
    entries: list[_Entry] = []
    for row in rows:
        name = _text(row.get(name_column)).strip()
        if not name:
            return None
        vrf = _vrf_of(row, columns)
        family = _text(row.get(ADDRESS_FAMILY_COLUMN)).strip() if ADDRESS_FAMILY_COLUMN in columns else ""
        address = _text(row.get(address_column)).strip() if address_column else ""
        state = _text(row.get(state_column)).strip() if state_column else ""
        key = tuple(_rep(p, replacements) for p in (vrf, family, name, address))
        entries.append(
            _Entry(
                key,
                (key[0], key[2]),
                _label(vrf, family, name),
                address,
                state,
                _neighbor_state(_rep(state, replacements)) if state_column else "",
            )
        )
    return entries


def _prefix_length(value: str) -> str:
    """長さの値を /24 の形の数にする(255.255.255.0 は 24 に直す。直せなければ元の値のまま)。"""
    if value.isdigit():
        return value
    try:
        return str(ipaddress.IPv4Network(f"0.0.0.0/{value}").prefixlen)
    except ValueError:
        return value


def _destination(row: dict[str, Any], network_column: str, length_column: str | None) -> str:
    network = _text(row.get(network_column)).strip()
    if not network or "/" in network or length_column is None:
        return network
    length = _text(row.get(length_column)).strip()
    return f"{network}/{_prefix_length(length)}" if length else network


def _next_hops(row: dict[str, Any], columns: set[str]) -> list[str]:
    """1 行の次の宛先。表にある列のうち、最初に空でない値を使う(直結で IP が空の行はインターフェースになる)。"""
    for column in ROUTE_NEXT_COLUMNS:
        if column not in columns:
            continue
        raw = row.get(column)
        values = _values(raw)
        if column == "next_hop":
            # next_hop の connected(EOS はリスト、IOS-XR は文字)は、同じ位置の interface に置き換える。
            # interface が空・無いときは connected のまま(IOS の本文を IOS-XR のテンプレートが読み違えた行など)
            items = raw if isinstance(raw, list) else [raw]
            interfaces = row.get("interface")
            interfaces = interfaces if isinstance(interfaces, list) else [interfaces]
            values = []
            for i, item in enumerate(items):
                value = _text(item)
                if not value.strip():
                    continue
                if value.strip().lower() == _CONNECTED and i < len(interfaces) and _text(interfaces[i]).strip():
                    value = _text(interfaces[i])
                values.append(value)
        values = [v.strip() for v in values if v.strip().lower() != _DIRECT_TEXT]
        if values:
            return values
    return []


def _route_entries(
    rows: list[dict[str, Any]], columns: set[str], replacements: CompiledReplacements
) -> list[_Entry] | None:
    network_column = _first(ROUTE_NETWORK_COLUMNS, columns)
    if network_column is None:
        return None
    length_column = _first(ROUTE_LENGTH_COLUMNS, columns)
    # 同じ宛先の複数の行は、次の宛先の集まりにまとめる(出てきた順に並べる)
    hops: dict[tuple[str, str], dict[str, str]] = {}
    labels: dict[tuple[str, str], str] = {}
    for row in rows:
        destination = _destination(row, network_column, length_column)
        if not destination:
            return None
        vrf = _vrf_of(row, columns)
        key = (_rep(vrf, replacements), _rep(destination, replacements))
        labels.setdefault(key, _label(vrf, destination))
        found = hops.setdefault(key, {})
        for hop in _next_hops(row, columns):
            found.setdefault(hop, _rep(hop, replacements))
    entries: list[_Entry] = []
    for key, found in hops.items():
        shown = tuple(sorted(found))
        compared = tuple(sorted(set(found.values())))
        entries.append(_Entry(key, key, labels[key], "", shown, compared))
    return entries


_BUILDERS = {"port": _port_entries, "neighbor": _neighbor_entries, "route": _route_entries}


def _unique(entries: list[_Entry], kind: Kind) -> bool:
    """対象の鍵が重ならないか(経路は重なってよい。同じ宛先は 1 つにまとめてある)。"""
    return kind == "route" or len({e.key for e in entries}) == len(entries)


def _lines(text: str) -> set[str]:
    return {line.strip() for line in text.splitlines() if line.strip()}


def _zero_side_ok(rows_before: list, rows_after: list, text_before: str, text_after: str) -> bool:
    """両側とも 0 行は不可。片方だけ 0 行のときは、その側の空でない行が全部もう片方の本文にもあるときだけ可(見出しだけが残った形)。"""
    if not rows_before and not rows_after:
        return False
    if rows_before and rows_after:
        return True
    zero, other = (text_before, text_after) if not rows_before else (text_after, text_before)
    return _lines(zero) <= _lines(other)


def _compare(kind: Kind, before: list[_Entry], after: list[_Entry]) -> tuple[StateChange, ...]:
    """変更前の表の順に、変わった・無くなった対象を、続けて変更後だけの対象(変更後の表の順)を並べる。"""
    # 同じ対象の文が 2 つ以上ある組では、相手のアドレスを後ろに足して見分ける
    duplicated = {label for side in (before, after) for label, n in Counter(e.label for e in side).items() if n > 1}

    def target(entry: _Entry) -> str:
        return _label(entry.label, entry.address) if entry.label in duplicated else entry.label

    after_by_key = {e.key: e for e in after}
    before_keys = {e.key for e in before}
    changes: list[StateChange] = []
    for entry in before:
        other = after_by_key.get(entry.key)
        if other is None:
            changes.append(StateChange(entry.cross, "removed", target(entry), entry.shown, None))
        elif entry.compared != other.compared:
            changes.append(StateChange(entry.cross, "changed", target(entry), entry.shown, other.shown))
    changes += [
        StateChange(e.cross, "added", target(e), None, e.shown) for e in after if e.key not in before_keys
    ]
    return tuple(changes)


def _read_platform(
    kind: Kind,
    platform: str,
    command: str,
    before: str,
    after: str,
    replacements: CompiledReplacements,
) -> PairReading | None:
    """1 つの機種で読む。読めなかった(読みの誤り・0 行・見出しの列が無い・鍵が重なった・空)ときは None。"""
    from ntc_templates.parse import ParsingException
    from textfsm.clitable import CliTableError
    from textfsm import TextFSMError
    try:
        rows_before = _parse_rows(platform, command, before)
        rows_after = _parse_rows(platform, command, after)
    except (ParsingException, CliTableError, TextFSMError):
        return None
    if not _zero_side_ok(rows_before, rows_after, before, after):
        return None
    columns = _columns(rows_before, rows_after)
    build = _BUILDERS[kind]
    entries_before = build(rows_before, columns, replacements)
    entries_after = build(rows_after, columns, replacements)
    if entries_before is None or entries_after is None:
        return None
    if not _unique(entries_before, kind) or not _unique(entries_after, kind):
        return None
    names: tuple[str, ...] = ()
    if kind == "port":
        names = tuple(dict.fromkeys(e.name for e in (*entries_before, *entries_after)))
    return PairReading("read", kind, _compare(kind, entries_before, entries_after), names)


def _signature(reading: PairReading) -> frozenset[tuple[tuple[str, ...], str]]:
    return frozenset((c.key, c.direction) for c in reading.changes)


def read_pair(
    before: str,
    after: str,
    *,
    command: str | None,
    platform: str | None = None,
    options: RawOptions = DEFAULT_RAW_OPTIONS,
) -> PairReading:
    """1 組(区間の本文。プロンプトの行を含まない)を読み、状態が変わった対象を返す(ADR-0266 決定3・決定4)。

    command は変更前の元のコマンドの文、platform は機種の指定(None・auto・名前)、options の置き換えは compare_show と同じ
    関数で、対象の名前と値に当ててから比べる。読めた機種が 1 つに決まる(残った機種の間で、変わった対象の鍵と向きが同じ)ときだけ
    status=read。読めない・食い違うときと、想定していない例外が出たときは status=failed(理由は短い符号だけ。本文は入れない)。
    """
    try:
        spec = target_kind(command)
        if spec is None or command is None:
            return _FAILED_UNREADABLE
        replacements: CompiledReplacements = []
        if options.replacements:
            require_valid(options)
            replacements = compile_replacements(options)
        text = " ".join(command.split())
        readings = [
            reading
            for name, cmd in _candidates(spec, text, platform)
            if (reading := _read_platform(spec.kind, name, cmd, before, after, replacements)) is not None
        ]
        if not readings:
            return _FAILED_UNREADABLE
        first = _signature(readings[0])
        if any(_signature(r) != first for r in readings[1:]):
            return _FAILED_MISMATCH
        return readings[0]
    except Exception:  # noqa: BLE001 - 要約の失敗で比較を失敗にしない(ADR-0266 決定1)。その組だけ要約できなかったことにする
        return _FAILED_ERROR


def _is_show(pair: PairResult) -> bool:
    return pair.request.kind == "show" and pair.command is not None


def read_pairs(outcome: MultiCompareOutcome, texts: Mapping[PairKey, tuple[str, str]]) -> dict[PairKey, PairReading]:
    """組ごとに read_pair を呼ぶ。対象のコマンドの show の組だけを読む。

    texts は (変更前の区間の番号, 変更後の区間の番号) → (変更前の本文, 変更後の本文)。返す値も同じ鍵で引ける
    (組の番号は選び直しで振り直されるが、区間の番号は変わらないので、画面が覚えた読みを使い回せる)。
    機種と置き換えは組ごとの要求(pair.request)から取る。本文が渡されていない組は入れない。渡した outcome は変えない。
    """
    readings: dict[PairKey, PairReading] = {}
    for pair in outcome.pairs:
        key = (pair.before_number, pair.after_number)
        if not _is_show(pair) or target_kind(pair.command) is None or key not in texts:
            continue
        before, after = texts[key]
        readings[key] = read_pair(
            before, after, command=pair.command, platform=pair.request.platform, options=pair.request.raw_options
        )
    return readings


# --- 全体の要約 ---


@dataclass(frozen=True)
class _Placed:
    """要約の行 1 つと、同じポートのまとめに使う値。"""

    row: StateRow
    position: int  # outcome.pairs の中の位置
    key: str  # 組の名前(表の定数の key)
    name: str
    devices: "_Devices" = None  # 組の機器の名前(複数の機器のログのときだけ。REQ-445)


def _split_name(name: str) -> tuple[str, str] | None:
    """ポートの名前を、最初の数字の前の部分と、数字から後ろの部分に分ける。どちらかが空なら None(まとめに使わない)。"""
    found = _FIRST_DIGIT.search(name)
    if found is None or found.start() == 0:
        return None
    return name[: found.start()], name[found.start() :]


def _related(head: str, other: str) -> bool:
    """片方の前の部分が、もう片方の前の部分そのものか(頭の部分。大文字小文字を分けない)。"""
    a, b = head.lower(), other.lower()
    return a.startswith(b) or b.startswith(a)


def _matches(name: str, names: Mapping[str, list[str]]) -> list[str]:
    """名前と同じ番号の部分で、前の部分が合う名前(names は番号の部分から引ける形)。"""
    split = _split_name(name)
    if split is None:
        return []
    head, rest = split
    return [n for n in names.get(rest, ()) if (s := _split_name(n)) is not None and _related(head, s[0])]


def _merge_ports(placed: list[_Placed], port_names: Mapping[int, tuple[str, ...]]) -> list[StateRow]:
    """同じポートが複数のコマンドに出たときは 1 行にまとめる(ADR-0266 決定4)。

    番号の部分が同じで、名前の前の部分が片方がもう片方の頭になり、当たる相手が(相手の組の表に出る全部の名前で数えて、
    どちらから見ても)1 つのときだけ。違うコマンドの組の間だけ。3 つ以上のコマンドでもつながったものは 1 行。
    位置・値・コマンドの文は先に出た組のもの。
    複数の機器のログでは、機器の名前が同じ組の間だけでまとめる(違う機器のポートは別の行。ADR-0295。REQ-445)。
    """
    devices_at = {p.position: p.devices for p in placed}
    by_rest: dict[int, dict[str, list[str]]] = {}
    for position, names in port_names.items():
        index: dict[str, list[str]] = {}
        for name in names:
            split = _split_name(name)
            if split is not None:
                index.setdefault(split[1], []).append(name)
        by_rest[position] = index
    rows_by_name = {(p.position, p.name): i for i, p in enumerate(placed)}
    links: list[set[int]] = [set() for _ in placed]
    for i, item in enumerate(placed):
        for position, index in by_rest.items():
            if position == item.position or devices_at.get(position) != item.devices:
                continue
            found = _matches(item.name, index)
            if len(found) != 1 or (position, found[0]) not in rows_by_name:
                continue
            j = rows_by_name[(position, found[0])]
            if placed[j].key == item.key or len(_matches(found[0], by_rest[item.position])) != 1:
                continue
            links[i].add(j)
            links[j].add(i)
    groups: list[list[int]] = []
    group_of: dict[int, int] = {}
    for i, item in enumerate(placed):
        linked = {group_of[j] for j in links[i] if j < i}
        if len(linked) == 1:
            (g,) = linked
            if all(placed[m].key != item.key for m in groups[g]):
                groups[g].append(i)
                group_of[i] = g
                continue
        group_of[i] = len(groups)
        groups.append([i])
    return [
        StateRow(
            placed[g[0]].row.kind,
            placed[g[0]].row.target,
            placed[g[0]].row.before,
            placed[g[0]].row.after,
            placed[g[0]].row.command,
            len(g) - 1,
            placed[g[0]].row.pair_index,
            placed[g[0]].row.devices,
        )
        for g in groups
    ]


def build_summary(outcome: MultiCompareOutcome, readings: Mapping[PairKey, PairReading]) -> StateSummary:
    """組ごとの読みから全体の要約を作る(読み直さない。渡した値は変えない)。

    行は ポート → 隣接 → 経路、その中は組の順、その中は変更前の表の順(変更後だけのものは後ろ)。
    read_count は読めた対象の組の数、other_commands は差分のある show の組のうち、読めた対象の組でないものの
    コマンドの名前(出てきた順。同じ名前は command_key で 1 回。config の組・コマンド不明の組は数えない)。
    """
    by_kind: dict[Kind, list[_Placed]] = {kind: [] for kind in KIND_ORDER}
    port_names: dict[int, tuple[str, ...]] = {}
    read_count = 0
    others: dict[tuple[_Devices, str], tuple[str, _Devices]] = {}
    with_devices = outcome.has_devices
    for position, pair in enumerate(outcome.pairs):
        if not _is_show(pair):
            continue
        devices: _Devices = pair_devices(pair) if with_devices else None
        spec = target_kind(pair.command)
        reading = readings.get((pair.before_number, pair.after_number)) if spec is not None else None
        if spec is None or reading is None or reading.status != "read" or reading.kind is None:
            if pair.outcome.has_diff and pair.command is not None:
                others.setdefault((devices, command_key(pair.command)), (pair.command, devices))
            continue
        read_count += 1
        if reading.kind == "port":
            port_names[position] = reading.port_names
        for change in reading.changes:
            row = StateRow(reading.kind, change.target, change.before, change.after, pair.command, 0, pair.index, devices)
            by_kind[reading.kind].append(_Placed(row, position, spec.key, change.target, devices))
    rows: list[StateRow] = []
    for kind in KIND_ORDER:
        rows += _merge_ports(by_kind[kind], port_names) if kind == "port" else [p.row for p in by_kind[kind]]
    other_devices = tuple(d for _c, d in others.values() if d is not None)
    return StateSummary(tuple(rows), read_count, tuple(c for c, _d in others.values()), other_devices)
