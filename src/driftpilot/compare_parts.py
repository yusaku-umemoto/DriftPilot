"""比較の部品の、読み込みの順(ADR-0290 決定3・5)。何も読み込まない(関数の中で読む)。

config_parser と diff_engine のパッケージは、中の部品どうしが輪になって読み合っている(1 つのスレッドなら、読み込み途中の
部品を先に使うことで抜けられる)。窓が出た後の先読み(gui_web/app.py の warm_up)がそのパッケージを読んでいる最中に、
操作の側が中の部品(config_parser.platforms・config_parser.gaia・diff_engine.show など)から入ると、2 つのスレッドが輪の
別の所から入って互いに待ち合い、Python が行き詰まりを検出して例外(_DeadlockError)を出す。さらに、読み込み途中の部品が
パッケージから抜けたまま残ることがある。

パッケージから入れば、後から来たスレッドは、先に読んでいるスレッドの読み込みが終わるまで待ち、その後で進む(Python の
import の仕組みによる待ち)。そこで、操作の側が config_parser・diff_engine の中の部品を関数の中で読む前に、必ずここの関数で
パッケージを先に読む。パッケージが読み込み済みなら何もしない(すぐ戻る)。
"""


def config_parser_first() -> None:
    """driftpilot.config_parser のパッケージを先に読む(先読み中なら、読み終わるまで待つ)。"""
    import driftpilot.config_parser  # noqa: F401


def diff_engine_first() -> None:
    """driftpilot.diff_engine のパッケージを先に読む(先読み中なら、読み終わるまで待つ)。"""
    import driftpilot.diff_engine  # noqa: F401


def package_first(module_name: str) -> None:
    """module_name(driftpilot.config_parser・driftpilot.diff_engine の中の部品の名前)のパッケージを先に読む。ほかの名前は何もしない。"""
    if module_name.startswith("driftpilot.config_parser."):
        config_parser_first()
    elif module_name.startswith("driftpilot.diff_engine."):
        diff_engine_first()
