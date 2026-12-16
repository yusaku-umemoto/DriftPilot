"""伏せる判定の3段: 秘密語ゲート → 伏せる表 → 送らない(ADR-0019 決定2〜5)。

1. ゲート: 行を空白で語に分け、語が秘密語と完全一致するかを見る。`<` も `>` も無い語は、さらに英数字・`_`・`-` の
   かたまりに分け、どれかが秘密語と大文字・小文字を区別せずに一致するかを見る(`secret=…`・`Password:`・`"secret"`・
   `SECRET` は当たる。ADR-0143 決定1)。`-` と `_` は区切りにしないので、部分文字列では当たらない(`community` は当たるが
   `send-community` は当たらない)。`<` か `>` のある語は、XML のタグ(`<phash>…</phash>` など)の判定だけを見る。行がその
   タグで始まるか同じ行に閉じるタグがあれば、タグの名前を語として見る(ADR-0140 決定2、ADR-0143 決定2)。全角は見ない
   (ADR-0143 決定4)。当たらない行は表を一度も引かずにそのまま送る
2. 表: ゲートを通った行だけ、mask_patterns.MASK_PATTERNS を上から試す。mask なら名前付きグループの位置を記号にし、
   pass ならそのまま送る
3. 表に無い行は送らない。送らなかったことは件数と行頭の形(値を含まない)で残す

記号は「同じ値は同じ記号、違う値は違う記号」(ADR-0018 決定3)。番号は1回の解析の中だけで通じ、対応表は残さない。
PEM ブロック(`-----BEGIN ` から `-----END ` まで)は行単位の表で扱えないため、ブロックごと送らない
(docs/notes/req-16-llm.md の「複数行の秘密」)。端末の幅で折り返されて割れた秘密の行のかたまりも、PEM と同じに
ブロックごと送らない(ADR-0137 決定2)。秘密語の無い決まった形の行(mask_patterns.UNSENT_FORMS)は、ゲートの前で送らないと決める
(ADR-0137 決定3)。形の一覧の行と形の頭(mask_patterns.UNSENT_FORM_HEADS)も、かたまりの判定では秘密の行として扱う
(REQ-198)。どちらも「送らない」にしかできない(送る側に戻す道は無い)。

秘密語が無くても、行の頭の形(mask_patterns.GATE_HEADS。ADR-0198 決定2)に頭から当たる行は、秘密語に当たったときと同じく
表を引く。ADR-0199 決定3 の3接頭辞で始まる値も同じ入口とし、XML タグには value も使う(決定4)。
値の形の入口は3接頭辞のままで、ADR-0208 の `/etc/shadow` の欄2の方式の印(`$6$` など)は、ここには足さず、行の頭の形(GH-15)の
正規表現の中で見る(判定の処理は変えない)。足した頭の形(GH-15〜19)も、割れた秘密の行のかたまりの判定では今までの頭の形と同じく
秘密の行として扱う。続く行が新しい設定の行に見えない出力(shadow・.env・ヘッダーの並び)は、かたまりごと送らないことがある。
当たれば伏せて送るか送り、どれにも当たらなければ送らない。判定の順は、見えない文字 → 形の一覧 → (秘密語・行の頭の形・値の形に
当たらなければそのまま送る)→ 表 → 送らない → (そのまま送るになった行だけ)ログの行の段。

ログの行の段(ADR-0215。REQ-306): 上の判定で「そのまま送る」になった行だけ、行の頭のログの形(mask_patterns.LOG_PREFIXES。時刻・
ホスト名・プロセス名・`+ `・プロンプトなど)を外して、残りを同じ判定(祖先の行も同じ)にもう一度かける。残りが伏せるなら、外した頭を
元のまま前に戻して返す。残りが送らないなら送らない。残りもそのまま送る(か pass)なら、行の途中の `<名前>=<値>` を探す
(名前を `_`・`-`・`.` で区切った最後の部分が KEY・TOKEN・PASSWORD・PASSWD・PASS・PWD・SECRET・CREDENTIAL・CREDENTIALS)。
値の終わりがはっきりしない形(閉じない引用符・閉じた後ろに文字が続く・引用符の中の `\\`・引用符の無い値の途中の引用符か `\\`)が
1つでもあれば、行ごと送らない。改行を含む値は、行ごとにこの段を通し、どれかの行が伏せるか送らないになれば値ごと送らない。
今「伏せる」「送らない」「pass」の行は、この段に回さない(送る行は増えない)。この段の決まりを変えたら、
mask_patterns.LOG_LINE_RULES の版を上げる。

行の途中の秘密(ADR-0219。REQ-315): 上の `<名前>=<値>` に、行のどこにあっても秘密のヘッダー(`Authorization: …`・`X-API-Key: …`・
`Cookie: …`。mask_patterns.SECRET_HEADER_NAMES・AUTH_SCHEMES)とコマンドの秘密の引数(`--token <値>`・`curl -u user:<値>`・
`sshpass -p <値>`。mask_patterns.COMMAND_SECRET_OPTIONS)を足し、「伏せる」になった行(表の判定・頭を外した判定で伏せた後の文)にも
当てる。伏せた後の文では、値が記号(`<secret:N>`)だけのものは見ない。「送らない」「pass」の行は今のまま。記号の番号は、送らないと
決まらないと分かってから付ける(表で付けた番号は、最後に送らないになったら巻き戻す)。

残る穴(ADR-0220。REQ-316): 同じ段に、行のどこにあってもパスワードのハッシュ(`$6$<salt>$<hash>`・`$apr1$…`など。mask_patterns.
CRYPT_HASH_SCHEMES・CRYPT_HASH。`$<方式>$` から続きの終わりまでを1つの記号にする)を足した。コマンドの語は頭の `"`・`'`・`(`・`` ` ``・
`$(` を外して見る(`sh -c "curl -u …"`)。`curl -U`・`curl -b`・`redis-cli -a` は続け書きも当てる。ヘッダーは、エスケープした引用符
(`{\\"Authorization\\": \\"Bearer …\\"}`)・タプルの形(`('Authorization', 'Bearer …')`)・引用符の無い値の方式の語(`"Authorization": Bearer …`
は方式の語を残して次の語を伏せる)も当てる。「送らない」「pass」の行は今のまま。名前の前だけがエスケープした引用符で名前の後ろに閉じる
引用符が無い形(`\\"Authorization: …\\"`)と、コマンドの値の後ろに閉じの引用符がくっつく形は、はっきりしない形として行ごと送らない。

残る穴(ADR-0221。REQ-317): コマンドの語は、語の中の最後の区切りの記号(`|`・`;`・`&`・`(`・`` ` ``・`"`・`'`・`=`)までを外して見る
(`RESULT=$(curl -u …)`・`x|curl -u …`・`ok;redis-cli -a …`)。パスワードのハッシュの前の文字は、英数字と `_` でなければよい(行の頭も含む。
`<hash>$6$…</hash>`・`x admin:!$6$…`)。値の取り方は今のまま(`(redis-cli -a <値>)` の閉じかっこは値に含まれる)。「送らない」「pass」の行は今のまま。

緩める直し(ADR-0247。REQ-375): (1) 割れた秘密の行のかたまりは、次の行が新しい記録の始まり(ログの時刻・`ls -l` の権限の並び・
`ps aux`・`ps -ef` の行。`_starts_new_record`)なら作らない(A の続きもその行の手前で止める。ADR-0222 の広げも同じ)。折り返しの続きは
新しい記録の始まりの形では始まらない。(2) sshd の決まった形(`ps` の `sshd: <利用者> [priv]`・`Failed password …`・`Accepted … ssh2`)は
表の pass(MSK-173〜175)で送る。ログの頭が付いた行は、どの表の行にも行の頭の形にも当たらないときだけ、頭を外した残りにこの 3 行だけを
当て直す(ほかの表の行は当て直さない)。(3) 秘密語のゲートで、秘密語の出現が空白で区切った語のうち「パスに使う文字だけでできた
`/` を含む語」か「ファイル名の形の語」の中だけなら数えない(`_is_path_word`)。`=`・`?`・`&`・`:`・引用符・かっこ・`<>` を含む語
(URL・JSON・`名前=値`)は外れるので、今までどおり数える。同じ行に語の外の秘密語があれば、今までどおり送らない。数えないのは
初期の秘密語だけで、利用者が足した語はパス・ファイル名の語の中でも数える(`_added_folded`。ADR-0247 の対象は初期の語。ADR に無い
判断なので完了報告で知らせる)。値の形
(`first_secret_value`)と行の頭の形(`gate_head`)は変えない。この 3 つを変えたら mask_patterns.LOG_LINE_RULES を上げる(v5)。

不具合の調べ(2026-12-09)の直し(mask_patterns.LOG_LINE_RULES を v6 に上げた): 形の一覧・形の頭・行の頭の形は、行の頭の CLI の
プロンプトと `no ` を外した形と、大文字・小文字を問わない当て方でも当てる(`_form_bodies`)。場所の条件は祖先の行の頭のプロンプトを
外しても比べ、場所の分からない `set name <値>` は送らない。行の途中の秘密に `名前: 値`(2 部分以上の名前)・`名前 = 値`・JSON の鍵・
URL の引数・`Bearer <値>`・iRule の HTTP::header・`\\r\\n` の後ろのヘッダー・LDAP の `{SSHA}…`・決まった形のトークンを足した。
ハッシュの探し方と式を、長い 1 行で 2 乗にならない形にし、とても長い行(`_LONG_LINE_CHARS`)は判定にかけず送らない。
引用符の閉じない秘密の行は、閉じるまでの続きをかたまりにする。PEM の開始行を広げ、PuTTY の鍵の本体もブロックにする。

同じ調べの第 2 回(LOG_LINE_RULES は配る前の v6 のまま): (1) 一覧に無い `<英字と->-password`・`-passwd`・`-passphrase`・`-secret`・
`-key-string` の語は、後ろに値(英小文字とハイフンだけ・数字だけ・空でない)があれば秘密語として扱う(`_suffix_secret`。コメントの行は
見ない。ADR-0143 の追記)。(2) `token <値>` は、値が 16 文字以上の英数字の並びで数字と英字を含むときだけ値を伏せる(ADR-0137 の追記)。
(3) 1 語の名前の `token:`・`pw:`・`pass:` など(`_KV_SECRET_PARTS` の語)は、値が 8 文字以上の秘密らしい形のときだけ値を伏せる
(`_one_word_value`。ADR-0219 の追記)。(端末の幅ちょうどの秘密の行の続きを止める規則は、足した同じ日に外した。ADR-0137 の追記)

見えない文字(Unicode の種類が Cc・Cf の文字。タブ・LF・CR を除く)のある行は、形の一覧とゲートより前に送らないと決める
(ADR-0142 決定1)。BOM の無い UTF-16 の NUL や語の中のゼロ幅の文字で、秘密語の判定を外れるため。文字の種類だけを見ていて、
値の形は ADR-0199 決定3 の3接頭辞だけを例外として見る。形には行の中身を残さない(ADR-0142 決定2)。
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from driftpilot.coverage_report.fold import fold_word
from driftpilot.llm_analyzer.mask_patterns import (
    AUTH_SCHEMES,
    COMMAND_SECRET_OPTIONS,
    CRYPT_HASH,
    CRYPT_HASH_SCHEMES,
    GATE_HEAD_SCOPES,
    GATE_HEADS,
    LOG_PREFIXES,
    MASK_PATTERNS,
    SECRET_HEADER_NAMES,
    SECRET_WORDS,
    SECRET_VALUE_PREFIXES,
    XML_SECRET_NAMES,
    UNSENT_FORM_HEADS,
    UNSENT_FORM_SCOPES,
    UNSENT_FORMS,
    MaskPattern,
    compiled,
)

Decision = Literal["plain", "mask", "pass", "unsent"]

PEM_BEGIN = "-----BEGIN "
PEM_END = "-----END "
# PEM の開始行・終了行の広げた形(不具合の調べ 2026-12-09 の「低」)。大文字・小文字を問わず、ハイフンは 4〜5 本、後ろに空白があってもよい
# (`---- BEGIN SSH2 ENCRYPTED PRIVATE KEY ----` も)。PuTTY の鍵(.ppk)の `Private-Lines: <行数>` は、その後ろの行数の本体をブロックにする
_PEM_BEGIN_RE = re.compile(r"-{4,5} ?BEGIN ", re.IGNORECASE)
_PEM_END_RE = re.compile(r"-{4,5} ?END ", re.IGNORECASE)
_PUTTY_PRIVATE = re.compile(r"\s*Private-Lines:\s*(\d{1,4})\s*$", re.IGNORECASE)
# とても長い行は、判定の式にかけずに送らない(不具合の調べ 2026-12-09 の A8)。式は長い 1 行で 2 乗にならないよう直したので、これは
# 最後の守り。AI に送る文の上限の既定(600,000 字。ADR-0259)より長くし、上限の内の 1 行の質問・指示を秘密の行として断らないようにする
_LONG_LINE_CHARS = 1_000_000
LONG_LINE_SHAPE = "<とても長い行>"
# 送らなかった行の形に残す、秘密語より前の語の数の上限
_SHAPE_HEAD_WORDS = 8
# これより長い語は形に残さない(HTML の文面などで形が読めなくなるため)
_SHAPE_WORD_CHARS = 40
_LONG_WORD = "<長い語>"
# 送らなかった行の形に残す、秘密語より前の語の決まり(2026-12-12 のコーパスの調べの L-3)。
# 1. 残すのは、コマンドの語らしい語(英字で始まり、英数字と、語の中の `-`・`_` だけ。頭の `-`・`--` はよい)・fold-v1 が畳んだ印(`<ipv4>` など)・
#    英数字を 1 つも持たない語(`{`・`=`・`"`)だけ。ほかの語(`.`・`/`・`+`・`=`・`:`・`@`・`$`・引用符などを含む語)は `<値>` にする
#    (`<名前>=<値>`・`<名前>:<値>` の語は名前と区切りを残す)。
#    fold-v1 は英数字と `+/=` だけの長い語しか畳まないので、記号の入ったハッシュ・合言葉がそのまま形に残っていた
# 2. 残した語が秘密らしい部分(下の語)を含むときは、そこで形を切る(その語の次は値でありうる。英数字だけの値は 1 では落ちない)。
#    一覧に無い語(`auth-pass-phrase-hashed`・`…-encrypted`・`…-key` の付く語)の後ろの値を、最初の秘密語が行の後ろにしか無い行でも残さない
_SHAPE_KEEP = re.compile(r"(?:--?)?[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*")  # 頭の `-`・`--` はコマンドのオプション(`-u`・`--header`)
_SHAPE_VALUE = "<値>"
# `<名前>=<値>`・`<名前>:<値>` の語は、名前と区切りだけを残す(名前はコマンドの語らしい語だけ)
_SHAPE_NAMED = re.compile(r"([A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*)([=:]).+")
_SHAPE_KEY_PARTS = (
    "pass", "phrase", "hash", "crypt", "secret", "key", "cipher", "token", "cred", "pwd", "psk", "community", "digest",
)  # fmt: skip

# 割れた秘密の行のかたまり(ADR-0137 決定2)。幅がこれ以上のときだけ「長い行」を考える
_WRAP_MIN = 40
# 長い行は、幅との差がこの文字数以内(端末が行末の空白を落とすため)
_WRAP_SLACK = 8
# 幅ちょうどの行がこの本数以上あれば、折り返しのファイルとみなす
_WRAP_EVIDENCE = 3
# かたまりの行の記録の形(値も行頭の語も残さない。ADR-0137 決定4)
WRAPPED_SHAPE = "<折り返しの続きがある秘密の行>"
# 1語だけで新しい設定の行に見える語
_FRESH_WORDS = frozenset({"next", "end", "exit", "!", "shutdown", "exit-address-family", "login"})
# 2語以上の行は、最初の語が英小文字とハイフンだけなら新しい設定の行に見える(行の頭の判定で、値の形は見ない)
_FRESH_HEAD = re.compile(r"[a-z][a-z-]*")
# 語の中の XML のタグの名前(開くタグと閉じるタグ。ADR-0140 決定2)
_TAG_NAME = re.compile(r"</?([A-Za-z][\w-]*)")
# 語を分けるかたまり(英数字・`_`・`-`。`-` と `_` は区切りにしない。ADR-0143 決定1)。語の名前を取り出すだけで、値の形は見ない
_WORD_PIECE = re.compile(r"[A-Za-z0-9_-]+")
# パス・ファイル名の語(ADR-0247 決定3。REQ-375)。秘密語の出現がこの語の中だけなら、ゲートで数えない。
# パスの語: パスに使う文字(英数字・`_`・`.`・`~`・`@`・`+`・`-`)と `/` だけでできていて `/` を含む語。`=`・`?`・`&`・`:`・引用符・かっこ・`<>` を
# 含む語(URL の `…?password=<値>`・JSON・`名前=<値>/<値>`)は外れる。ファイル名の語: 拡張子で終わる語。
# 2 つの式は mask_patterns.py の `_PATH_WORD`・`_FILE_WORD` と同じ文字列(2 ファイルを互いに読まないため、写して持つ。テストで同じことを確かめる)
_PATH_WORD_REGEX = r"[A-Za-z0-9_.~@+-]*/[A-Za-z0-9_.~@+/-]*"
_FILE_WORD_REGEX = r"[\w.-]+\.(?:key|pem|crt|cer|csr|der|p12|pfx|log|conf|cfg|yaml|yml|json|txt|ini|xml|toml)"
_PATH_WORD = re.compile(_PATH_WORD_REGEX)
_FILE_WORD = re.compile(_FILE_WORD_REGEX)


def _is_path_word(word: str) -> bool:
    """空白で区切った語が、パスの語かファイル名の語か(語の全体で見る。ADR-0247 決定3)。"""
    return _PATH_WORD.fullmatch(word) is not None or _FILE_WORD.fullmatch(word) is not None
# 見えない文字のある行の記録の形(行の中身を残さない。ADR-0142 決定2)
UNSEEN_SHAPE = "<見えない文字のある行>"
# 見えない文字から除く文字(タブ・LF・CR。ADR-0142 決定1)
_SEEN_CONTROLS = frozenset("\t\n\r")
# Cc・Cf のほかに見えない文字として扱う、幅の無い文字(不具合の調べ 2026-12-09 の「低」)。種類 Mn のうち既定で無視される文字
# (結合書記素結合子・クメールの母音の印・モンゴルの字形の選び・異体字の選び)と、ハングルの埋め字(種類 Lo)。日本語の濁点
# (U+3099 など)のような普通の結合文字は入れない
_UNSEEN_EXTRA = frozenset(
    "͏឴឵᠋᠌᠍᠏ᅟᅠㅤﾠ"
    + "".join(chr(c) for c in range(0xFE00, 0xFE10))
    + "".join(chr(c) for c in range(0xE0100, 0xE01F0))
)


@dataclass(frozen=True)
class LineJudgement:
    """1行の判定。text は送る文字列(字下げは元のまま)。unsent のときは None で、shape に行頭の形が入る。"""

    decision: Decision
    text: str | None
    pattern_id: str | None = None
    shape: str | None = None


class SymbolTable:
    """値 → `<secret:N>`。1回の解析の中だけで使い、外へは出さない(値との対応表を残さない)。"""

    def __init__(self) -> None:
        self._numbers: dict[str, int] = {}

    def symbol(self, value: str) -> str:
        number = self._numbers.setdefault(value, len(self._numbers) + 1)
        return f"<secret:{number}>"

    def __len__(self) -> int:
        return len(self._numbers)

    def _truncate(self, count: int) -> None:
        """記号表の件数を count に戻す(その後に足した値を消す)。送らないと決まった行の値を残さないための内部用。"""
        for value in list(self._numbers)[count:]:
            del self._numbers[value]

    def __repr__(self) -> str:  # 値を表示しない
        return f"SymbolTable({len(self)} 件)"


def has_unseen_char(text: str) -> bool:
    """Unicode の種類が Cc・Cf の文字(タブ・LF・CR を除く)か、幅の無い文字(`_UNSEEN_EXTRA`)があるか(ADR-0142 決定1)。"""
    return any(
        ch not in _SEEN_CONTROLS and (unicodedata.category(ch) in ("Cc", "Cf") or ch in _UNSEEN_EXTRA) for ch in text
    )


def normalize_words(extra: Iterable[str] = ()) -> tuple[str, ...]:
    """初期値の後ろに追加の語を足す(重複は除く)。削除はできない。"""
    words = list(SECRET_WORDS)
    for word in extra:
        if not isinstance(word, str) or not word or word != word.strip() or len(word.split()) != 1:
            raise ValueError(f"秘密語は空白を含まない1語にしてください: {word!r}")
        if word not in words:
            words.append(word)
    return tuple(words)


@lru_cache(maxsize=32)
def _folded_words(words: frozenset[str]) -> dict[str, str]:
    """小文字にした秘密語 → 秘密語の一覧の文字列。語の集まりごとに1回だけ作る(行ごとに作り直さない)。

    大文字・小文字だけが違う語が一覧に2つあるときは、並べて先に来る語を残す(毎回同じ結果にするため)。
    返した辞書は共有するので、呼び出し側で変えない。
    """
    folded: dict[str, str] = {}
    for word in sorted(words):
        folded.setdefault(word.lower(), word)
    return folded


@lru_cache(maxsize=32)
def _dehyphened_words(words: frozenset[str]) -> frozenset[str]:
    """秘密語を小文字にし、`-`・`_` を除いた形の集まり(show の列の名前 `KEYSTRING` を `key-string` に当てるため。B3)。"""
    return frozenset(word.lower().replace("-", "").replace("_", "") for word in words)


# show の列の名前を大文字・小文字の境目で分けた部分で見る、強い語(B3)
_COLUMN_STRONG = frozenset(
    {"password", "passwd", "passphrase", "secret", "key", "token", "pw", "pwd", "psk", "community", "apikey", "credential"}
)


@lru_cache(maxsize=32)
def _added_folded(words: frozenset[str]) -> dict[str, str]:
    """小文字にした、利用者が足した秘密語(初期の語に大文字・小文字を除いて無い語) → 一覧の文字列。語の集まりごとに1回だけ作る。

    パス・ファイル名の語の中でも、この語は数える(ADR-0247 の対象は初期の語。利用者が名前・顧客名などを足した語を、ファイル名の
    中だけだからと送る側に戻さない)。返した辞書は共有するので、呼び出し側で変えない。
    """
    initial = {word.lower() for word in SECRET_WORDS}
    return {key: word for key, word in _folded_words(words).items() if key not in initial}


def _secret_hit(text: str, words: frozenset[str], skip_paths: bool = False) -> tuple[int, str] | None:
    """最初に秘密語に当たった語の位置と、記録の形に残す文字列。

    skip_paths が真のときは、パスの語・ファイル名の語(`_is_path_word`)の中の、初期の秘密語の出現を数えない(ADR-0247 決定3)。
    利用者が足した語(`_added_folded`)は、この語の中でも数える。
    ゲート・かたまりの「秘密語のある行」・送らなかった行の形がこの形で見る。初めの値は偽(今までの数え方)。
    空白で区切った語ごとに、次の順で見る(ADR-0143)。
    1. 語がそのまま秘密語なら当たる。残すのはその語
    2. 語に `<` か `>` があれば、XML のタグの判定だけを見る(ADR-0140 決定2)。残すのは `<名前>`
    3. それ以外は、語を英数字・`_`・`-` のかたまりに分け、どれかが秘密語と大文字・小文字を区別せずに一致すれば当たる。
       残すのは秘密語の一覧のほうの文字列(元の語は `secret=<値>` のように値を含みうるため。決定3)
    4. 3 に当たらない語でも、語の頭の名前が `<英字と->-password` などの形で後ろに値があれば当たる(`_suffix_secret`。コメントの行は
       見ない。不具合の調べ 2026-12-09 の第 2 回)。残すのは名前だけ
    """
    head = text.lstrip()
    folded: dict[str, str] | None = None
    parts: list[str] | None = None
    comment = False
    for index, word in enumerate(text.split()):
        if skip_paths and _is_path_word(word):
            # 初期の秘密語は数えない。利用者が足した語は、この語の中でも数える(ADR-0247 の対象は初期の語)
            added = _added_folded(words)
            if added:
                for piece in _WORD_PIECE.findall(word):
                    listed = added.get(piece.lower())
                    if listed is not None:
                        return index, listed
            continue
        if word in words:
            return index, word
        if "<" in word or ">" in word:
            for name in _TAG_NAME.findall(word):
                if (name in words or name in XML_SECRET_NAMES) and (head.startswith("<" + name) or f"</{name}>" in text):
                    return index, f"<{name}>"
            continue
        if folded is None:
            folded = _folded_words(words)
        for piece in _WORD_PIECE.findall(word):
            listed = folded.get(piece.lower())
            if listed is not None:
                return index, listed
        if parts is None:
            parts = text.split()
            comment = _SUFFIX_COMMENT.match(text) is not None
        if not comment:
            suffixed = _suffix_secret(parts, index)
            if suffixed is not None:
                return index, suffixed
    return None


# 一覧に無い `<英字と->-password` などの語(不具合の調べ 2026-12-09 の第 2 回。ADR-0143 の追記)。語(頭の引用符・かっこを除く)の頭から
# 始まる、英数字・`_`・`-` のかたまりの全体がこの形で、行の中でその語の後ろに値があるときだけ秘密語として扱う。値は、同じ語の中の
# `:`・`=` の後ろか、次の語(`:`・`=`・`:=` だけの語は飛ばす)。値が英小文字とハイフンだけ(`enable`・`minimum-length`)・数字だけ・
# 空・`<…>`・`[…]`(Tcl のコマンド)なら当てない(FortiGate の `set save-password enable` などを止めないため)。コメントの行
# (`!`・`#`・`//` で始まる行)は見ない
_SUFFIX_SECRET = re.compile(r"[A-Za-z][A-Za-z0-9-]*-(?:password|passwd|passphrase|secret|key-string)", re.IGNORECASE)
_SUFFIX_LEAD = "\"'([{"
_SUFFIX_STRIP = "\"'`,;{}()[]\\"
_SUFFIX_PLAIN_VALUE = re.compile(r"[a-z]+(?:-[a-z]+)*|\d+")
_SUFFIX_COMMENT = re.compile(r"\s*(?:!|#|//)")


def _suffix_secret(parts: Sequence[str], index: int) -> str | None:
    """語 parts[index] が `<英字と->-password` などの形で、後ろに値があれば、その語の名前(値は含まない)。無ければ None。"""
    word = parts[index]
    low = word.lower()
    if "-" not in word or ("pass" not in low and "secret" not in low and "key-string" not in low):
        return None  # 速さのための先の確かめ(どの形にも当たらない語は式にかけない)
    lead = len(word) - len(word.lstrip(_SUFFIX_LEAD))
    piece = _WORD_PIECE.match(word, lead)
    if piece is None or _SUFFIX_SECRET.fullmatch(piece.group()) is None:
        return None
    rest = word[piece.end() :]
    tail = rest.lstrip(":=\"'")
    if rest and rest[0] in ":=" and tail:
        value = tail
    elif not rest.strip("\"':="):
        following = index + 1
        while following < len(parts) and parts[following] in (":", "=", ":="):
            following += 1
        if following >= len(parts):
            return None
        value = parts[following]
    else:
        return None
    if "<" in value or ">" in value or value.startswith("["):
        return None
    value = value.strip(_SUFFIX_STRIP)
    if not value or _SUFFIX_PLAIN_VALUE.fullmatch(value):
        return None
    return piece.group()


def first_secret_word(text: str, words: frozenset[str], *, skip_paths: bool = False) -> int | None:
    """行の語のうち、最初に秘密語に当たった語の位置。無ければ None。

    skip_paths が真なら、パスの語・ファイル名の語の中の出現は数えない(ADR-0247 決定3。ゲートの数え方)。初めの値は偽で、
    config の読み取り(device_settings)は今までの数え方のまま使う。

    語が秘密語と完全一致するとき。`<` も `>` も無い語は、英数字・`_`・`-` のかたまりのどれかが秘密語と大文字・小文字を
    区別せずに一致するときも当たる(`secret=…`・`Password:`・`SECRET`。ADR-0143 決定1)。`-` と `_` は区切りにしないので
    `send-community`・`client-secret-name` は当たらない。`<` か `>` のある語は、語の中の XML のタグの名前が秘密語で、行が
    そのタグで始まるか同じ行に閉じるタグがあるときだけ当たる(ADR-0140 決定2、ADR-0143 決定2)。本文の中で値の代わりに
    書いた `crypto isakmp <key>` は当たらない。全角の語は当たらない(ADR-0143 決定4)。
    """
    hit = _secret_hit(text, words, skip_paths)
    return None if hit is None else hit[0]


def scope_matches(scope: str, ancestors: Sequence[str]) -> bool:
    """scope が祖先の行(外側から順、字下げを除いたもの)に合うか。"""
    if scope == "*":
        return True
    if scope == "top":
        return not ancestors
    # 祖先の行の頭に CLI のプロンプト(`FGT # `・`R1(config)#`)が付いていても、外して比べる(不具合の調べ 2026-12-09 の B4)
    return any(
        a == scope or a.startswith(scope + " ") or (b := _ancestor_without_prompt(a)) == scope or b.startswith(scope + " ")
        for a in ancestors
    )


# 行の頭の CLI のプロンプト(不具合の調べ 2026-12-09 の A1・B4)。ホスト名(英数字・`_`・`.`・`-`)、任意の `(<モード>)`、`#`・`>`・`$`。
# プロンプトの後ろの空白は 0 個以上。外した残りを形の一覧・行の頭の形・場所の条件にもう一度当てる(当たる行が増えるだけで、送る行は増えない)
_PROMPT = re.compile(r"[A-Za-z0-9_.-]{1,63}(?: ?\([A-Za-z0-9_./:-]{0,40}\))? ?[#>$][^\S\n]*")


def _strip_prompt(text: str) -> str:
    """行の頭の CLI のプロンプトを外した残り。プロンプトが無いか、残りが空なら元のまま。"""
    m = _PROMPT.match(text)
    if m is None or m.end() >= len(text):
        return text
    return text[m.end() :]


@lru_cache(maxsize=4096)
def _ancestor_without_prompt(text: str) -> str:
    """祖先の行の `_strip_prompt`。同じ祖先の行は表の行ごと・判定する行ごとに何度も比べるので、結果を覚えておく(速さのためだけ)。

    `_strip_prompt` は文字列だけで決まる(式と文字列のほかに何も読まない)ので、覚えた結果は毎回求めた結果と同じ。
    """
    return _strip_prompt(text)


def scope_label(ancestors: Sequence[str]) -> str:
    """送らなかった行の場所の粗いラベル。トップレベルは top、それ以外は一番外側の祖先の先頭の語。

    `router <proto>` と `config <語> <語>`(FortiGate)は語を足して区別する。祖先の行の値は含めない。
    """
    if not ancestors:
        return "top"
    words = ancestors[0].split()
    if not words:
        return "top"
    if words[0] == "router" and len(words) > 1:
        return f"router {words[1]}"
    if words[0] == "config" and len(words) > 1:
        return " ".join(words[:3])
    return words[0]


def first_secret_value(text: str) -> int | None:
    """ADR-0199 決定3 の3接頭辞だけを見る。二重引用符は先頭の1文字だけ除く。"""
    return next(
        (i for i, word in enumerate(text.split()) if word.removeprefix('"').startswith(SECRET_VALUE_PREFIXES)),
        None,
    )


def _shape_head(words: Sequence[str], *, cut: bool = True) -> tuple[list[str], bool]:
    """秘密語より前の語を、形に残してよい形にする(`_SHAPE_KEEP` の決まり)。返すのは(残す語の並び, 秘密らしい語で切ったか)。

    切ったときの並びは、その語までで、`_SHAPE_HEAD_WORDS` 語を超えない(超える位置の語で切れるときは、先頭の語だけにする)。
    cut が偽なら切らない(PEM の開始行の形。`set private-key "-----BEGIN …` の後ろのラベルを残すため。記号の入った語は `<値>` にする)。
    """
    out: list[str] = []
    for word in words:
        if len(word) > _SHAPE_WORD_CHARS:
            out.append(_LONG_WORD)
            continue
        folded = fold_word(word)
        if folded != word or not any(ch.isalnum() for ch in word):
            out.append(folded)
            continue
        shown = word
        if _SHAPE_KEEP.fullmatch(word) is None:
            named = _SHAPE_NAMED.fullmatch(word)
            if named is None:
                out.append(_SHAPE_VALUE)
                continue
            shown = f"{named.group(1)}{named.group(2)}{_SHAPE_VALUE}"  # `priority=200` は名前だけを残す
        lowered = shown.lower()
        if cut and any(part in lowered for part in _SHAPE_KEY_PARTS):
            return ([*out, shown] if len(out) < _SHAPE_HEAD_WORDS else out[:_SHAPE_HEAD_WORDS]), True
        out.append(shown)
    return out, False


def unsent_shape(text: str, words: frozenset[str]) -> str:
    """行頭から最初の秘密語までの形。前の語は fold-v1 で畳み、秘密語より後ろは `…` にする(値を残さない)。"""
    parts = text.split()
    hit = _secret_hit(text, words, True)  # ゲートと同じ数え方(パス・ファイル名の語の中は数えない)
    value_index = first_secret_value(text)
    if value_index is not None and (hit is None or value_index <= hit[0]):
        # 秘密語より前の値も記録しない。値の語そのものは一切残さない。
        return "…"
    if hit is None:  # 呼び出し側はゲートを通った行だけを渡す
        return "…"
    index, shown = hit  # タグで当たった語は値を含みうるため、`<名前>` だけを残す
    before, cut = _shape_head(parts[:index])
    if cut:  # 秘密らしい語で切った形。その後ろ(値・一覧の秘密語)は残さない
        return " ".join([*before, "…"])
    if len(before) > _SHAPE_HEAD_WORDS:  # 文面のような長い行は先頭だけ残す
        before = [*before[:_SHAPE_HEAD_WORDS], "…"]
    head = [*before, shown]
    if index + 1 < len(parts) or shown != parts[index]:
        head.append("…")
    return " ".join(head)


# 形の一覧は表とは別に、読み込み時にコンパイルしておく(ゲートを通らない行で表を引かないことと分けるため)
_FORMS = tuple((form_id, re.compile(regex), UNSENT_FORM_SCOPES.get(form_id, "*")) for form_id, regex in UNSENT_FORMS)


_HEADS = tuple((form_id, re.compile(regex)) for form_id, regex in UNSENT_FORM_HEADS)

# 行の頭の形(秘密語が無くても表を引く入口。ADR-0198 決定2)。読み込み時にコンパイルしておく
_GATE_HEADS = tuple(
    (head_id, re.compile(regex), GATE_HEAD_SCOPES.get(head_id, "*")) for head_id, regex in GATE_HEADS
)

# 不具合の調べ(2026-12-09)の A1。形の一覧・形の頭・行の頭の形は、元の行のほかに、行の頭の CLI のプロンプトと `no ` を外した残りにも当て、
# キーワードが大文字の形(`vrrp 1 AUTHENTICATION text …`)は大文字・小文字を問わずにも当てる。当たる行が増えるだけで、送る行は増えない。
# 大文字・小文字を問わない当て方から外す形: UNS-13(show の出力の `LTE`・`GSM`・`CDMA` の行を送らなくしないため)
_NO_IGNORECASE_FORMS = frozenset({"UNS-13"})
_FORMS_I = tuple(
    (form_id, re.compile(regex, re.IGNORECASE), UNSENT_FORM_SCOPES.get(form_id, "*"))
    for form_id, regex in UNSENT_FORMS
    if form_id not in _NO_IGNORECASE_FORMS
)
_HEADS_I = tuple(
    (form_id, re.compile(regex, re.IGNORECASE)) for form_id, regex in UNSENT_FORM_HEADS if form_id not in _NO_IGNORECASE_FORMS
)
_GATE_HEADS_I = tuple(
    (head_id, re.compile(regex, re.IGNORECASE), GATE_HEAD_SCOPES.get(head_id, "*")) for head_id, regex in GATE_HEADS
)
_NO_PREFIX = re.compile(r"no (?=\S)", re.IGNORECASE)


def _any_of(entries: Sequence[tuple], flags: int = 0) -> re.Pattern[str]:
    """表の式(各要素の 2 つ目)を `(?:式1)|(?:式2)|…` に 1 本につないだ式。前ふるいにだけ使う(速さのためだけ)。

    つないだ式が文に match(fullmatch)するのは、どれかの式が同じ文に match(fullmatch)するときだけ。当たらない文は表のループを
    飛ばしてよい。当たった文は今までどおり表を順に当てるので、返す ID・順番・場所の条件は変わらない。一覧の式に名前付きの組・
    後方参照・式の頭の `(?i)` が入るとつなげないので、テスト(test_masking_prefilter.py)で確かめる。
    """
    return re.compile("|".join(f"(?:{entry[1].pattern})" for entry in entries), flags)


@dataclass(frozen=True)
class _Prefilters:
    """前ふるいの式の組。それぞれ(大文字・小文字を区別する版, 問わない版)。形の一覧・形の頭・行の頭の形。"""

    forms: tuple[re.Pattern[str], re.Pattern[str]]
    heads: tuple[re.Pattern[str], re.Pattern[str]]
    gate_heads: tuple[re.Pattern[str], re.Pattern[str]]


def _build_prefilters() -> _Prefilters:
    return _Prefilters(
        (_any_of(_FORMS), _any_of(_FORMS_I, re.IGNORECASE)),
        (_any_of(_HEADS), _any_of(_HEADS_I, re.IGNORECASE)),
        (_any_of(_GATE_HEADS), _any_of(_GATE_HEADS_I, re.IGNORECASE)),
    )


# つないだ式は大きく、6 本のコンパイルに約 56 ms かかる(読み込み時に作ると CLI の起動が遅くなる)。そこで読み込み時には作らず、
# 前ふるいを使う 4 つの関数(gate_head・_form_line_ids・_is_form_head・unsent_form)の呼び出しがこの数を超えたプロセスでだけ作る。
# それまでは前ふるい無しの今までのループを通る(どちらの道でも結果は同じ)。
# 決め方(2026-12-15 の実測。CPU 時間、6 回の中央値): コンパイルは 6 本の合計 約 56 ms(行の頭の形の 2 本が約 25〜38 ms ずつで
# ほとんど。形の一覧・形の頭は 1 本 約 1 ms)。前ふるいで縮む時間は 1 回の呼び出しあたり約 6 µs(コーパスの 4,415 行、4 関数の平均)。
# コンパイルの時間を前ふるい無しで使い切る回数(約 56 ms ÷ 6 µs ≒ 9,000 回)で作れば、どの入力でも損は高々コンパイル 1 回分で済む。
# 測りの揺れ(6 回で元が取れる回数は 7,000〜21,000 回。中央値 約 8,900 回)を見て、少し早めの 8,000 回にした。
_PREFILTER_AFTER = 8000
_prefilter_calls = 0  # スレッドから同時に呼ばれて数え違えても、作る時が少しずれるだけ
_prefilters: _Prefilters | None = None  # 作り終えた組を 1 回の代入で置く(作りかけの式は読まない)


def _prefilter() -> _Prefilters | None:
    """前ふるいの式の組。呼び出しが _PREFILTER_AFTER 回に届くまでは None(前ふるい無しで今までのループを通る)。"""
    global _prefilter_calls, _prefilters
    found = _prefilters
    if found is None:
        _prefilter_calls += 1
        if _prefilter_calls > _PREFILTER_AFTER:
            found = _build_prefilters()
            _prefilters = found
    return found


def _any_fullmatch(combined: tuple[re.Pattern[str], re.Pattern[str]], body: str) -> bool:
    return any(regex.fullmatch(body) is not None for regex in combined)


def _form_bodies(line: str) -> list[str]:
    """形を当てる文の並び。語を 1 つの空白で区切った元の形、プロンプトを外した形、さらに頭の `no ` を外した形(重なりは除く)。"""
    body = " ".join(line.split())
    bodies = [body]
    stripped = _strip_prompt(body)
    if stripped != body:
        bodies.append(stripped)
    for text in list(bodies):
        m = _NO_PREFIX.match(text)
        if m is not None and text[m.end() :] not in bodies:
            bodies.append(text[m.end() :])
    return bodies
# 列の名前を分ける区切り(`_`・`-`・空白)
_COLUMN_SPLIT = re.compile(r"[_\-\s]+")


def gate_head(line: str, ancestors: Sequence[str] | None = None) -> str | None:
    """行が行の頭の形(GATE_HEADS)に頭から当たれば、その ID。行は語を1つの空白で区切った形にして match する。

    ancestors が None のときは場所の条件を見ない(かたまりの判定。形の一覧の行と同じ扱い)。
    """
    if len(line) > _LONG_LINE_CHARS:  # とても長い行は式にかけない(呼び出し側の判定で送らない側に倒す)
        return None
    prefilters = _prefilter()
    for body in _form_bodies(line):
        if prefilters is not None and not any(regex.match(body) is not None for regex in prefilters.gate_heads):
            continue  # どの頭の形にも当たらない(前ふるい)
        for heads in (_GATE_HEADS, _GATE_HEADS_I):
            for head_id, regex, scope in heads:
                # 式を先に当てる(式も場所の条件も副作用の無い真偽なので、順を入れ替えても返す ID は同じ)
                if regex.match(body) and (ancestors is None or scope_matches(scope, ancestors)):
                    return head_id
    return None


def _form_line_ids(text: str) -> set[str]:
    """行が当たる形の一覧の ID(場所の条件は見ない)と、形の頭の ID。かたまりの判定だけで使う(REQ-198)。

    プロンプト・`no ` を外した形と、大文字・小文字を問わない当て方も見る(不具合の調べ 2026-12-09 の A1)。
    """
    if len(text) > _LONG_LINE_CHARS:
        return set()
    hits: set[str] = set()
    prefilters = _prefilter()
    for body in _form_bodies(text):
        if prefilters is None or _any_fullmatch(prefilters.forms, body):  # 前ふるい。当たらない文は、どの形の ID も足さない
            hits |= {form_id for forms in (_FORMS, _FORMS_I) for form_id, regex, _ in forms if regex.fullmatch(body)}
        if prefilters is None or _any_fullmatch(prefilters.heads, body):
            hits |= {form_id for heads in (_HEADS, _HEADS_I) for form_id, regex in heads if regex.fullmatch(body)}
    return hits


def _is_form_head(text: str) -> bool:
    """行が形の頭に当たるか(値が次の行にある形。REQ-198)。プロンプト・`no `・大文字の形も見る(A1)。"""
    if len(text) > _LONG_LINE_CHARS:
        return False
    prefilters = _prefilter()
    if prefilters is None:
        return any(regex.fullmatch(body) for body in _form_bodies(text) for heads in (_HEADS, _HEADS_I) for _, regex in heads)
    # つないだ式はどれかの頭の形が fullmatch するときだけ当たるので、表を順に当てた結果と同じ
    return any(_any_fullmatch(prefilters.heads, body) for body in _form_bodies(text))


# FortiGate の `set name <値>`(UNS-15・17・18。SNMP のコミュニティ名)は、場所の条件に頼る。祖先に `edit` があるのに `config …` が無い
# (親の行が読めない・構造が壊れている)か、祖先が 1 つも無い(字下げの無い写し)ときは、場所が分からないので送らない
# (不具合の調べ 2026-12-09 の B4)。記録は UNS-15 の ID にする
_SET_NAME = re.compile(r"set name .+", re.IGNORECASE)
_CONFIG_HEAD = re.compile(r"config \S", re.IGNORECASE)


def _unknown_set_name_place(body: str, ancestors: Sequence[str]) -> bool:
    if _SET_NAME.fullmatch(body) is None:
        return False
    return not any(_CONFIG_HEAD.match(_ancestor_without_prompt(a)) for a in ancestors)


def unsent_form(line: str, ancestors: Sequence[str]) -> str | None:
    """行が形の一覧(秘密語の無い、送らない形)に当たれば、その ID。行は語を1つの空白で区切った形にして fullmatch する。

    プロンプト・`no ` を外した形と、大文字・小文字を問わない当て方も見る(不具合の調べ 2026-12-09 の A1)。
    場所の分からない `set name <値>` は UNS-15 として送らない(B4)。
    """
    if len(line) > _LONG_LINE_CHARS:
        return None
    prefilters = _prefilter()
    for body in _form_bodies(line):
        # 前ふるい。当たらない文は表のループを飛ばす(下の `set name` の判定は飛ばさない)
        if prefilters is None or _any_fullmatch(prefilters.forms, body):
            for forms in (_FORMS, _FORMS_I):
                for form_id, regex, scope in forms:
                    # 式を先に当てる(式も場所の条件も副作用の無い真偽なので、順を入れ替えても返す ID は同じ)
                    if regex.fullmatch(body) and scope_matches(scope, ancestors):
                        return form_id
        if _unknown_set_name_place(body, ancestors):
            return "UNS-15"
    return None


_WORD = re.compile(r"\S+")

# ログの行の頭の形(ADR-0215 決定2)。読み込み時にコンパイルしておく
_LOG_PREFIXES = tuple((prefix_id, re.compile(regex), kind) for prefix_id, regex, kind in LOG_PREFIXES)

# 新しい記録の始まり(ADR-0247 決定1。REQ-375)。行の頭の空白を除いた頭から当てる。割れた秘密の行のかたまりで、次の行がこの形で始まれば
# 前の行の折り返しの続きではないので、つなげない。この一覧や式を変えたら mask_patterns.LOG_LINE_RULES を上げる
# ログの時刻: LOG_PREFIXES の種類 time の形(LP-01〜03)と、時刻で始まる形(LP-12 nginx・LP-13 Apache・LP-15 RFC 5424)。ID で選ぶ
_RECORD_PREFIX_IDS = frozenset({"LP-12", "LP-13", "LP-15"})
_RECORD_PREFIXES = tuple(
    regex for prefix_id, regex, kind in _LOG_PREFIXES if kind == "time" or prefix_id in _RECORD_PREFIX_IDS
)
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_RECORD_FORMS = tuple(
    re.compile(regex)
    for regex in (
        # ネットワーク機器のログの時刻の頭(`*` か `.` が付いた形・頭に `000123: ` の番号が付いた形)
        rf"(?:\d+: )?[*.]?{_MONTH} {{1,2}}\d{{1,2}} \d{{2}}:\d{{2}}:\d{{2}}(?:\.\d+)?(?: [A-Z]{{2,5}})?: ",
        r"[-dlcbps][rwxsStT-]{9}[.+@]?\s",  # ls -l の権限の並び
        r"\S+\s+\d+\s+\d+\.\d+\s+\d+\.\d+\s",  # ps aux(利用者名・PID・%CPU・%MEM)
        r"\S+\s+\d+\s+\d+\s+\d+\s+(?:\d{1,2}:\d{2}|\w{3}\d{2}|\d{4})\s+\S+\s+\d+:\d{2}:\d{2}\s",  # ps -ef
    )
)


def _starts_new_record(line: str) -> bool:
    """行が新しい記録の始まりか(ログの時刻・ネットワーク機器のログの時刻・`ls -l`・`ps aux`・`ps -ef`。ADR-0247 決定1)。

    行の頭の空白を除いた頭から当てる。この関数は割れた秘密の行のかたまりの判定だけで使い、1行ごとの伏せる判定は変えない。
    """
    head = line.lstrip()
    return any(regex.match(head) is not None for regex in _RECORD_PREFIXES) or any(
        regex.match(head) is not None for regex in _RECORD_FORMS
    )


# ログの頭を外した残りに当て直す表の pass の行(ADR-0247 決定2。sshd の決まった形)。ID が表にあって pass であることはテストで確かめる
_SSHD_PASS_IDS = ("MSK-173", "MSK-174", "MSK-175")
# 行の途中の `<名前>=<値>`(ADR-0215 決定4)。名前は語の頭から。名前を `_`・`-`・`.` で区切った最後の部分が秘密を示す語なら値を伏せる。
# この一覧や値の決まりを変えたら mask_patterns.LOG_LINE_RULES を上げる
# 名前の前は空白か行の頭。URL の引数(`?token=…`・`&access_token=…`)と `;` の後ろも見る(不具合の調べ 2026-12-09 の B2)
_KV_NAME = re.compile(r"(?<![^\s?&;])([A-Za-z_][\w.-]*)=")
_KV_SPLIT = re.compile(r"[_.-]")
_KV_SECRET_PARTS = frozenset(
    {"key", "token", "password", "passwd", "pass", "pwd", "secret", "credential", "credentials", "pw", "apikey"}
)
# 名前の全体(`_`・`-`・`.` を除いて小文字にしたもの)がこれで終われば秘密の名前(`dbpassword`・`accesstoken` など。B2)
_KV_SECRET_SUFFIXES = ("password", "passwd", "passphrase", "secret", "token", "apikey", "credential", "credentials")
# 名前の部分の切り方の大文字・小文字の境目(`apiKey` → `api`・`Key`、`APIKey` → `API`・`Key`。B2)
_CAMEL = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+")
# URL の引数の値の終わり(B2)
_URL_VALUE_END = re.compile(r"""[\s&#"'<>;]""")


def _is_secret_name(name: str, *, suffixes: bool = True) -> bool:
    """`<名前>=<値>`・`<名前>: <値>` の名前が秘密を示すか(B2)。

    `_`・`-`・`.` と大文字・小文字の境目で分けた最後の部分が `_KV_SECRET_PARTS` の語か、名前の全体が `_KV_SECRET_SUFFIXES` で終わる。
    suffixes が偽なら、名前の全体の終わりは見ない(`:` の形。`htpasswd: <利用者>:…` の利用者名まで伏せないため)。
    """
    parts = [piece for chunk in _KV_SPLIT.split(name) for piece in (_CAMEL.findall(chunk) or [chunk]) if piece]
    if parts and parts[-1].lower() in _KV_SECRET_PARTS:
        return True
    joined = "".join(_KV_SPLIT.split(name)).lower()
    return joined in _KV_SECRET_PARTS or (suffixes and joined.endswith(_KV_SECRET_SUFFIXES))


def _log_head_end(line: str, start: int) -> int:
    """行の start(字下げの後ろ)から、ログの頭の形を当たる限り順に外した後の位置。外せなければ start。"""
    pos = start
    after_time = False
    while True:
        for _, regex, kind in _LOG_PREFIXES:
            if kind == "after_time" and not after_time:
                continue
            m = regex.match(line, pos)
            if m is None or m.end() == pos:
                continue
            pos = m.end()
            if kind == "time":
                after_time = True
            elif kind == "any":
                after_time = False
            break
        else:
            return pos


def _secret_pairs(line: str) -> tuple[list[tuple[int, int, str]], str | None]:
    """行の中の秘密の `<名前>=<値>` の、(値の始まり, 終わり, 名前)の並びと、値の終わりがはっきりしない語の名前(無ければ None)。

    空白で区切った語の頭の `<名前>=` だけを見る。値が空(`""`・`''` を含む)なら伏せる対象が無い。引用符で正しく閉じた値は
    中(空白も含む)、引用符の無い値は空白までの1語を伏せる。はっきりしない形(閉じない引用符・閉じた後ろに文字が続く・
    引用符の中の `\\`・引用符の無い値の途中の引用符か `\\`)があれば、その語の名前を返す(呼び出し側は行ごと送らない)。
    """
    found: list[tuple[int, int, str]] = []
    pos = 0
    while True:
        m = _KV_NAME.search(line, pos)
        if m is None:
            return found, None
        name, value_start = m.group(1), m.end()
        pos = value_start
        if not _is_secret_name(name):
            continue
        if value_start >= len(line) or line[value_start].isspace():
            continue
        if m.start() > 0 and line[m.start() - 1] in "?&;" and line[value_start] not in "\"'":
            # URL の引数・`;` の後ろの値は、空白・`&`・`#`・引用符・`<>`・`;` の前まで(B2)
            stop = _URL_VALUE_END.search(line, value_start)
            end = len(line) if stop is None else stop.start()
            if end > value_start:
                found.append((value_start, end, name))
            pos = max(end, value_start)
            continue
        quote = line[value_start]
        if quote in "\"'":
            close = line.find(quote, value_start + 1)
            after = close + 1
            if close < 0 or "\\" in line[value_start + 1 : close] or (after < len(line) and not line[after].isspace()):
                return found, name
            if close > value_start + 1:
                found.append((value_start + 1, close, name))
            pos = after
        else:
            end = value_start
            while end < len(line) and not line[end].isspace():
                end += 1
            if any(ch in line[value_start:end] for ch in "\"'\\"):
                return found, name
            found.append((value_start, end, name))
            pos = end


# 行の途中の秘密のヘッダー・コマンドの秘密の引数(ADR-0219)。この一覧や値の決まりを変えたら mask_patterns.LOG_LINE_RULES を上げる
# ヘッダーの名前: 名前の前は行の頭・空白・`"`・`'`・`{`・`(`・`,`・`[`(語の途中には当てない)。名前の後ろは `:`(名前が引用符で囲まれた形は
# 閉じる引用符の後ろの `:`)と、0 個以上の空白
# 名前の前が `\r\n` の表記(`\r`・`\n` の 2 文字。F5 のモニターの send の文字列)でもよい(不具合の調べ 2026-12-09 の B1)。その形の値は、
# 次の `\r`・`\n` の表記か `"` の前まで
_HEADER = re.compile(
    r"""(?:(?<![^\s"'{(,\[])|(?<=\\[rn]))(?P<name>[A-Za-z][A-Za-z0-9-]*)(?P<close>["']?):[^\S\n]*"""
)
_ESCAPED_EOL = re.compile(r"""\\[rn]|\"""")
_HEADER_NAMES = frozenset(name.lower() for name in SECRET_HEADER_NAMES)
_AUTH_SCHEMES = frozenset(scheme.lower() for scheme in AUTH_SCHEMES)
_SCHEME_AND_SPACE = re.compile(r"\S+\s+")
# エスケープした引用符(`\"`・`\'`)・タプルの形(ADR-0220 決定4・5)。名前を同じ種類の引用符で囲み、閉じの後ろが `:` と空白(名前の前が
# エスケープした引用符のときだけ)、または空白 0 個以上・`,`・空白 0 個以上。引用符で囲んだ名前の `:` の形は `_HEADER` が受け持つ。
# 名前の前だけがエスケープした引用符で後ろに閉じる引用符が無い形(`\"Authorization: …\"`)は、ここに入れず `_HEADER` の決まりのままにする
_HEADER_QUOTED = re.compile(
    r"""(?P<open>\\["']|["'])(?P<name>[A-Za-z][A-Za-z0-9-]*)(?P<close>\\["']|["'])"""
    r"""(?:(?P<colon>:[^\S\n]*)|(?P<comma>[^\S\n]*,[^\S\n]*))"""
)
_QUOTE_AT = re.compile(r"""\\["']|["']""")
# 方式の語の後ろの空白と次の語(`,`・`}`・`]`・`)`・空白の前まで)
_NEXT_WORD = re.compile(r"[^\S\n]+([^\s,}\])]+)")
# 値が記号(`<secret:N>`)だけのものは、伏せ直さない
_SYMBOL_ONLY = re.compile(r"<secret:\d+>")
# 長い名前の引数(`--<名前>=<値>`・`--<名前> <値>`)。名前を `-`・`_` で区切った最後の部分が秘密を示す語なら値を伏せる
_LONG_OPTION = re.compile(r"--(?P<name>[A-Za-z][\w-]*)(?:=|$)")
_OPTION_SPLIT = re.compile(r"[-_]")
# コマンドの語の、最後に出る区切りの記号(`|`・`;`・`&`・`(`・`` ` ``・`"`・`'`・`=`)までを外す(ADR-0221 決定1。REQ-317)。
# `sh -c "curl …"`・`(curl …)`・`` `curl …` ``・`RESULT=$(curl …)`・`x|curl …`・`ok;redis-cli …`・`a&&sshpass …`。
# 最長一致なので、記号が続いても語の中で最後の記号までを外す。記号が無ければ何も外さない
_COMMAND_LEAD = re.compile(r"""^.*[|;&(`"'=]""")
# パスワードのハッシュ(ADR-0220 決定1)。読み込み時にコンパイルしておく
_CRYPT_HASH = re.compile(CRYPT_HASH)


# ハッシュの候補の並び(不具合の調べ 2026-12-09 の A8)。`$<方式>$` から、ハッシュに使う文字と `$` の続きの終わりまでを 1 回で取り、
# 残りの条件(続きに `$` が 1 つ以上あり、最後の `$` の後ろが 8 文字以上)は下で確かめる。CRYPT_HASH と同じ物に当たるが、
# `$1$$1$…` のような長い 1 行で 2 乗にならない(続きの途中から始まる候補は、同じ終わりを持つので確かめずに飛ばす)
_CRYPT_RUN = re.compile(
    r"(?<![A-Za-z0-9_])\$(?P<scheme>" + "|".join(CRYPT_HASH_SCHEMES) + r")\$[A-Za-z0-9./+=,$-]*"
)
# LDAP の形のハッシュ(`{SSHA}…`。不具合の調べ 2026-12-09 の B2)。方式の名前の後ろに base64 などの続きが 8 文字以上
_LDAP_HASH = re.compile(
    r"(?<![A-Za-z0-9_])\{(?P<scheme>(?i:SSHA|SHA|SMD5|MD5|CRYPT|SSHA256|SSHA384|SSHA512|SHA256|SHA384|SHA512"
    r"|PBKDF2(?:-SHA(?:1|256|512))?|ARGON2|BCRYPT|NS-MTA-MD5|CLEARTEXT|PLAIN))\}[A-Za-z0-9./+=$_-]{8,}"
)


def _crypt_hashes(line: str) -> list[tuple[int, int, str]]:
    """行の中のパスワードのハッシュの、(始まり, 終わり, 記録の語 `$<方式>$…`)の並び。`$<方式>$` から続きの終わりまでを1つにする。

    LDAP の形(`{SSHA}…`)も 1 つの記号にする(記録の語は `{<方式>}…`)。
    """
    found: list[tuple[int, int, str]] = []
    if "$" in line:
        pos = 0
        while (m := _CRYPT_RUN.search(line, pos)) is not None:
            rest = line[m.end("scheme") + 1 : m.end()]
            if "$" in rest and len(rest.rsplit("$", 1)[1]) >= 8:
                found.append((m.start(), m.end(), f"${m.group('scheme')}$…"))
            pos = max(m.end(), m.start() + 1)
    if "{" in line:
        found.extend((m.start(), m.end(), f"{{{m.group('scheme')}}}…") for m in _LDAP_HASH.finditer(line))
    return found


def _shown_name(name: str) -> str:
    """記録に残す名前。長い名前は `<長い語>` にする(HTML の文面などで形が読めなくなるため)。"""
    return _LONG_WORD if len(name) > _SHAPE_WORD_CHARS else name


def _is_secret_header(name: str) -> bool:
    lowered = name.lower()
    return lowered in _HEADER_NAMES or ("-" in name and lowered.rsplit("-", 1)[-1] in _KV_SECRET_PARTS)


def _closing_quote(line: str, start: int, quote: str) -> int | None:
    """start(引用符の次の位置)から、同じ引用符が閉じる位置。閉じない・中に `\\` がある(はっきりしない形)なら None。"""
    close = line.find(quote, start)
    if close < 0 or "\\" in line[start:close]:
        return None
    return close


def _header_value_span(line: str, start: int, end: int) -> tuple[int, int] | None:
    """ヘッダーの値の範囲 [start, end) から、伏せる範囲を決める。伏せる部分が空か記号だけなら None。

    末尾の空白は含めない。値の最初の語が認証の方式の語で後ろに語が続くなら、方式の語と空白を残して後ろを全部。ほかは値の全部。
    """
    # 引用符の中の値は、空白やタブから始まることがある。先頭と末尾の空白を除いた範囲で見る
    value = line[start:end]
    start += len(value) - len(value.lstrip())
    end = start + len(line[start:end].rstrip())
    if end <= start:
        return None
    value = line[start:end]
    first = value.split(None, 1)[0]
    scheme = _SCHEME_AND_SPACE.match(value)
    if first.lower() in _AUTH_SCHEMES and scheme is not None:
        start += scheme.end()
    if _SYMBOL_ONLY.fullmatch(line[start:end]):
        return None
    return start, end


def _secret_headers(line: str) -> tuple[list[tuple[int, int, str]], str | None]:
    """行の中の秘密のヘッダーの、(値の伏せる始まり, 終わり, 記録の語 `名前: …`)の並びと、値の終わりがはっきりしない形の記録の語。

    名前: SECRET_HEADER_NAMES、または `-` を含み最後の部分が `_KV_SECRET_PARTS` の語(大文字・小文字を問わない)。
    値の範囲: 名前の直前が引用符 q で、名前の後ろに q が無い形は次の q の前まで(無いか、中に `\\` があれば、はっきりしない形)。
    名前が引用符 q で囲まれた形は、`:` の後ろの空白の次が引用符 r なら次の r の前まで(閉じないか中に `\\` があれば、はっきりしない形)、
    引用符でなければ次の `,`・`}`・空白の前まで(最初の語が認証の方式の語で後ろに語が続けば、方式の語を残して次の語だけ。ADR-0220 決定6)。
    ほか(引用符の無い形)は行の終わりまで。
    もう1回、`_HEADER_QUOTED` で、名前を同じ種類のエスケープした引用符(`\\"`・`\\'`)か引用符で囲み、閉じの後ろが `:`(名前の前が
    エスケープした引用符のときだけ)か `,`(タプルの形)の形を見る(ADR-0220 決定4・5)。値の取り方は上と同じで、引用符の値は同じ引用符の前まで。
    """
    found: list[tuple[int, int, str]] = []
    for m in _HEADER.finditer(line):
        name = m.group("name")
        if not _is_secret_header(name):
            continue
        close = m.group("close")
        name_start = m.start("name")
        opened = line[name_start - 1] if name_start > 0 and line[name_start - 1] in "\"'" else ""
        label = f"{_shown_name(name)}: …"
        value_start = m.end()
        if opened and not close:  # 名前が引用符の中で始まる形(`"Authorization: Bearer …"`)
            end = _closing_quote(line, value_start, opened)
            if end is None:
                return found, label
        elif opened and close == opened:  # 名前が引用符で囲まれた形(`'Authorization': 'Bearer …'`)
            if value_start >= len(line):
                continue
            if line[value_start] in "\"'":
                value_start += 1
                end = _closing_quote(line, value_start, line[value_start - 1])
                if end is None:
                    return found, label
            else:
                span = _unquoted_header_span(line, value_start)
                if span is not None:
                    found.append((span[0], span[1], label))
                continue
        elif not opened and not close and name_start >= 2 and line[name_start - 2] == "\\":
            # `\r\n` の表記の後ろの形は、次の `\r`・`\n` の表記か `"` の前まで(B1)
            eol = _ESCAPED_EOL.search(line, value_start)
            end = len(line) if eol is None else eol.start()
        elif not opened and not close:  # 引用符の無い形は行の終わりまで
            end = len(line)
        else:
            continue
        span = _header_value_span(line, value_start, end)
        if span is not None:
            found.append((span[0], span[1], label))
    for m in _HEADER_QUOTED.finditer(line):  # エスケープした引用符・タプルの形(ADR-0220 決定4・5)
        name = m.group("name")
        if not _is_secret_header(name) or m.group("open") != m.group("close"):
            continue
        label = f"{_shown_name(name)}: …"
        value_start = m.end()
        if value_start >= len(line):
            continue
        quote = _QUOTE_AT.match(line, value_start)
        if quote is None:
            if m.group("comma") is not None or not m.group("open").startswith("\\"):
                continue  # 引用符の無い値は、名前もエスケープした `:` の形だけ(引用符で囲んだ名前の `:` は上で見た)
            span = _unquoted_header_span(line, value_start)
            if span is not None:
                found.append((span[0], span[1], label))
            continue
        if m.group("colon") is not None and not m.group("open").startswith("\\"):
            continue  # 引用符で囲んだ名前の `:` の形は上で見た
        token = quote.group()
        content = quote.end()
        close_at = line.find(token, content)
        if close_at < 0 or "\\" in line[content:close_at]:
            return found, label
        span = _header_value_span(line, content, close_at)
        if span is not None:
            found.append((span[0], span[1], label))
    return found, None


def _unquoted_header_span(line: str, start: int) -> tuple[int, int] | None:
    """引用符の無いヘッダーの値(start から)の、伏せる範囲。無ければ None(ADR-0220 決定6)。

    値は `,`・`}`・空白の前まで。その最初の語が認証の方式の語で、後ろに空白と語が続くなら、方式の語を残して次の語
    (`,`・`}`・`]`・`)`・空白の前まで)だけを伏せる。次の語が記号だけなら何もしない。ほかは最初の語の全部。
    """
    end = start
    while end < len(line) and line[end] not in ",}" and not line[end].isspace():
        end += 1
    if line[start:end].lower() in _AUTH_SCHEMES:
        word = _NEXT_WORD.match(line, end)
        if word is not None:
            return None if _SYMBOL_ONLY.fullmatch(word.group(1)) else (word.start(1), word.end(1))
    if end <= start or _SYMBOL_ONLY.fullmatch(line[start:end]):
        return None
    return start, end


def _option_value(line: str, start: int) -> tuple[int, int] | Literal["vague"] | None:
    """引数の値の範囲 [始まり, 終わり)。値が無い・空なら None、はっきりしない形なら "vague"(`_secret_pairs` の値と同じ決まり)。

    正しく閉じた引用符は中を伏せる。引用符の無い値は空白までの1語で、途中に引用符か `\\` があればはっきりしない形。
    """
    if start >= len(line) or line[start].isspace():
        return None
    quote = line[start]
    if quote in "\"'":
        close = line.find(quote, start + 1)
        after = close + 1
        if close < 0 or "\\" in line[start + 1 : close] or (after < len(line) and not line[after].isspace()):
            return "vague"
        return (start + 1, close) if close > start + 1 else None
    end = start
    while end < len(line) and not line[end].isspace():
        end += 1
    if any(ch in line[start:end] for ch in "\"'\\"):
        return "vague"
    return start, end


def _secret_options(line: str) -> tuple[list[tuple[int, int, str]], str | None]:
    """行の中のコマンドの秘密の引数の、(値の伏せる始まり, 終わり, 記録の語 `引数 …`)の並びと、はっきりしない形の記録の語。

    長い名前の引数: 空白で区切った語が `--<名前>=<値>`、または語 `--<名前>` の次の語が `<値>`。名前を `-`・`_` で区切った最後の部分が
    `_KV_SECRET_PARTS` の語なら値を伏せる。次の語が `-` で始まるか無ければ何もしない。
    COMMAND_SECRET_OPTIONS の引数: そのコマンドの語(前にパスが付いてもよい。語の中の最後の区切りの記号(`|`・`;`・`&`・`(`・`` ` ``・`"`・`'`・`=`)までは外して見る。
    ADR-0220 決定2・ADR-0221 決定1)が同じ行の前のほうにあるときだけ当てる。値の後ろに閉じの引用符がくっつく形は、はっきりしない形(行ごと送らない)。
    """
    found: list[tuple[int, int, str]] = []
    words = list(_WORD.finditer(line))
    first_seen: dict[str, int] = {}  # コマンドの語(パスを除く) → 最初に出る語の位置
    for position, word in enumerate(words):
        # 語の中の最後の区切りの記号(`|`・`;`・`&`・`(`・`` ` ``・`"`・`'`・`=`)までを外してから、`/` の前のパスを除いて比べる(ADR-0221 決定1)
        first_seen.setdefault(_COMMAND_LEAD.sub("", word.group()).rsplit("/", 1)[-1], position)

    def take(label: str, value_start: int, mode: str) -> str | None:
        """値を調べて found に足す。はっきりしない形なら記録の語を返す。"""
        value = _option_value(line, value_start)
        if value == "vague":
            return label
        if value is None:
            return None
        start, end = value
        if mode == "after-colon":
            colon = line.find(":", start, end)
            if colon < 0:
                return None
            start = colon + 1
        elif mode == "if-equals" and "=" not in line[start:end]:
            return None
        if start < end and not _SYMBOL_ONLY.fullmatch(line[start:end]):
            found.append((start, end, label))
        return None

    for index, word in enumerate(words):
        text = word.group()
        following = words[index + 1] if index + 1 < len(words) else None
        long = _LONG_OPTION.match(text)
        if long is not None and _OPTION_SPLIT.split(long.group("name"))[-1].lower() in _KV_SECRET_PARTS:
            label = f"{_shown_name('--' + long.group('name'))} …"
            if long.end() > len(long.group("name")) + 2:  # `--<名前>=<値>`
                vague = take(label, word.start() + long.end(), "all")
            elif following is not None and not line[following.start()] == "-":
                vague = take(label, following.start(), "all")
            else:
                vague = None
            if vague is not None:
                return found, vague
        for command, option, mode, attached in COMMAND_SECRET_OPTIONS:
            if first_seen.get(command, index) >= index:  # そのコマンドの語が、この語より前に無い
                continue
            label = f"{option} …"
            if text == option:
                vague = take(label, following.start(), mode) if following is not None else None
            elif option.startswith("--") and text.startswith(option + "="):
                vague = take(label, word.start() + len(option) + 1, mode)
            elif attached and text.startswith(option) and not text.startswith("--") and len(text) > len(option):
                vague = take(label, word.start() + len(option), mode)
            else:
                continue
            if vague is not None:
                return found, vague
    return found, None


# 不具合の調べ(2026-12-09)の B1・B2 で足した、行の途中の秘密の形。この一覧や値の決まりを変えたら mask_patterns.LOG_LINE_RULES を上げる。
# `<名前>: <値>`・`"<名前>": <値>`・`<名前> = <値>`(名前は `_is_secret_name` か秘密のヘッダーの名前)。名前の前は行の頭・空白・`"`・`'`・
# `{`・`(`・`,`・`[`。引用符の無い名前の `:` は、後ろに空白があるときだけ(`sip:…`・時刻・IPv6 に当てない)
_KV_COLON = re.compile(
    r"""(?<![^\s"'{(,\[])(?P<q>["']?)(?P<name>[A-Za-z_][\w.-]*)(?P=q)"""
    r"""(?:(?P<colon>[^\S\n]*:)|(?P<eq>[^\S\n]+=))(?P<space>[^\S\n]*)"""
)
# F5 の iRule の `HTTP::header insert|replace [lws] <名前> <値>`(B1)
_IRULE_HEADER = re.compile(
    r"""HTTP::header[^\S\n]+(?:insert|replace)[^\S\n]+(?:lws[^\S\n]+)?(?P<q>["']?)(?P<name>[A-Za-z][A-Za-z0-9-]*)(?P=q)[^\S\n]+"""
)


def _name_part_count(name: str) -> int:
    """名前を `_`・`-`・`.` と大文字・小文字の境目で分けた部分の数(`api_key` → 2、`apiKey` → 2、`Token` → 1)。"""
    return sum(len(_CAMEL.findall(chunk)) or 1 for chunk in _KV_SPLIT.split(name) if chunk)

# `Bearer <値>`(行のどこでも。B2)。値は 8 文字以上(`Bearer x` のような文の語は伏せない。REQ-315 の何もしない形)
_BEARER = re.compile(r"""(?<![A-Za-z0-9_-])[Bb]earer[^\S\n]+(?P<value>[^\s,;"'}\])\\]{8,})""")
# 決まった形のトークン(B2)。AWS のアクセスキー ID(AKIA・ASIA + 16 文字)、GitHub のトークン(ghp_ など + 36 文字以上、github_pat_)
_TOKEN_SHAPES = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})(?![A-Za-z0-9])"
)


# `token <値>`(不具合の調べ 2026-12-09 の第 2 回。ADR-0137 の追記)。`token` だけの語は一覧に入れず(`token.txt`・認証の方式の `Token`・
# 列の名前に多い)、空白の後ろの値が 16 文字以上の英数字(と `+`・`/`・`=`・`_`・`.`・`-`)の並びで、数字と英字の両方を含むときだけ値を伏せる
_TOKEN_VALUE = re.compile(r"(?<![\w.-])token[^\S\n]+(?P<value>[A-Za-z0-9+/=_.-]{16,})(?![^\s,;])", re.IGNORECASE)
# 1 語の名前の `<名前>: <値>`(`token:`・`pw:`・`pass:`)で伏せる値の形(不具合の調べ 2026-12-09 の第 2 回。ADR-0219 の追記)。
# 空白を含まず 8 文字以上で、数字・アドレス・時刻の並び(数字と `.`・`:`・`,`・`/`・`-` だけ)、英小文字とハイフンだけの語、頭だけ大文字の
# 語(`Enabled`・`Disabled`)、`<…>` でないもの。`Tests pass: 5`・`Token: abc`・`PW: neighbor …` は伏せない
_ONE_WORD_PLAIN = re.compile(r"[\d.:,/-]+|[a-z]+(?:-[a-z]+)*|[A-Z][a-z]+(?:-[a-z]+)*")
_ONE_WORD_MIN = 8


def _one_word_value(value: str) -> bool:
    """1 語の名前の `:` の値が、伏せる形か。"""
    return (
        len(value) >= _ONE_WORD_MIN
        and not any(ch.isspace() for ch in value)
        and not value.startswith("<")
        and _ONE_WORD_PLAIN.fullmatch(value) is None
    )


def _quoted_or_word_span(line: str, start: int) -> tuple[int, int] | Literal["vague"] | None:
    """start からの値の伏せる範囲。引用符の値は中(認証の方式の語は残す)、引用符の無い値は `_unquoted_header_span` の決まり。

    引用符が閉じない・中に `\\` があれば "vague"。値が無いか記号だけなら None。
    """
    if start >= len(line):
        return None
    if line[start] in "\"'":
        close = _closing_quote(line, start + 1, line[start])
        if close is None:
            return "vague"
        return _header_value_span(line, start + 1, close)
    return _unquoted_header_span(line, start)


def _extra_secrets(line: str) -> tuple[list[tuple[int, int, str]], str | None]:
    """B1・B2 で足した行の途中の秘密の、(伏せる始まり, 終わり, 記録の語)の並びと、はっきりしない形の記録の語。"""
    found: list[tuple[int, int, str]] = []
    if ":" in line or "=" in line:
        for m in _KV_COLON.finditer(line):
            name = m.group("name")
            colon = m.group("colon") is not None
            if colon and _is_secret_header(name):
                continue  # ヘッダーの `:` の形は _secret_headers が受け持つ
            one_word = colon and _name_part_count(name) < 2
            if one_word and name.lower() not in _KV_SECRET_PARTS:
                # `-`・`_`・`.`・大文字の境目の無い 1 語の名前は、show の出力やログの文に多いので、ふつうは当てない(ADR-0219 決定2)。
                # 名前が `_KV_SECRET_PARTS` の語(`token:`・`pw:`・`pass:`)のときだけ、値の形を見て当てる(下の `_one_word_value`)
                continue
            if not (_is_secret_name(name, suffixes=not colon) or name.lower() in _HEADER_NAMES):
                continue
            if colon and not m.group("q") and not m.group("space") and m.end() < len(line):
                continue  # 引用符の無い名前の `:` の後ろに空白が無い形(`sip:…` など)は当てない
            label = f"{_shown_name(name)}: …"
            name_start = m.start("name")
            opened = line[name_start - 1] if not m.group("q") and name_start > 0 and line[name_start - 1] in "\"'" else ""
            if opened:  # 名前が引用符の中で始まる形(`"token: <値>"`)は、同じ引用符の前まで
                close = _closing_quote(line, m.end(), opened)
                span = "vague" if close is None else _header_value_span(line, m.end(), close)
            else:
                span = _quoted_or_word_span(line, m.end())
            if one_word:
                # 1 語の名前は、値がはっきりした秘密らしい形のときだけ伏せる。はっきりしない形でも行ごと送らないにはしない(今までどおり)
                if span != "vague" and span is not None and _one_word_value(line[span[0] : span[1]]):
                    found.append((span[0], span[1], label))
                continue
            if span == "vague":
                return found, label
            if span is not None:
                found.append((span[0], span[1], label))
    if "token" in line.lower():
        for m in _TOKEN_VALUE.finditer(line):
            value = m.group("value")
            if any(ch.isdigit() for ch in value) and any(ch.isalpha() for ch in value):
                found.append((m.start("value"), m.end("value"), "token …"))
    if "HTTP::header" in line:
        for m in _IRULE_HEADER.finditer(line):
            name = m.group("name")
            if not (_is_secret_header(name) or _is_secret_name(name)):
                continue
            label = f"{_shown_name(name)}: …"
            span = _quoted_or_word_span(line, m.end())
            if span == "vague":
                return found, label
            if span is not None:
                found.append((span[0], span[1], label))
    for m in _BEARER.finditer(line):
        if not _SYMBOL_ONLY.fullmatch(m.group("value")):
            found.append((m.start("value"), m.end("value"), "Bearer …"))
    found.extend((m.start(), m.end(), "<token>") for m in _TOKEN_SHAPES.finditer(line))
    return found, None


def _midline_secrets(text: str, *, masked: bool) -> tuple[list[tuple[int, int, str]], str | None]:
    """行の途中の秘密(`<名前>=<値>`・ヘッダー・引数・パスワードのハッシュ)の、(伏せる始まり, 終わり, 記録の語)の並びと、はっきりしない形の記録の語。

    並びは始まりの順で、重なる範囲は1つにまとめる(記録の語は先のもの)。記録の語は `名前=…`・`名前: …`・`引数 …`・`$<方式>$…`。
    3つのどれかにはっきりしない形があれば、並びは空で記録の語を返す(呼び出し側は行ごと送らない。ハッシュにははっきりしない形が無い)。
    masked が真(伏せた後の文)のときは、値が記号だけの `<名前>=<値>` を除く(今伏せた値を伏せ直さない)。
    そのまま送る行(masked が偽)の `<名前>=<値>` は、REQ-306 の決まりのまま。
    """
    pairs, vague_pair = _secret_pairs(text)
    headers, vague_header = _secret_headers(text)
    options, vague_option = _secret_options(text)
    extras, vague_extra = _extra_secrets(text)  # 不具合の調べ(2026-12-09)の B1・B2
    if vague_pair is not None:
        return [], f"{_shown_name(vague_pair)}=…"
    if vague_header is not None:
        return [], vague_header
    if vague_option is not None:
        return [], vague_option
    if vague_extra is not None:
        return [], vague_extra
    if masked:  # 伏せた後の文では、値が記号だけのものは伏せ直さない
        extras = [span for span in extras if not _SYMBOL_ONLY.fullmatch(text[span[0] : span[1]])]
    spans = [
        (start, end, f"{_shown_name(name)}=…")
        for start, end, name in pairs
        if not (masked and _SYMBOL_ONLY.fullmatch(text[start:end]))
    ]
    spans = sorted([*spans, *headers, *options, *extras, *_crypt_hashes(text)], key=lambda span: (span[0], span[1]))
    merged: list[tuple[int, int, str]] = []
    for start, end, label in spans:
        if merged and start < merged[-1][1]:
            previous = merged[-1]
            merged[-1] = (previous[0], max(previous[1], end), previous[2])
        else:
            merged.append((start, end, label))
    return merged, None


def _original_value(line: str, start: int, end: int) -> str:
    """語を1つの空白で区切った形(body)の位置 [start, end) に当たる、元の行の文字列(空白の重なり・タブを残したもの)。

    body は `" ".join(line.split())` なので、語ごとに位置を対応させる。語の途中は同じ幅で、語の間の空白は元の空白の始まりに寄せる。
    """
    words = [(m.start(), m.end()) for m in _WORD.finditer(line)]
    shift = 0  # body の中の、いまの語の始まり
    starts: list[tuple[int, int, int]] = []  # (bodyの始まり, bodyの終わり, 元の始まり)
    for original_start, original_end in words:
        length = original_end - original_start
        starts.append((shift, shift + length, original_start))
        shift += length + 1

    def locate(position: int, *, is_end: bool) -> int:
        for body_start, body_end, original_start in starts:
            if body_start <= position < body_end or (is_end and position == body_end):
                return original_start + (position - body_start)
        for body_start, body_end, original_start in starts:  # 語の間(空白の位置)。その前の語の終わりへ
            if position == body_end:
                return original_start + (body_end - body_start)
        return len(line)

    return line[locate(start, is_end=False) : locate(end, is_end=True)]


class Masker:
    """1回の解析の判定器。記号表を持つ(構造化差分と行単位の差分で共有する)。"""

    def __init__(
        self,
        *,
        secret_words: Sequence[str] = SECRET_WORDS,
        patterns: Sequence[MaskPattern] = MASK_PATTERNS,
    ) -> None:
        self.secret_words = tuple(secret_words)
        self._words = frozenset(self.secret_words)
        self._patterns = tuple(patterns)
        self.symbols = SymbolTable()

    def gated(self, text: str) -> bool:
        """見えない文字・秘密語(XML の専用名を含む)・3接頭辞の値に当たるか。真なら表を引くか送らない側へ進む。

        show の差分の道(payload._show_body)は judge を通らずこれだけを見るため、見えない文字もここで見る(ADR-0143 決定5)。
        """
        return (
            len(text) > _LONG_LINE_CHARS  # とても長い値は判定にかけず秘密の側に倒す(不具合の調べ 2026-12-09 の A8)
            or has_unseen_char(text) or first_secret_word(text, self._words, skip_paths=True) is not None
            or first_secret_value(text) is not None
        )

    def is_secret_column(self, name: object) -> bool:
        """show の表の列の名前が秘密か。`_`・`-`・空白で区切った部分のどれかが秘密語に(大文字・小文字を問わず)当たる(REQ-277)。"""
        return _secret_column(str(name), self._words)

    def judge(self, line: str, ancestors: Sequence[str] = ()) -> LineJudgement:
        """1行を判定する。ancestors は祖先の行(外側から順、字下げを除く)。

        見えない文字のある行は、何よりも先に送らない(ADR-0142)。
        改行を含む値(バナーの本文など。REQ-161)は、表を当てずに改行で分けた行ごとに形の一覧とゲートだけを通す。
        どれかの行が形の一覧に当たるか秘密語を含めば値ごと送らない(1つの空白にまとめると、先頭の行に当たる pass の書式
        (`description …` など)が後ろの行の秘密を通してしまうため)。
        """
        return self._judge(line, ancestors, self.symbols)

    def is_pass(self, line: str) -> bool:
        """表の pass に当たる行か(祖先なしで判定する)。記号表の番号を使わないよう、使い捨ての記号表で判定する。"""
        return self._judge(line, (), SymbolTable()).decision == "pass"

    def judge_alone(self, line: str, ancestors: Sequence[str] = ()) -> LineJudgement:
        """1行を使い捨ての記号表で判定する。番号が行の間で続かず、この判定器の記号表も変えない(`is_pass` と同じ形)。"""
        return self._judge(line, ancestors, SymbolTable())

    def _judge(self, line: str, ancestors: Sequence[str], symbols: SymbolTable) -> LineJudgement:
        """今の判定(_judge_base)の後に、行の途中の秘密の段(ADR-0215・ADR-0219)を当てる。unsent・pass は変えない。

        「そのまま送る」の行はログの行の段(頭を外した判定 → 行の途中の `<名前>=<値>`・ヘッダー・引数)、「伏せる」の行は伏せた後の文に
        行の途中の秘密の決まりを当てる。最後の結果が「伏せる」でなければ、途中で記号表に足した値を戻す(送らない行の値を残さない)。
        """
        mark = len(symbols)
        base = self._judge_base(line, ancestors, symbols)
        if base.decision == "mask" and base.text is not None:
            result = self._midline(base.text, ancestors, symbols, True, base.pattern_id) or base
        elif base.decision == "plain":
            if "\n" in line:
                return self._log_stage_value(line, ancestors, base)
            result = self._log_stage_line(line, ancestors, symbols) or base
        else:
            return base
        if result.decision != "mask":
            symbols._truncate(mark)
        return result

    def _midline(
        self, text: str, ancestors: Sequence[str], symbols: SymbolTable, masked: bool, pattern_id: str | None
    ) -> LineJudgement | None:
        """行の途中の秘密(`<名前>=<値>`・ヘッダー・引数・パスワードのハッシュ)を伏せるか送らないにする。当たらなければ None。

        はっきりしない形が1つでもあれば行ごと送らない。記録は場所と記録の語(名前だけで、値は残さない)。
        記号の番号は、送らないと決まらないと分かってから付ける。
        """
        spans, vague = _midline_secrets(text, masked=masked)
        if vague is not None:
            return LineJudgement("unsent", None, None, f"[{scope_label(ancestors)}] {vague}")
        if not spans:
            return None
        out, last = [], 0
        for start, end, _ in spans:
            out.append(text[last:start])
            out.append(symbols.symbol(text[start:end]))
            last = end
        out.append(text[last:])
        return LineJudgement("mask", "".join(out), pattern_id)

    def _log_stage_line(self, line: str, ancestors: Sequence[str], symbols: SymbolTable) -> LineJudgement | None:
        """1行のログの行の段。伏せるか送らないになれば、その判定。変わらなければ None(呼び出し側が元の判定を返す)。"""
        start = len(line) - len(line.lstrip())
        head_end = _log_head_end(line, start)
        if head_end > start:
            inner = self._judge_base(line[head_end:], ancestors, symbols)
            if inner.decision == "mask" and inner.text is not None:
                text = line[:head_end] + inner.text
                return self._midline(text, ancestors, symbols, True, inner.pattern_id) or LineJudgement(
                    "mask", text, inner.pattern_id
                )
            if inner.decision == "unsent":
                return inner
        return self._midline(line, ancestors, symbols, False, None)

    def _log_stage_value(self, value: str, ancestors: Sequence[str], base: LineJudgement) -> LineJudgement:
        """改行を含む値のログの行の段。行ごとに使い捨ての記号表で当て、どれかが伏せるか送らないになれば値ごと送らない(記録に値を残さない)。"""
        label = scope_label(ancestors)
        for part in value.splitlines():
            found = self._log_stage_line(part, ancestors, SymbolTable())
            if found is None:
                continue
            if found.decision == "unsent":
                return LineJudgement("unsent", None, found.pattern_id, found.shape)
            if found.pattern_id is not None:  # 表の行(頭を外した後の伏せる)。記録は表の ID だけ
                return LineJudgement("unsent", None, None, f"[{label}] {found.pattern_id} …")
            words = [word for _, _, word in _midline_secrets(part, masked=False)[0]]  # 行の途中の秘密の伏せる。記録は名前だけ
            return LineJudgement("unsent", None, None, f"[{label}] {words[0] if words else '…'}")
        return base

    def _judge_base(self, line: str, ancestors: Sequence[str], symbols: SymbolTable) -> LineJudgement:
        if has_unseen_char(line):
            return LineJudgement("unsent", None, None, f"[{scope_label(ancestors)}] {UNSEEN_SHAPE}")
        if len(line) > _LONG_LINE_CHARS and any(len(part) > _LONG_LINE_CHARS for part in line.splitlines()):
            # とても長い行は式にかけずに送らない(不具合の調べ 2026-12-09 の A8)。形に行の中身を残さない
            return LineJudgement("unsent", None, None, f"[{scope_label(ancestors)}] {LONG_LINE_SHAPE}")
        if "\n" in line:
            for part in line.splitlines():
                form_id = unsent_form(part, ancestors)
                if form_id is not None:
                    return LineJudgement("unsent", None, form_id, f"[{scope_label(ancestors)}] {form_id} …")
            # 行の頭の形(ADR-0198)に当たる部分があれば、値ごと送らない。記録は頭の形の ID だけにする(秘密語より前に値があり得るため)
            for part in line.splitlines():
                head_id = gate_head(part, ancestors)
                if head_id is not None:
                    return LineJudgement("unsent", None, None, f"[{scope_label(ancestors)}] {head_id} …")
            gated = next((part for part in line.splitlines() if self.gated(part)), None)
            if gated is not None:
                body = " ".join(gated.split())
                return LineJudgement("unsent", None, None, f"[{scope_label(ancestors)}] {unsent_shape(body, self._words)}")
            return LineJudgement("plain", line)
        form_id = unsent_form(line, ancestors)
        if form_id is not None:
            return LineJudgement("unsent", None, form_id, f"[{scope_label(ancestors)}] {form_id} …")
        head_id = gate_head(line, ancestors)
        if head_id is None and not self.gated(line):
            return LineJudgement("plain", line)
        # 表は語を1つの空白で区切った形に当てる(`password 5 <値>  role …` のような空白の重なりで外さない)。
        # 伏せた行はこの形で送る。pass の行は元のまま送る
        body = " ".join(line.split())
        indent = line[: len(line) - len(line.lstrip())]
        for pattern in self._patterns:
            # 式を先に当てる(式も場所の条件も副作用の無い真偽なので、順を入れ替えても当たる表の行は同じ)
            m = compiled(pattern.match).fullmatch(body)
            if m is None:
                continue
            if not scope_matches(pattern.scope, ancestors):
                continue
            if pattern.kind == "pass":
                return LineJudgement("pass", line, pattern.id)
            spans = sorted(m.span(name) for name in m.groupdict() if m.group(name) is not None)
            out, last = [], 0
            for start, end in spans:
                out.append(body[last:start])
                # 記号の番号は、空白を詰める前の元の行の値で決める(引用符の中の空白だけが違う値を同じ記号にしない。ADR-0018 決定3)
                out.append(symbols.symbol(_original_value(line, start, end)))
                last = end
            out.append(body[last:])
            return LineJudgement("mask", indent + "".join(out), pattern.id)
        if head_id is not None:  # 頭の形に当たった行は、秘密語があっても頭の形の ID だけを残す(語より前に値があり得るため)
            return LineJudgement("unsent", None, None, f"[{scope_label(ancestors)}] {head_id} …")
        rematched = self._pass_after_log_head(line)
        if rematched is not None:
            return LineJudgement("pass", line, rematched)
        shape = f"[{scope_label(ancestors)}] {unsent_shape(body, self._words)}"
        return LineJudgement("unsent", None, None, shape)

    def _pass_after_log_head(self, line: str) -> str | None:
        """ログの頭が付いた sshd の決まった形の行を、頭を外した残りで当て直す(ADR-0247 決定2)。当たった pass の行の ID。無ければ None。

        表のどの行にも行の頭の形にも当たらなかった行だけがここに来る。当て直すのは `_SSHD_PASS_IDS` の行だけ(ほかの表の行は当て直さず、
        今の判定を変えない)。外した頭の中に秘密語(ゲートと同じ数え方)か値の形がある行は当て直さない。
        """
        start = len(line) - len(line.lstrip())
        head_end = _log_head_end(line, start)
        if head_end <= start:
            return None
        head = line[start:head_end]
        if _secret_hit(head, self._words, True) is not None or first_secret_value(head) is not None:
            return None
        body = " ".join(line[head_end:].split())
        for pattern in self._patterns:
            if pattern.id in _SSHD_PASS_IDS and pattern.kind == "pass" and compiled(pattern.match).fullmatch(body):
                return pattern.id
        return None

    def mask_value(self, value: object) -> str:
        """構造化差分の伏せる項目(基準1)の値を記号にする。"""
        return self.symbols.symbol(str(value))


class PlainMasker(Masker):
    """秘密語を伏せない判定(AI の面の「秘密語を伏せて送る」を外したとき。ADR-0270 決定2・ADR-0287)。

    行を 1 つも止めない。行はそのまま送る(伏せない・秘密語で送らない側にしない)。見えない文字のある行も、そのままの文字で送る
    (gated は常に偽。ADR-0287 決定1。ADR-0142 の「見えない文字の行は送らない」はマスキングするときだけ)。
    秘密語の一覧は空にするので、割れた秘密の行のかたまりも作らない。PEM の塊も止めない(payload の _Sides が塊を持たない)。
    """

    def __init__(self) -> None:
        super().__init__(secret_words=(), patterns=())

    def gated(self, text: str) -> bool:
        return False

    def is_secret_column(self, name: object) -> bool:
        return False

    def judge(self, line: str, ancestors: Sequence[str] = ()) -> LineJudgement:
        return self.judge_alone(line, ancestors)

    def judge_alone(self, line: str, ancestors: Sequence[str] = ()) -> LineJudgement:
        return LineJudgement("plain", line)

    def mask_value(self, value: object) -> str:
        return str(value)


def make_masker(secret_words: Sequence[str], mask_secrets: bool = True) -> Masker:
    """AI に送る文の判定。mask_secrets が偽なら何も止めない判定(PlainMasker。ADR-0270 決定2・ADR-0287)。"""
    return Masker(secret_words=secret_words) if mask_secrets else PlainMasker()


def ancestors_by_indent(lines: Sequence[str], masker: Masker | None = None) -> list[tuple[str, ...]]:
    """各行の祖先の行(外側から順、字下げを除く)を字下げから決める。空行は直前の状態を引き継ぐ。

    PEM ブロックと割れた秘密の行のかたまりの2行目以降は字下げが無いことが多いため、祖先の計算に使わない
    (開始行の祖先を引き継ぐ)。かたまりは masker の秘密語で求める(None なら初期値の語)。
    """
    return ancestors_with_blocks(lines, block_index(lines, masker))


def ancestors_with_blocks(lines: Sequence[str], blocks: Mapping[int, int]) -> list[tuple[str, ...]]:
    """ancestors_by_indent の本体。blocks は同じ lines の block_index(lines, masker) の結果を渡す。

    block_index を別に求める呼び出し側(payload の _Sides など)が、同じブロックを 2 回求めないために分けた(結果は同じ)。
    blocks は読むだけで変えない。
    """
    stack: list[tuple[int, str]] = []
    out: list[tuple[str, ...]] = []
    for index, line in enumerate(lines):
        body = line.strip()
        if not body or blocks.get(index, index) != index:
            out.append(out[blocks[index]] if index in blocks else tuple(s for _, s in stack))
            continue
        indent = len(line) - len(line.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        out.append(tuple(s for _, s in stack))
        stack.append((indent, body))
    return out


def pem_blocks(lines: Sequence[str]) -> list[tuple[int, int]]:
    """PEM ブロックの範囲(開始と終了の行の位置。0始まり、両端を含む)。

    `-----BEGIN ` を含む行から `-----END ` を含む行まで。終端が無ければ最後の行まで。ラベル(鍵か証明書か)は問わない。

    不具合の調べ(2026-12-09)の「低」: 開始・終了は大文字・小文字を問わず、ハイフン 4〜5 本(`_PEM_BEGIN_RE`・`_PEM_END_RE`)。
    PuTTY の鍵の `Private-Lines: <行数>` の行は、その行から後ろの行数の行までをブロックにする。
    """
    blocks: list[tuple[int, int]] = []
    start: int | None = None
    skip_to = -1
    for index, line in enumerate(lines):
        if index <= skip_to:
            continue
        if start is None:
            begin = _PEM_BEGIN_RE.search(line)
            if begin is not None:
                start = index
                if _PEM_END_RE.search(line, begin.end()):  # 1行に収まったブロック
                    blocks.append((start, index))
                    start = None
                continue
            putty = _PUTTY_PRIVATE.match(line)
            if putty is not None:
                end = min(index + int(putty.group(1)), len(lines) - 1)
                blocks.append((index, end))
                skip_to = end
        elif _PEM_END_RE.search(line):
            blocks.append((start, index))
            start = None
    if start is not None:
        blocks.append((start, len(lines) - 1))
    return blocks


def _secret_column(name: str, words: frozenset[str]) -> bool:
    """列の名前が秘密か(`Masker.is_secret_column` の中身。語の集まりを受け取る形)。"""
    folded = _folded_words(words)
    pieces = [piece for piece in _COLUMN_SPLIT.split(name) if piece]
    if any(piece.lower() in folded for piece in pieces):
        return True
    # 不具合の調べ(2026-12-09)の B3。`pw`・`apiKey`・`KEYSTRING`・`access_token` のような名前も秘密の列にする。
    # 大文字・小文字の境目で分けた最後の部分が、強い語(`_COLUMN_STRONG`)のときだけ見る(`SnmpIndex`・`TOKEN_BUCKET` などを秘密の列に
    # しすぎないため)。区切りを除いた名前の全体が、`-` を除いた秘密語(`keystring` = `key-string`)か `_KV_SECRET_SUFFIXES` で終わる名前も秘密
    camel = [part.lower() for piece in pieces for part in _CAMEL.findall(piece)]
    if camel and camel[-1] in _COLUMN_STRONG:
        return True
    joined = "".join(pieces).lower()
    return bool(joined) and (joined in _dehyphened_words(words) or joined.endswith(_KV_SECRET_SUFFIXES))


# show の出力の、秘密の列のある表(2026-12-12 のコーパスの調べの J-2)。見出しの行に秘密語があると、今までは次の 1 行だけがかたまりに
# なり(判定 D)、見出しの下が罫線の行だと、表の本体(コミュニティ名など)が全部そのまま送られていた。見出しから表の終わりまでをかたまりにする。
# 見出しの行: 升(2 つ以上の空白で区切る。`|` が 2 つ以上ある行は `|` でも区切る)のどれもが列の名前らしく(英字で始まる 4 語までの短い句。
#   `:`・`=`・引用符・アドレスを持たない)、1 つ以上が秘密の列(`_secret_column`)で、CLI のプロンプトの行でない。秘密の列が弱い語
#   (`key`・`auth`・`cipher`。`_TABLE_WEAK_PARTS`)の列だけの見出しは表にしない(REQ-426)。そのうえで次のどちらか
#   - 次の行が罫線の行(升は 1 つでもよい)
#   - 升が 3 つ以上あり、次の行にも升が 2 つ以上あって、升の始まる桁が見出しと 2 か所以上そろう(罫線の無い表。ヘルプの文
#     `<語>  <説明>` や、語の間に空白が 2 つある設定の行を表にしないため)
# 表の終わり: 空の行・CLI のプロンプトの行(プロンプトだけか、後ろがコマンドの語)・次の見出し(次の行が罫線の行で、その下に本体がある)・新しい記録の始まり
#   (`_starts_new_record`)の手前。字下げした表は、見出しより浅い行の手前でも終わる。行の数に上限は無い(表が続く間は全部の行を隠す)
_TABLE_CELL_SPLIT = re.compile(r"\s{2,}|\s*\|\s*")
_TABLE_GAP = re.compile(r"\s{2,}")
_TABLE_TITLE = re.compile(r"[A-Za-z][A-Za-z0-9_.#%()\[\]-]*(?: ?/ ?[A-Za-z0-9_.#%()\[\]-]+| [A-Za-z0-9_.#%()\[\]-]+){0,3}")
_TABLE_RULE_CHARS = frozenset("-=+| ")
# プロンプトの後ろに来るコマンドの語(表の行の 1 つ目の升が `#`・`>` で終わる値のとき、表を終わりにしないため、後ろの語を見る)
_TABLE_COMMAND_WORDS = frozenset({
    "show", "sh", "sho", "display", "dis", "disp", "get", "diagnose", "diag", "execute", "exec", "run", "do", "exit", "end", "quit",
    "logout", "configure", "conf", "config", "terminal", "term", "ping", "traceroute", "enable", "disable", "write", "copy", "dir",
    "clear", "debug", "undebug", "no", "more", "tmsh", "list", "cat", "ls", "clish", "fw", "cphaprob", "return", "save", "reload",
    "system-view", "undo", "set", "request", "file", "start", "telnet", "ssh",
})  # fmt: skip


# 升の中の、ポートの名前の形の語(`TenGigE0/0/0/4.479`・`ge-0/0/1`)。これがある行は表の本体の行で、見出しでない
_TABLE_PORT_NAME = re.compile(r"[A-Za-z-]+\d+(?:/\d+)+")
# 大文字の `PW` だけの語は、表の見出しでは pseudowire(IOS-XR・Junos・Huawei の L2VPN の表)。この語だけで秘密の列にしない
# (`Password`・`pw`・`Pw` は今までどおり秘密の列。`Masker.is_secret_column` は変えない)
_TABLE_PSEUDOWIRE = re.compile(r"(?<![A-Za-z0-9])PW(?![A-Za-z0-9])")


def _table_secret_cell(cell: str, words: frozenset[str]) -> bool:
    """表の見出しの升が秘密の列か。`_secret_column` と同じ。ただし大文字の `PW` だけの語は数えない。"""
    rest = _TABLE_PSEUDOWIRE.sub(" ", cell).strip()
    return bool(rest) and _secret_column(rest, words) if rest != cell else _secret_column(cell, words)


# 弱い語(ADR-0282 の追記・REQ-426)。表の見出しの升が、この語を除くと秘密でなくなるとき、その升は「弱い語の列」とする
# (LACP の `Oper-Key`・認証の方式の `Auth Type`・暗号の方式の `Cipher-Suite` など、値が秘密でない列)。表の見出しの判定
# (`_secret_table_end`)だけで使う。`_secret_column`・`Masker.is_secret_column`・秘密語の一覧は変えない
_TABLE_WEAK_PARTS = frozenset({"key", "auth", "cipher"})
# 升の全体が秘密語なら強い列とする判定(`Key-String`・`KEY HASH`・`Pre-shared Key`)で、数えない秘密語(ADR-0282 の追記・REQ-426)。
# `authtype` は認証の方式の名前の列(`Auth Type`)で、値の列ではない。秘密語の一覧そのものは変えない
_TABLE_WEAK_WHOLE_EXEMPT = frozenset({"authtype"})


def _weak_secret_cell(cell: str, words: frozenset[str]) -> bool:
    """秘密の列の升が、弱い語の列か(ADR-0282 の追記・REQ-426)。強い列なら False。

    升を `_COLUMN_SPLIT` で分け、弱い語(`_TABLE_WEAK_PARTS`)の部分を除く。
    - 残りが無い(弱い語だけの升。`Key`・`Auth Key`)→ 弱い語の列
    - 残りで `_table_secret_cell` が真(`Key Community`・`Auth-Token`・大文字・小文字の境目・`_KV_SECRET_SUFFIXES`)→ 強い列
    - 区切りを除いた升の全体が秘密語(`key-string`・`key-hash`・`pre-shared-key`。`_TABLE_WEAK_WHOLE_EXEMPT` を除く)→ 強い列
    - どれでもなければ弱い語の列
    """
    pieces = [piece for piece in _COLUMN_SPLIT.split(cell) if piece]
    rest = [piece for piece in pieces if piece.lower() not in _TABLE_WEAK_PARTS]
    if not rest:
        return True
    if _table_secret_cell(" ".join(rest), words):
        return False
    whole = "".join(pieces).lower()
    return not (whole in _dehyphened_words(words) and whole not in _TABLE_WEAK_WHOLE_EXEMPT)


def _is_table_rule(row: str) -> bool:
    """表の罫線の行か(`-`・`=`・`+`・`|` と空白だけで、`-` か `=` が 3 つ以上)。"""
    body = row.strip()
    return len(body) >= 3 and _TABLE_RULE_CHARS.issuperset(body) and body.count("-") + body.count("=") >= 3


def _table_cells(row: str) -> list[str]:
    return [cell for _, cell in _table_columns(row)]


def _table_columns(row: str) -> list[tuple[int, str]]:
    """行の升の(始まる桁, 中身)。2 つ以上の空白で区切る。`|` が 2 つ以上ある行(罫線つきの表)は `|` でも区切る。"""
    split = _TABLE_CELL_SPLIT if row.count("|") >= 2 else _TABLE_GAP
    out: list[tuple[int, str]] = []
    pos = 0
    for m in [*split.finditer(row), None]:
        end = len(row) if m is None else m.start()
        cell = row[pos:end]
        if cell.strip(" |"):
            out.append((pos + len(cell) - len(cell.lstrip(" |")), cell.strip(" |")))
        if m is not None:
            pos = m.end()
    return out


def _is_prompt_row(row: str) -> bool:
    """CLI のプロンプトの行か。プロンプトだけの行か、プロンプトの後ろの 1 語目がコマンドの語(`_TABLE_COMMAND_WORDS`)の行。"""
    m = _PROMPT.match(row.lstrip())
    if m is None or m.group().rstrip()[-1] == "$":  # `$` で終わる値は表の升にありうるので、プロンプトにしない
        return False
    rest = row.lstrip()[m.end() :].split()
    return not rest or rest[0].lower() in _TABLE_COMMAND_WORDS


def _secret_table_end(rows: Sequence[str], i: int, words: frozenset[str]) -> int | None:
    """行 i が秘密の列のある表の見出しなら、表の最後の行の位置。見出しでないか、表の本体が 1 行も無ければ None。"""
    if i + 1 >= len(rows) or len(rows[i]) > _LONG_LINE_CHARS:
        return None
    ruled = _is_table_rule(rows[i + 1])
    columns = _table_columns(rows[i])
    cells = [cell for _, cell in columns]
    if len(cells) < (1 if ruled else 3) or len(cells) > 40:
        return None
    if any(_TABLE_TITLE.fullmatch(cell) is None or _TABLE_PORT_NAME.search(cell) is not None for cell in cells):
        return None
    secret_cells = [cell for cell in cells if _table_secret_cell(cell, words)]
    if not secret_cells or all(_weak_secret_cell(cell, words) for cell in secret_cells):
        return None  # 秘密の列が無いか、弱い語の列だけ(REQ-426)なら表にしない。9f2ddf78 より前の行ごとの判定・A〜D に任せる
    if _PROMPT.match(rows[i].lstrip()) is not None and _strip_prompt(rows[i].lstrip()) != rows[i].lstrip():
        return None  # プロンプトの後ろにコマンドがある行(`SW1# show … | include …`)は見出しにしない
    if not ruled:
        starts = {start for start, _ in columns}
        body = _table_columns(rows[i + 1])
        if len(body) < 2 or sum(1 for start, _ in body if start in starts) < 2:
            return None
    j = i + 1 if ruled else i
    end = j
    indent = len(rows[i]) - len(rows[i].lstrip())
    first = rows[j + 1] if j + 1 < len(rows) else ""
    # 字下げした表(本体の 1 行目が見出しと同じかそれより深い)は、見出しより浅い行で終わる(`show ip protocols` のように、空の行なしで
    # 次の節が続く出力)。見出しの 1 つ目の列が空の表(本体のほうが浅い)では、この終わり方は使わない
    dedent_ends = indent > 0 and len(first) - len(first.lstrip()) >= indent
    while j + 1 < len(rows):
        row = rows[j + 1]
        if not row.strip() or _is_prompt_row(row) or _starts_new_record(row):
            break
        if dedent_ends and len(row) - len(row.lstrip()) < indent:
            break
        if (
            j + 3 < len(rows)
            and _is_table_rule(rows[j + 2])
            and not _is_table_rule(row)
            and rows[j + 3].strip()
            and not _is_prompt_row(rows[j + 3])
        ):
            # 次の表の見出し(次の行が罫線で、その下に本体がある)。その表に秘密の列があれば、そこから別のかたまりになる。
            # 罫線の下が空の行・プロンプト・出力の終わりなら、表を閉じる罫線(`+----+`)で、その上の行は本体の最後の行
            break
        j += 1
        end = j
    return end if end > (i + 1 if ruled else i) else None


# 不具合の調べ(2026-12-09)の B5。秘密の行の引用符が閉じないときに、続きとしてかたまりにする行の数の上限
_QUOTE_SPAN = 8


def _looks_like_fresh_line(line: str) -> bool:
    """新しい設定の行に見えるか(ADR-0137 決定2)。行の頭だけを見る。値が鍵らしいかどうかは見ない(ADR-0019 決定1)。"""
    parts = line.split()
    if not parts:
        return True
    if len(parts) == 1:
        return parts[0] in _FRESH_WORDS
    head = parts[0]
    return _FRESH_HEAD.fullmatch(head) is not None or head.startswith(("!", "#"))


def wrapped_secret_groups(
    lines: Sequence[str], words: Iterable[str], is_pass: Callable[[str], bool]
) -> list[tuple[int, int]]:
    """割れた秘密の行のかたまりの範囲(開始と終了の行の位置。0始まり、両端を含む。ADR-0137 決定2)。

    行は右の空白を落として見る。幅は一番長い行の長さ。行 i から、次の行が空でなければ次の順に見る。
    かたまりができたら、その終わりの次の行へ進む。ただし、かたまりの最後の行にも秘密語があれば、その行から
    もう一度見て、かたまりができれば広げる(広げたものを 1 つのかたまりとして返す。ADR-0222)。

    - B: 長い行で、その行にも次の行にも秘密語が無く、2行をつなぐと秘密語が現れる → 2行
    - A: 秘密語のある長い行 → 続く長い行と、その次の行まで(折り返しのファイルでなければ、次の行が新しい設定の行に見えるところで止める)
    - C: 秘密語で終わるか、秘密語 + 1桁の数字で終わる行(表の pass に当たる行を除く) → 2行
    - D: 秘密語のある行で、次の行が新しい設定の行に見えない → 2行
    - 表: 秘密の列のある表の見出しの行(`_secret_table_end`) → 表の終わり(空の行・プロンプト・次の見出し・新しい記録の始まりの手前)まで。
      A〜D より先に見る(2026-12-12。今までは D で見出しの次の 1 行だけだった)。秘密の列が弱い語の列だけの見出しは表にせず、
      9f2ddf78 より前と同じ行ごとの判定と A〜D に任せる(REQ-426)
    どの判定も、行 i+1 が新しい記録の始まり(`_starts_new_record`。ログの時刻・`ls -l`・`ps`)なら行 i につなげない。A の続きは
    その行の手前で止める。ADR-0222 の広げも同じ(ADR-0247 決定1)。秘密語は、パス・ファイル名の語の中を数えない(決定3)。
    形の一覧の行(場所の条件は見ない)と形の頭の行も「秘密語のある行」として扱う(REQ-198)。形の頭の行は C でも 2行にする。
    場所の条件が無い形の行で始まる A は、次の行が新しい設定の行に見えても伸ばす(値に小文字の語が続く形があるため)。
    祖先は見ない(ancestors_by_indent がこの関数を使うため)。
    """
    secret = frozenset(words)
    rows = [line.rstrip() for line in lines]
    width = max((len(row) for row in rows), default=0)
    wide = width >= _WRAP_MIN
    wrapped_file = wide and sum(1 for row in rows if len(row) == width) >= _WRAP_EVIDENCE

    def is_long(row: str) -> bool:
        return wide and len(row) >= width - _WRAP_SLACK

    def has_secret(text: str) -> bool:
        return (
            first_secret_word(text, secret, skip_paths=True) is not None or first_secret_value(text) is not None
            or bool(_form_line_ids(text)) or gate_head(text) is not None
        )

    def unscoped_form(text: str) -> bool:
        return any(form_id not in UNSENT_FORM_SCOPES for form_id in _form_line_ids(text))

    def group_at(i: int) -> tuple[int, int] | None:
        """行 i から A〜D の順に見て、かたまり (i, j) か None を返す。"""
        if i >= len(rows) - 1:
            return None
        row, following = rows[i], rows[i + 1]
        if not following.strip():
            return None
        table_end = _secret_table_end(rows, i, secret)
        if table_end is not None:  # 秘密の列のある表は、見出しから表の終わりまで(2026-12-12 のコーパスの調べの J-2)
            return (i, table_end)
        if _starts_new_record(following):  # 次の行が新しい記録の始まりなら、A〜D のどれでもつなげない(ADR-0247 決定1)
            return None
        group: tuple[int, int] | None = None
        found = has_secret(row)
        if is_long(row) and not found and not has_secret(following) and has_secret(row + following.lstrip()):
            group = (i, i + 1)
        elif is_long(row) and found:
            keep = wrapped_file or unscoped_form(row)
            j = i
            while (
                j + 1 < len(rows)
                and is_long(rows[j])
                and rows[j + 1].strip()
                and not _starts_new_record(rows[j + 1])  # A の続きは、新しい記録の始まりの行の手前で止める(ADR-0247 決定1)
                and (keep or not _looks_like_fresh_line(rows[j + 1]))
            ):
                j += 1
            if j > i:
                group = (i, j)
        if group is None and found and not is_pass(row):
            parts = row.split()
            last_digit = len(parts[-1]) == 1 and parts[-1] in "0123456789"
            if parts[-1] in secret or (len(parts) >= 2 and parts[-2] in secret and last_digit) or _is_form_head(row):
                group = (i, i + 1)
        if group is None and found and not _looks_like_fresh_line(following):
            group = (i, i + 1)
        if group is None and found and row.count('"') % 2 == 1:
            # 不具合の調べ(2026-12-09)の B5: 秘密の行の引用符が閉じていなければ、閉じるまでの続きの行もかたまりにする(上限 _QUOTE_SPAN 行)
            j, quotes = i + 1, row.count('"') + following.count('"')
            while (
                quotes % 2 == 1
                and j + 1 < len(rows)
                and j - i < _QUOTE_SPAN
                and rows[j + 1].strip()
                and not _starts_new_record(rows[j + 1])
            ):
                j += 1
                quotes += rows[j].count('"')
            group = (i, j)
        return group

    groups: list[tuple[int, int]] = []
    i = 0
    while i < len(rows) - 1:
        group = group_at(i)
        if group is None:
            i += 1
            continue
        start, end = group
        # かたまりの最後の行にも秘密語があれば、その行から続けて見て広げる(ADR-0222)
        seg_start = start
        while end > seg_start and has_secret(rows[end]):
            chained = group_at(end)
            if chained is None:
                break
            seg_start, end = end, chained[1]
        groups.append((start, end))
        i = end + 1
    return groups


def block_index(lines: Sequence[str], masker: Masker | None = None) -> dict[int, int]:
    """行の位置 → その行を含むブロックの開始位置。PEM ブロックを先に入れ、割れた秘密の行のかたまりを足す。

    かたまりは masker の秘密語と pass の判定で求める(利用者が足した語も効く。None なら初期値の語)。
    """
    masker = masker if masker is not None else Masker()
    found: dict[int, int] = {}
    for start, end in pem_blocks(lines):
        for index in range(start, end + 1):
            found[index] = start
    for start, end in wrapped_secret_groups(lines, masker.secret_words, masker.is_pass):
        for index in range(start, end + 1):
            found.setdefault(index, start)
    return found


def pem_start_shape(line: str) -> str:
    """PEM ブロックの開始行の形。`-----BEGIN` より前の語と、ラベルまでを残す(本体は含まない)。"""
    body = line.strip()
    if PEM_BEGIN not in body:
        begin = _PEM_BEGIN_RE.search(body)
        if begin is None:  # PuTTY の `Private-Lines:` の行など。行の中身は残さない
            return "Private-Lines: …" if _PUTTY_PRIVATE.match(body) else f"{PEM_BEGIN}----- …"
        # 小文字・ハイフン 4 本などの形(不具合の調べ 2026-12-09 の「低」)。ラベルは英大文字・数字・空白だけを残す
        label = re.split(r"-{4,5}", body[begin.end() :], maxsplit=1)[0]
        label = label if re.fullmatch(r"[A-Za-z0-9 ]{0,40}", label) else ""
        words = _shape_head(body[: begin.start()].split(), cut=False)[0]
        return " ".join([*words, f"{PEM_BEGIN}{label.upper().strip()}-----", "…"])
    head, _, rest = body.partition(PEM_BEGIN)
    label = rest.split("-----", 1)[0]
    words = _shape_head(head.split(), cut=False)[0]
    return " ".join([*words, f"{PEM_BEGIN}{label}-----", "…"])
