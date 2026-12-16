# -*- mode: python ; coding: utf-8 -*-
"""DriftPilot の exe（ADR-0036）。PyInstaller のフォルダー形式で、画面版とコマンド版を1つのフォルダーに入れる。

使い方（リポジトリの直下で。driftpilot を [gui,llm] つきで入れた環境から）:
    pyinstaller --noconfirm packaging/DriftPilot.spec

できるもの:
    Windows: dist/DriftPilot/DriftPilot.exe（画面。コンソールの窓を出さない）と driftpilot-cli.exe（コマンド）
    Mac:     dist/DriftPilot.app（画面）。コマンド版は DriftPilot.app/Contents/MacOS/driftpilot-cli

名前を大文字・小文字の違いだけにしない（Mac も Windows も区別しないのでぶつかる。ADR-0036 決定3）。
アイコンは packaging/icons/（ADR-0173）。
"""

import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

from driftpilot import __version__

HERE = SPECPATH  # この spec のあるフォルダー（packaging/）
ICONS = f"{HERE}/icons"
ICON_WINDOWS = f"{ICONS}/DriftPilot.ico"   # Windows の exe（ADR-0173 決定5）
ICON_MAC = f"{ICONS}/DriftPilot.icns"      # Mac の .app（ADR-0173 決定5）

# 同梱するデータ（ADR-0036 決定4）。driftpilot の表と、show の読み取りのテンプレート。
# pywebview の画面の static/（REQ-103）も、pyproject.toml の package-data に書いたので collect_data_files("driftpilot") で入る
datas = collect_data_files("driftpilot") + collect_data_files("ntc_templates")
# Mac のマイクの許可の理由(ADR-0233 決定7)。英語は下の BUNDLE の info_plist(NSMicrophoneUsageDescription)に、
# 日本語は ja.lproj/InfoPlist.strings に入れる(datas の行き先 "ja.lproj" は、PyInstaller 6 の .app では Contents/Resources の下になる。
# ビルドで入ったかは窓での確かめの手順に書いた)
if sys.platform == "darwin":
    datas += [(f"{HERE}/mac/ja.lproj/InfoPlist.strings", "ja.lproj")]
# 起動時に自分の版を読む部品があるので、版の情報（メタデータ）も入れる（試しのビルドで ntc_templates が起動しなかった）
# pywebview は selfcheck が版を読む（webview に __version__ が無い。REQ-103）
for dist in ("keyring", "ntc_templates", "driftpilot", "hier_config", "textfsm", "openai", "pywebview"):
    datas += copy_metadata(dist)
# keyring は使う保管庫の部品を後から探すので、明示して入れる
hiddenimports = collect_submodules("keyring")
# pywebview の画面（driftpilot.gui_web と webview。REQ-103）は、画面版の解析では gui_main.py の先頭の import から、
# コマンド版の解析では CLI と selfcheck の関数の中の import から入る（REQ-107）。
# pywebview の部品（js/、Windows の WebView2 の DLL）は、pywebview 自身の PyInstaller の設定（hook-webview.py）で入る


# 配る物に入れない部品。ntc_templates/__init__.py は `from importlib import metadata` を先に試し、
# 失敗したとき（Python 3.8 より前）だけ importlib_metadata を使う。Python 3.14 では使わないが、PyInstaller は
# 文を見て importlib_metadata と、それを引く setuptools・pkg_resources（とその _vendor）まで入れてしまう
# importlib_metadata はここに書かない: PyInstaller が setuptools の中の同じ名前の部品の別名にしようとして ValueError で止まる
# (2026-12-17)。setuptools を外せば、importlib_metadata も入らない
EXCLUDES = ["setuptools", "pkg_resources"]


def analysis(script):
    return Analysis(
        [f"{HERE}/{script}"],
        datas=datas,
        hiddenimports=hiddenimports,
        excludes=EXCLUDES,
        noarchive=False,
    )


def windows_version_info(file_name):
    """Windows の exe の「詳細」タブに出る版の情報。Windows のときだけ作る（Mac のビルドには影響しない）。"""
    if sys.platform != "win32":
        return None
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )

    numbers = [int(part) for part in __version__.split(".")[:3] if part.isdigit()]
    quad = tuple((numbers + [0, 0, 0, 0])[:4])
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=quad, prodvers=quad, mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
        kids=[
            StringFileInfo([StringTable("041104b0", [
                StringStruct("CompanyName", "DriftPilot"),
                StringStruct("FileDescription", "DriftPilot"),
                StringStruct("FileVersion", __version__),
                StringStruct("InternalName", file_name),
                StringStruct("LegalCopyright", "Copyright 2026 Yusaku Umemoto"),
                StringStruct("OriginalFilename", f"{file_name}.exe"),
                StringStruct("ProductName", "DriftPilot"),
                StringStruct("ProductVersion", __version__),
            ])]),
            VarFileInfo([VarStruct("Translation", [0x0411, 1200])]),
        ],
    )


gui = analysis("gui_main.py")
cli = analysis("cli_main.py")

gui_exe = EXE(
    PYZ(gui.pure),
    gui.scripts,
    [],
    exclude_binaries=True,
    name="DriftPilot",
    console=False,  # 画面版はコンソールの窓を出さない
    version=windows_version_info("DriftPilot"),
    # Mac の EXE にアイコンを渡すと、PyInstaller が Pillow で変換しようとして止まる。Mac は BUNDLE で付ける
    icon=ICON_WINDOWS if sys.platform == "win32" else None,
)
cli_exe = EXE(
    PYZ(cli.pure),
    cli.scripts,
    [],
    exclude_binaries=True,
    name="driftpilot-cli",
    console=True,
    version=windows_version_info("driftpilot-cli"),
    icon=ICON_WINDOWS if sys.platform == "win32" else None,
)

# 部品は2つの実行ファイルで共有する（2つに分けると大きさが倍になる。ADR-0036 決定3）
coll = COLLECT(
    gui_exe, gui.binaries, gui.datas,
    cli_exe, cli.binaries, cli.datas,
    name="DriftPilot",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="DriftPilot.app",
        bundle_identifier="io.github.yusaku-umemoto.driftpilot",
        icon=ICON_MAC,
        version=__version__,  # Finder の「情報を見る」に出る版（CFBundleShortVersionString）。渡さないと 0.0.0 になる
        # マイクの許可の理由(ADR-0233 決定7 / REQ-341)。録音は PartsPilot の子プロセスが行うが、許可は DriftPilot のものとして扱われる。
        # 日本語の文は packaging/mac/ja.lproj/InfoPlist.strings(上の datas で入れる)
        info_plist={
            "NSMicrophoneUsageDescription": "DriftPilot uses the microphone for voice input in the AI chat (recorded by PartsPilot).",
        },
    )
