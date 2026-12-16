"""python -m driftpilot.cli で起動する。"""

import sys

# `batch --jobs N` の子プロセスとして起動されたときのための呼び出し(ADR-0291)。配る形（PyInstaller）でなければ呼ばない
# （multiprocessing を読まない。呼んでも何もしない関数なので、動きは同じ）
if getattr(sys, "frozen", False):
    import multiprocessing

    multiprocessing.freeze_support()

from driftpilot.cli import main  # noqa: E402

raise SystemExit(main())
