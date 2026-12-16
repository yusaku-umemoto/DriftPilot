"""exe のコマンド版（driftpilot-cli）の入口（ADR-0036）。`driftpilot` と同じ。"""

import sys

# 配る形（PyInstaller）で `driftpilot batch --jobs N` の子プロセスとして起動されたときは、ここで子プロセスの仕事をして終わる
# （ADR-0291）。配る形でなければ呼ばない（multiprocessing を読まない。呼んでも何もしない関数なので、動きは同じ）
if getattr(sys, "frozen", False):
    import multiprocessing

    multiprocessing.freeze_support()

from driftpilot.cli import main  # noqa: E402

sys.exit(main())
