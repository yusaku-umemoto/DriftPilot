"""機種の名前の写し(ADR-0290 決定1)。何も import しない。

GUI の最初の画面(`state()`)は機種の選択肢と「自動」の値を返すが、その元(config_parser/platforms.py の CONFIG_PLATFORMS・
config_parser/family_hint.py の AUTO_PLATFORM)を読むと hier_config・pydantic まで読まれ、窓が出るのが遅れる。
そこで、窓までに必要な名前だけをここに写す。
元と同じことは tests/test_req440_gui_startup_deferred_load.py が確かめる。機種を足したら元とここの両方を直す(食い違えばテストが落ちる)。
"""

# 機種を中身から決める指定(config_parser/family_hint.py の AUTO_PLATFORM。ADR-0151)
AUTO_PLATFORM = "auto"
# 利用者が選べる config の系統(config_parser/platforms.py の CONFIG_PLATFORMS。名前の昇順)
CONFIG_PLATFORMS: tuple[str, ...] = (
    "checkpoint_gaia",
    "f5_bigip",
    "fortinet",
    "fujitsu_sir",
    "juniper_junos",
    "paloalto_panos",
    "yamaha",
)
