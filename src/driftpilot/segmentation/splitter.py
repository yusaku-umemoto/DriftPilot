"""端末ログをコマンド単位の区間に切り分ける(ADR-0012 決定2)。

規則は検証用プロトタイプから移したもの(プロトタイプは廃止済み。製品コードが唯一の実装)。
プロンプト候補の終端に `$` を加えている(ADR-0012 決定2b の手順1)。
候補の上限と、ホスト名が一致する候補のグループ採用は ADR-0014 決定1・2。
コマンドの正体への変換はしない(決定3b)。打ち間違いや補完候補も見分けず、全区間をそのまま持つ。
ただし、出力が空の区間のうち、次のコマンドが同じか語の途中で続くもの(Tab で補った跡。`show run` の次の `show running-config`)は外す(ADR-0237 決定1。REQ-355)。
行頭のページ送りの印(--More--)は、制御文字を消す前に外し、外した数を持つ(ADR-0134 決定1・2)。
FortiGate の形のプロンプト(`<host> # `・`<host> (<文脈>) # `)は別の規則でも見分ける(ADR-0134 決定3)。
アラクサラ AX の形のプロンプト(`> `・`# `・`(config)# `・`!<host># `・20文字までのホスト名)も別の規則で見分ける。
ホスト名が空の形(裸のプロンプト)は、人がコマンドを打ったログだと分かる手がかり(設定モードの行・ログインの並び・show など)があるときだけ採る
(`_bare_prompt_ok`。`# ` のコメントが多い設定ファイルをコマンドに分けないため。ADR-0207 の 2026-12-23・2026-12-24 の追記。REQ-450)。
Cisco IOS-XR の形のプロンプト(`RP/0/RSP0/CPU0:<host>#`・`RP/0/RP0/CPU0:<host>(config-if)#`)も別の規則で見分け、
設定モードの形の行のコマンドの頭の `do ` は外す(ADR-0211 決定7。場所の部分だけで 14〜15 文字あり、一般の候補の上限を超えるため)。
括弧の形のプロンプト(`[RTX1210] > `・`[RTX1210]# `・`[RTX830 Tokyo] > `。ヤマハ RTX の `console prompt`、Check Point Gaia の expert)も
別の規則で見分ける(ADR-0213 決定8)。一般の候補は頭の字が `[` の候補を数えないため。FortiGate の形では、`[` で始まるホスト名は数えない。
Cisco ASA の形のプロンプト(`<host>/pri/act# `・`<host>/sec/stby# `・`<host>/ctx1/pri/act(config-if)# `。フェイルオーバーの状態を出す設定)も
別の規則で見分け、設定モードの形の行のコマンドの頭の `do ` は外す(ADR-0214 決定7。`/pri/act` だけで 8 文字あり、一般の候補の上限を超えるため)。
Huawei VRP の形のプロンプト(`<名前>`・`[名前]`・`[~名前]`・`[*名前]`・`[名前-<ビュー>]`。後ろに空白 0〜1 個でコマンドが続く)も別の規則で見分け、
ページ送りの印 `---- More ----`(後ろに `ESC[<数>D`・空白・`ESC[<数>D` が続く)も外す(ADR-0231 決定 4)。
F5 BIG-IP の形のプロンプト(tmsh の `<人>@(<名前>)(…)(tmos)# ` と bash の `[<人>@<名前>:<状態>] <場所> # `)も別の規則(`f5`・`single-f5`)で見分け、
ほかのどの規則よりも先に見る(ADR-0235 決定 4。REQ-352)。括弧の中の状態(`Active`・`Standby`・`In Sync`)は機器の切り替えで変わるので、
区切りは同じホスト名の F5 の形の行(状態・パーティション・場所・人は問わない)。出力が空でも残す語の判定は、F5 で区切ったときだけ頭の `tmsh` と `-q` などを飛ばして見る。
設定モードの運用コマンドの頭の `$`(`(config)# $show ip arp`)は、区間のコマンドから外す(ADR-0207 決定1〜3)。
出力の無いコマンドの後ろに show などがくっついた行(`sw1#ter len 0 show run`)は、後ろのコマンドを区間のコマンドにし、外したコマンドは
`Segment.quiet_command` に持つ(ADR-0263。REQ-401。外し方は `joined_commands.strip_quiet_commands`)。プロンプトが 1 回だけのログの判定も、外した後のコマンドで見る。
採ったプロンプトが設定モードの形(`Router(config)# `)のときは、モードを外したホスト名(`Router`)の
ほかのモードのプロンプトと `Router# `・`Router> ` も区切りにする(ADR-0209 決定7)。
長いホスト名(21〜63 文字。`人@` は省略可)のプロンプトは、ほかの全部の規則で決まらなかったときだけ、同じ文字が 2 回以上出て
コマンドの形が 1 回以上のときに採る(規則 long。ADR-0014 の追記)。
"""

import collections
import re
from dataclasses import dataclass, field
from collections.abc import Callable, Sequence
from typing import Literal

from driftpilot.segmentation.joined_commands import is_view, strip_quiet_commands

# 端末制御文字: ESC シーケンス、ベル、バックスペース、復帰。ESC が落ちた状態で残る "[D[K" も消す
CONTROL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|[\x07\x08\r]|\[D\[K")
# バックスペースを除いた端末制御文字(バックスペースで直前の 1 文字を消す前に外す)
CONTROL_EXCEPT_BS = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|[\x07\r]|\[D\[K")

# ページ送りの印(ADR-0134 決定1)。行頭(前の空白は可)の大文字の --More-- だけで、行の途中の印は変えない。
# 3つ目のグループは、印を消すための制御文字と改行(read_text で \r が改行に変わった形も含む)
# 印の前後の反転表示などの ESC の並び(`ESC[7m--More--ESC[m`)は印の一部として外す。印の形は `--More--`(後ろに `(q=quit …)` の
# 括弧が付く形も)・`-- More --`・`-- MORE --`(ArubaOS-Switch の後ろの案内つきも)・`<--- More --->`・Junos の `---(more)---`・`---(more 50%)---`。
# 消すための制御文字には ESC の並び(`ESC[K` など)も含める
_PAGER_SGR = r"(?:\x1b\[[0-9;]*m)*"
_PAGER_MARK = (
    r"--More--(?: \([^()\r\n]{0,80}\))?|-- More --|-- MORE --(?:, next page: Space, next line: Enter, quit: Control-C)?"
    r"|<--- More --->|---\(more(?: \d{1,3}%)?\)---"
)
PAGER = re.compile(
    r"^([ \t]*)" + _PAGER_SGR + r"(?P<mark>" + _PAGER_MARK + r")" + _PAGER_SGR
    + r"( *)((?:(?:[\r\n\x08]|\x1b\[[0-9;]*[A-Za-z])+(?:[ \t]*(?:[\r\n\x08]|\x1b\[[0-9;]*[A-Za-z])+)?)?)",
    re.M,
)
# 制御文字の落ちたログで、端末が印を消すために書いた空白のうち、前の空白の数に足す分(印の後ろの1個 + 印の8文字 + 1個)。
# 印の長さが 8 文字でない形は、_erase_pager で印の長さに置き換える
PAGER_ERASE_EXTRA = 1 + 8 + 1

# プロンプト候補: 行頭から最初の # / > / $ まで(長さの上限は _within_limit で判定する)
# 反復は上限(MAX_PROMPT_LEN)で打ち切り、長い非候補行でバックトラッキングが膨らまないようにする
CANDIDATE = re.compile(r"^(?P<prefix>\S[^\n]{0,19}?\s{0,20}[#>$]\s?)(?P<rest>.*)$")
# 候補の上限(ADR-0014 決定1)。終端記号とその直後の空白1つまでを含めた文字列に対して判定する。
# コーパス 1,104 件の実測で、本物のプロンプトは最長16文字・空白2個。
# 危険な候補(設定値などを取り違えるもの)は中央25文字・最大42文字だった。
MAX_PROMPT_LEN = 20
MAX_PROMPT_SPACES = 2
# 長いホスト名のプロンプト(ADR-0014 の追記。2026-12-09)。上限(20 文字)を超える候補のうち、ホスト名の形
# (`人@` は省略可。ホスト名は頭が英数字で英数字・`.`・`_`・`-` だけの 1〜63 文字。DNS のラベルの長さ)+ `#` か `>` + 空白 0〜1 個のものだけ。
# ほかのどの規則でも決まらなかったときだけ見て、同じプロンプトの文字が 2 回以上出て、コマンドの形が 1 回以上のときだけ採る。
# コーパス 55,439 件の実測で、今は決まらないファイルのうち変わるのは 3 件(どれも本物のプロンプト)、誤りは 0 件
LONG_PROMPT = re.compile(r"^(?P<prefix>(?:[A-Za-z0-9._-]{1,32}@)?(?P<host>[A-Za-z0-9][A-Za-z0-9._-]{0,62})[#>] ?)(?P<rest>.*)$")
# プロンプトの後ろに来るのはコマンド。小文字英字で始まる語である、という一点だけで判定する
# 頭の語が英小文字で始まり英小文字・数字・- が続き、そのあとは空白で区切って何でもよい(引数・パイプつきも可。ADR-0201 決定1)
COMMAND_SHAPED = re.compile(r"^[a-z][a-z0-9-]*(?:\s.*)?$")
# 出力が空でも区間を残すコマンドの頭の語(小文字)。プロンプトが 1 回だけのログの判定にも使う(ADR-0201 決定4・5)
KEEP_EMPTY_COMMANDS = frozenset({"show", "get", "display", "diagnose", "execute", "fnsysctl", "dir", "more", "cat", "list"})
# 設定モードのプロンプト(ADR-0201 決定3): ホスト名に空白なしで (<モード>) が付き、終端が # か >。
# host が採ったプロンプトのホスト名のどれかと同じときだけ区切りにする
# 設定モードで打つホスト名の変更(`hostname R2`)。新しい名前のプロンプトも区切りにする
_HOSTNAME_COMMAND = re.compile(r"^hostname\s+([A-Za-z0-9][A-Za-z0-9._-]{0,62})$", re.IGNORECASE)
# ホスト名は 96 文字まで(長いホスト名のプロンプト `人@` 32 文字 + 名前 63 文字。ADR-0014 の追記。採ったホスト名と同じときだけ区切りにするので広げても取り違えない)
_MODE_HOST = re.compile(r"^(?P<host>[^\s()#>$]{1,96})\([^()\s]{1,30}\)$")
CONFIG_MODE_PROMPT = re.compile(r"^(?P<host>[^\s()#>$]{1,96})\((?P<mode>[^()\s]{1,30})\)[#>]\s?(?P<rest>.*)$")
# FortiGate の形のプロンプト(ADR-0134 決定3)。一般の候補の上限とは別に見分ける。
# ホスト名は空白なしの35文字まで、文脈は ( ) を含まない79文字まで。# の後ろは空白1つか行末
FORTIGATE_PROMPT = re.compile(r"^(?P<prefix>(?P<host>\S{1,35})(?: \([^()]{1,79}\))? #(?: |$))(?P<rest>.*)$")
# アラクサラ AX の形のプロンプト(ADR-0207 決定1)。一般の候補・FortiGate の形とは別に見分ける。
# 頭の `!` は未保存の印。ホスト名は空でもよい(裸のプロンプト)・20文字まで。(config…) は設定モード。終端の後ろは空白1つ
AX_PROMPT = re.compile(r"^(?P<prefix>!?(?P<host>[^\s#>()]{0,20})(?:\((?P<mode>config[^()\s]{0,30})\))?[#>] )(?P<rest>.*)$")

# Cisco IOS-XR の形のプロンプト(ADR-0211 決定7)。場所(`RP/0/RSP0/CPU0`・`LC/0/1/CPU0` など)+ `:` + ホスト名 + 設定モード(省略可)+ `#`。
# 場所だけで 14〜15 文字あり一般の候補の上限(20 文字)を超えるので、別に見分ける。`#` の後ろの空白は 0 個か 1 個。
# ホスト名の頭の字が文字か数字であることは _xr_match で確かめる
XR_PROMPT = re.compile(
    r"^(?P<prefix>(?P<loc>(?:RP|LC)/\d+/[A-Za-z0-9]+/CPU\d+):(?P<host>[^\s()#>$]{1,63})"
    r"(?:\((?P<mode>[^()\s]{1,40})\))?#\s?)(?P<rest>.*)$"
)

# 括弧の形のプロンプト(ADR-0213 決定8)。`[` + ホスト名(括弧の中の 1〜32 文字、`[`・`]` を含まない・頭の字は空白でない)+ `]` + 空白(0〜1 個)
# + 終端 `#` か `>` + 空白(0〜1 個)。ヤマハ RTX は `console prompt` の文字列の後に `>`(一般)か `#`(管理者)を付ける
BRACKET_PROMPT = re.compile(r"^(?P<prefix>\[(?P<host>[^\[\]\s][^\[\]]{0,31})\] ?[#>] ?)(?P<rest>.*)$")

# Cisco ASA の形のプロンプト(ADR-0214 決定7)。フェイルオーバーの状態を出す設定(`prompt hostname [context] [priority] state`)では
# `<host>[/<context>][/pri|/sec]/<state>[(<mode>)]#` になり、`/pri/act` だけで 8 文字ある(一般の候補の上限を超えるため別に見分ける)。
# 状態の語(act・stby・actNoFailover・stbyNoFailover)が最後の `/` の後に無い形(`/etc/freeradius#`・`asa01/admin#`)は当たらない。
# ホスト名に `@`・`:` は入らない。ctx と pri の組は `/pri/act` の `/pri` を ctx が取ることがあるので使わない(host・mode・prefix・state の終わりだけ使う)
ASA_PROMPT = re.compile(
    r"^(?P<prefix>(?P<host>[A-Za-z0-9][A-Za-z0-9._-]{0,62})(?P<ctx>/[A-Za-z0-9._-]{1,32})?(?P<pri>/(?:pri|sec))?"
    r"/(?P<state>act|stby|actNoFailover|stbyNoFailover)(?:\((?P<mode>[^()\s]{1,40})\))?[#>]\s?)(?P<rest>.*)$"
)

# Huawei VRP の形のプロンプト(ADR-0231 決定 4)。ユーザービュー `<名前>`、システムビューなど `[名前]`・`[~名前]`(CE の確定済み)・`[*名前]`(未確定)、
# ビューを変えた `[名前-<ビュー>]`。`>`・`]` の直後に空白 0〜1 個とコマンドが続く(後ろの決まりは _huawei_tail)。
# ホスト名は 1〜64 文字で空白・`<`・`>`・`[`・`]` を含まない(括弧の中身の数え方では `-<ビュー>` も含めて 1〜64 文字を 1 つの名前として見る)
HUAWEI_USER = re.compile(r"^<(?P<host>[^\s<>\[\]]{1,64})>")
HUAWEI_SYSTEM = re.compile(r"^\[(?P<mark>[~*]?)(?P<host>[^\s\[\]]{1,64})\]")
HUAWEI_VIEW = re.compile(r"[^\s\[\]]{1,64}\]")
HUAWEI_FULL = re.compile(r"^(?:<(?P<user>[^\s<>\[\]]{1,64})>|\[[~*]?(?P<system>[^\s\[\]]{1,64})\])$")
HUAWEI_CLOSE_TAG = re.compile(r"</([^\s<>/\[\]]{1,64})>")
# Huawei の形のページ送りの印(ADR-0231 決定 4)。行頭(前の空白は可)の `---- More ----`。後ろは次のどれか。
#   (a) 印を消すための制御文字 `ESC[<数>D` + 空白 + `ESC[<数>D`(ESC だけが落ちた `[42D` も可)
#   (b) 空白 0 個以上 + 改行(印だけの行)・復帰・バックスペース・ファイルの終わり
#   (c) 空白 1 個以上だけ(制御文字が落ちた形。端末が消すために書いた空白)
HUAWEI_PAGER = re.compile(
    r"^[ \t]*---- More ----(?:(?P<esc>\x1b?\[\d+D *\x1b?\[\d+D)|(?P<eol> *(?:\r\n|[\r\n\x08]|\Z))|(?P<pad> +))",
    re.M,
)
# (c) の形で、印の後ろの空白のうち消す数。実測の `ESC[42D` + 空白 42 個から決めた数(残りの空白は字下げとして残す)
HUAWEI_PAGER_ERASE = 42

# F5 BIG-IP の形のプロンプト(ADR-0235 決定 4。REQ-352)。どちらも一般の候補の上限(20 文字・空白 2 個)を超えるので別に見分ける。
# tmsh の形: `<人>@(<名前>)` + `(<中身>)` が 0 個以上 + `(tmos)` + `#` + 空白 0〜1 個。中身は空白可(`cfg-sync In Sync`)
F5_TMSH_PROMPT = re.compile(
    r"^(?P<prefix>[^\s@()]{1,64}@\((?P<host>[^\s@()]{1,64})\)(?:\([^()]{1,64}\))*\(tmos\)# ?)(?P<rest>.*)$"
)
# bash の形: `[<人>@<名前>:<状態>] <場所> # ` + 空白 0〜1 個。状態は `]` を含まない(`Active:In Sync` のように `:`・空白は可)。
# ホスト名は `:` を含まない(含むと `bigip1:Active` までがホスト名になる)。場所は空白を含まない(`config`・`~`・`images`)
F5_BASH_PROMPT = re.compile(
    r"^(?P<prefix>\[[^\s@()\[\]]{1,64}@(?P<host>[^\s@():\[\]]{1,64}):[^\]]{1,64}\] \S{1,64} # ?)(?P<rest>.*)$"
)

LOGIN = re.compile(r"^(Login|Username|Password)\s*:\s*$", re.IGNORECASE)
# ログインの行(LOGIN)を区間の終わりにする場所(ADR-0012 決定2 の 4)。コマンドの出力の中にたまたまある行
# (banner の中の `Password:` だけの行など)で区間を閉じると、その後ろの出力が「コマンド不明」の区間に移り、黙って比べなくなる。
# そこで、コマンドのある区間の中のログインの行は、次の空でない行を見てから決める(split_log の body_line・flush)。
# - 次の空でない行が、区切りになるプロンプトの行・別のログインの行・ファイルの終わりなら、今までどおり区間の終わり(行は捨てる)
# - 次の空でない行がプロンプトの形(_looks_like_prompt。別の機器へ渡った後の、採っていないプロンプト。ADR-0194)なら、今までどおり区間の終わり
# - それ以外は本文の行として残す(見分けが付かないときは、比べる範囲から外さない側に倒す)
# コマンドの無い区間(ログの頭・空のプロンプトの後の入り直し)のログインの行は、今までどおりすぐに区間の終わりにする
# パスワードの語の行(`Password:`)は、区切ったときも捨てずに後ろの区間の本文の先頭に残す(打ち込んだ値が次の行に見えていると、
# 行を捨てると文脈が消え、マスキングの「秘密語の行と次の行を組にして送らない」決まりが効かないため。2026-12-16)。
# 捨てるのは、次の空でない行が区切りになるプロンプトの行・別のログインの行・ファイルの終わりのとき(値は見えていない)だけ。
# 次の行がプロンプトの形でも捨てない(`P@ss#` のような値はプロンプトの形に見えるため)。`Username:`・`Login:` の行は今までどおり
BARE_COMMAND = re.compile(r"^(show|get|display|dir|more|cat)\b.*$", re.IGNORECASE)

# LOGIN のうち、区切っても行を残す語(上の説明)
_PASSWORD_WORD = "password"

# 出力の前置き行(決定2c)。本文から外してメタデータに移す
PREAMBLE = (
    re.compile(r"^Building configuration\.\.\.\s*$"),
    re.compile(r"^Current configuration.*bytes\s*$"),
    re.compile(r"^Using \d+ out of \d+ bytes\s*$"),
    re.compile(r"^#(config-version|conf_file_ver|buildno|global_vdom|vdom)=.*$"),
)

PromptSource = Literal["auto", "manual", "none"]


@dataclass(frozen=True)
class Segment:
    """コマンド1つ分の区間。既定値込み版かどうかは持たない(比較の各側の属性)。"""

    number: int  # 1始まり
    command: str | None  # 原文のコマンド。取得できないときは None
    preamble: tuple[str, ...]  # 本文から外した前置き行
    body: tuple[str, ...]
    line_count: int  # 本文の行数
    # この区間を始めたプロンプトの行(ページ送りの印・色の印を外した後。ADR-0251 決定1。REQ-380)。見せるためだけに持つ。
    # 比べる文(text)・区間どうしの比較・保存には入れない。区切りなし・前置きだけの区間・プロンプトの行が無い区間は None
    prompt_line: str | None = field(default=None, compare=False, metadata={"saved": False})
    # 出力の無いコマンドの後ろに show などがくっついた行(`sw1#ter len 0 show run`)から外した、頭のコマンドの文字(`ter len 0`。ADR-0263 決定3。REQ-401)。
    # 外したときだけ入る。比べる文・区間どうしの比較・保存には入れない(prompt_line と同じ)
    quiet_command: str | None = field(default=None, compare=False, metadata={"saved": False})
    # 複数の機器が入ったログを機器ごとに分けて比べるときの、この区間の機器の名前(ADR-0295 決定1。REQ-444)。
    # 2 台以上に分けたときだけ入る(1 台以下のログ・プロンプトを指定したときは None)。比べる文・区間どうしの比較・保存には入れない(prompt_line と同じ)
    device: str | None = field(default=None, compare=False, metadata={"saved": False})
    # 出力の無いコマンドを集めた区間か(ADR-0295 の 2026-12-24 の追記。compare_split だけが作る)。保存には入れない
    typed: bool = field(default=False, compare=False, metadata={"saved": False})

    @property
    def text(self) -> str:
        """前置き行を外した本文。比較エンジンへはこれを渡す。"""
        return "\n".join(self.body) + "\n" if self.body else ""


@dataclass(frozen=True)
class SplitResult:
    prompts: tuple[str, ...]  # 採用したプロンプト文字列(ホスト名が同じ複数形を含む)。切り分けなしなら空
    prompt_source: PromptSource
    segments: tuple[Segment, ...]
    pager_marks: int = 0  # ファイル全体で外したページ送りの印の数(ADR-0134 決定2)

    @property
    def prompt(self) -> str | None:
        """採用した先頭のプロンプト文字列。切り分けなしなら None。"""
        return self.prompts[0] if self.prompts else None


def _within_limit(prefix: str) -> bool:
    return len(prefix) <= MAX_PROMPT_LEN and prefix.count(" ") <= MAX_PROMPT_SPACES


def _host(prefix: str) -> str:
    """ホスト名部分: 終端記号と前後の空白を除いた部分。"""
    return prefix.strip()[:-1].strip()


def _host_head_ok(host: str) -> bool:
    """ホスト名の頭の字を見て、プロンプトの候補として数えてよいか(ADR-0201 決定2)。

    ホスト名が空(`# `・`> ` だけ)なら数える。空でなければ、頭の字が文字か数字(str.isalnum)のときだけ数える。
    BGP 表の印(`*>`・`*>i`・`*>e`)や `[`・`(` などの記号で始まる候補を除くため。
    「英字・数字」は Python の文字・数字の判定で読むので、日本語のホスト名は今までどおり数える(決定者の回答)。
    """
    return not host or host[0].isalnum()


def _mode_base(host: str) -> str | None:
    """ホスト名が設定モードの形(`sw1(config)`)なら、モードを除いたホスト名(`sw1`)。そうでなければ None。"""
    m = _MODE_HOST.match(host)
    return m.group("host") if m else None


def _first_word(command: str | None) -> str:
    """コマンドの頭の語を小文字で返す。コマンドが無ければ空の文字列。"""
    parts = (command or "").split(None, 1)
    return parts[0].lower() if parts else ""


def _unjoined(command: str, prompt: str) -> str:
    """プロンプトが 1 回だけのログの判定のために、コマンドの頭の出力の無いコマンドを外した後のコマンドを返す(ADR-0263 決定2)。

    採ったプロンプトがまだ無いので、途中のプロンプトは、その行の頭のプロンプトと同じ文字のときだけ外す。外せないときは元のコマンド。
    """
    return strip_quiet_commands(_display_command(command), (prompt,))[1]


def _keep_word(command: str | None, prompt: str) -> str:
    """プロンプトが 1 回だけのログの、出力が空でも残す語の判定に使う頭の語(小文字)。出力の無いコマンドを外した後のコマンドで見る(ADR-0263 決定2)。"""
    return _first_word(_unjoined(command or "", prompt))


def _fortigate_match(line: str) -> re.Match | None:
    """行が FortiGate の形のプロンプトで始まるときだけ当たりを返す。ホスト名が `[` で始まるものは当てない(括弧の形で読む。ADR-0213 決定8)。"""
    m = FORTIGATE_PROMPT.match(line)
    if m and not m.group("host").startswith("["):
        return m
    return None


def _fortigate_forms(lines: list[str]) -> tuple[dict[str, collections.Counter], collections.Counter, collections.Counter]:
    """FortiGate の形の候補をホスト名ごとに数える(ADR-0134 決定3)。

    (ホスト名 → 形ごとの出現回数, ホスト名ごとの全部の回数, ホスト名ごとのコマンドの形の回数) を返す。
    回数は形をまたいで合計する。どれもログに先に出た順に並ぶ。
    """
    forms: dict[str, collections.Counter] = {}
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in lines:
        m = _fortigate_match(line)
        if not m:
            continue
        host = m.group("host")
        forms.setdefault(host, collections.Counter())[m.group("prefix")] += 1
        total[host] += 1
        if COMMAND_SHAPED.match(m.group("rest").strip()):
            score[host] += 1
    return forms, total, score


def _strip_dollar(command: str) -> str:
    """コマンドの頭の `$` を1つ外す(AX の設定モードの運用コマンド `$show ip arp`。ADR-0207 決定3)。

    前後の空白を除いてから外し、外したあとの空白を詰め直す。`$` が無ければ空白を除いただけで返す。
    """
    c = command.strip()
    if c.startswith("$"):
        c = " ".join(c[1:].split())
    return c


def _strip_do(command: str) -> str:
    """設定モードの行のコマンドの頭の `do `(運用コマンドを呼ぶ語。大文字・小文字は区別しない)を外す。後ろに語が無ければそのまま。"""
    head, _, tail = command.partition(" ")
    if head.lower() == "do" and tail:
        return tail
    return command


def _xr_match(line: str) -> re.Match | None:
    """行が XR の形のプロンプトで始まり、ホスト名の頭の字が文字か数字(ADR-0201 決定2)のときだけ当たりを返す。"""
    m = XR_PROMPT.match(line)
    if m and _host_head_ok(m.group("host")):
        return m
    return None


def _xr_command(m: re.Match) -> str:
    """XR の形の行の後ろのコマンド。`mode` があるときだけ頭の `do ` も外す。"""
    c = _strip_dollar(_display_command(m.group("rest")))
    return _strip_do(c) if m.group("mode") else c


def _xr_forms(lines: list[str]) -> tuple[dict[str, collections.Counter], collections.Counter, collections.Counter]:
    """XR の形の候補をホスト名ごとに数える(ADR-0211 決定7)。`_fortigate_forms` と同じ組を返す。

    場所と設定モードが違っても、同じホスト名にまとめる。コマンドの形は `_xr_command` で整えてから `COMMAND_SHAPED` で判定する。
    """
    forms: dict[str, collections.Counter] = {}
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in lines:
        m = _xr_match(line)
        if not m:
            continue
        host = m.group("host")
        forms.setdefault(host, collections.Counter())[m.group("prefix")] += 1
        total[host] += 1
        if COMMAND_SHAPED.match(_xr_command(m)):
            score[host] += 1
    return forms, total, score


def _asa_command(m: re.Match) -> str:
    """ASA の形の行の後ろのコマンド。`mode` があるときだけ頭の `do ` も外す。"""
    c = _strip_dollar(_display_command(m.group("rest")))
    return _strip_do(c) if m.group("mode") else c


def _asa_forms(lines: list[str]) -> tuple[dict[str, collections.Counter], collections.Counter, collections.Counter]:
    """ASA の形の候補をホスト名ごとに数える(ADR-0214 決定7)。`_fortigate_forms` と同じ組を返す。

    コンテキスト・優先度・状態・設定モード・終端が違っても、同じホスト名にまとめる。コマンドの形は `_asa_command` で整えてから `COMMAND_SHAPED` で判定する。
    """
    forms: dict[str, collections.Counter] = {}
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in lines:
        m = ASA_PROMPT.match(line)
        if not m:
            continue
        host = m.group("host")
        forms.setdefault(host, collections.Counter())[m.group("prefix")] += 1
        total[host] += 1
        if COMMAND_SHAPED.match(_asa_command(m)):
            score[host] += 1
    return forms, total, score


def _bracket_forms(lines: list[str]) -> tuple[dict[str, collections.Counter], collections.Counter, collections.Counter]:
    """括弧の形の候補をホスト名(括弧の中)ごとに数える(ADR-0213 決定8)。`_fortigate_forms` と同じ組を返す。

    `>`・`#`・空白の違いは、括弧の中が同じなら同じホスト名にまとめる。コマンドの形は `rest` の前後の空白を除いて `COMMAND_SHAPED` で判定する。
    """
    forms: dict[str, collections.Counter] = {}
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in lines:
        m = BRACKET_PROMPT.match(line)
        if not m:
            continue
        host = m.group("host")
        forms.setdefault(host, collections.Counter())[m.group("prefix")] += 1
        total[host] += 1
        if COMMAND_SHAPED.match(m.group("rest").strip()):
            score[host] += 1
    return forms, total, score


def _ax_forms(lines: list[str]) -> tuple[dict[str, collections.Counter], collections.Counter, collections.Counter]:
    """AX の形の候補をホスト名ごとに数える(ADR-0207 決定1)。`_fortigate_forms` と同じ組を返す。

    ホスト名が空(裸のプロンプト)も1つのホスト名として数える。空でなければ、頭の字が文字か数字のものだけ数える。
    コマンドの形は、後ろの頭の `$` を外してから `COMMAND_SHAPED` で判定する。
    ここは数えるだけで、裸のプロンプトを採ってよいかは使う側が `_bare_prompt_ok` で見る。
    """
    forms: dict[str, collections.Counter] = {}
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in lines:
        m = AX_PROMPT.match(line)
        if not m:
            continue
        host = m.group("host")
        if not _host_head_ok(host):
            continue
        forms.setdefault(host, collections.Counter())[m.group("prefix")] += 1
        total[host] += 1
        if COMMAND_SHAPED.match(_strip_dollar(m.group("rest"))):
            score[host] += 1
    return forms, total, score


# 裸のプロンプト(ホスト名の無い `> `・`# `)と `# ` のコメント行を見分ける手がかり(ADR-0207 の 2026-12-24 の追記)。
# `> ` で打つ、管理者になるコマンド(行の全体)。すぐ次の行が Password で始まるときだけ、ログインの並びとみる
_BARE_LOGIN = re.compile(r"(?:administrator|admin|enable|ena|en)$")
# ヤマハの show config の頭の決まったコメント。設定ファイルの証拠に数えず、割合の母数にも入れない
_YAMAHA_HEADER = re.compile(r"\S+ Rev\.\d|MAC Address :|Memory \d|main:|Reporting Date:")
# 英語の文にだけ出る語。コマンドの引数にも出る in・on・to・as・no は入れない
_PROSE_WORDS = frozenset(
    "the a an this that these those is are was be by of for not and or if with your you it its will should must can".split()
)
# 行の最後の、ファイルの置き場(`dir flash:`・`copy run tftp:`)。`:` で終わっても文の終わりとみない
_FILE_PLACE = re.compile(r"\s(?:[\w-]*(?:flash|nvram|harddisk)|t?ftp|sftp|scp|volatile|crashinfo):$", re.IGNORECASE)
# 見るためのコマンドの頭の語(略した形と、秘密の一覧に当たる `s` も)。1 つも無い行は、コマンドとして調べない(大きなファイルで遅くしないため)
_VIEW_WORDS = KEEP_EMPTY_COMMANDS | frozenset(
    word[:n] for word, shortest in (("show", 1), ("display", 3), ("write", 2)) for n in range(shortest, len(word) + 1)
)
_DIGITS_AND_ENDS = str.maketrans(dict.fromkeys("0123456789#>", " "))  # `ter len 0show run` の show も語に分ける


def _is_prose(text: str) -> bool:
    """裸の行の後ろの文字が、コマンドでなくコメントの文に見えるか。`|` の後ろ(絞り込みの文字)は見ない。"""
    head = text.partition("|")[0].rstrip()
    return (
        not COMMAND_SHAPED.match(text)
        or not head.isascii()
        or not _PROSE_WORDS.isdisjoint(head.lower().split())
        or (head[-1:] in (".", ":") and head[-2:-1].isalpha() and not _FILE_PLACE.search(head))
    )


def _bare_secret(command: str) -> bool:
    """秘密の一覧のコマンド(`show crypto isakmp key` など。略した形も)か。分けないと、本文を AI に送らない決まり(ADR-0199 決定5)が効かない。"""
    # 区間分けだけを使うときに読まないよう、使うときに読む
    from driftpilot.llm_analyzer.mask_patterns import SECRET_SHOW_COMMANDS, secret_show_command

    # secret_show_command は組のキーを作るので遅い。語の数と語の頭が一覧と合う行だけに通す(キーは語の数も頭の字も変えない)
    words = command.lower().partition("|")[0].split()
    return any(
        len(words) == len(listed) and all(full.startswith(word) for full, word in zip(listed, words, strict=True))
        for listed in (secret.split() for secret in SECRET_SHOW_COMMANDS)
    ) and secret_show_command(command) is not None


def _bare_view_command(rest: str, prefix: str) -> str | None:
    """裸の行の後ろに見るためのコマンドの語があれば、出力の無いコマンド(ADR-0263 決定2)を外したコマンド。無ければ None。"""
    if _first_word(rest) in _VIEW_WORDS:
        return _display_command(rest)  # 頭の語が見るためのコマンドなら、外す物は無い
    if _VIEW_WORDS.isdisjoint(rest.lower().translate(_DIGITS_AND_ENDS).split()):
        return None
    return _unjoined(rest, prefix)


def _has_bare_secret(lines: list[str]) -> bool:
    """裸のプロンプトの行に、秘密の一覧のコマンドが 1 つでもあるか。"""
    for line in lines:
        m = AX_PROMPT.match(line)
        if m and not m.group("host") and not m.group("mode"):
            command = _bare_view_command(_strip_dollar(m.group("rest")), m.group("prefix"))
            if command and _bare_secret(command):
                return True
    return False


def _bare_prompt_ok(lines: list[str]) -> bool:
    """ホスト名が空の AX の形(`> `・`# `・`!# `・`(config)# `)を、プロンプトとして採ってよいか(ADR-0207 の 2026-12-23・2026-12-24 の追記)。

    `# ` のコメント行をコマンドと取り違えないための条件で、区切る側(`_detect`)と機器を数える側(`devices`)が同じものを使う。
    1. 次のどれかがあれば採る: 設定モードの行(`(config)# ` など)・ログインの並び(`> administrator` のすぐ次に Password)・
       秘密の一覧のコマンド(`_bare_secret`)
    2. 無ければ、見るためのコマンド(`KEEP_EMPTY_COMMANDS`・`is_view`。略した形も)が 1 行以上要る
    3. 設定ファイルの証拠(`#Port 22` のように `#` の直後に字が続く行か、裸の行の文(`_is_prose`))が 1 つでもあれば、
       見るためのコマンドが、後ろに文字のある裸の行の半分以上のときだけ採る。文に見える行は、頭の語が show でも数えない
    ヤマハの show config の頭のコメントは、証拠にも割合にも数えない。
    """
    total = views = 0
    comment = False
    for i, line in enumerate(lines):
        if line[:1] not in ("!", "#", ">", "("):
            continue  # 裸の形の頭の字でない行は、正規表現を通さない(大きなファイルで遅くしないため)
        m = AX_PROMPT.match(line)
        if not m:
            comment = comment or (line[0] == "#" and len(line) > 1 and not line[1].isspace())
            continue
        if m.group("host"):
            continue
        if m.group("mode"):
            return True
        prefix = m.group("prefix")
        rest = _strip_dollar(m.group("rest"))
        if not rest:
            continue
        if ">" in prefix and _BARE_LOGIN.match(rest) and lines[i + 1 : i + 2] and lines[i + 1].lstrip().startswith("Password"):
            return True
        command = _bare_view_command(rest, prefix)
        if command is None:
            if _YAMAHA_HEADER.match(rest):
                continue
            total += 1
            comment = comment or _is_prose(rest)
            continue
        if _bare_secret(command):
            return True
        total += 1
        if _is_prose(command):
            comment = True
        elif _first_word(command) in KEEP_EMPTY_COMMANDS or is_view(command):
            views += 1
    return views >= 1 and (not comment or 2 * views >= total)


def _ax_bang_forms(ax: dict[str, collections.Counter], host: str) -> list[str]:
    """一般の候補で決まったホスト名と同じ名前の、頭に `!` の付いた AX の形を出現の多い順に返す。

    設定モードの形(`sw1(config)`)で決まったときは、モードを除いたホスト名で比べる。
    """
    base = _mode_base(host) or host
    return [q for q in _by_count(ax.get(base, collections.Counter())) if q.startswith("!")]


def _huawei_tail(tail: str) -> str | None:
    """Huawei の形のプロンプトの `>`・`]` の後ろ。空白 0〜1 個で行末か、空白 0〜1 個 + 空白・`>`・`#` でない字で始まる残り。

    コマンド(空白を詰める前の残り)を返す。行末ならコマンドの無い空の文字列。当たらなければ None。
    `]` の後に空白と `>`・`#` が続くヤマハ RTX の括弧の形(`[RTX1210] > `)は当たらない。
    """
    if tail in ("", " "):
        return ""
    s = tail[1:] if tail[0] == " " else tail
    if not s or s[0].isspace() or s[0] in ">#":
        return None
    return s


def _huawei_match(line: str) -> tuple[str, str, str, str] | None:
    """行が Huawei の形のプロンプトで始まるとき (種類 user か system, ホスト名, 空白を含まないプロンプト, 後ろ) を返す。"""
    if line[:1] == "<":
        m = HUAWEI_USER.match(line)
        kind = "user"
    elif line[:1] == "[":
        m = HUAWEI_SYSTEM.match(line)
        kind = "system"
    else:
        return None
    if not m:
        return None
    rest = _huawei_tail(line[m.end() :])
    if rest is None:
        return None
    return kind, m.group("host"), m.group(0), rest


def _huawei_forms(
    lines: list[str],
) -> tuple[dict[str, collections.Counter], collections.Counter, collections.Counter, collections.Counter]:
    """Huawei の形の候補をホスト名ごとに数える(ADR-0231 決定 4)。

    (ホスト名 → 形ごとの出現回数, 全部の回数, コマンドの形の回数, `<名前>` の形でコマンドを打った行の回数) を返す。
    `<名前>` の行は、後ろがコマンドの形のときだけ数える。ログのどこかに閉じタグ `</名前>` があるときは、その名前の `<名前>` の行を数えない(HTML の除外)。
    括弧の行は全部を全部の回数に数える。括弧の中身はそのままホスト名として数える。
    """
    closed = {name for line in lines if "</" in line for name in HUAWEI_CLOSE_TAG.findall(line)}
    forms: dict[str, collections.Counter] = {}
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    user: collections.Counter = collections.Counter()
    for line in lines:
        m = _huawei_match(line)
        if not m:
            continue
        kind, host, prefix, rest = m
        shaped = bool(COMMAND_SHAPED.match(rest.strip()))
        if kind == "user":
            if host in closed or not shaped:
                continue
            user[host] += 1
        forms.setdefault(host, collections.Counter())[prefix] += 1
        total[host] += 1
        if shaped:
            score[host] += 1
    return forms, total, score, user


def _huawei_hosts(prompts: Sequence[str]) -> list[str] | None:
    """プロンプトの全部が Huawei の形(`<名前>`・`[名前]`・`[~名前]`・`[*名前]`)のときだけ、ホスト名を長い順に返す。そうでなければ None。"""
    hosts: set[str] = set()
    for p in prompts:
        m = HUAWEI_FULL.match(p)
        if not m:
            return None
        hosts.add(m.group("user") or m.group("system"))
    return sorted(hosts, key=len, reverse=True) if hosts else None


def _huawei_rest(line: str, hosts_by_length: list[str]) -> str | None:
    """行が採ったホスト名の Huawei の形のプロンプトで始まるとき、後ろの部分を返す。当たらなければ None。

    `<H>`・`[H]`・`[~H]`・`[*H]`・`[(印)H-ビュー]`。ホスト名は `SW-ACC-01` のように `-` が入ることがあるので、頭で比べる。
    """
    first = line[:1]
    if first not in ("<", "["):
        return None
    for h in hosts_by_length:
        if first == "<":
            if line.startswith(f"<{h}>"):
                rest = _huawei_tail(line[len(h) + 2 :])
                if rest is not None:
                    return rest
            continue
        body = line[2:] if line[1:2] in ("~", "*") else line[1:]
        if not body.startswith(h):
            continue
        after = body[len(h) :]
        if after.startswith("]"):
            rest = _huawei_tail(after[1:])
        elif after.startswith("-"):
            vm = HUAWEI_VIEW.match(after, 1)
            rest = _huawei_tail(after[vm.end() :]) if vm else None
        else:
            rest = None
        if rest is not None:
            return rest
    return None


def _f5_match(line: str) -> tuple[str, str, str] | None:
    """行が F5 BIG-IP の形(tmsh の形か bash の形)のプロンプトで始まるとき (ホスト名, プロンプトの部分, 後ろ) を返す。当たらなければ None。"""
    m = F5_TMSH_PROMPT.match(line) or F5_BASH_PROMPT.match(line)
    if not m:
        return None
    return m.group("host"), m.group("prefix"), m.group("rest")


def _f5_keep_word(command: str | None) -> str:
    """F5 で区切ったときの、出力が空でも残す語の判定に使う頭の語(小文字)。頭の `tmsh` と、その後ろの `-` で始まる語(`-q` など)を飛ばす。

    判定のときだけ飛ばす。区間のコマンドの文字は変えない。
    """
    words = (command or "").split()
    if words and words[0].lower() == "tmsh":
        i = 1
        while i < len(words) and words[i].startswith("-"):
            i += 1
        words = words[i:]
    return words[0].lower() if words else ""


def _f5_forms(lines: list[str]) -> tuple[dict[str, collections.Counter], collections.Counter, collections.Counter]:
    """F5 の形の候補をホスト名ごとに数える(ADR-0235 決定 4)。`_fortigate_forms` と同じ組を返す。

    tmsh の形と bash の形をまとめて、ホスト名ごとに数える。状態・パーティション・場所・人が違っても同じホスト名にまとめる。
    コマンドの形は、後ろの前後の空白を除いて `COMMAND_SHAPED` で判定する。
    """
    forms: dict[str, collections.Counter] = {}
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in lines:
        m = _f5_match(line)
        if not m:
            continue
        host, prefix, rest = m
        forms.setdefault(host, collections.Counter())[prefix] += 1
        total[host] += 1
        if COMMAND_SHAPED.match(rest.strip()):
            score[host] += 1
    return forms, total, score


def _f5_hosts(prompts: Sequence[str]) -> set[str] | None:
    """プロンプトの全部が F5 の形で後ろに何も無いときだけ、ホスト名の集合を返す。そうでなければ None。"""
    hosts: set[str] = set()
    for p in prompts:
        m = _f5_match(p)
        if not m or m[2].strip():
            return None
        hosts.add(m[0])
    return hosts or None


def _long_forms(lines: list[str]) -> tuple[collections.Counter, collections.Counter]:
    """長いホスト名のプロンプトの候補(`LONG_PROMPT` に当たり、上限の 20 文字を超えるもの)を数える(ADR-0014 の追記)。

    (プロンプトの文字 → 出現回数, プロンプトの文字 → コマンドの形が続いた回数) を返す。どちらもログに先に出た順に並ぶ。
    """
    freq: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in lines:
        m = LONG_PROMPT.match(line)
        if not m or len(m.group("prefix")) <= MAX_PROMPT_LEN:
            continue
        freq[m.group("prefix")] += 1
        if COMMAND_SHAPED.match(m.group("rest").strip()):
            score[m.group("prefix")] += 1
    return freq, score


def _detect_long(lines: list[str]) -> tuple[str, ...]:
    """長いホスト名のプロンプトを特定する(ADR-0014 の追記)。決まらなければ空。

    同じプロンプトの文字が 2 回以上出て、コマンドの形が 1 回以上のものを、コマンドの形の回数・出現回数の多い順に見る。
    採ったら、ホスト名(終端の記号と空白を除いた部分)が同じ候補(`#` と `>`、後ろの空白の有無)も足す(決定2 と同じ)。
    """
    freq, score = _long_forms(lines)
    for p in sorted(freq, key=lambda q: (score[q], freq[q]), reverse=True):
        if score[p] >= 1 and freq[p] >= 2:
            host = _host(p)
            return (p, *(q for q in freq if q != p and _host(q) == host))
    return ()


def _by_count(counter: collections.Counter) -> list[str]:
    """出現の多い順。同じ回数ならログに先に出た順。"""
    return sorted(counter, key=lambda p: counter[p], reverse=True)


def detect_prompt(lines: list[str]) -> tuple[str, ...]:
    """このファイルのプロンプト文字列を自己校正で特定する(決定2b)。

    上限内の候補だけを対象にし、採用した候補とホスト名が一致する候補も加える(ADR-0014 決定2)。
    決まったら、ホスト名が同じ FortiGate の形を出現の多い順に後ろへ足す(ADR-0134 決定3 の1)。
    一般の候補で決まったときは、同じホスト名で頭に `!` の付いた AX の形も足す(未保存の印。ADR-0207 の運用での追加)。
    決まらなければ FortiGate の形だけをホスト名ごとに数え、同じ基準を満たす順位1位のホスト名の形を
    出現の多い順にすべて返す(決定3 の2)。
    それでも決まらなければ XR の形(`XR_PROMPT`)を同じ基準でホスト名ごとに数え、順位1位のホスト名の形を
    設定モードの形も含めてすべて返す(ADR-0211 決定7)。
    それでも決まらなければ括弧の形(`BRACKET_PROMPT`。`[RTX1210] > `)を括弧の中のホスト名ごとに同じ基準で数え、
    順位1位のホスト名の形を出現の多い順にすべて返す(ADR-0213 決定8)。FortiGate の形は、`[` で始まるホスト名を数えない。
    それでも決まらなければ ASA の形(`ASA_PROMPT`。`fw-01/pri/act# `)をホスト名ごとに同じ基準で数え、
    順位1位のホスト名の形を設定モードの形も含めてすべて返す(ADR-0214 決定7)。
    それでも決まらなければ AX の形(`AX_PROMPT`)を同じ基準でホスト名ごとに数え、順位1位のホスト名の形を
    設定モードの形も含めてすべて返す(ADR-0207 決定2)。ホスト名が空の形は、`_bare_prompt_ok` を満たすときだけ数に入れる
    (満たさなければ裸のプロンプトは無いものとして、続きの規則を見る。ADR-0207 の 2026-12-23 の追記)。
    どの規則でも決まらず、プロンプトの 1 行が秘密の一覧のコマンドなら、1 回だけでも採る(裸のプロンプトは ADR-0207 の 2026-12-24 の追記、
    名前のあるプロンプトは ADR-0202 の 2026-12-25 の追記。`_detect_secret_prompt`)。
    最後に、プロンプトが 1 回だけのログの決まりを見る(`_detect_single_prompt`)。
    それでも決まらなければ Huawei の形(`<HUAWEI>display …`・`[HUAWEI]`・`[~HUAWEI]`)を同じ基準でホスト名ごとに数え(`_huawei_forms`)、
    順位1位のホスト名の形を返す(ADR-0231 決定 4)。次に Huawei の形の 1 回だけのログを見る。
    特定できなければ空のタプル。先頭は順位1位、一般の候補の残りは出現順。
    F5 BIG-IP の形(tmsh の `root@(bigip1)(Active)(/Common)(tmos)# `・bash の `[root@bigip1:Active:In Sync] config # `)は、
    ほかのどの規則よりも先に、ホスト名ごとに同じ基準で数えて順位1位のホスト名の形を出現の多い順にすべて返す(規則 f5)。
    決まらなければ、プロンプトが 1 回だけの F5 の形のログを見る(規則 single-f5。ADR-0235 決定 4)。
    最後に、長いホスト名(21〜63 文字)のプロンプトを見る(規則 long。`_detect_long`。ADR-0014 の追記)。
    """
    return _detect(lines)[0]


def _detect(lines: list[str]) -> tuple[tuple[str, ...], str]:
    """(プロンプトの組, どの規則で決まったか) を返す。規則は f5・single-f5・general・fortigate・xr・bracket・asa・ax・huawei・single-xr・single-asa・single-other・single-huawei・long・none。

    F5 の形(`f5`・`single-f5`)は、ほかの形と取り違えないので最初に見る。
    """
    f5, f5_total, f5_score = _f5_forms(lines)
    f5_ranked = sorted(f5_total, key=lambda h: (f5_score[h], f5_total[h]), reverse=True)
    for host in f5_ranked:
        if f5_score[host] >= 1 and f5_total[host] >= 2:
            return tuple(_by_count(f5[host])), "f5"
    first_line = next((line for line in lines if line.strip()), None)
    m5 = _f5_match(first_line) if first_line is not None else None
    if m5 and _f5_keep_word(_unjoined(m5[2], m5[1])) in KEEP_EMPTY_COMMANDS:
        host, prefix, _ = m5
        return (prefix, *(q for q in _by_count(f5.get(host, collections.Counter())) if q != prefix)), "single-f5"
    freq: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in lines:
        m = CANDIDATE.match(line)
        if not m or not _within_limit(m.group("prefix")) or not _host_head_ok(_host(m.group("prefix"))):
            continue
        freq[m.group("prefix")] += 1
        if COMMAND_SHAPED.match(m.group("rest").strip()):
            score[m.group("prefix")] += 1
    forms, fgt_total, fgt_score = _fortigate_forms(lines)
    xr, xr_total, xr_score = _xr_forms(lines)
    br, br_total, br_score = _bracket_forms(lines)
    asa, asa_total, asa_score = _asa_forms(lines)
    ax, ax_total, ax_score = _ax_forms(lines)
    ranked = sorted(freq, key=lambda p: (score[p], freq[p]), reverse=True)
    # 設定モードのプロンプト(sw1(config)#)は、同じ機器の通常のプロンプト(sw1#)が候補にあるときは、まず除いて順位を付ける。
    # 設定の行にもコマンドの形が続くので、そのままだと設定モードの形が通常のプロンプトを押しのけてしまう(ADR-0201 決定3)。
    # 除いたもので決まらなければ、全部の候補で今までどおり決める
    plain_hosts = {_host(p) for p in freq if _mode_base(_host(p)) is None}
    plain_ranked = [p for p in ranked if _mode_base(_host(p)) not in plain_hosts]
    for candidates in (plain_ranked, ranked):
        for p in candidates:
            if score[p] >= 1 and freq[p] >= 2:
                host = _host(p)
                if not host:
                    return (p,), "general"
                adopted = [p, *(q for q in freq if q != p and _host(q) == host)]
                adopted += [q for q in _by_count(forms.get(host, collections.Counter())) if q not in adopted]
                # 同じホスト名の、頭に `!` の付いた AX の形(未保存の印)も足す(決定者の回答による。ADR-0134 決定3 の足し方と同じ)
                adopted += [q for q in _ax_bang_forms(ax, host) if q not in adopted]
                return tuple(adopted), "general"
    hosts = sorted(fgt_total, key=lambda h: (fgt_score[h], fgt_total[h]), reverse=True)
    for host in hosts:
        if fgt_score[host] >= 1 and fgt_total[host] >= 2:
            return tuple(_by_count(forms[host])), "fortigate"
    xr_hosts = sorted(xr_total, key=lambda h: (xr_score[h], xr_total[h]), reverse=True)
    for host in xr_hosts:
        if xr_score[host] >= 1 and xr_total[host] >= 2:
            return tuple(_by_count(xr[host])), "xr"
    br_hosts = sorted(br_total, key=lambda h: (br_score[h], br_total[h]), reverse=True)
    for host in br_hosts:
        if br_score[host] >= 1 and br_total[host] >= 2:
            return tuple(_by_count(br[host])), "bracket"
    asa_hosts = sorted(asa_total, key=lambda h: (asa_score[h], asa_total[h]), reverse=True)
    for host in asa_hosts:
        if asa_score[host] >= 1 and asa_total[host] >= 2:
            return tuple(_by_count(asa[host])), "asa"
    # 裸のプロンプト(ホスト名が空)は、条件を満たさなければ AX の候補から外す。1 回だけのログの判定も、ここで残った候補だけを見る
    if "" in ax_total and not _bare_prompt_ok(lines):
        for counted in (ax, ax_total, ax_score):
            counted.pop("", None)
    ax_hosts = sorted(ax_total, key=lambda h: (ax_score[h], ax_total[h]), reverse=True)
    for host in ax_hosts:
        if ax_score[host] >= 1 and ax_total[host] >= 2:
            return tuple(_by_count(ax[host])), "ax"
    single = _detect_single_prompt(lines, freq, forms, xr, br, asa, ax)
    if single[1] != "none":
        return single
    # Huawei の形は、ほかの全部の規則で決まらなかったときだけ見る(ADR-0231 決定 4)。
    # `<名前>` の形でコマンドを打った行がある名前だけを採る(セッションはユーザービューから始まる。`[10/0] via …` などの取り違えを避ける)
    hw, hw_total, hw_score, hw_user = _huawei_forms(lines)
    hw_hosts = sorted((h for h in hw_total if hw_user[h] >= 1), key=lambda h: (hw_score[h], hw_total[h]), reverse=True)
    for host in hw_hosts:
        if hw_score[host] >= 1 and hw_total[host] >= 2:
            return tuple(_by_count(hw[host])), "huawei"
    first = next((line for line in lines if line.strip()), None)
    m = _huawei_match(first) if first is not None else None
    if m and _keep_word(m[3], m[2]) in KEEP_EMPTY_COMMANDS:
        _, host, prefix, _ = m
        return (prefix, *(q for q in _by_count(hw.get(host, collections.Counter())) if q != prefix)), "single-huawei"
    # 長いホスト名のプロンプト(21〜63 文字のホスト名)は、ほかの全部の規則で決まらなかったときだけ見る(ADR-0014 の追記。今決まるログの結果を変えない)
    long_prompts = _detect_long(lines)
    if long_prompts:
        return long_prompts, "long"
    secret_prompt = _detect_secret_prompt(lines, freq, forms, xr, br, asa, ax)
    if secret_prompt[1] != "none":
        return secret_prompt
    if "" in ax and _has_bare_secret(lines):
        # 裸のプロンプトが 1 回だけでも、秘密の一覧のコマンドなら採る(`# sh crypto isakmp key` だけのログの表を、--all-segments のとき送らないため)
        return tuple(_by_count(ax[""])), "ax"
    return (), "none"


def _detect_single_prompt(
    lines: list[str],
    freq: collections.Counter,
    forms: dict[str, collections.Counter],
    xr: dict[str, collections.Counter],
    br: dict[str, collections.Counter],
    asa: dict[str, collections.Counter],
    ax: dict[str, collections.Counter],
) -> tuple[tuple[str, ...], str]:
    """プロンプトが 1 回だけのログ(ADR-0201 決定5)。最初の空でない行がプロンプト+出力が空でも残す語のコマンドなら採る。

    一般の候補を先に見て、次に FortiGate の形(`[` で始まるホスト名を除く)、XR の形、括弧の形、ASA の形、最後に AX の形を見る。同じホスト名の候補を後ろに足す。
    XR の形・ASA の形では、設定モードなら頭の `do ` を外してから頭の語を見る(ADR-0211 決定7・ADR-0214 決定7)。
    AX の形では、後ろの頭の `$` を外してから頭の語を見る(ADR-0207 決定2)。`ax` に残っているホスト名のときだけ採る
    (裸のプロンプトは、ファイル全体で `_bare_prompt_ok` を満たすときだけ残る。満たさなければ `_detect` が外している)。
    (プロンプトの組, 規則) を返す。XR の形で決まったときの規則は single-xr、ASA の形は single-asa、ほかは single-other、決まらなければ none。
    """
    first = next((line for line in lines if line.strip()), None)
    if first is None:
        return (), "none"
    return _single_prompt_of(first, lambda rest, prefix: _keep_word(rest, prefix) in KEEP_EMPTY_COMMANDS, freq, forms, xr, br, asa, ax)


# 秘密の一覧のコマンドを探す行の長さの上限(これより長い行はコマンドの行と見ない)
_SECRET_LINE_MAX = 400
# 秘密の一覧のコマンドがありそうな行(正規表現を何本も通す前の、軽いふるい)
_MAYBE_SECRET = re.compile(r"s(?:h(?:ow?)?)?\s+[cs]", re.IGNORECASE)


def _detect_secret_prompt(
    lines: list[str],
    freq: collections.Counter,
    forms: dict[str, collections.Counter],
    xr: dict[str, collections.Counter],
    br: dict[str, collections.Counter],
    asa: dict[str, collections.Counter],
    ax: dict[str, collections.Counter],
) -> tuple[tuple[str, ...], str]:
    """ほかのどの規則でも決まらなかったログで、名前のあるプロンプトの行が秘密の一覧のコマンドなら、1 回だけでも採る。

    `sw1#sh crypto isakmp key` と表だけのログを分けないと、コマンドが分からず表の本文が AI に送られるため(ADR-0202 の 2026-12-25 の追記)。
    形は `_single_prompt_of` と同じで、ほかに長いホスト名の形を見る。最初の行でなくてもよい。
    """
    for line in lines:
        found = _secret_prompt_line(line, freq, forms, xr, br, asa, ax)
        if found is not None:
            return found[0], found[1]
    return (), "none"


def _secret_prompt_line(
    line: str,
    freq: collections.Counter,
    forms: dict[str, collections.Counter],
    xr: dict[str, collections.Counter],
    br: dict[str, collections.Counter],
    asa: dict[str, collections.Counter],
    ax: dict[str, collections.Counter],
) -> tuple[tuple[str, ...], str, str] | None:
    """行がプロンプト + 秘密の一覧のコマンド(略した形も)なら (採るプロンプトの組, 規則, コマンド)。そうでなければ None。"""
    if len(line) > _SECRET_LINE_MAX or not _MAYBE_SECRET.search(line):
        return None
    command = ""

    def accept(rest: str, prefix: str) -> bool:
        nonlocal command
        command = _strip_do(_unjoined(_strip_dollar(rest), prefix))
        return _bare_secret(command)

    prompts, rule = _single_prompt_of(line, accept, freq, forms, xr, br, asa, ax)
    if rule != "none":
        return prompts, rule, command
    m = LONG_PROMPT.match(line)
    if m and accept(m.group("rest"), m.group("prefix")):
        return (m.group("prefix"),), "long", command
    return None


def _other_secret_command(line: str) -> str | None:
    """区切りにしていないプロンプト(1 回だけ出た別の機器など)の行が秘密の一覧のコマンドなら、そのコマンド。裸のプロンプトは見ない(コメントの行と紛れる)。"""
    m = AX_PROMPT.match(line)
    ax = {m.group("host"): collections.Counter()} if m and m.group("host") else {}
    found = _secret_prompt_line(line, collections.Counter(), {}, {}, {}, {}, ax) if line[:1] not in ("", " ", "#", ">") else None
    return found[2] if found is not None else None


def _single_prompt_of(
    first: str,
    accept: Callable[[str, str], bool],
    freq: collections.Counter,
    forms: dict[str, collections.Counter],
    xr: dict[str, collections.Counter],
    br: dict[str, collections.Counter],
    asa: dict[str, collections.Counter],
    ax: dict[str, collections.Counter],
) -> tuple[tuple[str, ...], str]:
    """行 first がプロンプト + accept(後ろの文, プロンプト) が真のコマンドなら、採るプロンプトの組と規則。形の順は `_detect_single_prompt`。"""
    m = CANDIDATE.match(first)
    if m and _within_limit(m.group("prefix")):
        prefix = m.group("prefix")
        host = _host(prefix)
        if host and _host_head_ok(host) and accept(m.group("rest"), prefix):
            adopted = [prefix, *(q for q in freq if q != prefix and _host(q) == host)]
            adopted += [q for q in _ax_bang_forms(ax, host) if q not in adopted]
            return tuple(adopted), "single-other"
    m = _fortigate_match(first)
    if m and accept(m.group("rest"), m.group("prefix")):
        host = m.group("host")
        prefix = m.group("prefix")
        return (prefix, *(q for q in _by_count(forms.get(host, collections.Counter())) if q != prefix)), "single-other"
    m = _xr_match(first)
    if m and accept(_xr_command(m), m.group("prefix")):
        prefix = m.group("prefix")
        return (prefix, *(q for q in _by_count(xr.get(m.group("host"), collections.Counter())) if q != prefix)), "single-xr"
    m = BRACKET_PROMPT.match(first)
    if m and accept(m.group("rest"), m.group("prefix")):
        prefix = m.group("prefix")
        return (prefix, *(q for q in _by_count(br.get(m.group("host"), collections.Counter())) if q != prefix)), "single-other"
    m = ASA_PROMPT.match(first)
    if m and accept(_asa_command(m), m.group("prefix")):
        prefix = m.group("prefix")
        return (prefix, *(q for q in _by_count(asa.get(m.group("host"), collections.Counter())) if q != prefix)), "single-asa"
    m = AX_PROMPT.match(first)
    if m and m.group("host") in ax and accept(_strip_dollar(m.group("rest")), m.group("prefix")):
        prefix = m.group("prefix")
        return (prefix, *(q for q in _by_count(ax[m.group("host")]) if q != prefix)), "single-other"
    return (), "none"


def _erase_pager(m: re.Match) -> str:
    """印を外す。消すための制御文字・改行があれば丸ごと消し、無ければ端末が消した分の空白だけ消して字下げを残す。"""
    if m.group(4):
        return ""
    extra = PAGER_ERASE_EXTRA - 8 + len(m.group("mark"))
    return " " * max(0, len(m.group(3)) - (len(m.group(1)) + extra))


def _erase_huawei_pager(m: re.Match) -> str:
    """Huawei の形の印を外す。制御文字・改行が続くときは丸ごと消し(続きの文字は行頭から始まる)、空白だけのときは消した分の空白を除いて字下げを残す。"""
    pad = m.group("pad")
    if pad:
        return " " * max(0, len(pad) - HUAWEI_PAGER_ERASE)
    return ""


def _strip_pager(text: str) -> tuple[str, int]:
    """行頭のページ送りの印(Cisco の `--More--` と Huawei の `---- More ----`)を外す。(外した後の文字列, 外した数) を返す。"""
    text, n = PAGER.subn(_erase_pager, text)
    text, n2 = HUAWEI_PAGER.subn(_erase_huawei_pager, text)
    return text, n + n2


def _apply_backspace(line: str) -> str:
    """バックスペースで、直前の 1 文字を消す(`R1#shwo\\b\\bow run` → `R1#show run`)。前に字が無いバックスペースは捨てる。"""
    kept: list[str] = []
    for ch in line:
        if ch == "\x08":
            if kept:
                kept.pop()
        else:
            kept.append(ch)
    return "".join(kept)


def _clean_line(line: str) -> str:
    """1 行の端末制御文字を消す。バックスペースは直前の 1 文字を消してから外す(ESC の並びは先に外す)。"""
    if "\x08" in line:
        line = _apply_backspace(CONTROL_EXCEPT_BS.sub("", line))
    return CONTROL.sub("", line)


def _clean_lines(text: str) -> list[str]:
    return [_clean_line(line) for line in text.replace("\r\n", "\n").split("\n")]


def _is_preamble(line: str) -> bool:
    return any(r.match(line) for r in PREAMBLE)


def _finish(body: list[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """前置き行を本文から外し、末尾の空行を落とす。(前置き行, 本文) を返す。"""
    pre = tuple(line for line in body if _is_preamble(line))
    rest = [line for line in body if not _is_preamble(line)]
    while rest and not rest[-1].strip():
        rest.pop()
    return pre, tuple(rest)


def _display_command(raw: str) -> str:
    return " ".join(raw.split())


def _looks_like_prompt(line: str) -> bool:
    """ログインの行の次の行が、プロンプトの形か(採っていない別の機器のプロンプトも含む。LOGIN の説明)。

    一般の候補(上限つき)か長いホスト名の形で、ホスト名が空でなく頭が文字か数字、後ろが空かコマンドの形のとき真。
    """
    for pattern in (CANDIDATE, LONG_PROMPT):
        m = pattern.match(line)
        if m is None or (pattern is CANDIDATE and not _within_limit(m.group("prefix"))):
            continue
        host = _host(m.group("prefix"))
        rest = m.group("rest").strip()
        if host and _host_head_ok(host) and (not rest or COMMAND_SHAPED.match(rest)):
            return True
    return False


def _plain_base_rest(line: str, bases_by_length: list[str]) -> str | None:
    """行が `<B>#` か `<B>>` で始まり、その次が空白か行の終わりなら、後ろの部分を返す。当たらなければ None。

    B はモードを外したホスト名(ADR-0209 決定7 の2)。`Router2# …`・`Router#show` は当たらない。
    """
    for b in bases_by_length:
        if line.startswith(b) and line[len(b) : len(b) + 1] in ("#", ">"):
            rest = line[len(b) + 1 :]
            if not rest or rest[0].isspace():
                return rest
    return None


def _is_xr_mode_prompt(prompt: str) -> bool:
    """XR の形で、設定モードのプロンプトか(`mode` があり、プロンプトの後ろが空)。"""
    m = _xr_match(prompt)
    return bool(m and m.group("mode") and not m.group("rest"))


def _is_asa_mode_prompt(prompt: str) -> bool:
    """ASA の形で、設定モードのプロンプトか(`mode` があり、プロンプトの後ろが空)。"""
    m = ASA_PROMPT.match(prompt)
    return bool(m and m.group("mode") and not m.group("rest"))


def _tab_remnant(command: str, next_command: str) -> bool:
    """Tab で補った跡か(ADR-0237 決定1)。次のコマンドが同じ文字か、このコマンドの文字で始まり、すぐ後ろが空白でないとき真。"""
    a = " ".join(command.split())
    b = " ".join(next_command.split())
    if not a or not b:
        return False
    if a == b:
        return True
    return b.startswith(a) and not b[len(a)].isspace()


def split_log(text: str, prompt: str | Sequence[str] | None = None) -> SplitResult:
    """端末ログを区間に切り分ける。prompt を渡すと自己校正をせずそれを使う(1つでも複数でもよい)。"""
    return split_log_silent(text, prompt)[0]


def split_log_silent(text: str, prompt: str | Sequence[str] | None = None) -> tuple[SplitResult, tuple[str, ...]]:
    """(`split_log` の結果, 出力が無いので区間にしなかったコマンドの並び) を返す。Tab で補った跡は並びに入れない。"""
    text, marks = _strip_pager(text)
    lines = _clean_lines(text)
    prompts: tuple[str, ...] = ((prompt,) if prompt else ()) if isinstance(prompt, str) else tuple(p for p in (prompt or ()) if p)
    source: PromptSource = "manual" if prompts else "auto"
    # 設定モードの行の頭の `do ` を外す対象にする規則(XR・ASA の形で自分で決めたときと、手で渡されたときだけ。ADR-0211 決定7・ADR-0214 決定7)
    strip_do_ok = source == "manual"
    rule = "manual" if prompts else "auto"
    if not prompts:
        prompts, rule = _detect(lines)
        strip_do_ok = rule in ("xr", "single-xr", "asa", "single-asa")
    if not prompts:
        # 特定できなければ切り分けない。1ファイル=1区間(現在の動作への縮退)
        pre, body = _finish(lines)
        return SplitResult((), "none", (Segment(1, None, pre, body, len(body)),), marks), ()
    # 複数が一致するときは最長のものでコマンドとの境目を決める
    by_length = sorted(prompts, key=len, reverse=True)
    # 設定モードのプロンプト(sw1(config)#)で区切るための、使うプロンプトのホスト名(ADR-0201 決定3)。
    # 採ったホスト名が設定モードの形(`Router(config)`)なら、モードを外したホスト名(`Router`)も足す。
    # これで `Router(config-GigaEthernet0.0)# …` も同じ機器の設定モードのプロンプトとして区切れる(ADR-0209 決定7 の1)
    # Huawei の形のプロンプト(規則が huawei・single-huawei、または手で渡されたプロンプトが全部この形)のときは、ホスト名で区切る。設定モードの組には入れない
    hw_hosts = _huawei_hosts(prompts) if rule in ("manual", "huawei", "single-huawei") else None
    # F5 の形のプロンプト(規則が f5・single-f5、または手で渡されたプロンプトが全部この形で後ろが空)のときも、ホスト名で区切る。設定モードの組には入れない(REQ-352)
    f5_hosts = _f5_hosts(prompts) if rule in ("manual", "f5", "single-f5") else None
    hosts = {h for h in (_host(p) for p in prompts) if h} if hw_hosts is None and f5_hosts is None else set()
    bases = {b for b in (_mode_base(h) for h in hosts) if b}
    hosts |= bases
    # 長いホスト名から順に見る(`Router#` の判定で、より長い名前を先に当てるため)
    bases_by_length = sorted(bases, key=len, reverse=True)

    def learn_hostname(line: str, command: str | None) -> None:
        """設定モードの行で `hostname <名前>` を打ったら、新しい名前の設定モードのプロンプトと `<名前>#`・`<名前>>` も区切りにする。"""
        nonlocal bases_by_length, by_length
        mode = CONFIG_MODE_PROMPT.match(line)
        if hw_hosts is not None or f5_hosts is not None or not command or not mode:
            return
        m = _HOSTNAME_COMMAND.match(command)
        if not m or m.group(1) in hosts:
            return
        old, new = mode.group("host"), m.group(1)
        hosts.add(new)
        bases_by_length = sorted({*bases_by_length, new}, key=len, reverse=True)
        # 採ったプロンプトのうち前の名前の形(`R1#`・`R1(config)#`)を、新しい名前に置き換えた形も足す(`R2#show run` も区切る)
        derived = {new + p[len(old) :] for p in by_length if p.startswith(old) and old in (_host(p), _mode_base(_host(p)))}
        by_length = sorted({*by_length, *derived}, key=len, reverse=True)

    # XR・ASA の形で設定モードのプロンプト(`...(config-if)#`)。この行のコマンドは頭の `do ` を外す
    do_mode_prompts = frozenset(p for p in prompts if strip_do_ok and (_is_xr_mode_prompt(p) or _is_asa_mode_prompt(p)))

    # 区間: (コマンド, 本文の行, 区間を始めた行, 外した出力の無いコマンドの文字)
    sections: list[tuple[str | None, list[str], str | None, str | None]] = []
    cmd: str | None = None
    pline: str | None = None  # 今の区間を始めたプロンプトの行(REQ-380)
    quiet: str | None = None  # 今の区間のコマンドから外した出力の無いコマンドの文字(ADR-0263。REQ-401)
    buf: list[str] = []
    # 決めるのを待っているログインの行の buf の中の位置と、それがパスワードの語か(LOGIN の説明)
    pending_login: int | None = None
    pending_password = False

    def flush() -> None:
        nonlocal cmd, buf, pline, quiet, pending_login
        if pending_login is not None:
            # 次がプロンプトの行・ログインの行・ファイルの終わり: 今までどおり、ログインの行で区間を閉じたのと同じにする
            # (ログインの行の後ろは空の行だけなので、本文の末尾の空行として落ちる)
            del buf[pending_login]
            pending_login = None
        name, body, started, dropped = cmd, buf, pline, quiet
        cmd, buf, pline, quiet = None, [], None, None
        if name is None:
            if not any(line.strip() for line in body):
                return
            head = next(i for i, line in enumerate(body) if line.strip())
            if BARE_COMMAND.match(body[head].strip()):
                name, body = _display_command(body[head]), body[head + 1 :]
        sections.append((name, body, started, dropped))

    def body_line(line: str) -> None:
        """本文の行を足す。待っているログインの行があれば、この行(空でないとき)で区切りか本文かを決める(LOGIN の説明)。

        採っていないプロンプトの行でも、秘密の一覧のコマンドなら区切る(前のコマンドの本文に混ざると、表が AI に送られるため。
        ADR-0202 の 2026-12-25 の追記)。
        """
        nonlocal buf, pending_login, pending_password, cmd, pline
        secret = _other_secret_command(line)
        if secret is not None:
            flush()
            cmd, pline = secret, line
            return
        if pending_login is not None and line.strip():
            if _looks_like_prompt(line):
                # 別の機器のプロンプトの形: 今までどおり、ログインの行で区間を閉じ、後ろの行は新しい区間に入れる。
                # パスワードの語の行は捨てずに、新しい区間の先頭に残す(この行が打ち込んだ値のこともある)
                tail = buf[pending_login if pending_password else pending_login + 1 :]
                del buf[pending_login:]
                pending_login = None
                flush()
                buf = tail
            else:
                # コマンドの出力の中の行と見て、ログインの行を本文に残す
                pending_login = None
        buf.append(line)

    for line in lines:
        login = LOGIN.match(line.strip())
        if login:
            password = login.group(1).lower() == _PASSWORD_WORD
            if cmd is None or pending_login is not None:
                flush()
                if not password:
                    continue
            # コマンドのある区間の中の行と、区切った後のパスワードの語の行は、次の空でない行で決める
            pending_login, pending_password = len(buf), password
            buf.append(line)
            continue
        if hw_hosts is not None:
            hw_rest = _huawei_rest(line, hw_hosts)
            if hw_rest is not None:
                flush()
                pline = line
                dropped, c = strip_quiet_commands(_display_command(hw_rest), prompts)
                if c:
                    cmd, quiet = c, dropped or None
                continue
            if rule != "manual":
                body_line(line)
                continue
            # 手で渡された括弧だけのプロンプト(`[RTX1210]`・`[Expert@gw:0]`)は、Huawei の形でない行(`[RTX1210] > show …`)を
            # 今までどおり頭の一致で区切る(ほかの機種の結果を変えない)
        if f5_hosts is not None:
            f5_line = _f5_match(line)
            if f5_line is not None and f5_line[0] in f5_hosts:
                flush()
                pline = line
                dropped, c = strip_quiet_commands(_display_command(f5_line[2]), prompts)
                if c:
                    cmd, quiet = c, dropped or None
                continue
            if rule != "manual":
                body_line(line)
                continue
            # 手で渡された F5 の形のプロンプトは、F5 の形でない行(や別のホスト名の行)を今までどおり頭の一致で区切る(ほかの機種の結果を変えない)
        hit = next((p for p in by_length if line.startswith(p)), None)
        if hit is not None:
            flush()
            pline = line
            c = _strip_dollar(_display_command(line[len(hit) :]))
            if hit in do_mode_prompts or _bare_secret(_strip_do(c)):
                c = _strip_do(c)
            dropped, c = strip_quiet_commands(c, prompts)
            if c:
                cmd, quiet = c, dropped or None
            learn_hostname(line, c)
            continue
        mode = CONFIG_MODE_PROMPT.match(line)
        if mode and mode.group("host") in hosts:
            flush()
            pline = line
            c = _strip_dollar(_display_command(mode.group("rest")))
            c = _strip_do(c)
            dropped, c = strip_quiet_commands(c, prompts)
            if c:
                cmd, quiet = c, dropped or None
            learn_hostname(line, c)
            continue
        plain_rest = _plain_base_rest(line, bases_by_length)
        if plain_rest is not None:
            # 設定モードを抜けた通常のプロンプト(`Router# `・`Router> `。ADR-0209 決定7 の2)
            flush()
            pline = line
            c = _strip_dollar(_display_command(plain_rest))
            dropped, c = strip_quiet_commands(c, prompts)
            if c:
                cmd, quiet = c, dropped or None
            continue
        body_line(line)
    flush()

    # 各区間の後ろで最初にコマンドのある区間のコマンド(本文の有無は問わない。ADR-0237 決定1)
    next_commands: list[str | None] = [None] * len(sections)
    following: str | None = None
    for i in range(len(sections) - 1, -1, -1):
        next_commands[i] = following
        if sections[i][0]:
            following = sections[i][0]

    segments: list[Segment] = []
    silent: list[str] = []
    for index, (name, body, started, dropped) in enumerate(sections):
        pre, rest = _finish(body)
        if any(line.strip() for line in rest):
            segments.append(Segment(len(segments) + 1, name, pre, rest, len(rest), started, dropped))
        elif name and (_f5_keep_word(name) if f5_hosts is not None else _first_word(name)) in KEEP_EMPTY_COMMANDS:
            # 出力が空でも、見るためのコマンドの区間は残す(ADR-0201 決定4)。
            # ただし、次のコマンドが同じか語の途中で続くなら、Tab で補った跡なので残さない(ADR-0237 決定1)
            following_command = next_commands[index]
            if following_command is not None and _tab_remnant(name, following_command):
                continue
            segments.append(Segment(len(segments) + 1, name, pre, (), 0, started, dropped))
        elif name:
            silent.append(name)
    return SplitResult(prompts, source, tuple(segments), marks), tuple(silent)
