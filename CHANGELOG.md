# 変更の記録 / Changelog

版の付け方は `MAJOR.MINOR.PATCH`。0.x の間は、出すたびに PATCH を上げます（0.2.0 → 0.2.1 → 0.2.2 …）。大きな区切りのときだけ MINOR を上げます。

## 0.2.18

- **安全の直し:** 端末のログに、認証を試すコマンド（Cisco の `test aaa group … <利用者> <パスワード> legacy`、FortiGate の `diagnose test authserver …`、Huawei の `test-aaa …`）を打った行があると、打ったパスワードがマスキングされずに AI に送る文に出ることがありました。パスワードの語をマスキングし、並びの違う行は行ごと送らないようにしました。この形のログを 0.2.17 以前で AI に送ったことがあれば、そのパスワードを変えることをおすすめします / **Security fix:** When a terminal log contained a typed authentication test command (Cisco `test aaa group … <user> <password> legacy`, FortiGate `diagnose test authserver …`, Huawei `test-aaa …`), the typed password could appear unmasked in text sent to AI. The password word is now masked, and lines with a different word order are not sent at all. If you sent logs of this form to AI with 0.2.17 or earlier, we recommend changing those passwords
- **安全の直し:** 秘密の一覧を出すコマンド（`show crypto isakmp key` など）がログに 1 回だけあり、ほかにプロンプトの行が無いとき、その表の本文が AI に送る文に出ることがありました（`sh` と略した形や、種類が config のとき）。この形でも本文を送らないようにしました。あわせて、マスキングした HTML・CSV の書き出しにも、秘密の一覧のコマンドの本文を書かないようにしました（今までは値が出ていました）。この形のログを 0.2.17 以前で AI に送ったことがあれば、その鍵を変えることをおすすめします / **Security fix:** When a log contained a command that lists secrets (such as `show crypto isakmp key`) only once and had no other prompt lines, the body of that table could appear in text sent to AI (with the abbreviated `sh`, or when the kind was config). The body is no longer sent in this form either. Masked HTML and CSV exports also no longer contain the body of a command that lists secrets (the values appeared there before). If you sent logs of this form to AI with 0.2.17 or earlier, we recommend changing those keys
- **比較の直し:** 1 つのログに複数の機器があると、2 台目からの出力が 1 台目の最後のコマンドに混ざり、正しく比べられませんでした。機器ごとに分けてからコマンドに分け、同じ名前の機器どうしで比べるようにしました。片側にしかない機器も結果に出ます。同じ名前の 2 台と、プロンプトの無いログは分けられません。機器が 1 台のログの結果は変わりません / **Comparison fix:** When one log contained several devices, output from the second device onward was mixed into the last command of the first one and was not compared correctly. The log is now split by device and then by command, and devices with the same name are compared with each other. A device that appears on only one side is shown too. Two devices with the same name, and logs without prompts, cannot be split. Results for single-device logs are unchanged
- **比較の直し:** `# ` で始まるコメント行の多いファイル（Linux の設定ファイルなど）で、コメント行がコマンドとして区切られていました。分けないようにしました / **Comparison fix:** In files with many comment lines starting with `# ` (such as Linux configuration files), comment lines were split off as commands. They no longer are
- **変わった動き:** ホスト名の無いプロンプト（`# `・`> ` など）のログは、`show` などの見るコマンドの行があるときに分けます。設定ファイルらしい行（`#Port 22` のような行や、文章のコメント）があるファイルは、見るコマンドの行が半分以上のときだけ分けます。分かれないときは `--prompt '# '` を指定してください / **Behavior change:** Logs whose prompts have no host name (`# `, `> ` and so on) are split when they contain lines with a viewing command such as `show`. Files that look like configuration files (lines such as `#Port 22`, or comments written as sentences) are split only when at least half of those lines are viewing commands. Use `--prompt '# '` if a log is not split
- **変わった動き:** 複数の機器のログでは、区間の番号が今までと変わります。CLI の出力・AI に送る文・保存・HTML に機器の名前が付き、CSV は最後に「機器」の列が増えます。JSON には `device`・`devices` が増えます / **Behavior change:** For logs with several devices, segment numbers differ from before. Device names are added to CLI output, text sent to AI, saved results and HTML exports, and CSV exports get a "Device" column at the end. JSON output gets `device` and `devices`
- 複数の機器のログで、出力の無いコマンド（設定の打ち込みなど）だけの機器は、「（出力の無いコマンド）」の区間として比べます。この区間の本文は AI に送らず、マスキングした出力にも書きません / In logs with several devices, a device where only commands without output were typed (such as configuration commands) is compared as a "(commands with no output)" section. The body of this section is not sent to AI and is not written to masked exports
- 複数の機器のログでは、左の一覧が「機器 → コマンド」の 2 段になります。見出しで開閉でき、「AI に送る」を機器ごとに付け外しできます / For logs with several devices, the left list now has two levels, device and command. You can collapse each device and check or clear "send to AI" for a whole device
- 比較の画面がタブになりました。違うファイルの組を最大 20 組並べて持てます。結果・絞り込み・AI の会話・添付はタブごとです。キーは ⌘T・⌘W・⌃Tab（Windows は Ctrl+T・Ctrl+W・Ctrl+Tab）です。同じ名前のタブは、2 つ目から「R9 (2)」のように番号が付きます / The compare window now has tabs. You can keep up to 20 file pairs side by side, each with its own results, filters, AI conversation and attachments. Shortcuts: ⌘T, ⌘W, ⌃Tab (Ctrl+T, Ctrl+W, Ctrl+Tab on Windows). Tabs with the same name are numbered from the second one, such as "R9 (2)"
- あるタブで比較中や AI の返事待ちでも、ほかのタブを使えます。比較は順番に 1 つずつ、AI の送信は同時に 3 つまで（CLI の接続は 1 つずつ）です / You can keep using other tabs while one is comparing or waiting for the AI. Comparisons run one at a time; up to three AI requests run at once (one at a time for CLI connections)
- 比較の窓に変更前と変更後のフォルダー 2 つを落とすと、同じ名前のファイルを組にしてタブで開きます。この場合は自動では AI に送りません。一括比較の「比較画面で開く」と「保存した結果を開く…」も、今の結果を残してタブで開きます / Dropping a "before" folder and an "after" folder on the compare window opens each pair of same-named files in its own tab. Nothing is sent to AI automatically from these tabs. "Open in compare window" in batch compare and "Open saved result…" now open in a tab and keep your current result
- AI の欄の「ほかのタブも送る ▾」で、ほかのタブの差分を一緒に送れます。変更後の全文も選べます。ほかのタブの会話と添付は送りません。足すときは必ず送る前の確認が出て、秘密の値は今のタブと同じようにマスキングします。足したタブの差分が上限で省かれたときと、送れない行があるときは、確認の注記にタブの名前を付けて出します。保存すると、足した差分も保存に入ります（0.2.16 以前では開けません） / "Also send other tabs ▾" in the AI area sends the differences of other tabs together with the current one, optionally with the full "after" text. Their conversations and attachments are not sent. A confirmation is always shown first, and secret values are masked as for the current tab. When differences of an added tab are left out by the limit, or lines cannot be sent, the notes in the confirmation say so with the tab name. Saved results include the added differences (versions 0.2.16 and earlier cannot open them)
- 設定の窓で単純比較の「いつも効く設定」を保存したとき、比べ直すのは今見ているタブだけです。ほかのタブには「比べ直す」のボタンが出て、押すまで結果と AI の会話は残ります / When you save the always-applied raw compare settings in the settings window, only the tab in front is compared again. Other tabs show a "Compare again" button, and keep their results and AI conversation until you press it
- Mac で、AI の欄の「＋」（添付と定型の質問）のボタンの絵が見えないのを直しました / Fixed the icon of the **+** button (attachments and prepared questions) in the AI area not showing on Mac

## 0.2.17

- **安全の直し:** 端末のログで、`Password:` だけの行の次の行に打ち込んだパスワードが見えているとき、その値がマスキングされずに AI に送る文に出ることがありました（ログの頭・入り直し・コマンドの出力の途中）。この版で、`Password:` の行を捨てずに残し、次の行を送らないようにしました。この形のログを 0.2.16 以前で AI に送ったことがあれば、そのパスワードを変えることをおすすめします / **Security fix:** In terminal logs, when the typed password was visible on the line after a bare `Password:` line, the value could appear unmasked in text sent to AI (at the start of a log, after a re-login, or in the middle of a command's output). The `Password:` line is now kept and the next line is not sent. If you sent logs of this form to AI with 0.2.16 or earlier, we recommend changing those passwords
- **比較の直し:** コマンドの出力の途中に `Password:`・`Username:`・`Login:` だけの行があると、そこから後ろを比べずに「差分なし」になることがありました。次の行を見て、本文なら続けて比べるようにしました / **Comparison fix:** A bare `Password:`, `Username:` or `Login:` line in the middle of a command's output could end the comparison there and report "No differences". The next line is now checked, and the output is compared to its end when it is body text
- **比較の直し:** 先頭の列が 1 ずつ増える表（番号の列）を、道具の付けた行番号と見て番号を消していました。1 から始まるか、行番号の形（右寄せ・`:`・`|`・タブ）のときだけ外します / **Comparison fix:** A table whose first column counts up by one was treated as tool line numbers and the numbers were removed. They are now removed only when they start at 1 or have a line-number shape (right-aligned, `:`, `|` or tab)
- **変わった動き:** `driftpilot batch` は、片側にしかないファイルがあると、ほかが差分なしでも終了コード `1` を返し、集計の後に片側だけの数を出します（今までは `0`）。Ctrl+C で止めたときは `130` を返します（今までは `1` か `2`）。要約の JSON に `before_only_count`・`after_only_count` を足しました / **Behavior change:** `driftpilot batch` now returns exit code `1` when a file exists on only one side, even if every pair has no differences, and shows the number of one-sided files after the totals (it returned `0` before). Stopping with Ctrl+C returns `130` (it was `1` or `2`). The summary JSON has new `before_only_count` and `after_only_count` fields
- 単純比較で、変わった行が多い（50 行以上）ときの比較を速くしました（ある入力で 8.6 秒 → 0.1 秒）。変わった行が 50 行未満の比較の結果は変わりません。変更の多い比較では、差分の行の出方が変わることがあります / Raw compare is now much faster when many lines change (50 or more), e.g. 8.6 s → 0.1 s on one input. Results for comparisons with fewer than 50 changed lines are unchanged. When many lines change, the diff may be laid out differently
- 更新の入れ替えを、途中で止まっても古い版か新しい版に戻れる手順にしました。新しい中身を隣に写して確かめてから、名前の変更だけで入れ替えます。止まった跡は、次の起動か次の更新で片づけます。始める前に空きも確かめます / The update swap can now recover to the old or the new version if it is interrupted. The new files are copied next to the app and checked first, then swapped by renaming only. An interrupted swap is resolved at the next start or the next update. Free space is checked before starting
- 「足した差分」のある保存は、版 `2` で書きます。0.2.16 までの版では開けません（「版が違う」と出ます）。ほかの保存は今までどおり古い版でも開けます / Saved results that contain an added diff are written as version `2`. Versions up to 0.2.16 cannot open them (they report a version mismatch). Other saved results still open in older versions
- 新しい版と古い版で同じ設定を使っても、接続とプロンプトの設定の知らない項目が消えないようにしました。今の版が知らない形式の接続は、一覧に出さずにそのまま残します / Connection and prompt settings keep items this version does not know when the file is rewritten, so using an older and a newer version on the same settings no longer loses them. A connection of an unknown format is kept as it is and not listed
- 配る物の `THIRD_PARTY_LICENSES.txt` に、部品のライセンスの本文が入っていなかったのを直しました（0.2.16 までは本文の欄が `UNKNOWN` でした）。キャラクターの絵・アイコン・名前の扱いを `NOTICE` と README に書きました / Fixed `THIRD_PARTY_LICENSES.txt` in the distributions, which did not contain the license texts (the text fields were `UNKNOWN` up to 0.2.16). The terms for the character artwork, icons and names are now in `NOTICE` and the README
- 変わった動き: 「秘密語をマスキングして送る」を外したときは、見えない文字のある行と証明書・鍵の塊も止めずに、全部そのまま AI に送ります（今までは送っていませんでした）。自分で書いた質問とプロンプトは、マスキングする・しないを問わず、秘密の語があっても止めずに書いたとおりに送ります。質問に秘密の値を書かないでください。既定のマスキングは今までどおりです / Behavior change: when "Mask secret words when sending" is cleared, nothing is held back: lines with invisible characters and certificate/key blocks are now sent as they are too (they were not sent before). Questions and prompts you write yourself are sent as written, with masking on or off, even if they contain secret words, so do not put secret values in a question. Masking of configs (the default) is unchanged
- 比較の窓の AI の欄を作り直しました。添付と定型の質問は入力欄の「＋」に、「差分＋全文を送る」「秘密語をマスキングして送る」は「送信設定」に入りました。送るボタンは 1 つで、確認が出るときは「送信内容を確認 →」、すぐ送るときは「送信 →」です。会話の途中で別の行やタブについて聞くと、その差分を足して、同じ会話のまま続けます / The AI area in the compare window is redesigned. Attachments and prepared questions are in the **+** menu of the input box, and "Send differences + full text" and "Mask secret words when sending" are under "Send settings". There is one send button: "Review what is sent →" when a confirmation comes first, "Send →" when it is sent right away. Asking about another row or tab during a conversation adds that difference and continues the same conversation
- AI に送る前の確認を、質問・指示・差分のカード・添付に分けて見せるようにしました。差分の部分も、この 1 回だけ「テキストで編集」で直せます / The confirmation before sending now shows the question, instructions, differences (as cards) and attachments separately. The differences can also be edited for this send only with "Edit as text"
- 単純比較の表でも、行を右クリックして「同じ変更を隠す」「同じ変更だけ表示」を選べるようにしました。「戻す」で元に戻ります。比較の結果・保存・出力は変わりません / In the simple compare table you can now right-click a row and choose "Hide the same change" or "Show only the same change". "Show all" puts the rows back. The result, saved files and exports do not change
- 100 ページを超える PDF の添付は、差分のコマンドに関係するページだけ（最大 30 ページ）を手元で選んで送ります。「送るページ」の欄で、自分で決めることもできます / For PDF attachments over 100 pages, only the pages related to the commands in the differences (up to 30) are picked on your computer and sent. You can also enter the pages yourself in "Pages to send"
- 構造化比較の「要約」から「注意して見る」の組をなくし、一覧の文に秘密の値を書かないようにしました / The structured compare "Summary" no longer has the "Needs attention" group, and its sentences no longer contain secret values
- 画面・CLI・手引きの日本語の「伏せる」を「マスキング」にそろえました / Japanese wording for masking is now consistent in the app, the CLI and the guide
- AI の接続テストで、接続先が別の URL へ転送（3xx）したときに、その理由と確かめる欄を出すようにしました / The AI connection test now explains when the server redirects (3xx) to another URL, and which field to check
- 起動を速くしました。窓を先に出し、比較の部品は後から読みます。一括比較・大きなログの比較・探す・AI の答えの表示も速くしました / Faster startup: the window opens first and the compare engine loads after it. Batch compare, large logs, search and showing AI answers are faster too
- `driftpilot batch` に `--jobs N` を足しました。N 組まで同時に比べます（既定は 1 組ずつ。出る物は同じです） / Added `--jobs N` to `driftpilot batch`, which compares up to N pairs at the same time (default: one at a time; the output is the same)

## 0.2.16

- **安全の直し:** 0.2.15 まで、Cisco ASA の `username <名前> password <値> encrypted`（`pbkdf2`・`nt-encrypted`・`mschap` も。値が先で方式が後の形で、後ろに `privilege` が続かない行）で、パスワードの値（暗号化された値）が伏せられずに AI に送る文と出力に出ていました。空白のある平文のパスワード（`enable password <語1> <語2>`・`username <名前> password <語1> <語2>`）も、1 語目が同じように出ていました（Cisco 系）。構造化比較が値を「型」の欄に入れ、型の欄は伏せない欄だったためです。AI に送る文・伏せた HTML と CSV・`pilot-call` の伏せた一覧など、21 の出口のうち 14 に出ていました。この版で、型の欄に決まった語（`5`・`9`・`sha512`・`encrypted` など）でない値が入ったときは伏せるようにしました。0.2.15 以前で、この形の config を比べて AI に送った・伏せた出力を人に渡したことがあれば、そのパスワードを変えることをおすすめします / **Security fix:** Up to 0.2.15, on Cisco ASA, the password value (the encrypted value) in `username <name> password <value> encrypted` (also `pbkdf2`, `nt-encrypted` and `mschap`; the form with the value first and the method after, with no `privilege` following) was not masked in text sent to AI and in exports. For plain-text passwords containing a space (`enable password <word1> <word2>`, `username <name> password <word1> <word2>`, Cisco family), the first word was exposed the same way. The structured comparison put the value in the "type" field, which was not masked. It appeared in 14 of 21 outputs, including text sent to AI, masked HTML and CSV exports, and the masked list of `pilot-call`. This version masks the type field when it holds anything other than a known type word (`5`, `9`, `sha512`, `encrypted` and so on). If you compared configs in these forms and sent them to AI, or gave masked exports to others, with 0.2.15 or earlier, we recommend changing those passwords
- **安全の直し:** 秘密の語の無い秘密の行を、AI に送らないか、値を伏せて送るようにしました。今までは値がそのまま送られていました / **Security fix:** Secret lines that contain no secret keyword are now not sent to AI, or are sent with the value masked. These values were sent as they were before
  - VRRP の認証: NX-OS の `vrrp <番号>` の下、IOS の `vrrp <番号> address-family ipv4|ipv6` の下、IOS-XR の `vrrp <番号>` の下の `authentication text <値>`・`authentication <値>`、Arista の `vrrp <番号> peer authentication <値>`（値を伏せて送る。値の後ろに語が続く形などは送らない） / VRRP authentication under `vrrp <n>` (NX-OS, IOS-XR), under `vrrp <n> address-family ipv4|ipv6` (IOS), and Arista `vrrp <n> peer authentication <value>` (the value is masked; forms with words after the value are not sent)
  - SNMPv3 の通知先の利用者の名前: `snmp-server host <宛先> version 3 auth|priv|noauth <利用者>`（名前を伏せて送る。IOS-XR の `snmp-server vrf` の中の形は送らない） / SNMPv3 notification user names in `snmp-server host <target> version 3 auth|priv|noauth <user>` (the name is masked; the IOS-XR form inside `snmp-server vrf` is not sent)
  - 引用符の中に空白のあるコミュニティ名（`snmp-server community "<語> <語>" RO` など。2 語目が残っていました。送らない） / Community names with a space inside quotes (the second word was left; now not sent)
  - Cisco の EIGRP の名前つきの形の `authentication mode hmac-sha-256 <値>`、NX-OS の `bfd authentication keyed-sha1 key-id <番号> hex-key <値>`、手で入れる IPsec の `set session-key …`、Huawei の `authentication-mode hmac-sha256 <値>` などの `cipher`・`plain` を書かない形・`ntp-service authentication-keyid …`・`sa authentication-hex|encryption-hex …`・`nhrp authentication …`、ヤマハの `snmpv2c host <アドレス> <コミュニティ>`・`mobile pin code …`・`external-memory … filename <名前> <パスワード>`・`yno access code …`（送らない） / Cisco EIGRP named-mode `authentication mode hmac-sha-256 <value>`, NX-OS BFD `hex-key`, manual IPsec `set session-key …`, Huawei `authentication-mode` forms without `cipher`/`plain`, `ntp-service authentication-keyid …`, `sa authentication-hex|encryption-hex …`, `nhrp authentication …`, and Yamaha `snmpv2c host`, `mobile pin code`, `external-memory … filename`, `yno access code` (not sent)
  - 機器の config の外の行: SQL の `IDENTIFIED BY <値>`、URL の中の利用者と値（`https://<利用者>:<値>@…`）、npm の `_authToken`、`sqlplus <利用者>/<値>` などの Oracle の道具、`lftp -u <利用者>,<値>`、`vault login <値>`、FortiGate の番号や段の付く秘密の欄（`set password2 …`・`set auth-password-l1 …` など）（送らない） / Lines outside device configs: SQL `IDENTIFIED BY`, user and value in URLs, npm `_authToken`, Oracle tools such as `sqlplus <user>/<value>`, `lftp -u <user>,<value>`, `vault login <value>`, and FortiGate secret fields with a number or level suffix (not sent)
- **安全の直し:** HSRP の認証（`standby [<番号>] authentication [text] <値>`、NX-OS の `hsrp <番号>` の下の `authentication [text] <値>`、`md5 key-chain <名前>`）は、今まで行ごと送っていませんでした。値を伏せて送るようにしたので、AI は「認証が変わった」ことを読めます。値は今までどおり送りません / HSRP authentication (`standby [<n>] authentication [text] <value>`, `authentication [text] <value>` under NX-OS `hsrp <n>`, and `md5 key-chain <name>`) used to be held back as whole lines. The value is now masked and the line is sent, so the AI can see that the authentication changed. The value is still not sent
- **安全の直し:** Cisco の AAA の認証サーバーの行で、`hashed <値>` のように秘密の語でない語の後ろにある値が、AI に送る文と出力にそのまま出ていました（`radius-server host …`・`tacacs-server host …` の行、`radius server <名前>`・`tacacs server <名前>`・`aaa group server …`・`aaa server radius dynamic-author` の下の `address`・`client`・`server`・`server-private` の行）。この版で、`hash`・`crypt`・`cipher`・`token` などを含む語の後ろを伏せるか、構造化比較で読まずに送らないようにしました / **Security fix:** On Cisco AAA server lines, a value after a word that is not a secret keyword, such as `hashed <value>`, was shown as is in text sent to AI and in exports (`radius-server host …` and `tacacs-server host …` lines, and `address`, `client`, `server` and `server-private` lines under `radius server <name>`, `tacacs server <name>`, `aaa group server …` and `aaa server radius dynamic-author`). This version masks what follows a word containing `hash`, `crypt`, `cipher`, `token` and similar parts, or keeps the structured comparison from reading and sending it
- **安全の直し:** 構造化比較が行を「親 > 子 > 行」の道すじや、頭の語を外した形で持つ項目（EIGRP・OSPF・BFD・HSRP・トンネルなど）でも、行の頭の形で秘密の行を見分けるようにしました。今までは、行の比較では送らない行の値が、構造化比較の差分から送られることがありました / **Security fix:** Items that the structured comparison keeps as a path (`parent > child > line`) or without their first word (EIGRP, OSPF, BFD, HSRP, tunnels and so on) are now also checked by the line-start patterns. Before, a value that the line comparison did not send could be sent from the structured diff
- **安全の直し:** show の出力で、秘密の列（コミュニティ名など）のある表は、見出しから表の終わりまで AI に送らないようにしました。今までは見出しの次の 1 行だけを送らず、2 行目からは送っていました。`show snmp-server`（Aruba AOS-Switch）も、秘密を出すコマンドの一覧に足しました。`Key`・`Auth`・`Cipher` の列だけの表（LACP の鍵の番号・認証の方式など）は、今までどおりの扱いです / **Security fix:** In show output, a table with a secret column (such as community names) is now not sent to AI from its heading to its end. Before, only the first row after the heading was held back. `show snmp-server` (Aruba AOS-Switch) is added to the commands whose output is treated as secret. Tables whose secret-looking columns are only `Key`, `Auth` or `Cipher` (LACP key numbers, authentication types and so on) are handled as before
- **安全の直し:** 送る前の確認と `--llm-dry-run` に出る「送らなかった行の形」に、記号の入った値（`… hashed <値> key …` など）が残っていたのを直しました。AI には送っていませんでした / **Security fix:** The "lines not sent" shapes shown in the confirmation and by `--llm-dry-run` could keep a value containing symbols (such as `… hashed <value> key …`). These values were not sent to AI
- **安全の直し:** OpenAI 形式の送り先で、使っている openai のライブラリーがリダイレクトを断れない版のときは、送らずに知らせるようにしました。接続先がリダイレクトを返したときに、送る文と API キーが別の場所へ行かないようにするためです / **Security fix:** For OpenAI-style destinations, if the installed openai library cannot refuse redirects, DriftPilot now stops and tells you instead of sending. This keeps the text and the API key from following a redirect to another host
- 読める形を増やしました。IOS-XR の `neighbor-group`・`bundle id`・`router static`・最上位の `vrf`、Junos の語の中の `/*`（`ge-*/*/*` など）・行をまたぐ `[ … ]`・set の行の終わりの `[ a b ]`。ヤマハ RTX の BGP だけの断片を、機種の自動判定でヤマハと見分けます。Gaia・Si-R で、秘密の語がスコープの名前の側にある行の「送らなかった行の形」に値を残さないようにしました / More forms are read: IOS-XR `neighbor-group`, `bundle id`, `router static` and top-level `vrf`; Junos `/*` inside words, `[ … ]` across lines and `[ a b ]` at the end of set lines. A Yamaha RTX fragment with only BGP lines is now detected as Yamaha. On Gaia and Si-R, lines whose secret word is on the scope-name side no longer keep the value in the "lines not sent" shape
- 比較の窓と AI の窓の AI の面に、添付の一覧と「添付…」を足しました。PDF・画像・Word・Excel を質問と一緒に AI に渡せます（比較の窓にはファイルを落としても入ります。文字のファイルは 1 つ目と 2 つ目が変更前・変更後のまま、3 つ目からは添付になります）。送り先に送れない種類は「この送り先には送れません」と出して送りません。添付は伏せずにそのまま送るので、送る前の確認の先頭に帯が出ます。続けての質問でも、同じファイルを毎回付けて送ります。添付を付けて送った答えは、伏せた HTML の出力には入りません（代わりに 1 行を出します。伏せずに出す HTML には入ります） / The AI pane of the compare window and the AI window now has a list of attachments and an "Attach…" button. PDF, image, Word and Excel files can be handed to the AI with your question (in the compare window you can also drop them; text files stay Before/After for the first two and become attachments from the third). A kind the destination cannot take shows "Can't be sent to this destination" and is not sent. Attachments are sent as they are, without masking, so the confirmation starts with a band saying so. Follow-up questions attach the same files every time. The answer to a send with attachments is not put in the masked HTML export (one line is shown instead; the unmasked HTML export includes it)
- 比較の窓と AI の窓で、欄が空のときのボタンを「定型の質問を入れる」にしました。押すと、選んでいるプロンプトの本文が入力欄に入ります（送りません）。読んで直してから送ると、差分を入れる印 `{{diff}}` を含む文は「この 1 回のプロンプト」として解析され、今までどおり送る前の確認が出ます。設定のプロンプトは変わりません。一括比較の窓の「定型の質問で解析」は今のままです / In the compare window and the AI window, the button for an empty box is now "Insert prompt". It puts the body of the selected prompt in the input box without sending it. A text containing the diff mark `{{diff}}` is analyzed as the prompt for that one time, with the usual confirmation first. The saved prompt does not change. The batch window keeps "Analyze with preset question"
- 比較の窓の構造化比較のタブを、1 件 1 文の一覧（左）と選んだ件の詳細（右）で見られるようにしました。既定は「要約」で、「表」に切り替えると今までの表のままです。選んだ見せ方は次に窓を開いたときも使います。一覧と詳細の間の境目をドラッグするか矢印のキーで動かすと、一覧の幅を変えられます（位置も覚えます）。比較の結果・AI に送る文・保存・出力は変わりません / The Structured tab now shows a one-sentence-per-change list (left) and the details of the selected change (right). "Summary" is the default; "Table" keeps the previous table. The window remembers your choice. Drag the divider between the list and the details, or move it with the arrow keys, to change the list width (the position is remembered). Results, text sent to AI, saved files and exports do not change
- 「表示中の差分に質問」（右クリックの「この差分について AI に質問する」を含む）で最初に送った後、「差分＋全文を送る」をオンにして続けて質問すると、「全文を作れませんでした。比較し直してから送ってください」で送れなかったのを直しました / Fixed: after a first question with "Ask about the shown differences" (including "Ask AI about this difference" from the right-click menu), turning on "Send differences + full text" and asking a follow-up stopped with "Could not build the full text". It now sends

## 0.2.15

- 比較の窓で、大きな表を出したまま AI の欄に文字を打つ・行を選ぶのを速くしました（表の描き直しを表の中に閉じます）。単純比較を全部広げた状態でも、文字を打つ遅さはほぼ無くなります
- 大きな入力（5MB ほど・10 万行を超える show や config）を比べた後、単純比較のタブを開く・AI の欄に文字を打つなどが遅かったのを速くしました。単純比較の表は、見えている所の行だけを描くようにしました。何行あっても、折りたたまずに、タブを開く・スクロール・差分のみ表示の切り替えがすぐ終わります。行をまたいで選んでコピーすると、画面の外の行も含めて、列はタブ・行は改行で区切った文になります。表を選んで ⌘A（Windows は Ctrl+A）を押すと、表の全部の行を選びます
- 比較の窓の AI の面に「秘密語を伏せて送る」を足しました。既定はオンです。外すと、パスワードや鍵の値も伏せずに AI に送ります（送る前の確認の先頭に注意の帯が出ます）。入力を変える・比べ直すとオンに戻ります
- AI に送る前の確認に「送る文をすべてコピー」を足しました。欄に見えていない所や、送る直前に足す答えの書き方の決まりも含めて、AI に届く文をそのままコピーします
- パスワードや鍵の値だけが変わった行も、構造化比較の差分（`secret_values`）に出し、「差分あり」にするようにしました。画面では元の値のまま見えます。AI に送るときは伏せた形（変更前 `<secret:1>`・変更後 `<secret:2>`）で、変わったことが分かるように送ります
- Cisco 系のバナーの本文に `banner` で始まる行があると、比べられずに止まっていたのを直しました
- FortiGate の config で、`set passwd ENC …` などの ENC の付く値も既定で比べるようにしました。パスワードを変えたときに「差分なし」にならず、差分に出ます。FortiGate は config を取るたびに暗号文を作り直すので、パスワードを変えていなくても ENC の行は差分に出ます。AI に送る文では、今までどおり値を伏せます
- Mac の Finder の「情報を見る」で、DriftPilot の版が `0.0.0` と出ていたのを、正しい版が出るように直しました
- Mac で、Claude Code CLI と Codex CLI を「CLI の場所」が空のままでも見つけるようにしました。PATH のほかに `~/.local/bin`・`/opt/homebrew/bin`・`/usr/local/bin` を探します（Finder や Dock から開いたアプリの PATH には、ふつうこれらの場所が入りません）

## 0.2.14

- 比較の窓で、まとめて比べたときに「状態の変化 (N)」のタブを「全コマンド比較結果」の左に出すようにしました。ポート・隣接・経路（`show interfaces status`・`show ip ospf neighbor`・`show ip route` など）の落ちた・切れた・消えた・変わったものだけを、種類・対象・変更前・変更後・コマンドの表で見られます（1,000 行まで）。表の下に、要約に入らない違いの数と名前が 1 行出ます。比較の結果・AI に送る文・保存・出力は変わりません

## 0.2.13

- 端末のログで、プロンプトが返る前に次のコマンドを打って 2 つが 1 行にくっついた行（`sw1#ter len 0 show run`）を、後ろの `show run` の出力として読むようにしました。相手の `show running-config` と自動で組になり、そう読んだことを画面で知らせます。外すのは `terminal length` などの、画面の出し方を決めるコマンドだけです
- Codex CLI を AI の送り先にしたとき、検索・画像を開く・別の AI を動かすなどの機能を止める指定を付けるようにしました。コマンドの実行は前から止めています
- 使い方の手引き（日本語・英語）・README・`examples/` の文と写真を、今の版の形に直しました。ログビューアー・右クリックのメニュー・読める機種の一覧・`pilot-call` の説明を足し、端末のログの例（`examples/logs/`）を置きました
- 配る物に、英語の「READ ME FIRST.txt」を足しました

## 0.2.12

- 比較の窓の下の行の「比較しています」に、進み具合の % と経過時間を足し、左に細い進み具合の棒を出すようにしました（例「比較しています（60%・12 秒）」）。% は工程の数で数えた大まかな値です。まとめての比較は終えた組の割合です。AI に送っている間は経過時間だけを出します
- 比較の窓で「比較実行」を押したとき（自動の比較も）、選んだファイルを読み直すようにしました。ファイルを外で直してから比べると、直した後の中身で比べます。中身が変わっていたら、下の行に「読み直して比べました」と出します。ファイルが消えた・読めないときは、比べずに知らせます
- 単純比較のタブに「文字で絞る」の欄を足しました。入れた文字を変更前か変更後に含む行だけを出します（大文字と小文字は区別しません）。印の列の絞り込みと重ねて効きます。見せ方だけで、結果・保存・出力は変わりません。絞り込みで隠れた行は、表示中の差分への質問で AI に送りません
- 比較の窓で Ctrl+F（Mac は ⌘F）を押すと、表の上に「探す」の行が出るようにしました。表示中のタブの表の見えている行から文字を探し、当たった所に印を付けます。Enter・F3（Mac は ⌘G）で次へ、Shift を付けると前へ、Esc で閉じます。ログビューアーでは Ctrl+F（⌘F）で「探す」の欄に移り、日本語の変換を確定する Enter では次へ進まないようにしました

## 0.2.11

- AI に送る文の上限を、設定で変えられるようにしました（設定の窓の「比較と自動の動き」のタブの「AI に送る文の上限」と、設定ファイルの `[llm]` の `max_prompt_chars`。100,000〜2,000,000 文字）。既定を 200,000 から 600,000 文字に上げました。「差分＋全文を送る」の全文は、この値から 50,000 文字を引いた長さまでです（今までは 150,000 文字）。上限で送らなかったときの知らせに、使った上限の数と、変えられる場所を添えます。AI が長すぎると断ったときは、比較の窓に下げる案内を出します。送る前の確認の後で上限を下げ、承認した文が収まらなくなったときは、送りません
- まとめての比較を速くしました。コマンドが多いログで、比べ終わって表を出すまでの待ち時間が大きく減ります（開発用の Mac の架空のログで、200 組が 3.6 秒から 0.03 秒）。比べた結果は変わりません。比較の窓・一括比較の窓・CLI のどれも同じです
- 「HTML・CSV で出力…」で、秘密の行を伏せるかを出力のたびに選べるようにしました。既定は伏せます（開くたびに「伏せる」から始まります）。伏せずに出したファイルは、名前の最後に `-unmasked` が付き、HTML の先頭に注意の 1 行が出ます
- 構造化比較の表の右クリックに「同じ変更を隠す」「同じ変更だけ表示」を足しました。相手の名前（インターフェースなど）だけが違う同じ変更がたくさん出たときに、まとめて隠せます。表の上に隠している件数と「戻す」のボタンが出ます。見せ方だけで、結果・保存・出力は変わりません
- 結果の表の列の見出しに、Excel と同じような絞り込みを付けました（構造化比較の全部の列と、単純比較の印の列）
- 「前の差分」「次の差分」と「元の行を単純比較のタブで見る」で、行を表の縦の真ん中に出すようにしました
- 比較の窓の下の段に「クリア」を置きました。選んだファイル・結果・AI の会話を消して、起動したときの画面に戻します（消える物があるときだけ 1 回確かめます）
- ほかの Pilot から呼ぶ入口 `pilot-call` に、作業の記録の退避の 4 つの操作（`records-list`・`records-export`・`records-delete`・`records-import`）を足しました（呼び出しの合意 v1.2）。扱うのは、更新に失敗したときの記録だけです。Windows では、ごみ箱の無いドライブのファイルを完全に消さないようにしています

## 0.2.10

- 「ログを見る」の窓の名前を「ログビューアー」にしました。比較の窓の上の右に、「一括比較…」と「ログビューアー…」の大きなボタンを置きました（下の段からは外しました）。キャラクターをオンにすると、2 つのボタンの絵が Mirarin になります
- ログビューアーで、表示中のログについて AI に質問できるようにしました。機器とコマンドの一覧の AI の印のチェックで送る区間を選びます（チェックが無いときは表示中の 1 区間。複数の機器をまとめて送れます）。送る前に毎回確認を出し、秘密の値は比較の窓と同じ決まりで伏せます。続けて質問でき、「会話を消す」で始め直せます
- 比較の窓の単純比較のタブと、ログビューアーの出力の一番上に、プロンプトから始まるコマンドの行（`sw1#show running-config` など）を出すようにしました。見せるだけで、比べる文・AI に送る文・報告書・保存する結果には入れません
- ログビューアーの直し: 3 つの表（機器・コマンド・出力）の列の境目を見える線にし、幅を変えやすくしました。機器の一覧とコマンドの一覧の間に上下の境目を足し、左右・上下の境目の位置を覚えるようにしました。出力の上のボタンの文字が、狭いときに縦に折り返さないようにしました
- 設定を保存したときに開いている窓へ知らせる作りを 1 つにまとめました（動きは今までと同じです）

## 0.2.9

- **安全の修正:** AI に送る前の確認を出している間に、設定の窓で秘密の語・使う AI プロファイル・送る上限を変えて保存すると、承認した送信には前の設定のまま送っていました。送る直前に読み直し、確認を出したときと違えば送らずに「もう一度確認してください」と知らせるようにしました
- 新しく「ログを見る」の窓を足しました（比較の窓の「ログを見る…」）。1 つのログを機器ごと・コマンドごとに分けて見られます（探す・コピー・機器ごとのファイルに書き出す）。手元で読むだけで、何も送りません
- 単純比較の設定を、設定の窓の「いつも効く単純比較の設定」と、比較の窓の「この窓だけの単純比較の設定（保存しません）」に分けました。設定の窓で保存すると、開いている窓にすぐ効きます（一括比較から開いた比較の窓でも同じ）。この窓だけのルールは「いつも効く設定に足す」で保存できます
- 単純比較のタブに「効いているルール」の一覧を出し、ルールごとに当たった行の数と有効・無効を切り替えられるようにしました。同じルールは 2 度登録できません
- 単純比較の置き換えのルールを、show を表で比べるときの値にも当てるようにしました（`show ip route` の経過時間など）
- 右クリックのメニューを足しました。単純比較のタブ: 選んだ文字を正規表現で消す（AI に式を頼む）・選んだ文字をそのまま／数字を `\d+` にして置き換えのルールにする・この行を無視する行のルールにする・この行に効いているルールを見る・この差分について AI に質問する。構造化比較: 元の行を単純比較のタブで見る・この列をこの窓だけ比べない。コマンドの組の一覧: この区間を比べる対象から外す。一括比較の窓: 単一比較で開く・この組だけ比べ直す・機種を指定し直して比べ直す
- 一括比較から開いた比較の窓で比べ直すと、その結果を一括比較の窓の組の行にも返すようにしました
- 報告書（HTML・CSV）に、使った単純比較の設定（式）を出すようにしました（式の中の秘密は伏せます）
- 端末のログで、Tab で補った跡（`show run` の後にすぐ `show running-config`）を区間から外しました。これで比較の窓で後の側が中身なしになることがなくなります
- Linux の出力（ログ・`ls -l`・`ps`）で、秘密の語に当たった行の後ろの行まで AI に送らなかった不具合を直しました。sshd の決まった形と、パス・ファイル名の中の語は送るようにしました
- 画面の直し: 一括比較の表が件数が多いとスクロールしない不具合、窓を小さくするとコマンドの列が切れる不具合を直しました。列の境目のダブルクリックで幅を中身に合わせ、構造化比較は見出しで並べ替えられます。AI の欄は最初は狭く、動かした幅と隠した状態を覚えます。AI の欄の入力欄の中に送信ボタンを置きました
- 警告・注意・CLI の文を、何が起きたか・どうすればよいかが分かる形に直しました
- アプリのアイコンをフォーマル版（ピクセル風）にしました。キャラクターをオンにすると、動いている間のアイコンがキャラクターになります

## 0.2.8

- **安全の修正:** F5 BIG-IP の iRule（Tcl）の `set <変数> <値>` の行で、変数の名前に `token`・`secret`・`password` などが入る形（`set api_token "…"` など）を、値を伏せずに AI に送っていました。行を送らないようにしました
- **安全の修正:** Huawei VRP の平文で入れる鍵の形（`… plain <鍵>`・`area-authentication-mode simple <鍵>`・`security-key simple <鍵>`）と、SNMP の `snmp-agent target-host … securityname <コミュニティ名>`・`snmp-agent usm-user v3 … authentication-mode <方式> <鍵>` を、伏せるか送らないようにしました。富士通 Si-R の行頭の範囲の中の読めない行は、範囲の名前とつないだ 1 行でも秘密の語を確かめてから送るようにしました
- 新しく読める機種: Huawei VRP（Cisco の形の読み方に Huawei の見立てと前処理を足しました。ホスト名・インターフェース・VLAN・ポートの L2・スタティックルート・OSPF の `network`・NTP・DNS・ログの送り先・SNMP の場所と連絡先）、Check Point Gaia（`checkpoint_gaia`。インターフェース・ボンディング・スタティックルート・全体の設定）、F5 BIG-IP（`f5_bigip`。ホスト名・管理 IP・インターフェース・Self IP・VLAN・経路・NTP・DNS・syslog・SNMP の場所と連絡先）。Gaia と F5 は機種の自動判定にも足しました
- 端末のログの区切りに、Huawei のプロンプト（`<名前>`・`[名前]`・`[~名前]` など）とページ送りの印、F5 の tmsh と bash のプロンプトを足しました。F5 は括弧の中の状態（`Active`・`Standby` など）が変わっても、同じホスト名なら同じプロンプトとして区切ります
- AI の欄の入力欄に、PartsPilot の音声入力を呼ぶマイクのボタンを足しました（PartsPilot が入っているときだけ使えます）。設定の「音声入力」タブで、使うかどうか・ボタンの押し方・PartsPilot の場所を選べます。「LLM で文脈を踏まえて直す」（既定は切）を入にすると、話した文字を、それまでのやり取りを踏まえて AI に直させます
- ほかの Pilot から呼ぶ入口 `pilot-call` を、呼び出しの合意 v1.1 に合わせました（誤りの code・`correlation_id` に使える文字・止められたときの code）

## 0.2.7

- **安全の修正:** `snmp-server host` の行で、コミュニティ名の前に別の語が付く形（Aruba AOS-CX の `… trap version v2c community <値>`、AOS-Switch の `… community "<値>"`、Cisco IOS-XR の `… encrypted <値>`・`… clear <値>`、`use-vrf`・`source-interface`・`udp-port` などの語が前に来る形）では、コミュニティ名を構造化比較の差分の欄に入れて AI に送っていました。コミュニティ名を伏せるか、行を送らないようにしました
- **安全の修正:** 伏せた行に残る `key=value`、行の途中の秘密のヘッダー（`Authorization`・`X-API-Key`・`Cookie` など）、コマンドの秘密の引数（`curl -u`・`sshpass -p`・`redis-cli -a`・`--token` など）、行のどこにあってもパスワードのハッシュ、シェルの区切り記号の直後のコマンド、ログの行の頭（時刻・ホスト名・プロンプト）の後ろの秘密、行をまたいで割れた秘密の続きを、伏せるか送らないようにしました
- 新しく読める機種: ヤマハ RTX（専用の読み方 `yamaha`。`pp select`・`tunnel select` の範囲、インターフェース）、Juniper Junos（`juniper_junos`。brace と set のどちらでも同じ木。ホスト名・インターフェース・経路・BGP・ポリシー・フィルター）、Palo Alto PAN-OS（`paloalto_panos`。XML・set・brace のどれでも同じ木。ホスト名・インターフェース・経路）。Junos と PAN-OS は機種の自動判定にも足しました
- Cisco ASA（行頭の `:`・1 行ずつのバナー・`access-list` のまとめ・`nameif`・`security-level` など）、HPE Aruba AOS-Switch（`exit` の行・`;` の行・1 行のバナー、VLAN の名前・SVI のアドレス・ポートの名前・停止・速度、ポートの VLAN の所属と `trunk`）、Aruba AOS-CX（`vlan access`・`vlan trunk`・`lag` など）、FortiSwitch（`config switch …`）を、止まらずに読み、共通の項目で比べられるようにしました。FortiOS の書式の断片は FortiGate として自動で見分けます
- 端末のログの区切りに、ヤマハの括弧のプロンプト（`[RTX1210] > ` など）と Cisco ASA のプロンプト（`<ホスト名>/pri/act#` など）を足しました
- ほかの Pilot から呼ぶ入口に、1 つの config を「道すじ・値」の一覧にする操作（`pilot-call config-facts`）を足しました

## 0.2.6

- 比較の窓の AI の欄で、今表示している差分（単純比較・構造化比較のタブ、選んだカテゴリ）について質問できるようにしました。「AI で解析」は「定型の質問で解析」になりました。質問は、自動送信がオンでも送る前に確認を出します
- 単純比較の設定に「AI に式を頼む…」を足しました。そろえたい行を貼ると、伏せてから AI に正規表現を作ってもらい、貼った行に当てた結果を確かめてから欄に入れられます（保存と比較は、手で押すまでしません）
- 単純比較の置き換えの例に、時刻・経過時間・日付・稼働時間を足しました（最初は使いません）。正規表現の書き方の解説を付けました（既定は閉じています）
- 一括比較の窓の送る前の確認と、組の案を聞く確認で、指示文をその場で直せるようにしました（直した文は保存しません）
- 一括比較から比較の窓へ移ったらすぐ比べるようにしました。窓の大きさと AI の欄の幅を変えないようにし、まとめて比べた組の下にコマンドの組を出します
- 比較の窓の AI の欄を隠すボタンと AI の印を足しました。質問は Shift+Enter で送ります（Enter は改行）
- Cisco のインターフェースの `logging event`、最上位の `ap`、`aaa server radius dynamic-author` の `client … server-key` を読めるようにしました（鍵の値は読みません）。IOS-XE の版による ACL の書き方の違い（番号の ACL の `access-list 10 …` と `ip access-list standard 10`、行の順番の番号の有無）だけでは差分にしないようにしました
- Windows は `PilotSeries\DriftPilot\`、Mac は `/Applications` に置く、Pilot シリーズの推奨の置き場所を README に書きました。Mac のアプリに bundle identifier（`io.github.yusaku-umemoto.driftpilot`）を付けました

## 0.2.5

- **安全の修正:** 次の形の秘密の値を、構造化比較の差分の欄に入れて AI に送っていました。値を伏せるか、行を送らないようにしました
  - Cisco ASA の `enable password <値> encrypted`
  - `snmp-server host` の ASA の形と、Cisco IOS の `vrf` 付きの形のコミュニティ名
- **安全の修正:** 秘密の語が無いために、そのまま AI に送っていた形を、伏せるか送らないようにしました
  - Cisco IOS-XR の `snmp-server vrf` の中の `host … <コミュニティ名>`・VRRP の `text-authentication`・`snmp-server community-map`
  - Aruba AOS-CX の `secret-key`・`clearpass-password`、OSPFv3 の IPsec の鍵（AOS-CX と Cisco IOS・IOS-XE）
  - ASA の `aaa-server … host <アドレス> <鍵>` などと、FortiOS・Huawei の残りの形
  - 暗号化した値に決まった形（`$M$`・`$9$`・`%^%#` で始まる値）を持つ行
- **安全の修正:** show のうち秘密を並べるコマンド（`show snmp community`・`show crypto isakmp key`）は、略して打っても本文を AI に送らないようにしました
- 伏せる処理に、Linux の出力の秘密の形（`/etc/shadow` のハッシュ、`Authorization` のヘッダー、`.env` の `*_KEY=` など、`mysql -p…`・`--password=`）を足しました
- show を表で比べたときも単純比較を流し、表に出ない行の変化を見落とさないようにしました（「単純比較」か「表＋単純比較」で出します）。表の行のキーを、識別の列（隣接・宛先・アドレス・インターフェースなど）から選ぶようにしました
- 端末のログの区切りを直しました（引数つきの 1 コマンド、NX-OS の BGP 表の `*>`、設定モードの `do show`、出力が空のコマンド、プロンプトが 1 回だけのログ、アラクサラ AX のプロンプト）。略したコマンド（`get sys stat` など）も同じコマンドとして組にします
- アライドテレシス AW+（`vlan database`・トランクの `add`・ポートの範囲）、NEC IX（IKE・IPsec・1 行の ACL）、Cisco IOS-XR（`end-policy` などの区切りの行で止まっていた config）を読めるようにしました
- `coverage` のレポートで、読めなかった行の秘密の値を伏せてから出すようにしました
- ほかの Pilot から呼ぶ入口 `pilot-call capabilities`・`pilot-call compare` を足しました

## 0.2.4

- **安全の修正:** Cisco の `snmp-server host <アドレス> … <コミュニティ名>` の行を、単純比較と全文の道で、コミュニティ名を伏せずに AI に送っていました。コミュニティ名だけを伏せて送るようにしました。同じように秘密の語が無い形（NEC の `snmp-agent`、`rmon event … trap`、VRRP・RIP の認証の行など）も伏せるか送らないようにしました
- **安全の修正:** ヤマハ・NEC・Huawei・Check Point・F5・Junos・PAN-OS・Aruba・IOS-XR などの秘密の語と書き方を足し、パスワード・鍵・コミュニティ名を伏せるか送らないようにしました
- show の表で、列の名前に秘密の語がある列（`COMMUNITY` など）に値がある行は、AI に送らないようにしました
- 構造化比較の値と表を読みやすくしました（コマンドの出力と画面の表。追加・削除・変更の印、対象と項目をまとめた列、長い値の折り返し）
- コマンドの `batch --pair-by-name` で、機種を自動で見分けるようにしました
- Windows の zip 版で、画面を開く前に同梱のファイルの「インターネットから取った」印を外すようにしました

## 0.2.3

- **安全の修正:** 富士通 Si-R の BGP の認証の鍵（`bgp neighbor <番号> authentication …` の行）を、AI に送らないようにしました
- AI の解析を押したときに、比較をやり直さないようにしました。まとめて比べたときは、AI に送るコマンドの組を選べます（複数選べます）
- AI に送る前の確認で、指示の部分を直せるようにしました（差分の部分は直せません）
- まとめて比べている間、進み具合を出すようにしました。「全部」のタブの名前を「全コマンド比較結果」にしました
- 複数の機器が入ったログを、機器ごとのファイルに分けて、一括比較の窓で開けるようにしました（書き出し先のフォルダーは選べます。比較は「実行」を押してから始まります）
- 打ち間違いのエラーの出力（`% Invalid input detected`、Si-R の `<ERROR> … : Unknown command` など）の区間を、自動の組と AI に送る組から外し、「エラーの出力」として分けて出すようにしました
- まとめて比べた結果で、組を手で選び直せるようにしました（「相手を選ぶ…」・「組を外す」。変わった組だけ比べ直します）
- Windows で同梱のファイルが欠けていて画面を開けないとき、展開し直すよう知らせるようにしました。Windows の zip に、フォルダーの項目を入れました
- README を英語にしました（日本語は README.ja.md）

## 0.2.2

- 英語に対応しました。画面・コマンド・AI の答えが英語になります。**既定は英語です。** 日本語にするには、設定の「表示」タブで「日本語」を選んで保存し、DriftPilot を開き直してください

## 0.2.1

- 設定の「表示」タブで、画面の色をシステム設定に合わせる・白モード・黒モードから選べるようにしました

## 0.2.0

- 設定の「更新」タブで、新しい版を確かめられるようにしました（既定はボタンを押したときだけ。設定で起動時の自動の確かめ）
- 新しい版を取ってきて、署名を確かめて、その場で入れ替えられるようにしました（Windows の zip 版・Mac のアプリ）
- キャラクターの名前を Mirarin（ミラリン）にしました

## 0.1.0

- 最初の試用版
