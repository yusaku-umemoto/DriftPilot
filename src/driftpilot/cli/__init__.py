"""コマンドラインの入口(REQ-06 / REQ-13)。`driftpilot compare <変更前> <変更後>` など。本体は cli/commands.py。

ここは、比較の部品(core・diff_engine。読み込むときに ntc_templates や hier_config を読む)を読まない。
自己診断の `driftpilot selfcheck`(REQ-38 / ADR-0036 決定6)は、本体を読まずに cli/selfcheck.py へ渡す。
部品やその版の情報が欠けていて本体を読み込めない exe でも、自己診断の結果と終了コード 1 を返すため。
引数が `--version` だけのときも、本体を読まずに版の 1 行を出す(起動を速くするため。文は本体と同じ)。
引数が `gui` だけのときも、本体と比較の部品を読まずに gui_web.main へ入る(窓を先に出すため。ADR-0290。_gui_only)。
selfcheck 以外は本体の main に渡す。`from driftpilot.cli import EXIT_ERROR` などは、本体の名前をそのまま返す。
"""

import importlib
import sys
from typing import Any

SELFCHECK = "selfcheck"
VERSION = "--version"
GUI = "gui"
EXIT_INTERRUPTED = 130  # Ctrl+C(シェルの決まり。128 + SIGINT。本体の cli/commands.py の EXIT_INTERRUPTED と同じ)


def main(argv: list[str] | None = None) -> int:
    """コマンドを実行して終了コードを返す(selfcheck は cli/selfcheck.py、`--version` だけはここ、それ以外は cli/commands.py の main)。"""
    args = sys.argv[1:] if argv is None else list(argv)
    if args[:1] == [SELFCHECK]:  # 全体の引数は -h と --version だけなので、selfcheck は必ず先頭に来る
        from driftpilot.cli.selfcheck import main as selfcheck_main

        return selfcheck_main(args[1:])
    if args == [VERSION]:
        code = _version_only()
        if code is not None:
            return code
    if args == [GUI]:
        code = _gui_only(args)
        if code is not None:
            return code
    from driftpilot.cli.commands import main as commands_main

    return commands_main(args)


def _gui_only(args: list[str]) -> int | None:
    """引数が `gui` だけのとき、本体(cli/commands.py)を読まずに画面へ入る(窓を出すまでを速くするため。ADR-0290 決定1)。

    本体の main と同じことをする: 出力の設定(表せない文字を `\\u3042` の形にする)・閉じたパイプは黙って 2・Ctrl+C は 130・
    想定外の例外は本体の _report_internal で型の名前だけ(2)・ValueError と CliError は本体と同じ文で 2。
    本体は例外のときだけ読む。pywebview が無いときは None を返し、本体の道(案内の文と終了コードが同じになる)に渡す。
    `gui -h` や余分な引数は、ヘルプとエラーの文が全体の引数の表から作られるので、今のとおり本体の道に渡す(呼ばれない)。
    """
    from driftpilot import gui_web

    if not gui_web.available():
        return None
    for stream in (sys.stdout, sys.stderr):  # 本体の _prepare_streams と同じ
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="backslashreplace")
        except (ValueError, OSError, TypeError):
            pass
    try:
        return gui_web.main()
    except BrokenPipeError:
        from driftpilot.cli import commands

        commands._silence_stdout()
        return commands.EXIT_ERROR
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 — 本体の main と同じ最後の受け皿
        from driftpilot.cli import commands

        if isinstance(exc, (commands.CliError, ValueError)):
            print(f"{commands.CLI_ERROR_PREFIX}{commands.visible(str(exc))}", file=sys.stderr)
            return commands.EXIT_ERROR
        return commands._report_internal(exc, args)


def _version_only() -> int | None:
    """引数が `--version` だけのとき、本体を読まずに版の 1 行を出して 0 を返す(起動を速くするため)。

    文は本体(cli/commands.py の build_parser)と同じ messages.version_line と driftpilot.__version__ で作る。
    argparse は版の文を端末の幅 − 2(最低 11)で折り返し、空白の並びを 1 つにまとめて前後を落とし、`%(prog)` を置き換える。
    本体は出す前に、表せない文字を `\\u3042` の形にする設定を標準出力に当てる(_prepare_streams)。
    そのどれかで文が変わりうるとき(ASCII でない文字を含むときも)は None を返し、本体の道(argparse)で出す
    (出力を 1 文字も変えないため)。書き方も argparse に合わせる(標準出力が無ければ標準エラー、書けなくても止まらない)。
    """
    import shutil

    from driftpilot import __version__
    from driftpilot.messages import version_line

    line = version_line(__version__)
    if "%(prog)" in line or not line.isascii() or line != " ".join(line.split()):
        return None
    if len(line) > max(shutil.get_terminal_size().columns - 2, 11):
        return None
    stream = sys.stdout or sys.stderr
    try:
        stream.write(line + "\n")
    except (AttributeError, OSError):
        pass
    return 0


def __getattr__(name: str) -> Any:
    """本体(cli/commands.py)の名前を、`driftpilot.cli` の名前としても使えるようにする(初めて使うときに本体を読む)。"""
    if name.startswith("__"):  # 道具が調べる特別な名前では本体を読まない
        raise AttributeError(name)
    # `from driftpilot.cli import commands` と書くと、この関数がまた呼ばれる
    commands = importlib.import_module("driftpilot.cli.commands")
    return getattr(commands, name)
