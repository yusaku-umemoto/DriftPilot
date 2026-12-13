"""パスワード・secret の行の「型の語」を 1 か所に持つ(ADR-0282 決定5、REQ-425)。

`username … password|secret`・`enable secret`・`enable password` の後ろが 2 語のとき、
どちらが型でどちらが値かを、ここの 2 つの集合で決める。

- 型の語: 1〜2 桁の数字(IOS・NX-OS の 0・5・7・8・9 など)と、方式の名前(sha512 など)
- ASA の後ろの方式の語: `username <名前> password <値> encrypted|pbkdf2|nt-encrypted|mschap` のように、値が先・方式が後の形の後ろの語

AI に送る側の止め(`llm_analyzer.payload.is_type_word`)もここを読む。依存の向きは llm_analyzer → config_parser の 1 方向だけ。
"""

TYPE_WORDS = frozenset({"sha512", "sha256", "md5", "scrypt", "encrypted", "pbkdf2"})
ASA_TRAILING_METHODS = frozenset({"encrypted", "pbkdf2", "nt-encrypted", "mschap"})


def is_type_word(word: str) -> bool:
    """1〜2 桁の数字か、型の語(大文字・小文字は問わない)。"""
    return (word.isascii() and word.isdigit() and len(word) <= 2) or word.lower() in TYPE_WORDS


def is_asa_trailing_method(word: str) -> bool:
    """ASA の後ろの方式の語(大文字・小文字は問わない)。"""
    return word.lower() in ASA_TRAILING_METHODS


def is_sendable_type_word(word: str) -> bool:
    """型の欄に入ってよい語(型の語か、ASA の後ろの方式の語)。"""
    return is_type_word(word) or is_asa_trailing_method(word)


def split_type_and_value(first: str, second: str | None) -> tuple[str | None, str]:
    """型・値の後ろの語から (型, 値) を決める。

    1. 1 語目が型の語 → (1 語目, 2 語目)。両方に当たるときもこちらが先
    2. 2 語目が ASA の後ろの方式の語 → (2 語目, 1 語目)。値が先・方式が後
    3. どちらでもない → 空白のある平文として、2 語を空白 1 つでつないだ値。型は None
    2 語目が無ければ (None, 1 語目)。
    """
    if second is None:
        return None, first
    if is_type_word(first):
        return first, second
    if is_asa_trailing_method(second):
        return second, first
    return None, f"{first} {second}"
