"""伏せる値だけが変わった行を、構造化比較の差分にする(ADR-0269)。

構造化比較の IR は、パスワードや鍵の値を持たない(`password_configured` や欄の名前だけ。ADR-0038 決定6・ADR-0040 決定3)。
そのため値だけが変わっても構造化比較の差分は 0 件で、状態は「差分なし」になり、AI にも送られなかった。

ここでは、木の差分(安全網3と同じ unified_diff)の変わった行のうち、AI に送るときの伏せる判定(Masker)で
「伏せる」か「秘密語があって送らない」になる行を集め、同じ親の下で伏せた後の形が同じ「消えた行」と「足した行」を組にして、
category `secret_values` の changed の差分を 1 件ずつ作る。

- 差分の値は行の本文のまま持つ(画面・保存・出力で差分として見せる。未解釈の行の差分と同じ)。AI に送るときと、
  伏せ字を選んだ出力では、行ごとに伏せる判定を通す(payload・redact)。同じ値は同じ `<secret:N>`、違う値は違う番号になるので、
  変わったことが AI に分かる
- 構造化比較の差分がすでにその値を持つ(Cisco の `username … secret` のハッシュなど)組は作らない(二重に数えない)
- 判定は同梱の秘密語と表だけで行う(利用者が足した語は使わない)。伏せる判定では「そのまま送る」でも、名前の部分に
  秘密らしい語の断片がある行も含める。その行は AI に送る文と伏せ字の出力では値を出さず、「値が変わった」とだけ書く
"""

import re
from collections.abc import Iterable, Sequence
from typing import Any

from driftpilot.diff_engine.types import Diff

CATEGORY = "secret_values"

_SYMBOL = re.compile(r"<secret:\d+>")
# 伏せる判定(Masker)では「そのまま送る」でも、読み方が秘密として値を捨てる行(FortiGate の `set authpasswd …`・`set hostkey-x …`
# など)を見つけるための、名前の部分(値の前の語)に含まれる語の断片。値を IR に持つ行は、下の突き合わせで除く
_NAME_FRAGMENTS = ("secret", "passw", "pwd", "key", "psk", "token", "community", "passphrase", "credential")
_TOKEN_SPLIT = re.compile(r"[\s,\"']+")


def _tokens(text: str) -> set[str]:
    return {token for token in _TOKEN_SPLIT.split(text.lower()) if token}


def _value_tokens(diffs: Iterable[Diff]) -> set[str]:
    """構造化比較の差分の値に出る語(二重に数えないための突き合わせに使う)。"""
    found: set[str] = set()

    def add(value: Any) -> None:
        if value is None or isinstance(value, bool):
            return
        if isinstance(value, dict):
            for item in value.values():
                add(item)
            return
        if isinstance(value, (list, tuple, set, frozenset)):
            for item in value:
                add(item)
            return
        found.update(_tokens(str(value)))

    for diff in diffs:
        add(diff.get("before"))
        add(diff.get("after"))
    return found


def _form(masker: Any, text: str, ancestors: Sequence[str]) -> tuple[str, str] | None:
    """伏せる行なら (伏せた後の形, 項目の見出し)。伏せる行でなければ None。

    形は記号の番号を外した文(`set passwd ENC <secret>`)。送らない行は、秘密語を含むときだけ、値を含まない形(shape)にする。
    """
    from driftpilot.llm_analyzer.masking import first_secret_word  # 輪を避けて呼ぶときに読む(config_parser.f5 と同じ)

    judged = masker.judge_alone(text, ancestors)
    words = text.split()
    if judged.decision == "mask" and judged.text is not None:
        form = _SYMBOL.sub("<secret>", " ".join(judged.text.split()))
        return form, form.split("<secret>", 1)[0].strip()
    if judged.decision == "unsent" and first_secret_word(text, masker._words, skip_paths=True) is not None:
        return f"unsent:{judged.shape}", words[0] if words else ""
    name = " ".join(words[:-1])
    if len(words) >= 2 and any(fragment in name.lower() for fragment in _NAME_FRAGMENTS):
        return f"named:{name}", name
    return None


def secret_value_diffs(changed: Sequence[tuple[str, str, tuple[str, ...], tuple[str, ...], str]], diffs: list[Diff]) -> list[Diff]:
    """木の差分の変わった行(safety._parse_tree_diff の形)から、伏せる値だけが変わった行の差分を作る。"""
    from driftpilot.llm_analyzer.masking import Masker  # 輪を避けて呼ぶときに読む

    masker = Masker()
    groups: dict[tuple[tuple[str, ...], str], dict[str, list[tuple[str, str]]]] = {}
    for sign, _key, _ancestor_keys, ancestors, text in changed:
        found = _form(masker, text, tuple(a.strip() for a in ancestors))
        if found is None:
            continue
        form, head = found
        groups.setdefault((ancestors, form), {"-": [], "+": []})[sign].append((text, head))
    known = _value_tokens(diffs)
    out: list[Diff] = []
    for (ancestors, _form_text), sides in groups.items():
        for (before, head), (after, _) in zip(sides["-"], sides["+"]):
            if before == after:
                continue
            gone, came = _tokens(before) - _tokens(after), _tokens(after) - _tokens(before)
            if gone and came and gone & known and came & known:
                continue  # 構造化比較の差分がもう値を持っている
            name = " > ".join(a.strip() for a in ancestors) or None
            out.append(
                Diff(op="changed", category=CATEGORY, name=name, path=(head,) if head else (), before=before, after=after)
            )
    return out
