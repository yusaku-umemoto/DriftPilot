# DriftPilot

[![最新の版](https://img.shields.io/github/v/release/yusaku-umemoto/DriftPilot?label=release)](https://github.com/yusaku-umemoto/DriftPilot/releases/latest)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
![Windows | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey)
![Python 3.14](https://img.shields.io/badge/python-3.14-blue)

**Cisco・FortiGate・Si-R の config を意味で比べ、パスワードを見せずに AI に変更を説明させるツールです。**

[English](README.md) · [手引き](docs/guide/ja/README.md) · [ダウンロード](#ダウンロード方法)

![左は手元の差分で、BGP のパスワードと SNMP のコミュニティ名がそのまま見える。右は AI が受け取る文で、秘密がそれぞれ <secret:N> に置き換わっている](docs/images/masking-demo.svg)

ネットワーク機器の config と show コマンドの出力を比べ、意味のある差分だけを取り出します。望めば、その差分の意味を AI に答えさせます。パスワード・鍵・SNMP のコミュニティ名は、手元を出る**前に** `<secret:N>` に置き換え、送る文の全体を先に見せます。

## なぜ DriftPilot か

- **ふつうの diff は雑音が多い:** 行の並べ替えやブロックの移動に、大事な ACL の 1 行が埋もれます。DriftPilot は config を読んで意味で比べ（構造化比較）、読めない部分は行の比較で補います
- **config をチャットに貼ると秘密が漏れる:** 送るのは差分だけです。公開している表で秘密をマスキングし、安全にマスキングできない行は送らず、毎回承認を求めます
- **通信しないで使える:** AI と更新の確かめを使わなければ、どこにも通信しません。AI は自分の API キー（OpenAI 互換・Anthropic）か手元の CLI で使います

## 2 分で試す

### 配布版で（Python は要りません）

1. [Releases](https://github.com/yusaku-umemoto/DriftPilot/releases/latest) から使う OS の分を取って開きます。Windows では、展開する前に zip の「許可する」に✔を入れてください（「[ダウンロード方法](#ダウンロード方法)」）。初めて開くときの警告は「[入れる](#入れる)」を見てください
2. 例の config を取ります: [`examples/cisco/before.cfg`](examples/cisco/before.cfg) と [`examples/cisco/after.cfg`](examples/cisco/after.cfg)
3. 2 つのファイルを DriftPilot の窓に落とします。比較が自動で始まります

上りのインターフェース・BGP のネイバー・ACL の行が増え、SNMP のコミュニティ名が変わったことが分かります。AI も通信も使いません。

### コマンドで

```bash
git clone https://github.com/yusaku-umemoto/DriftPilot.git
cd DriftPilot
python3.14 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/driftpilot compare examples/cisco/before.cfg examples/cisco/after.cfg
```

続けて、AI に送る文をそのまま見ます。送信はせず、API キーも要りません:

```bash
.venv/bin/driftpilot compare examples/cisco/before.cfg examples/cisco/after.cfg --mode raw --llm-dry-run
```

その中の変わった行:

```text
-    24   neighbor 203.0.113.1 password <secret:1>
+    29   neighbor 203.0.113.1 password <secret:2>
+    31   neighbor 198.51.100.1 remote-as 64501
+    32   neighbor 198.51.100.1 password <secret:3>
+    33   neighbor 198.51.100.1 description ISP-B
+    38   25 permit tcp 192.0.2.0 0.0.0.255 any eq 22
-    32  snmp-server community <secret:4> RO
+    41  snmp-server community <secret:5> RO
```

FortiGate と Si-R の例と、短い試し方は [`examples/`](examples/README.md) にあります。

## 画面

### 2 つの config を比べる

<img src="docs/images/gui-compare-ja.png" alt="DriftPilot の比較の窓。2 つの Cisco の config の差分を左右に並べて出している" width="800">

変更前と変更後のファイルを入れると（「**参照…**」「**貼り付け…**」、またはドラッグ＆ドロップ）、比較が自動で始まります。DriftPilot が機種を見分け、結果を 3 つのタブで出します。

- **構造化比較** — 行の位置ではなく意味（インターフェース・BGP のネイバー・ACL の行・SNMP など）で変わった所を出します
- **単純比較** — おなじみの左右に並べた行の差分です。写真は「差分のみ表示」にしたところです
- **構造化不可の行** — 構造として読めなかった行です。黙って捨てる行はありません

入力欄の「**＋**」の「**定型の質問**」（任意）で選ぶと、定型の質問が入力欄に入ります。送ると、秘密をマスキングした差分を設定した AI に送り、答えを結果の横に出します。今表示している差分について、自分の質問を打って聞くこともできます。

### 一括比較

<img src="docs/images/gui-batch-ja.png" alt="DriftPilot の一括比較の窓。富士通 Si-R・Cisco・FortiGate の 3 つの組を比べている" width="800">

「**一括比較…**」を開き、変更前のフォルダーと変更後のフォルダーを選んで「**実行**」を押します。ファイル名（または hostname）で組にし、組ごとに機種を見分けて（機種が混ざっていてもかまいません）、全部の組をまとめて比べます。

- どの機器が変わったか、差分がいくつあるかを一覧で見られます
- 組をダブルクリックする（または「**比較画面で開く**」）と、その組をくわしく見られます
- 結果の保存、HTML・CSV への書き出し、全部の組の要点を AI に聞くこともできます

### ログビューアー

<img src="docs/images/guide-log-viewer-ja.png" alt="DriftPilot のログビューアー。2 台分のログを、機器・コマンド・出力に分けて出している" width="800">

「**ログビューアー…**」を開くと、1 つの端末のログを機器ごと・コマンドごとに分けて読めます。探す、写す、機器ごとのファイルに分けることができ、AI に質問もできます（送る前にマスキングして、確認します）。

## できること

- **config の比較:** 次の機種の config を、行の並びではなく意味で比べます（構造化比較）。読めない部分は行の比較（単純比較）で補います
  - Cisco 系などの字下げの config（Cisco IOS・IOS-XE・NX-OS・IOS-XR・ASA、Arista EOS、HPE Aruba、Huawei VRP、NEC IX、アライドテレシス AW+ など）
  - FortiGate・FortiSwitch、富士通 Si-R、ヤマハ RTX、Juniper Junos、Palo Alto PAN-OS、Check Point Gaia、F5 BIG-IP
  - 読める量は機種で違います。ここに無い機種も、行の比較はできます
- **show の比較:** 機種（例: `cisco_ios`）を選ぶと、テンプレートがある show の出力（Cisco・Arista・Juniper・FortiGate・Si-R など。ntc-templates を使います）を表に読みます。インターフェース・隣接・経路などの行ごとに、変わった列だけを出します。表に出ない行が変わったときは、行の比較も出します。機種が「自動」のときと、テンプレートが無いときは、行で比べます
- **複数のコマンドが入ったログ:** 1 つのファイルに config と show がまとめて入っていても、コマンドごとに分けて比べます
- **一括比較:** 変更前と変更後のフォルダーを選ぶと、ファイル名や hostname で組にして、まとめて比べます
- **AI での解析（任意）:** 差分の要点と影響を AI に答えさせます。OpenAI 互換・Anthropic などの API、手元の CLI を使えます
- **ログビューアー:** 1 つの端末のログを、機器ごと・コマンドごとに分けて読めます
- **出力:** 結果を JSON・HTML・CSV で保存できます

## 秘密を守るしくみ

- AI に送るのは差分だけです。config の全文は、選んだときだけ送ります
- パスワード・鍵・コミュニティ名などは、送る前にマスキングします（`<secret:N>`）。同じ値は同じ番号になるので、AI は「パスワードが変わった」と言えます。マスキングできない形の行は送りません
- 送る前に、送る文の全体を見せて承認を求めます
- AI と更新の確かめを使わなければ、どこにも通信しません

マスキングのコードは `src/driftpilot/llm_analyzer/` にあります。誰でも確かめられます。`driftpilot mask-patterns` でマスキングの表の全体を出せます。

## ダウンロード方法

[Releases](https://github.com/yusaku-umemoto/DriftPilot/releases/latest) から、使う OS の分を取ってください。

| OS | ファイル | メモ |
|---|---|---|
| Windows 10 / 11（x64） | `DriftPilot-<版>-windows-x64.zip` | **先に zip の「許可する」に✔を入れ（下を見てください）**、それから展開して `DriftPilot.exe` を開きます。Windows 10 では WebView2 Runtime が要ることがあります |
| macOS（Apple シリコン） | `DriftPilot-<版>-macos-arm64.dmg` | `DriftPilot.app` を「アプリケーション」に入れて開きます |

### Windows では、展開する前に zip の「許可する」に✔を入れる

ブラウザで取ったファイルには、「インターネットから取った」印が付きます。印が付いたまま Windows の「すべて展開」で展開すると、中の全部のファイルにも印が付き、DriftPilot の画面が開きません（「画面の表示部品を使えません」、英語の画面では「Cannot use the display component: RuntimeError」）。展開する前に、次のようにしてください。

1. zip を右クリックして「**プロパティ**」を選びます。

   <img src="docs/images/unblock-zip-menu.png" alt="zip の右クリックのメニュー。下のほうにプロパティがある" width="240">

2. 「**全般**」タブの下の「セキュリティ: このファイルは他のコンピューターから取得したものです…」の「**許可する**」に✔を入れて、「**OK**」を押します。

   <img src="docs/images/unblock-zip-properties.png" alt="zip のプロパティの窓。セキュリティの許可するに✔が入っている" width="360">

3. zip を展開して（すべて展開）、`DriftPilot.exe` を開きます。

「許可する」が無いときは、印が付いていないので、そのまま展開して構いません。

もう展開してしまったときは、DriftPilot のフォルダーで PowerShell を開き、次を実行してから `DriftPilot.exe` を開き直してください。7-Zip や PowerShell の `Expand-Archive` で展開すると、印は引き継がれません。

```powershell
Get-ChildItem -Recurse -File | Unblock-File
```

## 入れる

### 配布版（Python は要りません）

「[ダウンロード方法](#ダウンロード方法)」のとおりに、使う OS の分を取ってください。

おすすめの置き場所（Pilot シリーズで共通の形です。ほかの Pilot のソフトが、設定しなくても DriftPilot を見つけられます）:

- **Windows:** zip を `PilotSeries\` のような 1 つのフォルダーに展開して、`PilotSeries\DriftPilot\DriftPilot.exe` になるようにします
- **Mac:** `DriftPilot.app` を `/Applications` に移します。設定は `~/Library/Application Support/DriftPilot/` に置かれます

署名をしていないので、初めて開くときに OS の警告が出ます。

- **Windows:** 「Windows によって PC が保護されました」→「詳細情報」→「実行」
- **Mac:** 「開発元を確認できない」→ システム設定の「プライバシーとセキュリティ」→「このまま開く」

Windows で「画面の表示部品を使えません」と出たら、ほとんどは Windows が展開したファイルを止めています。「[ダウンロード方法](#ダウンロード方法)」のとおりに印を外してください。ファイルが足りないときは、フォルダーを消して、PowerShell の `Expand-Archive` か 7-Zip で展開し直してください（[くわしく](docs/guide/ja/troubleshooting.md)）。

### ソースから

Python 3.14 が要ります。

```bash
git clone https://github.com/yusaku-umemoto/DriftPilot.git
cd DriftPilot
python3.14 -m venv .venv
.venv/bin/python -m pip install -e ".[gui,llm]"
.venv/bin/driftpilot gui
```

Windows では `.venv\Scripts\python.exe`・`.venv\Scripts\driftpilot.exe` に読み替えてください。`gui` は画面、`llm` は AI での解析のための追加です。コマンドでの比較は、これらが無くても動きます。

コマンドで比べる例:

```bash
driftpilot compare before.cfg after.cfg
driftpilot compare before.cfg after.cfg --format json --save result.json
driftpilot batch --pair-by-name before_dir after_dir --confirm
```

`driftpilot --help` で全部のコマンドを見られます。くわしくは [コマンドの手引き](docs/guide/ja/cli.md) を見てください。

### 設定の置き場所

- **Windows:** 展開したフォルダーの `settings\`。フォルダーの外には置きません（API キーを除く）
- **Mac:** `~/Library/Application Support/DriftPilot/`
- **API キー:** Windows は資格情報マネージャー、Mac はキーチェーン。設定画面の「削除…」で消せます
- **画面の色:** 設定画面の「表示」タブで、システム設定に合わせる・白モード・黒モードから選べます
- **言語:** 設定画面の「表示」タブ（英語の画面では「Settings…」→「Display」）で、English・日本語・システム設定に合わせる から選べます。既定は英語です。日本語にするには「日本語」を選んで保存し、DriftPilot を開き直してください

### 新しい版の確かめ

- 設定画面の「更新」タブの「更新を確かめる」で、GitHub に新しい版が出ているかを確かめます
- 既定では、ボタンを押したときだけ確かめます
- 「起動したときに新しい版を確かめる（自動アップデートチェック）」をオンにして保存すると、起動のたびに確かめ、新しい版があれば比較の画面の上に知らせます
- 送るのは DriftPilot の版だけです（config・設定・API キーは送りません）
- Windows の zip 版と Mac のアプリは、新しい版があれば「更新する」で取ってきて、署名を確かめてから入れ替えます（DriftPilot が一度閉じて、新しい版が開きます）
- 0.1.0 には更新の機能がありません。0.1.0 から 0.2.0 へは、配る物に入っている `はじめにお読みください.txt` の「■ 更新するとき」の手順で、手で入れ替えてください

## 状態

0.2.18（試用版）です。画面と出力の形は、これから変わることがあります。不具合や、うまく読めない config の例は [Issues](https://github.com/yusaku-umemoto/DriftPilot/issues) へどうぞ。実在のアドレス・ホスト名・秘密は、例の値に置き換えてから貼ってください。

## ライセンス

[Apache License 2.0](LICENSE)。配布版に同梱している部品のライセンスは、配布版の中の `THIRD_PARTY_LICENSES.txt` にあります。

キャラクターの絵・アイコンと、キャラクターの名前（Rudy・Mirarin・Pyunta）は、Apache License の対象ではありません。DriftPilot と一緒に、変えずに配ることはできますが、変えること、ほかの物に使うことはできません。詳しくは [NOTICE](NOTICE) にあります。
