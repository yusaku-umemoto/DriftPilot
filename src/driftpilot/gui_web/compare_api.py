"""pywebview の比較画面の Python の側(REQ-105 / ADR-0074 決定3)。

画面の状態(入力・表示中の結果・実行中か・待っているプレビュー)はここに持ち、判断は screen_model/model.py の関数を
呼ぶだけにする(wx の比較画面 gui/app.py の ComparisonFrame と同じ動き)。比較は screen_model/worker.py の CompareWorker で動かす。
JavaScript(static/js/compare.js)は返した JSON を描くことと、操作をここへ渡すことだけをする。

- どのメソッドも {"ok": true, "view": {...}} を返す。知らせ(wx の MessageBox)は "notice" を足す。
  形の違う引数と想定外の例外は {"ok": false, "message": <文>}(bridge の _guarded)
- 入力の本文(config)はここ(SideSource の中)にだけ置く。画面に渡すのは名前と要約と、結果の行だけ。
  貼り付けの文字は属性・ログ・返す値に入れない
- 結果の行は view に入れない(数万行になる)。view には result_revision だけを入れ、画面は変わったときだけ result() を呼ぶ
- ワーカーのスレッドから状態を触るのはロックの中だけ。画面への知らせ {"type": "compare.changed"} はロックの外で送る
  (evaluate_js は画面の返事を待つことがある)。窓が閉じた後の知らせの失敗は握りつぶす
- 「AI に送る」(send_llm。ADR-0080 決定1): 比較の後に押す。チェックボックスは無く、form の llm は使わない
  (画面の入力 ScreenInput の llm はいつも偽なので、AI を送った後も比較したときの入力と同じで、保存できる)。
  押せるのは、最後の結果があり、入力が比較したときと同じで、送る差分があり(payload.source_of)、比較中でないとき(can_send_llm)。
  押すと、持っている最後の結果から AI の解析の工程だけを行い(比較はやり直さない。REQ-264。model.analyze_screen)、
  1回目は送らない(dry_run)。承認した2回目も同じ結果から行う。終わっても結果の表示(組の一覧・表・選んでいる組)は作り直さず、
  AI の答えだけを出し直す(result の rows_revision は進めず、result_revision だけ進める)。
  画面は、表が変わっていなければ(state の rows_revision が描いた表と同じ)、result() でなく ai_result() で答えの部分だけを受け取る(ADR-0289)
- 送信前のプレビュー(ADR-0018 決定6): 待っているプレビューがあり、入力が比較したときと同じで、
  「送信する」と答えたときだけ、承認した内容で2回目を始める(approve。送る直前の照合は core)。1つのプレビューで送れるのは1回だけ
- 自動送信([gui] auto_send_llm。ADR-0080 決定2): 「比較実行」・自動の比較が終わって結果を出した後、オンで can_send_llm なら、
  確認なしに plan_llm の send で送る比較を裏で始める(approve を通さない)。送っている間の状態の文は「AI に送っています」。
  届いた答えは、入力が比較したときと同じときだけ出す(違えば捨てる)。設定は決めるたびに読む。オンの間は帯に送り先を出す(auto_send)。
  一括比較の窓・CLI・wx の画面は読まない
- 追加の質問(ask_follow_up。REQ-118 / ADR-0081): 最後の結果の llm が送って答えが届いたもの(status=done・transmitted)で、
  入力が比較したときと同じで、比較中・質問中でないときだけ押せる(_can_ask)。質問は llm_analyzer/follow_up.py で確かめてから、
  最初に送った全文・これまでのやり取り・質問を1つの文にして、ワーカーのスレッドで plan_llm の send の client.ask に渡す
  (確認は出さない。ADR-0081 決定3)。送っている間は門を持ち、ほかの操作は止める。「中止」は届いた答えを捨てるだけ。
  やり取りは _turns にだけ持ち(答えが届いたものだけ)、比較を始める・結果を消す・入力を変える・窓を閉じると消す。
  質問の文はログ・知らせ・例外に残さない(送るときはスレッドのローカル変数だけ)
- 最初の依頼(ADR-0179 決定1 / REQ-242 §2): 承認した送信・自動送信・まとめての比較の全体の送信で答えが届いたとき、
  打った文(確かめを通った文そのもの)か「プロンプト『…』で解析」「自動で送りました（プロンプト『…』）」を _first_request に持ち、
  view の follow_up.first_request で渡す(画面は最初の答えの上の右の吹き出し)。やり取りと同じときに消す(_clear_follow_up)
- やり取りの保存(ADR-0179 決定2 / REQ-242 §3): 「結果を保存…」で、最初の依頼の文・送り先の名前・_turns を
  CompareOutcome.conversation に入れて渡す(書くかは storage の決まり。答えが無い・やり取りの無い保存は今と1文字も変えない)。
  まとめての比較は全体の答えを入れた行に入れる。考えている内容・接続先・キー・CLI の場所は入れない
- 開いた結果からの追加の質問(ADR-0179 決定3 / REQ-242 §4): 開いた保存に送って届いた AI の答えがあれば、_first_answer は
  その答え(.jsonl は全体の答えの行)を返し、保存からやり取り・最初の依頼・送り先の名前(名前で比べる)を戻す(_opened_saved)。
  入力の欄は「質問する」だけに使える。送る文は保存の payload・保存したやり取り・新しい質問だけ(入力のファイルは読まない)。
  伏せる語は保存の語と今の設定の語。保存に語が無ければ送る前に1回確かめる。送り先の記録が無いときも確かめる。
  上限には保存したやり取りも数える。「比較実行」「AI で解析」「入れ替え」「差分＋全文を送る」・出力は今どおり押せない。
  「結果を保存…」は、保存日時を今にし、やり取りだけを今のものに替えて新しいファイルに書く(上書きしない)
- ファイルのダイアログは、ここから窓の create_file_dialog で開く(開いている間はロックを持たない)
- 一括比較の「比較画面で開く」は _load_handoff(WebSession が呼ぶ。画面からは呼べない)。入力欄と設定を埋め(REQ-106 §2.2)、
  答えの有無によらずいつも比較を始める(RUN_HANDOFF。auto_compare は読まない。AI は呼ばない。ADR-0216 決定3 が ADR-0076 決定2 を
  この場合だけ変える)。一括比較が門を持っていて始められないときは入力欄だけを埋め、窓の下に HANDOFF_NOT_STARTED を出す。
  一括比較の結果は渡さない。一括比較の AI の答えがあれば、比べ直した差分の本文が一括比較で送った文と同じときだけ、
  その答えを結果に付ける(ADR-0170)。入力や比較の設定を変えたら答えは捨てる。
  まとめて比べた組の全体の答えは、比べ直したまとめての比較の全体の本文が同じときだけ全体の答えとして付ける(attach_whole_answer。REQ-241 §5)
- ファイルのドロップは _on_drop(app.watch_drop が窓の読み込みの後に印の要素(#drop-anchor)の drop に登録する。REQ-205・REQ-110 / ADR-0076 決定1)。
  パスは事象の dataTransfer.files[*].pywebviewFullPath だけから取り、画面のスクリプトからパスを受け取るメソッドは作らない。
  2つのときの順は drop_order.order_pair(更新日時・語・数字・名前の順。ADR-0078 決定1)。
  pywebview が事象ごとに別のスレッドで呼ぶので、状態に触るのはロックの中だけ。結果は compare.changed の知らせで画面に届ける
- 自動の比較(ADR-0076 決定2・ADR-0078 決定2・3): 「参照…」「貼り付け…」・ドロップ・「入れ替え」で入力を変えた後と、
  form_changed で比較の設定(比較方式・種類・機種・show のコマンド・区間)が前回と違うとき、[gui] auto_compare がオンで
  「比較実行」を押せるなら、「比較実行」と同じ処理(_begin)で始める。設定は始めるかどうかを決めるたびに読む。
  「比較実行」と同じく AI は呼ばない(ADR-0080 決定1)。比較中に設定を変えても、終わった後にやり直さない
- 「入れ替え」(swap。ADR-0078 決定2): 入力の中身と名前・区間の選択・要約を入れ替える。比較を始めなかったときは、
  向きの違う結果を残さないよう、表示中の結果を消して「結果なし」に戻す
- 「結果を開く…」(open_result。REQ-120 / ADR-0083): 窓のファイルのダイアログで選んだ保存ファイル(.json)を読むだけで表示する。
  パスは画面から受け取らない。比較中・質問中・閉じている途中は何もしない。200MB を超えるファイルは読まない。
  読めないときは決まった文の知らせ(ファイルの中身・パス・storage の例外の文を入れない)。表は比較したときと同じ view_outcome で作り、
  帯に保存日時と入力の名前・機密の注記を出す(opened)。表示中は _last が無いので「AI に送る」は出ず(追加の質問と保存し直しは
  保存に AI の答えがあるときだけ。REQ-242 §4)、「比較実行」「入れ替え」・自動の比較も始めない。開く前の入力(中身・名前・区間・要約)には触らない。
  「閉じる」(close_result)か、新しい入力(参照・貼り付け・ドロップ・一括比較からの引き渡し)で表示を消す。
  表示を消したその入力では自動の比較を始めない。保存した AI の答えは文字として出すだけ(送らない)
- 複数のコマンドのまとめての比較(REQ-122 / ADR-0084 決定3・5・6): 入力のどちらかに区間が複数あり、区間の選択が両方「自動」なら、
  比べる関数(model.compare_screen)が core.compare_all で組ごとに比べる。区間を選べば今の1組の比較(片側だけなら core の選択待ち)。
  結果は _multi(入力・要求・まとめた結果)に持ち、表示は _mview(一覧の行・全体の文)と選んでいる行 _pair。
  view の multi に一覧の行・選んでいる行・全体の文を入れる(行は短い)。result() は選んでいる組の分だけを渡す(相手なしの行は空の表と説明)。
  窓の下の左に全体の文、右に選んだ組の REQ-113 の内訳を出す。区間の選択欄には区間の一覧を入れ、選択は「自動」のまま
- 組の手での選び直し(REQ-269 / ADR-0195 決定2): まとめて比べた結果(開いた保存の結果と、1つのログの中で組にしたときを除く)で、
  一覧の下の「相手を選ぶ…」(相手なし・エラーの出力の行で。partner_choices で候補を読み、choose_partner で選んだ2つを組にして
  その1組だけを比べ直す)と「組を外す」(組の行で。unpair。比べない)。押せるのは「AI に送る」のチェックと同じ場面(_pairing_editable)。
  手で作った組は PairResult.manual で印を付け(保存の job.paired_by_hand)、組の並び・番号・全体の状態は作り直す。選び直すと前の AI の答えは消す。
  「AI に送る」のチェックは carry_send_checks で引き継ぎ、新しい組は送れる組ならチェックする
- まとめて比べたときの「AI に送る」(ADR-0152 決定3): 全部の組を1つの文にして1回で送る(core.analyze_all。答えは MultiCompareOutcome.llm)。
  1回目は送らずに比べ直し(dry_run)、送る文ができれば1組と同じ送信前の確認(pending_confirm.PendingConfirm が持つ。全文を見せる)を1回だけ出す。
  全体の上限を超えた・送る内容が無いときは確認を出さずに一括比較と同じ文で知らせる。「送信する」で承認した文だけを送る(approve)。
  組のチェックは無い。自動送信は確認なしに1回で送る(model.auto_send_all)。どちらも届いたところから出す(ADR-0152 決定10)
- 追加の質問は全体の答えに対して1つのやり取り(_turns)。行を選び直しても AI の面とやり取りは変わらない。送り先の記録も全体で1つ(番号 0)
- まとめて比べたときの「結果を保存…」は JSON Lines(1行が1組。相手なしは入れず、あれば知らせる)。全体を送ったときは最初の組の行に
  全体の答え、ほかの組は in_whole(model.whole_pair_results)。「結果を開く…」は .jsonl も一覧で読む
- 「全部」のタブ(ADR-0152 決定7): view の multi に all_title・all_revision を入れ、行は all_rows() で渡す(行を選ぶたびに送らない)。
  行に合うタブ(決定8): view の multi の tab・tab_revision。行を選ぶと model.pair_tab のタブ、比べ終わる(keep が偽)と all。
  画面は tab_revision が変わったときだけタブを移す
- pywebview は js_api の _ で始まらない属性をたどって画面に出すので、内部の属性とメソッドは _ で始める
- AI の答えの欄(REQ-204 / ADR-0146): result() の llm は知らせの行と AI が返したままの答え、llm_blocks はそれを
  model.answer_blocks で読み取ったブロック。追加の質問の回答の行にも blocks を添える。画面(js/answer_view.js)は
  createElement と textContent だけで描き、答えを HTML として扱わない
- 窓の配置(REQ-206 / ADR-0148): result() の llm は頭の行を除いた行(model の llm_screen_lines)。llm_copy と追加の質問の
  回答の copy はコピーのアイコンで入れる文(<red> を外した答え)。view の ai は AI の面の操作(プロファイルと指示文の名前と使用中の
  位置・1つのボタンの判定の材料・欄を空にする番号)。名前だけを渡し、接続先の URL・キー・CLI の場所は渡さない
- 解析の前に打った文(ADR-0148 決定6)は REQ-312 でボタンからは無くなった。send_llm は定型の質問だけで、空でない instruction は送らない
  (形の誤り)。欄に文字があるときは ask_shown(表示中の差分に質問)か ask_follow_up を呼ぶ。質問の文は check_typed_text(空と長さだけ。ADR-0287)で確かめ、
  断れば送らない(追加の質問の断りと同じ知らせ)。通れば計画の1回目と2回目の両方に入れる(model.with_question)
  質問を足した文が prompt_too_long を超えたら確認を出さずに知らせる。自動送信は欄を読まない(表示中の差分への質問は自動送信がオンでも確認を出す)。
  承認して送った答えが届いたら欄を空にさせる
- 送り先の確かめ(ADR-0148 決定7): 承認して送った回と自動送信の回の送り先のプロファイルを組ごとに覚え、追加の質問の前に今の使用中と比べる。
  違えば送らずに confirm を返し、画面が同じ番号で呼び直したときだけ送る(その組の記録を今の送り先に替える)
- AI の面の切り替え(use_ai_profile・use_prompt_profile): 比較中・質問中は断る。settings_model の use_selected・use_prompt で
  使用中を変え、書けたら WebSession.publish({PROFILES}, origin=この窓) で、設定の窓へは読み直しを、一括比較の窓へは描き直しを
  知らせる(ADR-0250・REQ-379。AI の窓へは _notify_other が届く)。結果と答えは消さない
- 設定が変わった知らせの受け口(ADR-0250 決定2): _on_settings_change(change)。種類ごとの処理(キャラクターの覚えた値を捨てる・
  音声入力の設定を読み直す・単純比較の既定に追いつく)を、ここに集める。窓が覚える値を足すときは、ここに捨て方を書く
- キャラクターの設定(ADR-0245 決定2): 設定の窓で保存したら _on_settings_change が _forget_characters を呼び、覚えた値を捨てて
  次の state() で今の設定を読み直す(送っている途中でも絵の出し方だけが変わる)
- 「HTML・CSV で出力…」(export_result。ADR-0156 / REQ-216): 押せるのは保存と同じ条件で、保存した結果を開いていないとき(can_export)。
  既定は伏せる: 設定の秘密の語を読めなければ出さない。差分の行・組の名前・ファイル名は AI に送るときと同じ判定で伏せ(model の
  compare_report・multi_report)、新しいファイルに書く(上書きしない)。チェックを外したとき(masked が偽)だけ、判定に通さず画面と
  同じ値で出す。そのときは設定を読まない(ADR-0257)。保存の書き出しと、報告書の作り手・組み立て・書き出しは result_files.py の関数に出した
  (REQ-405。ロックの中で読む・ロックの外でダイアログを待つ・もう一度確かめる流れと、窓の値の書き換え・知らせはここに残す)
- 音声入力の LLM の直し(ADR-0233 決定4 / REQ-342): 送る文・やり取りの文脈・送り先の比べ方は voice_correct.py の関数
  (voice_prompt・voice_context・same_destination。REQ-405)に出した。ロックの中で読み、ロックの外で送り、もう一度確かめる流れはここに残す

- 届いたところから答えを出す(ADR-0157 決定5〜8 / REQ-217 §5): 承認して送る2回目(_answer_preview)・1組の自動送信(_auto_send)・
  追加の質問(_ask_in_thread)だけ、要求に on_delta(answer_progress.AnswerStream。値と処理は answer_progress.AnswerProgress。REQ-404)を付ける。届いた文字は 0.15 秒に1回まで
  {"type": "compare.partial", "revision", "blocks", "target"} で画面に知らせ(ロックの外)、view の partial にも持つ。
  途中の文字は _turns・LlmAnalysis.answer・保存の結果・追加の質問の文・ログ・例外に入れない。全部届いたら・失敗したら partial は null。
  中止(比較の中止・質問の中止・窓を閉じる)では on_delta が StreamStopped を出して読むのをやめ、ためた文字があれば
  stopped と注記を付けて partial に残す(保存しない)。次の送信・結果を消す・入力を変えるで消す(1組の比較の組の切り替えは無い)。
  まとめての比較の全体の送信(承認した2回目・auto_send_all)にも付ける(ADR-0152 決定10)
- AI が考えている内容(ADR-0169 / REQ-231 §5): on_delta を付ける所に on_thinking(AnswerStream.thinking)も付ける。
  考えは ThinkingBuffer にため(見えない文字を外し、20,000 文字で切る)、答えと同じ 0.15 秒の決まりで compare.partial と
  view の partial に "thinking": {text, cut, cut_note} か null を入れる(答えの文字が無いときの blocks は [])。
  全部の答えが結果ややり取りに入ったら、途中の答えを消す前に考えを _thinking に移し、view の thinking({…, target, revision})で返す。
  中止は partial に考えも残し、失敗は partial も thinking も消す。次の送信・結果を消す・入力を変える・閉じると消す。
  考えの文は _turns・LlmAnalysis・保存・追加の質問の文・コピーの文・ログ・例外に入れない
- 「差分＋全文を送る」(set_full_text。ADR-0158 / REQ-218): 状態は _full_text にだけ持ち、新しく比較を始める(_begin)・結果を消す
  (_clear_result。開いた結果を閉じたときも)・入力を変える(_set_source・_swap)と外す。押せるのは _full_text_state のときだけ
  (1組の config か show の比較か、まとめての比較で全体の答えが届き、選んでいる組が本文に入れた config か show の組。
  ADR-0182 決定1。押せないとき(まとめての最初の解析など)は理由を title に出す)。まとめての比較の全文は選んでいる組の変更後の区間だけ(follow_up.rebuild_whole_after_text)。
  最初の解析(_send_llm)では1回目と2回目の両方に include_after_text を付け、送信前の確認の先頭に帯を出す。自動送信は付けない。
  追加の質問では、最初の送信と同じ入力で全文を作り直し(follow_up.rebuild_after_text)、最初の送信の文の直後に足す。
  最初の送信が表示中の差分への質問だったときも、続けての質問で同じ形(_answer_shape。送る差分の種類・カテゴリ・隠した行・1 行だけの指定)に
  絞って作り直す。まとめての比較で組を選んで聞いたときは、その組 1 つで作り直す(REQ-432)。表示中の差分への質問そのものには全文を付けない
  まだ確かめていない組の全文なら送らずに送信前の確認(pending_confirm.PendingConfirm が持つ)を出し、「送信する」で確認に出した文のまま送る
- 表示中の差分に質問する(shown_changed・ask_shown。REQ-312 / ADR-0218): 画面は表示中のタブとカテゴリを shown_changed で知らせ、
  Python が _shown に持つ(値の確かめは使うときに今の結果で行う)。欄に文字があれば、画面は答えの対象が表示と同じなら
  ask_follow_up、違えば ask_shown を呼ぶ(send_llm は文を受け取らない=定型の質問だけ)。ask_shown は単純比較のタブでも行の差分を送り
  (LlmRequest の prefer_source・category・question)、自動送信がオンでもいつも送信前の確認を出す。
  答えの対象は _answer_target、まとめての比較で組を選んで聞いた答えは _llm_holder(組の位置と聞く前のその組の llm)で持つ。
  view の ai の can_ask_shown・shown_reason・can_follow_up・shown_label・target・target_note・shown がその材料
- AI の欄を隠す・出す(set_ai_hidden。ADR-0216 決定5 / REQ-309 / REQ-370): 状態は _ai_hidden に持つ(比較中・送信中でも変えられる
  表示だけの操作)。利用者が押したときだけ、窓の配置のファイル(ui-state.json。REQ-374)の compare_ai_hidden に書く(値が変わったときだけ。
  書けなくても画面は止めず知らせない)。窓を作るときにそのファイルから読んで始める。自動の AI への送信が始まったとき(_auto_send)と、一括比較から
  持ってきた答えが結果に付いたとき(_on_done)に偽に戻すが、これは書かない(届いた答えを見落とさないため)。view の ai_hidden で画面に渡す
- 左右の境目の割合を覚える(remember_split。REQ-370): 画面が境目を動かし終えたときに呼ぶ。割合を小数 3 桁に丸めて ui-state.json の
  compare_split_left に書く(値が変わったときだけ。AI を別の窓に出している間は書かない。書けなくても画面は止めず知らせない)。
  窓を作るときに ui-state.json から読んだ割合(0.3〜0.9 の外・数でなければ null)を _split_left に持ち、view の split_left で画面に渡す(あとで変えない)
- 「一覧で見る」の一覧と詳細の境目の割合を覚える(remember_structured_list_split。REQ-430): 画面が境目を動かし終えたときに呼ぶ。一覧の割合を
  小数 3 桁に丸めて ui-state.json の compare_structured_list_split に書く(値が変わったときだけ。AI を別の窓に出している間も書く。
  書けなくても画面は止めず知らせない。数でない・真偽値・NaN・無限は形の誤りとして断る)。窓を作るときに ui-state.json から 1 回だけ読んだ割合
  (0.2〜0.8 の外・数でなければ null)を view の structured_list_split の ratio に、動かせる範囲を range に入れて渡す(あとで変えない)。
  クリアでも変えず、設定の窓はこの値を読まず書かない
- AI の面を別の窓で出す(open_ai_pane。ADR-0160 / REQ-220): 窓は WebSession.open_ai_pane が開き、_ai_attached・_ai_detached で
  知らせる。状態と門はここに持ったまま。AI の窓の Python の側(ai_pane_api.AiPaneApi)は _call_as("ai", …) でここの処理を呼ぶ
  (form は _form_copy。返す view は "ai" 向け)。view は窓ごとに描く(_render(pane))。別の窓が開いている間は、比較の窓の view の
  preview・approval を null にし、送り先の確認も比較の窓には返さない。AI の知らせ(印 "pane": "ai" を付けたもの)は AI の窓の
  view にだけ入れる。compare.changed は両方の窓へ、compare.partial は AI の窓があればそこだけへ送る。
  AI の窓が開いている間は、片方の窓から状態を変える操作をしたら(組の切り替え・入れ替えなど、ワーカーを通らない操作も)、
  もう一方の窓へ compare.changed を送る(_call の後。読むだけの処理 _READ_ONLY では送らない)。
  AI の窓を閉じたら、待っている送信前の確認・全文の確認は「送らない」と同じにする。送っている途中なら止めない
- 比較の窓の小さな直し(ADR-0164 / REQ-225): result() の tabs に構造化比較のタブと構造化不可の行のタブの押せる・押せない
  (model.structured_off。比較方式が「単純」の組と show を単純比較で比べた組は押せない)と理由の文、fallback_tab に押せないタブを
  選んでいたときに移るタブ(raw)を入れる。view の busy_result は結果の面のクルクル(比較だけのとき)、ai_busy は AI に送る間の
  AI の面のクルクルの文(途中の答えが出ている間は null)。busy は今のまま入力の欄とボタンの押せる条件
- API が返したエラーの文(ADR-0168 決定5 / REQ-230 §7): 比較の窓が送る全部の道(承認した2回目・1組の自動送信・まとめての比較の
  全体の送信・追加の質問)で、LLMResponseError の api_error を利用者の秘密の語でもう一度掃除した文と秒を _api_error に持つ
  (解析は要求の on_api_error に answer_progress.ApiErrorSink を付ける。追加の質問は例外から読む)。view の api_error は AI の面の折りたたみの
  題・文・注記・番号(文が無ければ null)。429 で秒があれば、結果の AI の行と追加の質問の知らせに秒を出す。
  次の送信・結果を消す・入力を変える・比較し直す・閉じる・答えがやり取りに入ると消す。ログ・例外・保存・_turns・コピーの文に入れない

- AI の面の添付(REQ-412 / ADR-0276 決定1・2・3・5): 添付の一覧と会話の値(最初の文に入った文字の添付・確認で見せたファイルの SHA-256)は
  部品 attachment_list.AttachmentList が _attachments に持つ(メモリだけ。設定・ui-state.json・保存・報告書に書かない。クリア・窓を閉じると消える)。
  入れ方は「添付…」(attach_files。窓のダイアログで複数)とドロップ(_drop)。ドロップは落としたファイルを種類で分ける: 画像・PDF・Word・Excel は添付へ、
  文字のファイルは 1 つ目と 2 つ目が変更前・変更後(3 つ目からは添付へ)、読めない・添付にできないファイルは名前と理由を知らせて入れない。
  添付だけを落としたときは入力を変えず、自動の比較も始めない。外すのは remove_attachment(AI の窓も同じ一覧。どちらで外しても両方から消える)。
  最初の質問(定型の質問・欄のプロンプト・表示中の差分への質問)は、計画に今の添付を入れて送る前の確認を出す(自動送信も、添付があれば確認なしには送らない)。
  確認に出す送る添付・送らない添付と、確認で見せたファイルの SHA-256 の並びは PendingConfirm が持つ。「送信する」の直前に今の添付を承認の照合に渡し、
  確認の後に添付が変わると送らない。続けての質問は、会話の間は同じファイルを毎回渡し(ask_with_attachments)、まだ見せていないファイルは確認を出す
  (確認の後に選び直した並びが違えば送らない)。添付の名前・中身は ログ・例外・repr に出さない

webview は読まない(窓は app.py が開いて WebSession.attach_compare で渡す。テストは偽の窓を渡す)。
"""

import dataclasses
import math
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from driftpilot.batch_io import JSONL_SUFFIX, DeviceSplitError
from driftpilot.core.batch import run_compare
from driftpilot.core import (
    DEFAULT_MAX_TOTAL_DIFFS,
    MAX_PATTERNS,
    CompareCancelled,
    CompareOutcome,
    CompareRequest,
    Conversation,
    LlmRequest,
    MultiCompareOutcome,
    Unpaired,
    attach_whole_answer,
    whole_candidates,
    whole_sections,
)
if TYPE_CHECKING:
    from driftpilot.llm_analyzer.masking import Masker
from driftpilot.gui_web.answer_progress import (
    TARGET_ANALYSIS,
    TARGET_FOLLOW_UP,
    AnswerProgress,
    AnswerStream,
    ApiErrorSink,
    done_thought,
)
from driftpilot.gui_web.attachment_list import AttachmentList
from driftpilot.gui_web.bridge import Api, _failure, _guarded, notify
from driftpilot.gui_web.call_errors import BadRequest as _BadRequest
from driftpilot.gui_web.other_tabs import (
    OtherTabs,
    TabRow,
    comparing_row,
    multi_row,
    not_compared_row,
    opened_row,
    refusal_text,
    single_row,
)
from driftpilot.gui_web.drop_order import dropped_paths, order_pair
from driftpilot.gui_web.pending_confirm import PendingConfirm
from driftpilot.gui_web.rule_ai import RuleAi
from driftpilot.gui_web.session import WebSession
from driftpilot.gui_web.state_summary_view import NOT_READ, StateSummaryState, summarizing, unwrap
from driftpilot.gui_web.structured_list_view import StructuredListView
from driftpilot.gui_web.table_filters import SYNC_CATEGORY, SYNC_RAW, TableFilters
from driftpilot.gui_web.settings_change import PROFILES, RAW_DEFAULTS, SETTINGS, SettingsChange, quietly
from driftpilot.gui_web.voice import PANE_AI as VOICE_PANE_AI
from driftpilot.gui_web.voice import PANE_COMPARE as VOICE_PANE_COMPARE
from driftpilot.gui_web.voice import TARGET_BOTH as VOICE_TARGET_BOTH
from driftpilot.gui_web.voice import VoiceHub, hidden_view
from driftpilot.gui_web.result_files import FileResult, report_plan, save_file, write_report
from driftpilot.gui_web.voice_correct import VoiceCorrector, same_destination, voice_context, voice_prompt
from driftpilot.llm_analyzer import (
    ApiErrorText,
    InstructionEdit,
    LLMClient,
    PromptParts,
    for_display,
)
from driftpilot.llm_analyzer.attachments import (
    HEAD_BYTES,
    UNREADABLE,
    UNSUPPORTED_KIND,
    Attachment,
    AttachmentPlan,
    FollowUpAttachments,
    PickSource,
    Refusal,
    attachment_candidate,
    digests as attachment_digests,
    follow_up_attachments,
    must_confirm,
    plan_attachments,
    read_attachment,
)
from driftpilot.llm_analyzer.client import (
    LLMConnectionError,
    LLMResponseError,
    StreamStopped,
    accepts_files,
    ask_with_attachments,
    ask_with_deltas,
)
from driftpilot.llm_analyzer.follow_up import (
    ADDED,
    ANSWER,
    MAX_QUESTION_CHARS,
    MAX_TURNS,
    QUESTION,
    REBUILD_MISMATCH,
    REBUILD_NOTHING,
    REBUILD_TOO_LONG,
    AddedDiff,
    AddedInput,
    Continuation,
    SingleFirst,
    WholeFirst,
    added_section,
    build_added,
    build_follow_up,
    check_typed_text,
    prompt_too_long,
    rebuild_added_diff,
    rebuild_additions,
    rebuild_after_text,
    rebuild_whole_after_text,
    replay_masker,
    same_sent_body,
)
from driftpilot.llm_analyzer.other_compare import (
    OVER_PROMPT,
    OtherBlock,
    OtherCompares,
    build_others,
    over_limit,
    refusal_detail,
)
from driftpilot.llm_analyzer.payload import AfterText, build_after_text, pick_body_lines, source_of
from driftpilot.llm_analyzer.prompt import check_prompt_template, normalize_newlines, with_after_text
from driftpilot.llm_analyzer.question_shape import QuestionShape
from driftpilot.llm_analyzer.types import LlmAnalysis
from driftpilot.llm_constants import DEFAULT_MAX_PROMPT_CHARS, MAX_MAX_PROMPT_CHARS, full_text_limit
from driftpilot.llm_settings import (
    WORKDIR_CONFIG,
    LlmSettings,
    SettingsError,
    auto_compare_enabled,
    auto_send_llm_enabled,
    auto_send_target,
    auto_update_check_enabled,
    is_cli,
    character_enabled,
    load_settings,
    voice_settings,
)
from driftpilot.messages import (
    RAW_ADD_CONFIRM_NO,
    RAW_ADD_CONFIRM_TITLE,
    RAW_ADD_CONFIRM_YES,
    RAW_ADD_NONE,
    RAW_ADD_TITLE,
    RAW_DEFAULTS_TITLE,
    RAW_FOLLOW_KEPT,
    RAW_FOLLOW_LOADED,
    RAW_HANDOFF_DIFFERS,
    raw_add_over_limit,
    raw_added_band,
    raw_follow_pending,
    DEVICE_SPLIT_CONFIRM_TITLE,
    DIALOG_CANCEL,
    DEVICE_SPLIT_CONFIRM_YES,
    device_split_confirm_body,
    device_split_done,
    device_split_not_opened,
    BATCH_NOT_SENT_TITLE,
    BATCH_SAVED_TITLE,
    REREAD_NOT_SENT,
    COMPARE_ADDED_DIFF_MISMATCH,
    COMPARE_AI_ADDED_LABEL,
    COMPARE_AI_BAND_ATTACH,
    COMPARE_AI_BAND_UNMASKED,
    COMPARE_AI_BAND_UNMASKED_ATTACH,
    COMPARE_AI_BLANK_REASON,
    COMPARE_AI_BUTTON_CONFIRM,
    COMPARE_AI_BUTTON_SEND,
    COMPARE_AI_PLACEHOLDER_FOLLOW_UP,
    COMPARE_AI_ROW_CLEAR,
    COMPARE_AI_TARGET_LABEL,
    COMPARE_AI_TARGET_PREFIX,
    COMPARE_AI_NO_PAIRS,
    COMPARE_AI_ROW_QUESTION,
    COMPARE_AI_SHOWN_NO_DIFF,
    COMPARE_AI_SHOWN_NO_RAW,
    COMPARE_AI_SHOWN_ROW,
    COMPARE_AI_SHOWN_UNPARSED,
    COMPARE_AI_SHOWN_UNREAD,
    COMPARE_AI_PREPARING,
    COMPARE_AI_QUEUED,
    COMPARE_QUEUED,
    COMPARE_AI_PROFILE_FAILED_TITLE,
    COMPARE_AUTO_SENDING,
    COMPARE_ELAPSED_MARK,
    COMPARE_CLEAR_BUSY,
    COMPARE_CLEAR_NOTHING,
    COMPARE_DROP_FOLDER,
    COMPARE_DROP_NO_PATH,
    COMPARE_DROP_TITLE,
    COMPARE_FAILED_TITLE,
    COMPARE_FIRST_REQUEST_AUTO,
    COMPARE_FIRST_REQUEST_BOX,
    COMPARE_FIRST_REQUEST_EDITED,
    COMPARE_FIRST_REQUEST_NO_PROMPT,
    COMPARE_FIRST_REQUEST_PROMPT,
    COMPARE_FOLLOW_UP_ASKING,
    COMPARE_FOLLOW_UP_NOTICE_TITLE,
    COMPARE_FULL_TEXT_BUSY,
    COMPARE_FULL_TEXT_MISMATCH,
    COMPARE_FULL_TEXT_MULTI_FIRST,
    COMPARE_FULL_TEXT_NOT_CONFIG,
    COMPARE_FULL_TEXT_NOT_SENT,
    COMPARE_FULL_TEXT_NOT_YET,
    COMPARE_FULL_TEXT_OPENED,
    COMPARE_FULL_TEXT_PAIR,
    COMPARE_FULL_TEXT_UNPAIRED,
    COMPARE_HANDED_ANSWER_TITLE,
    COMPARE_HANDED_ANSWER_UNUSED,
    COMPARE_LLM_SETTINGS_TITLE,
    COMPARE_MULTI_NOTHING_TO_SAVE,
    COMPARE_OPEN_FAILED_TITLE,
    COMPARE_PROMPT_FAILED_TITLE,
    COMPARE_READ_FAILED_TITLE,
    COMPARE_SAVE_FAILED_TITLE,
    COMPARE_SAVED_NO_WORDS,
    COMPARE_SEGMENTS,
    COMPARE_SEGMENTS_WAITING,
    COMPARE_TAB_RAW,
    COMPARE_TAB_STRUCTURED,
    COMPARE_TAB_UNPARSED,
    DIALOG_NO,
    DIALOG_OK,
    DIALOG_YES,
    FOLLOW_UP_ANSWER_LABEL,
    FOLLOW_UP_QUESTION_LABEL,
    COMPARE_FOLDER_NO_AUTO_SEND,
    HANDOFF_NOT_STARTED,
    LLM_PREVIEW_CHANGED,
    LLM_PREVIEW_TITLE,
    all_tab_title,
    auto_send_band,
    auto_send_settings_unreadable,
    batch_llm_nothing_to_send,
    batch_llm_over_limit,
    compare_ai_fold,
    compare_ai_key_hint,
    compare_ai_placeholder_empty,
    compare_ai_progress,
    compare_ai_row_title,
    compare_ai_target,
    compare_elapsed,
    compare_filter_all,
    compare_handed_answer_note,
    compare_paste_title,
    compare_raw_folded,
    compare_reread_failed,
    compare_reread_note,
    compare_box_prompt_invalid,
    compare_save_note,
    compare_saved_no_profile,
    compare_send_pairs,
    compare_status_with_reread,
    compare_warning_line,
    export_settings_unreadable,
    follow_up_destination_changed,
    follow_up_failed,
    follow_up_limit,
    follow_up_refused,
    follow_up_too_long,
    follow_up_unavailable,
    full_text_too_long,
    gui_web_call_failed,
    instruction_too_long,
    multi_unpaired_not_saved,
    prompt_refused_text,
    user_prompt_template_ignored,
    with_prompt_limit_hint,
    workdir_api_key_ignored,
    workdir_limits_ignored,
)
from driftpilot.screen_model.batch_model import JSONL_WILDCARD, limit_lines
from driftpilot.screen_model.model import (
    AUTO_PLATFORM,
    CANCELLED,
    attachments_sent_multi,
    attachments_sent_outcome,
    EXPORT_FILE_TYPES,
    EXPORT_KINDS,
    EXPORT_PAIRS,
    KIND_CHOICES,
    MODE_CHOICES,
    PASTED_NAME,
    SIDE_LABEL,
    SIDES,
    InputReadError,
    LlmPlan,
    MultiView,
    OutcomeView,
    SavedResultError,
    ScreenInput,
    Side,
    SideSource,
    SideView,
    WEB_PLATFORM_CHOICES,
    AllRow,
    all_marks,
    all_rows,
    analyze_pair_screen,
    answer_blocks,
    answer_copy_text,
    approve,
    with_current_premise,
    with_attachments,
    analysis_template,
    analyze_screen,
    auto_send_all,
    build_request,
    build_save_record,
    carry_send_checks,
    category_counts,
    compare_screen,
    export_choices,
    export_filename,
    find_diff,
    fold_ranges,
    input_summary,
    is_current,
    multi_rest,
    multi_view,
    opened_multi,
    opened_view,
    opened_answer_index,
    pair_by_hand_screen,
    pair_records,
    pair_tab,
    partner_choices as model_partner_choices,
    pasted,
    plan_llm,
    raw_marks,
    read_file,
    read_saved_lines_raw,
    read_saved_raw,
    resaved_lines,
    row_target,
    save_state,
    segment_index,
    segment_items,
    segment_number,
    segment_views,
    progress_percent,
    progress_status,
    stage_label,
    structured_marks,
    suggested_filename,
    suggested_multi_filename,
    unpair_screen,
    exclude_rows,
    exclude_screen,
    excluded_names,
    restore_screen,
    view_outcome,
    wants_preview,
    web_kind_platform,
    web_settings_summary,
    whole_answer_lines,
    with_full_text,
    with_unmasked,
    with_question,
    with_template,
    with_others,
)
from driftpilot.raw_keys import DEFAULT_RAW_OPTIONS, RawOptions
from driftpilot.screen_model.batch_model import BatchOrigin, BatchPair, CompareHandoff, HandedAnswer
from driftpilot.screen_model.compare_tabs import TabFacts
from driftpilot.screen_model.device_tree import DeviceGroup, device_groups, row_names, send_state
from driftpilot.messages import device_send_label
from driftpilot.core import AddedCompares
from driftpilot.llm_analyzer.types import SentCompare
from driftpilot.messages import (
    COMPARE_OTHERS_NOTICE_TITLE,
    compare_others_added_title,
    compare_others_bubble_title,
    compare_others_unavailable,
    llm_preview_other_row,
)
from driftpilot.screen_model.model import (
    DeviceNotice,
    diff_count,
    SendBasis,
    basis_change,
    current_send_basis,
    prompt_limit_lowered,
    device_notice,
    device_split_reason,
    write_device_files,
    RAW_FOLD_CONTEXT,
    RAW_MARK_LABEL,
    append_raw_rules,
    raw_add_confirm_body,
    raw_additions,
    raw_baseline,
    raw_defaults_file,
    raw_typed_differs,
    write_raw_defaults_file,
    RawSettings,
    raw_examples,
    outcome_raw_options,
    raw_form_defaults,
    raw_form_from_settings,
    raw_form_values,
    raw_line_rules,
    raw_move_labels,
    raw_options_summary,
    raw_rule_rows,
    raw_set_aside_rows,
    read_context_lines,
    read_raw_form,
    saved_raw_settings_line,
)
from driftpilot.messages import (
    ATTACH_NOT_ADDED_TITLE,
    CAPI_ATTACH_FILE_TYPES,
    CAPI_INPUT_FILE_TYPES,
    CAPI_OPEN_RESULT_FILE_TYPES,
    FOLLOW_UP_ATTACH_CHANGED,
    RAW_OPTIONS_INVALID_TITLE,
    attach_refused_line,
)
from driftpilot.screen_model.column_filters import (
    find_visible_diff,
)
from driftpilot.screen_model.same_changes import (
    raw_same_counts,
    same_change_counts,
)
from driftpilot.screen_model.settings_model import (
    ProfileChoices,
    active_api_format,
    destination_of,
    llm_choices,
    prompt_choices,
    use_prompt,
    use_selected,
)
from driftpilot.screen_model.settings_model import workdir_destination_key, workdir_destination_note
from driftpilot.screen_model.worker import TURN_QUEUED, TURN_REFUSED, AiTicket, CompareWorker
from driftpilot.storage import StoredRecord, resaved_record
from driftpilot.ui_state import (
    COMPARE_AI_HIDDEN_KEY,
    COMPARE_SPLIT_LEFT_KEY,
    COMPARE_STRUCTURED_LIST_SPLIT_KEY,
    COMPARE_STRUCTURED_VIEW_KEY,
    STRUCTURED_LIST_SPLIT_MAX,
    STRUCTURED_LIST_SPLIT_MIN,
    load_compare_layout,
    load_compare_structured_list_split,
    load_compare_structured_view,
    save_compare_layout,
    ui_state_path,
)

# Python から画面への知らせの種類。static/js/compare.js が受け、state() を呼び直す
CHANGED_EVENT = "compare.changed"
# 「設定…」で開けるタブ(省くと今と同じ。知らせの「更新…」は "update"。REQ-252 §5)
SETTINGS_TABS = (None, "update")
# 比べている間の進み具合の時計(途中の答えの時計は answer_progress の _clock)。時計はテストで差し替える
_clock = time.monotonic
# 窓のファイルのダイアログの種類(webview.FileDialog の OPEN・SAVE の値。webview は読まない)と、選べるファイルの種類(wx と同じ)
DIALOG_OPEN = 10
DIALOG_FOLDER = 20
DIALOG_SAVE = 30
INPUT_FILE_TYPES = CAPI_INPUT_FILE_TYPES
ATTACH_FILE_TYPES = CAPI_ATTACH_FILE_TYPES  # 「添付…」で選べるファイル(REQ-412)
SAVE_FILE_TYPES = ("JSON (*.json)",)
# まとめて比べた結果の保存(JSON Lines。一括比較の窓と同じ)
MULTI_SAVE_FILE_TYPES = (JSONL_WILDCARD.split("|")[0],)
OPEN_RESULT_FILE_TYPES = CAPI_OPEN_RESULT_FILE_TYPES
MODE_VALUES = tuple(value for value, _ in MODE_CHOICES)
KIND_VALUES = tuple(value for value, _ in KIND_CHOICES)
TAB_ORDER = ("structured", "raw", "unparsed")
# 「全部」のタブ(ADR-0152 決定7)。まとめて比べたときだけ結果のタブの先頭に出す。行は all_rows() で渡す(TAB_ORDER には入れない)
TAB_ALL = "all"
# 「状態の変化」のタブ(ADR-0266 決定5 / REQ-407)。「全部」のタブの左。要約は state_summary_view の部品が持ち、行は state_rows() で渡す。
# AI の対象(_current_target)は「全部」のタブと同じ扱い
TAB_STATE = "state"
# 画面がまだ知らせていないときに表示中とみなす (タブ, カテゴリ)(REQ-312 §2: 構造化比較のタブ・絞り込み無し)
DEFAULT_SHOWN: tuple[str, str | None] = ("structured", None)
# 結果が無いときのタブの題(wx の最初の題と同じ)
EMPTY_TITLES = {"structured": COMPARE_TAB_STRUCTURED, "raw": COMPARE_TAB_RAW, "unparsed": COMPARE_TAB_UNPARSED}
# 画面の欄の値(form)の既定。AI のチェックボックスは無い(「AI に送る」のボタン。ADR-0080 決定1)。
# 種類と機種は「自動」(ADR-0151 決定4。wx の既定は config・指定なしのまま)。config_platform は WEB_PLATFORM_CHOICES の番号で、0 が自動
DEFAULT_FORM: dict[str, Any] = {
    "mode": MODE_VALUES[0],
    "kind": "auto",
    "config_platform": 0,
    "platform": "",
    "command": "",
    "before_segment": 0,
    "after_segment": 0,
}
# 比較を始めた理由(終わったときの扱いが違う)。比較だけ・送信前の確認の1回目・承認した2回目・自動送信
RUN_COMPARE, RUN_PREVIEW, RUN_APPROVED, RUN_AUTO_SEND = "compare", "preview", "approved", "auto_send"
# 一括比較の答えを持ってきた「比較画面で開く」の後の比較(ADR-0170 決定2)。表示は RUN_COMPARE と同じ。AI は呼ばず、自動送信もしない
RUN_HANDOFF = "handoff"
# まとめて比べた結果で、手で組にした1組だけを比べ直す回(REQ-269)。表示は結果の面。AI は呼ばず、自動送信もしない
RUN_PAIRING = "pairing"
# 「AI で解析」の2つの回(送信前の確認の1回目・承認した2回目)。比較はやり直さず、持っている結果から AI の工程だけを行い、
# 終わっても結果の表示(組の一覧・表・選んでいる組)は作り直さない(REQ-264 §2)
AI_ONLY_RUNS = (RUN_PREVIEW, RUN_APPROVED)
# 比較の門を取る回(順番待ちに入る。ADR-0294 決定13)。ほかは、送る文を作る回(何も取らない)と、承認して送る回(AI の枠を待つ)
_COMPARE_RUNS = (RUN_COMPARE, RUN_HANDOFF, RUN_PAIRING, RUN_AUTO_SEND)
# 単純比較の設定の属性。「比べ直す」の回が終わらなかったときに、入れ替える前の値へ戻す(CompareApi._raw_undo)
_RAW_UNDO_NAMES = ("_raw", "_raw_values", "_raw_context", "_raw_baseline", "_raw_context_baseline", "_raw_band")
# view を描く窓(ADR-0160 決定6)。比較の窓と AI の窓。AI の知らせには印 NOTICE_PANE: PANE_AI を付ける(画面には出さない)
PANE_COMPARE, PANE_AI = "compare", "ai"
NOTICE_PANE = "pane"


def _filters(view: OutcomeView | None, context: int = RAW_FOLD_CONTEXT) -> dict[str, Any]:
    """result() に足す、差分の要約と絞り込みの値(ADR-0155 決定1・2 / REQ-215 §2)。結果が無ければ空の一覧。

    - raw_folds: 「差分のみ表示」で折りたたむ範囲(raw_rows の番号)と、その行の文。context は前後の行数(REQ-228 §2)
    - categories: 構造化比較の表の上のチップ(件数の多い順、同数は名前の順)。種類が 2 つ以上のときだけ入れ、1 つ以下は []
    - categories_all: 「すべて N」の文(N は構造化比較の行の総数)
    件数と文字は Python が作り、行を隠すのは画面が行う。
    """
    if view is None:
        return {"raw_folds": [], "categories": [], "categories_all": compare_filter_all(0)}
    counts = category_counts(view.structured_rows)
    return {
        "raw_folds": [
            {"start": fold.start, "count": fold.count, "text": compare_raw_folded(fold.count)}
            for fold in fold_ranges(view.raw_rows, context)
        ],
        "categories": [{"value": name, "label": f"{name} {count}"} for name, count in counts] if len(counts) >= 2 else [],
        "categories_all": compare_filter_all(len(view.structured_rows)),
    }


# 押せないタブを選んでいたときに移るタブ(ADR-0164 決定1)
FALLBACK_TAB = "raw"


def _tab_states(off: str | None) -> dict[str, Any]:
    """result() に足す、構造化比較のタブと構造化不可の行のタブの押せる・押せない(ADR-0164 決定1・2)。

    off は OutcomeView.structured_off(押せない理由の文。押せるなら None)。2 つのタブは同じ値。
    fallback_tab は、選んでいるタブが押せなくなったときに画面が移るタブ。
    """
    state = {"disabled": off is not None, "reason": off}
    return {"tabs": {"structured": dict(state), "unparsed": dict(state)}, "fallback_tab": FALLBACK_TAB}


# 比べない列(REQ-367 §3)。名前は ntc-templates の列の名前(英数字と _ だけ)。この窓だけの設定で、20 個まで
SKIP_COLUMN_MAX = 20
_SKIP_COLUMN_NAME = re.compile(r"[A-Za-z0-9_]{1,64}")


def _same_log_texts(known: ScreenInput, inp: ScreenInput) -> bool:
    """複数の機器の知らせ(device_notice。前と後の文だけから作る)が、known と inp で同じになるか。同じ物なら文は比べない。"""
    return known is inp or (known.before.text == inp.before.text and known.after.text == inp.after.text)


def _run_at_once(fn: Callable[..., Any], *args: Any) -> None:
    """CompareWorker の post。wx の wx.CallAfter の代わりに、受け取った関数をそのまま(ワーカーのスレッドで)呼ぶ。"""
    fn(*args)


def _is_index(value: Any, count: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < count


def _read_head(path: Path) -> bytes | None:
    """ファイルの先頭を少しだけ読む(ドロップの振り分け用。REQ-412)。開けなければ None。"""
    try:
        with path.open("rb") as handle:
            return handle.read(HEAD_BYTES)
    except OSError:
        return None


def _read_attachments(paths: list[Path], current: tuple[Attachment, ...]) -> tuple[list[Attachment], list[Refusal]]:
    """ロックの外で呼ぶ。ファイルを順に読んで添付にする。上限は今の並び(current)と、ここまでに読んだ物を足して見る。

    入れられた物と、入れなかった物(名前と理由の種類だけ。中身は持たない)を返す。
    """
    added: list[Attachment] = []
    refused: list[Refusal] = []
    for path in paths:
        result = read_attachment(path, (*current, *added))
        if isinstance(result, Attachment):
            added.append(result)
        else:
            refused.append(result)
    return added, refused


# 送った添付の SHA-256: (最初の文に入った文字の添付, ファイルのまま渡した添付)
_Sent = tuple[tuple[str, ...], tuple[str, ...]]


def _sent_attachments(llm: LlmRequest | None) -> _Sent:
    """送る要求に入れた添付を、最初の文に入る文字の添付と、ファイルのまま渡す添付に分けた SHA-256(REQ-412)。添付が無ければ空。

    分け方は analyze が送るときと同じ(送り先の形と、接続が添付の口を持つか)。送った答えが届いたら、会話の値になる。
    """
    if llm is None or not llm.attachments:
        return (), ()
    split = plan_attachments(llm.attachments, llm.attachment_target, accepts_files=accepts_files(llm.client))
    return tuple(item.sha256 for item in split.texts), attachment_digests(split.files)


def _pages_note(files: Sequence[Attachment]) -> str | None:
    """渡すファイルのうち、選んだページだけの PDF の対応の 1 行(続けての質問の送る文に足す。REQ-438)。無ければ None。"""
    from driftpilot.llm_analyzer.analyze import pages_notes
    notes = pages_notes(files)
    return "\n".join(notes) if notes else None


def _sent_from_plan(split: AttachmentPlan) -> _Sent:
    """analyze が知らせた分け方から、最初の文に入る文字の添付と、ファイルのまま渡した添付(選んだページだけの PDF を含む)の SHA-256(REQ-438)。"""
    return tuple(item.sha256 for item in split.texts), attachment_digests(split.files)


class _AttachmentsTap:
    """送る要求の on_attachments(REQ-438)。analyze が送る前に知らせる分け方(選んだページだけの PDF を含む)を覚えるだけ(ワーカーのスレッドから呼ばれる)。"""

    def __init__(self) -> None:
        self.plan: AttachmentPlan | None = None

    def __call__(self, plan: AttachmentPlan) -> None:
        self.plan = plan

    def __repr__(self) -> str:
        return f"_AttachmentsTap(plan={self.plan is not None})"


def _attachment_split(plan: LlmPlan | None) -> AttachmentPlan | None:
    """確認で見せる、送る添付・送らない添付の分け方(REQ-412 / ADR-0276 決定3)。添付が無い・送る接続が無いときは None。

    approve(送る直前の承認)と同じ決め方: 送り先の形(plan.send.attachment_target)と、送る接続が添付の口を持つか。
    """
    if plan is None or plan.send is None or not plan.first.attachments:
        return None
    return plan_attachments(
        plan.first.attachments, plan.send.attachment_target, accepts_files=accepts_files(plan.send.client)
    )


def _renamed_paste(source: SideSource | None, side: Side) -> SideSource | None:
    """入れ替えで side に入る入力。貼り付け(path が無い)なら名前をその側の PASTED_NAME にする。ファイルはそのまま。"""
    if source is None or source.path is not None:
        return source
    return dataclasses.replace(source, name=PASTED_NAME[side])


def _answered(llm: LlmAnalysis | None) -> bool:
    """送って答えが届いた AI 解析か(追加の質問ができる結果。ADR-0081 決定1)。"""
    return (
        llm is not None
        and llm.status == "done"
        and llm.transmitted
        and isinstance(llm.payload, str)
        and isinstance(llm.answer, str)
    )


def _selected_command(outcome: CompareOutcome) -> str | None:
    """選んだ変更前の区間のコマンド(AI の面の「質問の対象」に出すだけ。送らない)。分からなければ None。"""
    segmentation = outcome.segmentation
    if segmentation is None:
        return None
    selected = segmentation["before"].selected
    return selected.command if selected is not None and selected.command else None


@dataclasses.dataclass(frozen=True, eq=False)
class _OpenedSaved:
    """開いた保存の結果(REQ-242 §4)。保存し直しと、保存の答えへの追加の質問に使う。

    raw は読み込んだ JSON の値(1件は dict、.jsonl は行の dict の並び)、records は組み立てた行(1件は1つ)、
    whole は答えを持つ行の位置(1件は 0、.jsonl は全体の答えを入れた行。無ければ None)、multi は .jsonl か。
    同じ開いた結果かは is で比べる(eq=False)。
    """

    raw: Any
    records: tuple[StoredRecord, ...]
    whole: int | None
    multi: bool

    @property
    def llm(self) -> LlmAnalysis | None:
        """答えを持つ行の AI 解析(無ければ None)。"""
        return None if self.whole is None else self.records[self.whole].outcome.llm

    @property
    def conversation(self) -> Conversation | None:
        """答えを持つ行の保存したやり取り(無ければ None)。"""
        return None if self.whole is None else self.records[self.whole].outcome.conversation


@dataclasses.dataclass(frozen=True, eq=False)
class _Correction:
    """音声入力の「LLM で文脈を踏まえて直す」の持ち物(ADR-0233 決定4 / REQ-342)。マイクのボタンで録音を止めたとき(stop を書く時点)に決める。

    context は stop に付ける、やり取りの古い順の {"role", "content"} の並び(20 件まで)。destination は、そのやり取りの送り先の
    プロファイル (id, 名前)。name_only は保存から戻した記録(名前だけ)なので名前で比べるか。words は最初に送ったときの秘密の語
    (直す文の確かめには、これと今の設定の語の両方を使う)。epoch・result_key・opened_saved は、同じやり取り・同じ結果・同じ開いた保存かの確かめ用。
    送った文・話した文字は持たない。
    """

    context: tuple[dict[str, str], ...]
    destination: tuple[str, str]
    name_only: bool
    words: tuple[str, ...]
    epoch: int
    result_key: object
    opened_saved: "_OpenedSaved | None"


# 表示中の差分の対象(REQ-312 / ADR-0218 決定3): (タブ, カテゴリ, まとめての比較で組を選んでいるときの pairs の位置)。
# 全コマンド比較結果のタブは ("all", None, None)
# 前のやり取りをたたむ(REQ-434 §5): 3 往復を超えたら新しい 2 往復を残してたたむ。頭に出す最初の質問の文字数
FOLD_AFTER_ROUNDS = 3
FOLD_KEEP_ROUNDS = 2
FOLD_HEAD_CHARS = 30

_Target = tuple[str, str | None, int | None]
# 単純比較の表の 1 行だけを聞くときの対象の行(REQ-366 §6): (変更前の行番号, 変更後の行番号)。片側が無い行はその側が None
_Row = tuple[int | None, int | None]


@dataclasses.dataclass(frozen=True, eq=False)
class _Reread:
    """比べ始める前に、ファイルから選んだ側を読み直す予定(ADR-0261 / REQ-397)。ロックの中(_begin)で作り、ロックの外(_begin_after_read)で使う。

    sources は予定を作ったときの両側の入力そのもの(読んでいる間に入力が替わったかを「同じものか」で確かめる)。
    sides は読み直す側(パスのある側。選んだ直後の側は入れない)。auto は自動の比較から来た予定か(読めないときの知らせを 1 回に絞る)。
    """

    sources: dict[Side, SideSource]
    sides: tuple[Side, ...]
    auto: bool


@dataclasses.dataclass(frozen=True)
class _AskMeta:
    """表示中の差分への質問の持ち物(REQ-312)。送信前の確認と組で持ち、答えが届いたときに対象を覚える。

    holder はまとめての比較で組を選んで聞いたときの (その組の pairs の位置, 差し替える前のその組の llm)。
    全コマンド比較結果・1組の比較では None。
    """

    target: _Target
    holder: tuple[int, LlmAnalysis | None] | None = None
    # 単純比較の 1 行だけを聞いたときの (変更前の行番号, 変更後の行番号)。それ以外は None(REQ-366 §6)
    row: _Row | None = None
    # 最初の送信が差分を絞った形(REQ-432)。答えが届いたとき _answer_shape に覚え、続けての質問の全文の作り直しで同じ形に絞る。
    # 全コマンド比較結果のタブで聞いたとき(絞らない)は None
    shape: QuestionShape | None = None


@dataclasses.dataclass(frozen=True)
class _ShownInfo:
    """表示中の差分に質問できるかと、送る値(REQ-312 §4.1。_shown_info が作る)。

    ok が偽のとき、reason は押せない理由の文(共通の条件〈比較中など〉が崩れているときは None)。
    ok が真のとき、prefer・category・kind は LlmRequest に入れる値、target は答えの対象、position は組を選んだときの
    pairs の位置、whole は全コマンド比較結果のタブか。text は AI の面に出す「質問の対象: …」(見えていれば ok でなくても入る)。
    """

    ok: bool
    reason: str | None = None
    prefer: str | None = None
    category: str | None = None
    kind: str | None = None
    target: _Target | None = None
    position: int | None = None
    whole: bool = False
    text: str | None = None
    raw_lines: _Row | None = None  # 単純比較の 1 行だけを聞くときの対象の行(REQ-366 §6)
    # 構造化比較のタブで隠している行のうち、送らない構造化差分の位置(REQ-389 §5。隠していなければ None)
    skip: tuple[int, ...] | None = None
    # 単純比較のタブで、印の列の絞り込みで隠している行の差分の位置(REQ-391 §6。隠していなければ None)
    skip_raw: tuple[int, ...] | None = None


@dataclasses.dataclass(frozen=True, repr=False)
class _AddedTurn:
    """会話に足した差分 1 件(REQ-434)。title は題、body は送った形の差分の行(伏せた後)。送る文の節は added_section で作る。

    別の比較を足した件(REQ-449)は compares に足したタブを、text に送った節の全部(表示中の差分も一緒に足したときはその節も)を持つ。
    body は表示中の差分の行だけ(無ければ空)。sent_diffs は表示中の差分の送った件数(上限を合わせて数える)。
    """

    title: str
    body: str
    compares: tuple[SentCompare, ...] = ()
    text: str = ""
    sent_diffs: int = 0

    def section(self) -> str:
        return self.text if self.compares else added_section(self.title, self.body)

    def __repr__(self) -> str:
        return "_AddedTurn()"


@dataclasses.dataclass(frozen=True, repr=False)
class _AddedPending:
    """会話に足す物の持ち物(送る前の確認と組で持ち、答えが届いたら会話に入れる。REQ-434・REQ-449)。

    turn は足す件、continuations は同じ Masker の続きで同じ節を作り直す記録、target と row は答えが届いたら
    「会話に入れた対象」に足す表示の対象(_Target と単純比較の 1 行。表示中の差分を足さないときは None)。
    others と block は足す別の比較の写しと作った節(足さないときは None)。中身は repr に出さない。
    """

    turn: _AddedTurn
    continuations: tuple[Continuation, ...]
    target: _Target | None
    row: _Row | None
    source: AddedInput | None
    # 足す差分の範囲の単純比較の差分の行(100 ページを超える PDF のページを手元で選ぶ材料。送る文には入れない。REQ-438)
    picks: tuple[str, ...] = ()
    others: OtherCompares | None = None
    block: OtherBlock | None = None

    def __repr__(self) -> str:
        return "_AddedPending()"


def _prompt_name(settings: LlmSettings) -> str:
    """最初の依頼の文に入れるプロンプトの名前(送ったときの設定の名前。無ければ「-」。ADR-0179 決定1)。"""
    return settings.prompt_profile_name or COMPARE_FIRST_REQUEST_NO_PROMPT


@dataclasses.dataclass
class _Progress:
    """比べている間の進み具合の持ち物(ADR-0262・REQ-398)。ロックの中でだけ読み書きする。

    started は始めた時刻(_clock)、with_llm は AI を行う回か(% の工程の数え方)、percent は今の % (AI だけの回は None)、
    plain は工程の名前だけの文、template は経過の印({elapsed})入りの文(最初の工程が届くまでは両方 None)。
    """

    started: float
    with_llm: bool
    percent: int | None
    plain: str | None = None
    template: str | None = None


@dataclasses.dataclass
class _Waiting:
    """比較の順番待ち(ほかの窓が比較中で、列に入っている間。ADR-0294 決定13)。ロックの中でだけ読み書きする。

    kind は始めようとした理由(RUN_*。待つ間の表示の場所を決める)。again は番が来たときに、今の状態でもう一度始める関数
    (始めたら True。始めなかったら False で、呼んだ側が門を返して次へ渡す)。
    """

    kind: str
    again: Callable[[], bool]


class _Asking:
    """追加の質問を送っている間のワーカー(スレッド1本)。送る文と質問は持たない(スレッドに渡す関数のローカル変数だけ)。

    cancelled は「中止」の印(送った要求は止められないので、届いた答えを捨てる)。
    epoch はやり取りを始めた番号(やり取りを消すと変わる。違えば届いた答えを捨てる)。status はステータスの左の元の文。
    pair は送ったときに選んでいた一覧の行(まとめての比較。違う組に切り替えた後に届いた答えは捨てる。1組の比較は 0)。
    """

    def __init__(self, run: Callable[["_Asking"], None], epoch: int, status: str, pair: int = 0) -> None:
        self.cancelled = False
        self.epoch = epoch
        self.status = status
        self.pair = pair
        self.ticket: AiTicket | None = None  # AI の枠の札(取れていれば granted。待っている間は送らない。ADR-0294 決定5)
        self._thread = threading.Thread(target=run, args=(self,), name="driftpilot-follow-up", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive()


@dataclasses.dataclass(frozen=True, repr=False)
class _PairMark:
    """一括比較の「比較画面で開く」で受け取った組の覚え(REQ-448 §3)。同じ組を開いているタブへ移るときに使う。

    answer は受け取った一括比較の答え。remembered は結果を返すかを決める、受け取った入力(単純比較の設定と比べない列は
    既定)。入力の文を持つので repr に出さない。
    """

    handoff: CompareHandoff
    answer: HandedAnswer | None
    remembered: ScreenInput | None


@dataclasses.dataclass(frozen=True, repr=False)
class _LoadedSaved:
    """選んで読んだ保存の結果(まだ表示していない)。opened は opened_view・opened_multi の返す組。"""

    opened: tuple[Any, ...]
    saved: _OpenedSaved


class CompareApi(Api):
    """比較画面から呼べるメソッド(window.pywebview.api.<名前>)。REQ-103 の app_info・messages も使える。

    session は窓をまたいで共有する門と設定の窓(WebSession)。
    cwd・env・platform・home は LLM の設定の読み元(テストで一時フォルダを渡す。省くと利用者の設定)。
    client_factory は LLM の client を作る関数(テストで偽物にする)。post は CompareWorker の戻し方、runner は比較の関数。
    """

    def __init__(
        self,
        session: WebSession,
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        platform: str | None = None,
        home: Path | None = None,
        client_factory: Callable[..., LLMClient] | None = None,
        post: Callable[..., Any] = _run_at_once,
        runner: Callable[..., CompareOutcome] = run_compare,
        voice: VoiceHub | None = None,
    ) -> None:
        self._session = session
        self._where: dict[str, Any] = {"cwd": cwd, "env": env, "platform": platform, "home": home}
        # 音声入力(ADR-0233 / REQ-341)。渡さなければ音声入力は無し(ボタンは出ず、知らせも出ない)。ロックの順は、このロック → hub のロック
        self._voice = voice
        # 音声入力の LLM の直し(REQ-342)。直す送信は追加の質問のやり取り・門・送信中の表示に入れない(専用の入れ物が 1 回だけ送る)
        self._voice_corrector = VoiceCorrector()
        if voice is not None:
            voice.bind(
                partial(voice_settings, env=env, platform=platform, home=home), self._voice_deliver, self._voice_correct
            )
        self._client_factory = client_factory
        # ほかのタブの写しを取る口(タブの入口が渡す。番号の集まり → 番号と写し。REQ-449)。無ければほかのタブは無い
        self._others_source: Callable[[tuple[int, ...]], dict[int, TabRow]] | None = None
        self._post = post
        self._runner = runner
        self._window: Any = None
        # 単純比較の設定の「AI に式を頼む…」(REQ-314)。確認と送信は専用の入れ物が持つ(この窓の状態・門・ロックには触らない)
        self._rule_ai = RuleAi(self._where, client_factory, self._notify_rule_ai)
        # 状態はここだけに持つ。js_api の呼び出しとワーカーのコールバックは別々のスレッドで動くので、触るのはロックの中だけ。
        # ロックの順は、このロック → session.lock だけ(session からこの窓を呼ぶのはロックの外)
        self._lock = threading.RLock()
        # --- クリアしても変えないもの(番号・ui-state.json から読んだ値・窓の持ち物。_set_start_state は触らない) ---
        self._raw_fill = 0
        self._worker: CompareWorker | None = None
        self._closing = False
        self._asking: _Asking | None = None
        # 比較の順番待ち(ほかの窓が比較中の間。列に入っているときだけ。ADR-0294 決定13)と、今の比較(承認して送る回・自動送信)が持つ AI の枠の札
        self._waiting: _Waiting | None = None
        self._ai_ticket: AiTicket | None = None
        self._follow_up_epoch = 0
        self._follow_up_revision = 0
        # 届いている途中の答え・残した考え・API のエラー(番号 3 つもここ。クリアしても戻さない。REQ-404)
        self._answer_progress = AnswerProgress()
        # 解析の前に打った文の欄を空にする番号(承認して送った答えが届いたときだけ増やす。REQ-206 §6)
        self._instruction_clear = 0
        # 開いたときの左の面の割合(null は初めの幅)と AI の欄を隠すか(REQ-370。窓の配置のファイル ui-state.json から 1 回だけ読む。REQ-374)。
        # _ai_hidden は自動送信が始まる・一括比較の答えが付くと偽に戻す(ファイルには書かない)。
        # _remembered_* は最後に読んだ・書いた値(同じ値なら書かないために持つ)
        self._split_left, self._ai_hidden = load_compare_layout(ui_state_path(**self._where_user()))
        self._remembered_split: float | None = self._split_left
        self._remembered_hidden: bool = self._ai_hidden
        # 構造化比較のタブの見せ方("list"=一覧と詳細・"table"=表。REQ-409)。ui-state.json から 1 回だけ読む(読めない・使えない値は一覧)。
        # 一覧の絞り込みもこの部品が持つ(メモリだけ。新しい結果・クリアで戻す)。_remembered_structured_view は最後に読んだ・書いた値
        self._list_view = StructuredListView(load_compare_structured_view(ui_state_path(**self._where_user())))
        self._remembered_structured_view: str = self._list_view.mode
        # 「一覧で見る」の一覧と詳細の境目(一覧の割合。無い・範囲の外は None=半分ずつ。REQ-430)。ui-state.json から 1 回だけ読み、窓の間は変えない。
        # _remembered_structured_list_split は最後に読んだ・書いた値
        self._structured_list_split: float | None = load_compare_structured_list_split(ui_state_path(**self._where_user()))
        self._remembered_structured_list_split: float | None = self._structured_list_split
        self._row_prefill = 0
        self._all_revision = 0
        self._tab_revision = 0
        # 番号(画面は変わったときだけ描き直す・入れ直す)
        self._revision = 0
        self._result_revision = 0
        # 表の中身の番号(REQ-264 §2)。表も変わるときは _result_changed で result_revision と一緒に進める。
        # AI の答えだけが変わったとき(送る前の確認・答え)は result_revision だけ進め、画面は表・選んでいる行・位置を描き直さない
        self._rows_revision = 0
        # 開くタブの番号(REQ-282)。新しい結果を出したとき(_show・_show_opened)だけ進める。前後の行数・単純比較の既定の変更など、
        # 比べ直さず表だけ描き直すときは進めない(画面は変わったときだけ open_tab のタブを選ぶ)
        self._open_tab_revision = 0
        self._fill = 0  # 変わったら、画面は欄に form を入れ直す
        self._focus_revision = 0
        self._multi_revision = 0  # 変わったら、画面は一覧の行を作り直す
        self._serial = 0  # プレビュー・確認・知らせの番号
        # AI の窓(ADR-0160)。開いている間だけ窓を持つ。どの窓からの呼び出しかはスレッドごとの値で持つ(_call_as)
        self._ai_window: Any = None
        self._pane = threading.local()
        # キャラクターの絵(ADR-0174 決定1)。窓ごとに、描いたときの [gui] character を覚える。
        # 設定の窓で保存したら捨てて読み直す(ADR-0245 決定2。_forget_characters)。
        # 鍵は窓("compare"・"ai")。AI の窓を開き直したら、その窓の分だけ読み直す
        self._characters: dict[str, bool] = {}
        # 「状態の変化」のタブの要約(REQ-407)。番号を進め続けるので、作るのは 1 回だけ(クリアは reset を呼ぶ)
        self._state_summary = StateSummaryState()
        # 起動したときの状態(クリアも同じ処理で戻す。REQ-388)
        self._reset_others()
        self._set_start_state()
        session.watch(self, self._changed)

    def _reset_others(self) -> None:
        """ほかのタブの一覧(タブの入口が配る)と、チェックの状態を空にする。"""
        self._others = OtherTabs()
        self._others_inbox: tuple[int, tuple[tuple[int, str, TabRow], ...]] = (0, ())
        self._others_applied = 0

    def _set_start_state(self) -> None:
        """窓を起動したときの状態を作る(__init__ とクリア(REQ-388)の両方が通る。ロックの中、または作る途中で呼ぶ)。

        入力・比較の設定の行・結果・AI の会話・この窓だけの一時の設定・知らせの文を、設定のファイルと ui-state.json の値に合わせて作り直す。
        番号(revision など)・ui-state.json から読んだ値・呼び出しの道具・動いている処理の持ち物には触らない
        (番号は進め続ける。画面は前より小さい番号の知らせを古いとして捨てるため)。
        """
        env, platform, home = self._where["env"], self._where["platform"], self._where["home"]
        self._sources: dict[Side, SideSource | None] = {"before": None, "after": None}
        self._side_views: dict[Side, SideView | None] = {"before": None, "after": None}
        self._summaries: dict[Side, str] = {side: input_summary(None) for side in SIDES}
        self._form: dict[str, Any] = dict(DEFAULT_FORM)
        # 単純比較の設定(ADR-0166 決定10。REQ-227 §11)。窓を開いたときは設定の窓の既定(raw-compare.json)。窓を閉じるまで保つ。
        # _raw は読んだ設定(誤りがあれば options が None)、_raw_values は欄の値(打っている途中の文字を消さないよう受け取ったまま)、
        # _raw_band は既定のファイルを読めないときの帯の文、_raw_fill は変わったら画面が欄に値を入れ直す番号
        # _raw_context は「差分のみ表示」の前後の行数(REQ-228 §2。表示だけの値。変えても比べ直さない)
        # REQ-359: _raw は無効のルールを除いた比べるときの設定(options)と、全部のルール・無効のルールも持つ
        raw_settings, self._raw_band = raw_form_defaults(env=env, platform=platform, home=home)
        self._raw_context = raw_settings.context_lines
        self._raw = raw_form_from_settings(raw_settings)
        self._raw_values: dict[str, Any] = raw_form_values(
            raw_settings.options, self._raw_context, raw_settings.disabled
        )
        # REQ-361: 最後に既定を読んだときの値(全部のルール, 無効のルール)。窓を開いたとき・「いつも効く設定に戻す」・保存の知らせで
        # 入れ替えたとき・「いつも効く設定に足す」で更新する。欄の値がこれと違えば「直接書いた値あり」(raw_typed_differs)。
        # _raw_follow は欄の下の帯 {text, load}(load が真ならボタン「いつも効く設定を読み込む」も出す)。
        # _handoff_raw_band は「比較画面で開く」で組の設定と窓の設定が違ったときの帯の文(次に比べるまで残す)
        self._raw_baseline = raw_baseline(raw_settings)
        self._raw_follow: dict[str, Any] | None = None
        # 前に出ていない間に「いつも効く設定」が保存され、まだ前の設定のままか(帯とボタン「比べ直す」。ADR-0294 の 2026-12-25 の追記)。
        # 次に本当に比べ始めるとき(門を取った後。_start)か、結果を消したときに _adopt_raw_defaults が読み込む。_raw_adopted は、
        # 読み込んで比べ始めた回か(読み込みましたの帯を、始まりで消さない)。_raw_undo は、その回が中止・失敗したときに戻す前の設定
        self._raw_pending = False
        self._raw_adopted = False
        self._raw_undo: dict[str, Any] | None = None
        self._handoff_raw_band: str | None = None
        # 比べない列(REQ-367 §3。show の表の比較で値の違いを変更の列にしない列。大文字の名前の並び)。この窓だけの設定で、単純比較の
        # 設定の欄の値(read_raw_form の形)・RawOptions・いつも効く設定のファイルには入れない。「いつも効く設定に戻す」でだけ空にする
        self._skip_columns: tuple[str, ...] = ()
        # 一括比較の組の覚え(REQ-448 §3)と、フォルダーからまとめて開いたタブの「自動で AI に送らない」印(REQ-448 §2)。
        # どちらもクリアで外れる。_raw_context_baseline は最後に既定を読んだときの前後の行数(空のタブかの判定に使う)
        self._pair_mark: _PairMark | None = None
        self._auto_send_blocked = False
        self._raw_context_baseline = raw_settings.context_lines
        self._kind_shown = self._form["kind"]  # 機種の欄を合わせた種類(show から変わったときだけ系統の選択を戻す)
        self._last: tuple[ScreenInput, CompareRequest, CompareOutcome] | None = None
        self._outcome: OutcomeView | None = None  # 表示中の結果
        # 隠している「同じ変更」と結果の表の列の絞り込みの値(REQ-389・REQ-391・REQ-395 / ADR-0255・0256・0260。部品 TableFilters が持つ。
        # REQ-403 / ADR-0265)。メモリだけに持ち、設定・ui-state.json・保存・報告書・出力には書かない。新しい結果・クリアで作り直す
        self._table_filters = TableFilters()
        # 「状態の変化」のタブの要約(REQ-407 / ADR-0266。部品 StateSummaryState が持つ)。メモリだけに持ち、設定・ui-state.json・保存・報告書・出力には
        # 書かない。クリア・新しい結果・保存した結果を開くと消える。番号は進め続ける(__init__ で 1 回だけ作る)
        self._state_summary.reset()
        self._llm_text: str | None = None  # LLM 解析の欄の文(作業フォルダの無視の注記を前に足したもの。頭の行は除く)
        self._llm_copy: str | None = None  # 最初の答えのコピーの文(<red> を外した答え。答えが無ければ None)
        self._result_status = ""  # 表示中の結果の状態の文(入力を元に戻したときにステータスへ戻す)
        self._stale = False  # ステータスに「前の入力の結果」と出している
        self._can_save = False
        self._failed = False  # 最後の比較か追加の質問の送信が失敗した(タブの印の「誤り」。REQ-447 §4)
        self._run_kind = RUN_COMPARE  # 走っている(最後に始めた)比較の理由
        self._llm_notes: list[str] = []
        self._status = ["", ""]  # ステータスの左(状態の文)と右(件数の文)
        self._progress: _Progress | None = None  # 比べている間の進み具合(比べていないときは None。REQ-398)
        # 読み直したら中身が変わっていたときの、状態の行の文(ADR-0261 決定2)。結果の文の後ろに続ける。次の比較・入力の変更・結果を消す・
        # 保存した結果を開くで消える。_result_status には入れない(元に戻したときに戻す文は結果の文だけ)
        self._reread_note: str | None = None
        # 読み直せなかったときの、最後に知らせた (パス, 誤りの文)(側ごと。自動の比較で同じ知らせを続けて出さない。ADR-0261 決定3)。
        # その側を読めた・選び直した・入れ替えたときに消す
        self._reread_failed: dict[Side, tuple[Path, str]] = {}
        self._banner: list[str] = []
        self._segment_title = COMPARE_SEGMENTS
        # 待っている送信前の確認(最初の解析の確認とその組の値・送る文の部分の受け取り口・追加の質問の全文の確認)は部品が持つ
        # (REQ-415 / ADR-0280)。番号は窓が _next_serial() で取って渡す。送ってよいかの判断は窓に残す
        self._pending = PendingConfirm()
        # AI の面の添付の一覧と会話の値(REQ-412 / ADR-0276。部品 AttachmentList が持つ。ADR-0265・0280 と同じ分け方)。メモリだけに持ち、
        # 設定・ui-state.json・保存・報告書には書かない。クリア(ここを通る)・窓を閉じる(_closed)で消える。AI の窓も同じ一覧を見る
        self._attachments = AttachmentList()
        self._late_notice: dict[str, Any] | None = None  # ワーカーから戻った知らせ(画面は番号で1回だけ出す)
        # 追加の質問(ADR-0081): 答えが届いたやり取り (質問, 回答) の並び・送っている間のワーカー・やり取りの番号(消すと変わる)
        self._turns: list[tuple[str, str]] = []
        # 会話に足した差分(REQ-434 / ADR-0285 決定6〜8): 質問の位置(_turns の番号。その質問の直前に足した)ごとの足した差分、
        # 最初の送信の後に Masker を続けて使った順の記録(全文と足した差分。作り直しに使う。ADR-0285 決定7)、
        # 足した差分の対象(最初の答えの対象のほかに「会話に入れた対象」。同じ表示なら足さずに続けて質問する)。
        # どれも _turns と同じときに消す(_clear_follow_up)。保存するのは足した差分だけ(Conversation.added)
        self._added: dict[int, _AddedTurn] = {}
        self._continuations: list[Continuation] = []
        # ほかのタブの比較(REQ-449)。チェックは比べ直す・クリアで外す。下の 3 つは会話と一緒に消す
        self._others.clear()
        self._row_cache: tuple[tuple[Any, ...], TabRow] | None = None  # このタブの写し(結果が同じ間は同じ物)
        self._first_others: OtherCompares | None = None  # 最初の送信で足した物(作り直しに使う)
        self._first_added: AddedCompares | None = None  # 同じ物の吹き出しと保存の形
        self._others_flight: tuple[OtherCompares, OtherBlock] | None = None  # 承認して送っている最初の送信で足した物
        self._added_targets: set[tuple[_Target, _Row | None]] = set()
        # 送り先(ADR-0148 決定7): 答えが届いた送信の AI の接続のプロファイル (id, 名前)。組の番号(1組の比較は 0)ごと。
        # 追加の質問の前に今の使用中と比べ、違えば確かめる。待っている確かめは (番号, 今の id, 組の番号)。質問の文は持たない
        self._sent_profiles: dict[int, tuple[str, str]] = {}
        self._destination_confirm: tuple[int, str, int] | None = None
        # 届いたところまでの答え・残した考え・API のエラーの文は部品が持つ(値だけ戻す。番号は戻さない。REQ-404)
        self._answer_progress.reset()
        # 「差分＋全文を送る」(ADR-0158): チェックの状態(窓の間だけ。新しく比較を始める・入力を変えると偽)・
        # 最初の解析で全文を送ったか(組の番号ごと)・追加の質問で作った全文(組の番号ごと)・送信前の確認で確かめた組の番号・
        # 待っている追加の質問の確認(_pending が持つ)。
        # 質問の文は確認を待っている間だけ持ち、答えたら・やり取りを消したら・窓を閉じたら消す(ログ・例外・知らせに入れない)
        self._full_text = False
        self._first_full_text: dict[int, bool] = {}
        # 「秘密語を伏せて送る」(ADR-0270 決定2): チェックの状態(既定は伏せる。入力を変える・新しく比較を始めると伏せるに戻す)と、
        # 今のやり取りの最初の解析で伏せたか(追加の質問で全文を作り直すときに、同じ伏せ方にする)
        self._send_masked = True
        self._first_masked = True
        self._after_sections: dict[int, AfterText] = {}
        self._full_text_confirmed: set[int] = set()
        self._focus: str | None = None
        # 待っている一括比較の答え(ADR-0170): (持ってきたときの入力, 答え)。比べ終わったら必ず消す(使うのは入力が同じときだけ)。
        # 入力や比較の設定を変えた・結果を消した・窓を閉じたときも消す(決定4)
        self._handed: tuple[ScreenInput, HandedAnswer] | None = None
        # 一括比較の組から受け取った入力と、元の組の目印(REQ-362 / ADR-0242 決定1): (単純比較の設定を既定に替えた入力, 目印)。
        # 比べ終わったとき、比べた入力(単純比較の設定を除く)が同じで誤りでなければ、結果を一括比較の窓の組の行へ返す。
        # 入力を差し替えた(参照・貼り付け・ドロップ・次の「比較画面で開く」)・入れ替えた・結果を開いた・窓を閉じたときに捨てる。
        # 種類・機種・比較方式・区間を変えただけでは捨てない(入力が違う回は返さないだけで、元に戻せばまた返す)
        self._back: tuple[ScreenInput, BatchOrigin] | None = None
        # 開いた保存の結果(REQ-120)の帯の文。表示していなければ None
        self._opened: str | None = None
        # 開いた保存の中身(REQ-242 §4。読み込んだ JSON と組み立てた行)。保存し直しと、保存の答えへの追加の質問に使う。
        # _opened と同じときに入れ、結果を消すと消える
        self._opened_saved: _OpenedSaved | None = None
        # 保存から戻した送り先の記録(名前だけ)を、名前で比べるか(id が分からないため。ADR-0179 決定3)
        self._sent_name_only = False
        # 保存に送ったときの伏せる語が無いときの確認(ADR-0179 決定3): 待っている確認の番号と、開いた結果で確かめたか(1回だけ)
        self._words_confirm: int | None = None
        self._saved_words_confirmed = False
        # 最初の依頼の文(ADR-0179 決定1)。答えが届いたとき(承認した送信・自動送信・まとめての比較の全体の送信)に決め、
        # 追加の質問のやり取りと同じときに消す(_clear_follow_up)。保存した結果を開いたときは保存から戻す。
        # 送信前の確認と組で持つ文は _pending が持つ(承認した2回目に運ぶ)
        # 続けての質問でファイルのままの添付(伏せていない)を渡した会話か(REQ-423)。保存・出力で解析の印にする。やり取りと同じときに消す
        self._follow_up_files_sent = False
        self._first_request: str | None = None
        # 確認を作ったときに持っていた結果(_last か _multi)は _pending が持つ。承認のとき、今の結果がこれと同じ物かを見る。
        # 「送信しない」なら前の答えとやり取りが残る(ADR-0218 決定3 の追記 2026-12-09)。
        # 作業フォルダの設定(driftpilot.toml)の接続先に送るときは、送り先と「作業フォルダの設定の値です」を確認に必ず出す
        # (確認と組の注記も _pending が持つ。ADR-0035 の追記 2026-12-09)。
        # _workdir_destination_ok は、確認で承認して送った作業フォルダの接続先 (接続先, ファイルの場所)。窓の間だけ持つ。
        # 自動送信は、これと同じ接続先のときだけ確認なしに送る(違えば 1 回は確認を出す)
        self._workdir_destination_ok: tuple[str, str] | None = None
        # 表示中の差分への質問(REQ-312 / ADR-0218 決定2・3)。
        # _shown は画面が知らせた (タブ, カテゴリ)(shown_changed。値の確かめは使うときに今の結果で行う。結果が変わったら既定の
        # 「構造化比較のタブ・絞り込み無し」に戻し、画面が次に知らせるまでそうみなす)。
        # _answer_target は今の答えの対象(答えが届いたときに覚える。答えが無ければ None)。
        # _llm_holder はまとめての比較で組を選んで聞いた答えを入れた組の (pairs の位置, 差し替える前のその組の llm)。
        # 送信前の確認と組で持つ質問の持ち物(承認した2回目に運ぶ)は _pending が持つ
        self._shown: tuple[str, str | None] = DEFAULT_SHOWN
        # 単純比較の表の 1 行だけを聞く対象の行(REQ-366 §6。shown_changed が row 付きで呼ばれたときだけ。タブ・カテゴリを
        # 知らせ直す・比べ直す・入力を変える・結果を消す・組を選び直すと消える)と、その答えの行(_answer_target と同じ決まりで覚える)。
        # _row_prefill は AI の欄に決まった質問を入れる合図の番号(行を覚えるたびに進む。画面は変わったときだけ入れる)
        self._shown_row: _Row | None = None
        self._answer_row: _Row | None = None
        # 答えが表示中の差分への質問のとき、その最初の送信の差分の絞り方(REQ-432。続けての質問の全文の作り直しに使う)。
        # _answer_row と同じ決まりで覚え、同じところで消す
        self._answer_shape: QuestionShape | None = None
        self._answer_target: _Target | None = None
        self._llm_holder: tuple[int, LlmAnalysis | None] | None = None
        # まとめての比較(REQ-122): 最後の結果(入力・要求・まとめた結果。比べたときだけ)・表示中の一覧(比べた結果か開いた .jsonl)・
        # 選んでいる行・組ごとの表示・相手なしの行を選んだときの説明
        self._multi: tuple[ScreenInput, CompareRequest, MultiCompareOutcome] | None = None
        self._mview: MultiView | None = None
        # AI に送る組(REQ-265。ADR-0193 決定3): 送れる組の pairs の位置(比べ終わったときに1回だけ求める)と、チェックしている位置。
        # 新しく比べるまで覚え、新しく比べたら送れる組をすべてチェックした既定に戻す
        self._send_candidates: tuple[int, ...] = ()
        self._send_pairs: frozenset[int] = frozenset()
        # 複数の機器のログの左の一覧(ADR-0295 決定4。REQ-445): たたんでいる機器の名前(同じ結果の間だけ覚える。メモリだけ。
        # 新しく比べ終えたとき・保存を開いたとき・クリア・結果が無くなったときに消し、組を外す・対象から外す・戻す・相手を選ぶときは残す)と、
        # 機器の見出しの並びと行の名前(一覧の番号 _multi_revision ごとに 1 回だけ作る)
        self._collapsed: set[str | None] = set()
        self._tree_cache: tuple[int, list[DeviceGroup], list[tuple[str, str | None]]] | None = None
        # 手で組にした1組を比べ直している間の持ち物(REQ-269): (前の結果, 前のチェックの位置, 新しい組の (変更前の番号, 変更後の番号))
        self._pairing_carry: tuple[MultiCompareOutcome, frozenset[int], tuple[int, int]] | None = None
        self._pair = 0
        self._pair_views: dict[int, OutcomeView] = {}
        self._unpaired_note: str | None = None
        # 「全部」のタブ(ADR-0152 決定7)の行の番号と、作った行(番号ごとに1回だけ作る)。行に合うタブ(決定8)とその番号
        self._all_rows: tuple[int, list[AllRow]] | None = None
        # 違う文字の印(ADR-0165 / REQ-226)。求めた元(表示中の結果の view か「全部」のタブの行の並び)と印の組。
        # 元が同じもの(is)の間は使い回し、変わったときだけ求め直す
        self._view_marks: tuple[OutcomeView, list[dict[str, Any]], list[dict[str, Any]]] | None = None
        self._all_marks: tuple[list[AllRow], list[dict[str, Any]]] | None = None
        self._tab = TAB_ALL
        # この窓で一度でも比べたか(始めた・保存した結果を開いた・一括比較から受け取った)。空の窓の絵に使う(ADR-0174 決定2)
        self._compared_once = False
        # 複数の機器の知らせ(REQ-267): (求めた入力, 知らせか None)。比べたときの入力の前と後の文が変わったときだけ求め直す
        self._devices_cache: tuple[ScreenInput, DeviceNotice | None] | None = None

    def _attach(self, window: Any) -> None:
        """pywebview の窓(知らせ・閉じる・ファイルのダイアログに使う)。WebSession.attach_compare が渡す。"""
        self._window = window

    # --- 画面から呼ぶメソッド(form は画面の欄の値の dict) ---

    def state(self) -> dict[str, Any]:
        """今の状態。読むだけ。"""
        return self._call(self._state)

    def form_changed(self, form: Any) -> dict[str, Any]:
        """欄が変わったとき。種類の扱いと保存の止め方を見直す。比較の設定が変わっていれば自動の比較を始める(ADR-0078 決定3)。"""
        return self._call(self._form_changed, form)

    def swap(self, form: Any) -> dict[str, Any]:
        """「入れ替え」。変更前と変更後の入力と区間の選択を入れ替える(ADR-0078 決定2)。"""
        return self._call(self._swap, form)

    def browse(self, form: Any, side: Any) -> dict[str, Any]:
        """「参照…」。窓のファイルのダイアログで選んだファイルを読む。"""
        return self._call(self._browse, form, side)

    def paste(self, form: Any, side: Any, text: Any) -> dict[str, Any]:
        """貼り付けのダイアログの「OK」。text は入力にするだけ(残さない)。"""
        return self._call(self._paste, form, side, text)

    def run(self, form: Any) -> dict[str, Any]:
        """「比較実行」。"""
        return self._call(self._run, form)

    def cancel(self) -> dict[str, Any]:
        """「中止」。工程の境目で止まる。順番待ちの間は列から外れる(番が来る窓があれば動かす)。"""
        with self._lock:
            queued = self._waiting is not None
        result = self._call(self._cancel)
        if queued:
            self._session.gate_changed(self)
        return result

    def clear(self) -> dict[str, Any]:
        """「クリア」(ADR-0254 / REQ-388)。選んだファイル・比較の結果・AI の会話を消し、窓を起動したときの状態に戻す。

        比較の設定の行は設定の窓で決めた既定の値に戻る。ui-state.json の値(境目・AI の欄を隠しているか)と設定のファイルは変えない。
        比較中・AI の答え待ち・閉じている途中は、何も変えずに ok: false と理由の文を返す。確かめ(結果か AI の会話があるとき)は画面が出す。
        """
        return self._call(self._clear)

    def send_llm(self, form: Any, instruction: Any = "") -> dict[str, Any]:
        """「定型の質問で解析」。持っている結果から AI の解析だけを行い、送信前のプレビューで止まる(確認なしに送らない。ADR-0080 決定1)。

        選んだプロンプト(定型の質問)だけで送る。instruction は空(空白だけを含む)でなければならない(REQ-312 / ADR-0218 決定3。
        欄に文字があるときは画面が ask_shown か ask_follow_up を呼ぶ)。空でなければ送らず、形の誤りにする。
        """
        return self._call(self._send_llm, form, instruction)

    def prompt_text(self, form: Any) -> dict[str, Any]:
        """「定型の質問を入れる」。選んでいるプロンプトの本文を返す(欄に入れるのは画面。送らない。REQ-410 / ADR-0275 決定1)。

        押せない条件は「定型の質問で解析」と同じ(can_send_llm)。押せなければ prompt_text は None。本文は返す値の prompt_text にだけ入れ、
        view・属性・ログには入れない。既定のプロンプトを選んでいるときは「送ったら今と同じになる本文」(show の構造化の比較は「状態の確認」)を返す。
        """
        return self._call(self._prompt_text, form)

    def send_prompt(self, form: Any, text: Any) -> dict[str, Any]:
        """欄の文に {{diff}} があるときの送信(REQ-410 §3 / ADR-0275 決定2)。欄の文を、この 1 回のプロンプトとして解析する。

        文は check_prompt_template と check_typed_text(空と長さだけ。ADR-0287)で確かめ、断れば送らない(理由の種類だけを知らせ、文は残さない)。通れば「定型の質問で解析」と
        同じに、1 回目(送る前の確認を作る。自動で送らない)から始める。前の答えがあっても新しい解析にする。設定のプロンプトは変えない。
        """
        return self._call(self._send_prompt, form, text)

    def shown_changed(self, form: Any, tab: Any, category: Any = None, row: Any = None) -> dict[str, Any]:
        """画面が今表示している差分(タブと構造化比較の表のカテゴリの絞り込み)を知らせる(REQ-312 §2 / ADR-0218 決定2)。

        tab は "state"・"all"・"structured"・"raw"・"unparsed"("state" は "all" と同じ扱い。REQ-407)、category は絞っていなければ None。値の確かめは使うときに今の結果で行う
        (合わなければ質問を送れない)。タブとカテゴリ以外の型は形の誤り。状態は変えるだけで、送らない。

        row は単純比較の表の 1 行だけを聞くときの {before_no, after_no}(REQ-366 §6。省くと今と同じ)。tab が raw でない・category がある・
        番号が 1 以上の整数か null でない・両方 null のときは形の誤り。今の結果の差分の行(変更前は削除の行、変更後は追加の行)でなければ、
        行は覚えない。覚えたら入力欄に決まった質問を入れる合図(view.ai.prefill)を進める。
        """
        return self._call(self._shown_changed, form, tab, category, row)

    def hide_same(self, form: Any, index: Any) -> dict[str, Any]:
        """構造化比較の表の行の右クリック「同じ変更を隠す」(REQ-389 §3 / ADR-0255 決定2)。

        index は構造化比較の行(result の structured_rows)の番号。その行と同じ鍵の行を、隠す鍵の集まりに足す(何回でも重ねられる)。
        結果が無い・番号が範囲の外・同じ鍵の行が 1 行だけ・だけ表示をしている間は、何も変えずに今の view を返す。番号の型が違えば形の誤り。
        見せ方だけを変える(行・保存・報告書・設定・ui-state.json は変えない)。隠した行は view.same_changes で返す。
        """
        return self._call(self._hide_same, form, index)

    def only_same(self, form: Any, index: Any) -> dict[str, Any]:
        """構造化比較の表の行の右クリック「同じ変更だけ表示」(REQ-389 §3)。index の行の鍵の行だけを残す(隠す鍵の集まりは空になる)。

        何も変えない場面と形の誤りは hide_same と同じ。
        """
        return self._call(self._only_same, form, index)

    def show_all_same(self, form: Any) -> dict[str, Any]:
        """表の上の「戻す」(REQ-389 §4)。隠している同じ変更を全部戻す。"""
        return self._call(self._show_all_same, form)

    def hide_same_raw(self, form: Any, index: Any) -> dict[str, Any]:
        """単純比較の表の行の右クリック「同じ変更を隠す」(REQ-443 / ADR-0292 決定2)。

        index は単純比較の行(result の raw_rows)の番号。印が - + ~ の行で、同じ鍵(印・変更前の文字の strip()・変更後の文字の strip())の行が
        2 行以上あるときだけ、その鍵を隠す鍵の集まりに足す(何回でも重ねられる)。結果が無い・番号が範囲の外・鍵の無い行・同じ鍵の行が 1 行だけ・
        だけ表示をしている間は、何も変えずに今の view を返す。番号の型が違えば形の誤り。構造化比較の隠し方とは別に持つ。
        見せ方だけを変える(行・保存・報告書・設定・ui-state.json は変えない)。隠す行は view.column_filters.raw.hidden、表の上の文は view.raw_same_changes で返す。
        """
        return self._call(self._hide_same_raw, form, index)

    def only_same_raw(self, form: Any, index: Any) -> dict[str, Any]:
        """単純比較の表の行の右クリック「同じ変更だけ表示」(REQ-443)。index の行の鍵の行だけを残す(変わらない行も隠れる。隠す鍵の集まりは空になる)。

        何も変えない場面と形の誤りは hide_same_raw と同じ。
        """
        return self._call(self._only_same_raw, form, index)

    def show_all_same_raw(self, form: Any) -> dict[str, Any]:
        """単純比較の表の上の「戻す」(REQ-443 §4)。単純比較の隠している同じ変更を全部戻す(構造化比較の隠し方は変えない)。"""
        return self._call(self._show_all_same_raw, form)

    def set_structured_view(self, form: Any, mode: Any) -> dict[str, Any]:
        """構造化比較のタブの「一覧で見る｜表で見る」(REQ-409 §2 / ADR-0274 決定1)。mode は "list"(一覧と詳細)か "table"(今の表)。

        値が変わったときだけ ui-state.json の compare_structured_view に書く(書けなければ捨てる。設定のファイルには書かない)。
        値が違えば形の誤り。表示だけの操作なので、比較中・送信中でも変えられる。一覧の絞り込み・同じ変更の隠しは戻さない。
        """
        return self._call(self._set_structured_view, form, mode)

    def filter_structured_list(self, form: Any, ops: Any, category: Any, text: Any) -> dict[str, Any]:
        """一覧と詳細の上のチップと文字の欄(REQ-409 §3)。ops は操作の鍵(added・changed・removed)の一覧、
        category は区分の鍵か None(「すべて」)、text は「文字で絞る」の文字。3 つを重ねて効かせる。

        ops・category の型や値が違えば形の誤り。文字でない・200 字を超える・結果が無い・今の一覧に無い区分のときは、
        何も変えずに今の view を返す(誤りの知らせは出さない)。見せ方だけを変える(設定・ui-state.json・保存・報告書は変えない)。
        """
        return self._call(self._filter_structured_list, form, ops, category, text)

    def hide_same_item(self, form: Any, item: Any) -> dict[str, Any]:
        """一覧と詳細の詳細の「同じ変更を隠す」(REQ-409 §4)。item は result の structured_list.items の番号。

        その件の行の鍵をまとめて、隠す鍵の集まりに足す。まとめた件(同じ鍵の組を持つ件が 2 件以上)でない・結果が無い・番号が範囲の外・
        だけ表示をしている間は、何も変えずに今の view を返す。番号の型が違えば形の誤り。
        """
        return self._call(self._hide_same_item, form, item)

    def only_same_item(self, form: Any, item: Any) -> dict[str, Any]:
        """一覧と詳細の詳細の「同じ変更だけ表示」(REQ-409 §4)。その件の行の鍵だけを残す(隠す鍵の集まりは空になる)。

        何も変えない場面と形の誤りは hide_same_item と同じ。
        """
        return self._call(self._only_same_item, form, item)

    def column_values(self, form: Any, table: Any, column: Any, search: Any = "") -> dict[str, Any]:
        """見出しの絞り込みの窓に出す、列の値の一覧(REQ-391 §3・§4 / ADR-0256 決定2・3)。状態は変えない。

        table は "structured"(列は op・category・target_item・before・after)か "raw"(列は mark だけ)。search は検索の欄の文字
        (大文字小文字を区別せず、表示の文字を含む値だけを残す)。返すのは `column`:
        {items: [{value, label, count, checked}](件数の多い順、同じ件数は名前の順。1,000 種類まで)、over(超えたか)、over_text、column_label}。
        検索があるときの checked は全部真。結果が無い・列の名前を知らないときは、今の view だけを返す。型が違えば形の誤り。
        """
        return self._call(self._column_values, form, table, column, search)

    def set_column_filter(self, form: Any, table: Any, column: Any, search: Any, values: Any) -> dict[str, Any]:
        """窓の「OK」(REQ-391 §3)。values は窓でチェックした値(column_values の items の value)の一覧。

        検索が空なら一覧に出した値はチェックのとおりに、出なかった値は今の選択のまま。検索があれば当たってチェックした値だけを残す。
        全部の値が選ばれていれば、その列は絞っていない扱い。1 つも選ばれていなければ何も変えない。
        結果が無い・列の名前を知らないときも何も変えない。型が違えば形の誤り。見せ方だけを変える(設定・ui-state.json・保存・報告書は変えない)。
        """
        return self._call(self._set_column_filter, form, table, column, search, values)

    def filter_category(self, form: Any, value: Any) -> dict[str, Any]:
        """カテゴリのチップ(REQ-391 §3)。value が None(「すべて」)ならカテゴリの列の絞り込みを外し、今の表にあるカテゴリなら
        カテゴリの列をその 1 つにする(ほかは何も変えない)。型が違えば形の誤り。
        """
        return self._call(self._filter_category, form, value)

    def clear_column_filters(self, form: Any, table: Any) -> dict[str, Any]:
        """表の上の「すべて解除」(REQ-391 §5)。structured なら全部の列とカテゴリのチップの絞り込みを、raw なら印の列の絞り込みと
        文字の絞り込み(REQ-395)の両方を外す。同じ変更を隠す(REQ-389)には触らない。
        """
        return self._call(self._clear_column_filters, form, table)

    def set_raw_text_filter(self, form: Any, text: Any) -> dict[str, Any]:
        """単純比較のタブの「文字で絞る」(REQ-395 / ADR-0260 決定1)。text を変更前か変更後の文に含む行だけを見せる。

        大文字と小文字を区別せず、式ではない(前後の空白もそのままの文字)。空・空白だけなら絞りを外す。印の列の絞り込み(REQ-391)と重ねて効く。
        text が文字でない・200 字を超えるときは、絞り込みを変えずに今の状態を返す(誤りの知らせは出さない)。
        単純比較の行が無いときも何も変えない。見せ方だけを変える(設定・ui-state.json・保存・報告書・出力は変えない)。
        """
        return self._call(self._set_raw_text_filter, form, text)

    def ask_shown(self, form: Any, question: Any, confirm: Any = None) -> dict[str, Any]:
        """「表示中の差分に質問」。今表示している差分だけに質問を送る(REQ-312 §4 / ADR-0218 決定2〜5)。

        1回目は送らず、送信前の確認を出す(自動送信がオンでも出す)。確認で指示・質問・差分(・全文)の部分を直せる(REQ-431)。
        質問の文は check_typed_text(空と長さだけ。ADR-0287)で確かめ、断れば送らない(理由の種類だけを知らせ、文は残さない)。直した差分・全文は確かめない。

        会話があるとき(続けて質問できる状態で、表示が会話に入れた対象のどれとも違うとき)は、新しい会話にせず、今の会話に差分を足して
        続ける(REQ-434 / ADR-0285 決定6)。送り先が最初の送信と違えば送らずに "confirm" を返し、「はい」のとき画面はその番号を confirm に入れて
        呼び直す(ask_follow_up と同じ)。差分を足した送る前の確認の後、答えが届くと会話の欄に足した差分の吹き出しと質問の吹き出しが並ぶ。
        """
        return self._call(self._ask_shown, form, question, confirm)

    def clear_shown_row(self, form: Any) -> dict[str, Any]:
        """質問の対象の「×」(REQ-434 §6.8)。右クリックで選んだ 1 行だけの対象を外し、表示中の差分全体の質問に戻す。状態を変えるだけで送らない。"""
        return self._call(self._clear_shown_row, form)

    def answer_preview(self, form: Any, yes: Any, instructions: Any = None, number: Any = None) -> dict[str, Any]:
        """送信前のプレビューの答え。「送信する」(yes が真)のときだけ、待っているプレビューの内容を送る。

        instructions は指示の欄を直したときだけ渡す、指示の部分の文の並び(REQ-266。直さなければ None)。
        number は答えた確認の番号(view.preview.id。画面はいつも渡す)。待っている確認の番号と違えば、送らず・確認も消さずに
        「確認が変わりました」を返す(送り先の確認・伏せる語の確認と同じく番号で照合する)。
        形が違えば扱えない要求として断る。
        """
        return self._call(self._answer_preview, form, yes, instructions, number)

    def select_pair(self, form: Any, index: Any) -> dict[str, Any]:
        """まとめての比較の一覧で行を選んだとき(REQ-122 §2)。index は一覧の行の番号(0始まり)。"""
        return self._call(self._select_pair, form, index)

    def set_send_pair(self, form: Any, index: Any, checked: Any) -> dict[str, Any]:
        """まとめての比較の一覧で、1行の「AI に送る」のチェックを変えたとき(REQ-265 §2)。index は一覧の行の番号、checked は真偽値。

        押せないとき(送れない組・開いた保存の結果・比較中・送信前の確認を待っている間など)は何も変えない。表に出している組は変えない。
        """
        return self._call(self._set_send_pair, form, index, checked)

    def set_device_open(self, form: Any, group: Any, open: Any) -> dict[str, Any]:
        """複数の機器のログの左の一覧で、機器の見出しを開く・たたむ(ADR-0295 決定4。REQ-445)。group は view.multi.tree.groups の位置、open は真偽値。

        たたんだ状態は同じ結果の間だけ覚える(メモリだけ)。複数の機器のログの一覧が無いときは何も変えない。形の誤り・範囲の外は断る。
        """
        return self._call(self._set_device_open, form, group, open)

    def set_send_device(self, form: Any, group: Any, checked: Any) -> dict[str, Any]:
        """機器の見出しの「AI に送る」のチェック。その機器の送れる行を全部付け外しする(ADR-0295 決定4。REQ-445)。

        押せないとき(set_send_pair と同じ。送れない行は変えない・開いた保存の結果・比較中など)は何も変えない。形の誤り・範囲の外は断る。
        """
        return self._call(self._set_send_device, form, group, checked)

    def set_send_all(self, form: Any, checked: Any) -> dict[str, Any]:
        """一覧の見出しのチェック(すべて選ぶ・すべて外す)。checked は真偽値。押せない組は変えない(REQ-265 §2)。"""
        return self._call(self._set_send_all, form, checked)

    def partner_choices(self, index: Any) -> dict[str, Any]:
        """「相手を選ぶ…」を押したとき。読むだけ(REQ-269 §2)。index は一覧の行の番号(0始まり)。

        押せるとき(まとめて比べた結果で、押せる状態で、index の行が相手なしかエラーの出力)は
        partners={title, prompt, choices: [{number, label, state}]} を返す。ほかは partners を None にして返す。
        """
        return self._call(self._partner_choices, index)

    def choose_partner(self, form: Any, index: Any, number: Any) -> dict[str, Any]:
        """相手を選ぶ窓の「OK」(REQ-269 §2・§3)。index は一覧の行の番号、number はもう片方の側の区間の番号。

        その2つの区間を組にして、その1組だけを比べ直す(ほかの組は比べ直さない)。押せないときは何も変えない。
        形の違い・もう片方の側に無い番号は扱えない要求として断る。
        """
        return self._call(self._choose_partner, form, index, number)

    def unpair(self, form: Any, index: Any) -> dict[str, Any]:
        """「組を外す」(REQ-269 §2・§3)。index は一覧の行の番号。組の行のときだけ、2つの相手なし(エラーの出力は戻す)にする。比べない。"""
        return self._call(self._unpair, form, index)

    def exclude_row(self, form: Any, index: Any) -> dict[str, Any]:
        """一覧の右クリック「この区間を比べる対象から外す」(REQ-367 §4)。index は一覧の行の番号。組・相手なし・エラーの出力・1回だけの区間。

        外した組・区間は、一覧・全コマンド比較結果・AI に送る組・保存・報告書に入れない。比べない。押せないとき(比較中・開いた保存の結果・
        最後の1行など)は何も変えない。
        """
        return self._call(self._exclude_row, form, index)

    def restore_excluded(self, form: Any, k: Any) -> dict[str, Any]:
        """「外した区間」の 1 つの「戻す」(REQ-367 §4)。k は外した区間の番号(0始まり、外した順)。

        区間なら比べずに戻す。組ならその1組だけを比べ直して戻す(ほかの組は比べ直さない)。押せないときは何も変えない。
        """
        return self._call(self._restore_excluded, form, k)

    def skip_column(self, form: Any, name: Any) -> dict[str, Any]:
        """構造化比較の show の表の右クリック「この列をこの窓だけ比べない」(REQ-367 §3)。name は ntc-templates の列の名前。

        名前は英数字と _ だけで 1〜64 文字(違えば扱えない要求として断る)。大文字にして、この窓だけの「比べない列」に足す。
        すでにあれば skip_column="duplicate"、20 個あれば "full" を返して足さない。足せたら "added" を返し、自動の比較がオンなら比べ直す。
        """
        return self._call(self._skip_column, form, name)

    def unskip_column(self, form: Any, name: Any) -> dict[str, Any]:
        """この窓だけの「比べない列」の 1 つの「外す」(REQ-367 §3)。自動の比較がオンなら比べ直す。"""
        return self._call(self._unskip_column, form, name)

    def structured_source(self, form: Any, index: Any) -> dict[str, Any]:
        """構造化比較のタブの右クリック「元の行を単純比較のタブで見る」(REQ-367 §2)。index は構造化比較の行の番号。

        読むだけ。表示中の単純比較の行から元の行を探し、source={row: 行の番号 | None} を返す(None は見つからない)。
        """
        return self._call(self._structured_source, form, index)

    def ask_follow_up(self, form: Any, question: Any, confirm: Any = None) -> dict[str, Any]:
        """「質問する」。AI の答えに追加で質問する(ADR-0081)。question は確かめて送るだけ(返す値・知らせ・属性に残さない)。

        送り先のプロファイルが最初の送信と違えば送らずに "confirm"(番号・題・本文・はい・いいえ)を返す(ADR-0148 決定7)。
        「はい」のとき、画面はその番号を confirm に入れて呼び直す。
        """
        return self._call(self._ask_follow_up, form, question, confirm)

    def set_others_open(self, form: Any, opened: Any) -> dict[str, Any]:
        """「ほかのタブも送る ▾」の開け閉め(REQ-449)。開いている間だけ、view にほかのタブの行が入る。"""
        return self._call(self._set_others_open, form, opened)

    def set_other_tab(self, form: Any, number: Any, checked: Any) -> dict[str, Any]:
        """「ほかのタブも送る」のタブのチェック(REQ-449)。number はタブの番号。送信済みのタブは外せない。"""
        return self._call(self._set_other, form, number, checked, False)

    def set_other_full(self, form: Any, number: Any, checked: Any) -> dict[str, Any]:
        """「ほかのタブも送る」のタブの「全文も送る」のチェック(REQ-449)。"""
        return self._call(self._set_other, form, number, checked, True)

    def set_full_text(self, form: Any, checked: Any) -> dict[str, Any]:
        """AI の面の「差分＋全文を送る」を変えたとき(ADR-0158 決定1)。checked は真偽値。押せないときは入れない(外すのはいつでも)。"""
        return self._call(self._set_full_text, form, checked)

    def set_send_masked(self, form: Any, checked: Any) -> dict[str, Any]:
        """「秘密語を伏せて送る」のチェック(ADR-0270 決定2)。外すと、次に作る送る前の確認から秘密語を伏せない。既定は伏せる。"""
        return self._call(self._set_send_masked, form, checked)

    def attach_files(self, form: Any) -> dict[str, Any]:
        """AI の面の「添付…」(REQ-412 / ADR-0276 決定1)。窓のファイルのダイアログで複数を選び、添付に入れる(読むのはロックの外)。

        比較中・質問中・閉じている途中は何もしない。入れなかったファイルは、名前と理由の知らせにする。
        """
        return self._call(self._attach_files, form)

    def remove_attachment(self, form: Any, attachment_id: Any) -> dict[str, Any]:
        """添付の一覧の × で 1 件外す(attachment_id は view.ai.attachments.items[*].id)。比較中・質問中は外せない。"""
        return self._call(self._remove_attachment, form, attachment_id)

    def set_attachment_pages(self, form: Any, attachment_id: Any, text: Any) -> dict[str, Any]:
        """100 ページを超える PDF の件の「送るページ」の欄の値を入れる(REQ-438 §5。空なら自動)。比較中・質問中は受けない。"""
        return self._call(self._set_attachment_pages, form, attachment_id, text)

    def set_ai_hidden(self, form: Any, hidden: Any) -> dict[str, Any]:
        """「AI の欄を隠す」「AI の欄を出す」(ADR-0216 決定5)。hidden は真偽値。表示だけの操作なので、比較中・送信中でも変えられる。"""
        return self._call(self._set_ai_hidden, form, hidden)

    def remember_split(self, form: Any, ratio: Any) -> dict[str, Any]:
        """利用者が左右の境目を動かし終えたとき(REQ-370)。ratio は左の面の割合(数)。窓の配置のファイル(ui-state.json。REQ-374)に覚える。"""
        return self._call(self._remember_split, form, ratio)

    def remember_structured_list_split(self, form: Any, ratio: Any) -> dict[str, Any]:
        """利用者が「一覧で見る」の一覧と詳細の境目を動かし終えたとき(REQ-430)。ratio は一覧の割合(数)。ui-state.json の compare_structured_list_split に覚える。"""
        return self._call(self._remember_structured_list_split, form, ratio)

    def use_ai_profile(self, form: Any, index: Any, label: Any) -> dict[str, Any]:
        """AI の面の「AI プロファイル」を選んだとき(ADR-0148 決定4)。index は選択肢の位置、label はその名前。使用中を変える。"""
        return self._call(self._use_profile, form, index, label, "llm")

    def use_prompt_profile(self, form: Any, index: Any, label: Any) -> dict[str, Any]:
        """AI の面の「プロンプト」を選んだとき(ADR-0148 決定4)。index は選択肢の位置、label はその名前。使用中を変える。"""
        return self._call(self._use_profile, form, index, label, "prompt")

    def reset_raw_options(self) -> dict[str, Any]:
        """単純比較の設定の「既定に戻す」。既定のファイルを読み直して欄に入れる(比べ直しはしない。ADR-0166 決定10)。"""
        return self._call(self._reset_raw_options)

    def ask_rule_ai(self, lines: Any, description: Any, kind: Any, selection: Any = None) -> dict[str, Any]:
        """単純比較の設定の「AI に式を頼む…」(REQ-314)。送らずに、送る全文の確認(rule_ai.confirm)か送れない理由(rule_ai.refused)を返す。

        selection は単純比較のタブで選んだ文字(REQ-360。右クリックから開いたときだけ)。省くと(None)今と同じ動き。
        """
        return _guarded(self._rule_ai.ask, lines, description, kind, selection)

    def answer_rule_ai(self, number: Any, yes: Any) -> dict[str, Any]:
        """式を頼む確認の答え。number は rule_ai.confirm.id。「送信する」(yes が True)のときだけ 1 回送る。答えは rule_ai.done の知らせで届く。"""
        return _guarded(self._rule_ai.answer, number, yes)

    def close_rule_ai(self, number: Any) -> dict[str, Any]:
        """式を頼む小さな窓を閉じた。待っている確認を捨て、送っていれば届く答えを捨てる。"""
        return _guarded(self._rule_ai.close, number)

    def result(self) -> dict[str, Any]:
        """表示中の結果の行・説明・警告・タブの題・LLM 解析の文。"""
        return self._call(self._result)

    def ai_result(self) -> dict[str, Any]:
        """表示中の結果のうち AI の答えの部分だけ(ADR-0289 / REQ-439)。表が変わっていないとき、画面は result() の代わりにこれを呼ぶ。

        revision・rows_revision・llm・llm_blocks・llm_copy・no_diff・never_compared。値は同じ時点の result() の同じ鍵と等しい。行は入れない。
        """
        return self._call(self._answer_result)

    def all_rows(self) -> dict[str, Any]:
        """「全部」のタブの行(ADR-0152 決定7)。まとめて比べていなければ空。画面は view の multi の all_revision が変わったときだけ呼ぶ。"""
        return self._call(self._all)

    def state_rows(self) -> dict[str, Any]:
        """「状態の変化」のタブの行(ADR-0266 決定5 / REQ-407)。まとめて比べていなければ rows は空。画面は view の multi の state_revision が変わったときだけ呼ぶ。"""
        return self._call(self._state_rows)

    def jump(self, current: Any, step: Any) -> dict[str, Any]:
        """「前の差分」(step=-1)・「次の差分」(step=1)。current は選んでいる単純比較の行(未選択は -1)。"""
        return self._call(self._jump, current, step)

    def save(self, form: Any) -> dict[str, Any]:
        """「結果を保存…」。"""
        return self._call(self._save, form)

    def export_result(self, form: Any, kind: Any, masked: Any = True) -> dict[str, Any]:
        """「HTML・CSV で出力…」(ADR-0156)。kind は "html"・"csv"・"csv_pairs"(組の一覧はまとめて比べたときだけ)。

        秘密の行は AI に送るときと同じ判定で伏せる。masked を偽にしたときだけ、判定に通さず画面と同じ値で出す(ADR-0257。
        省いたときは伏せる。真偽値でなければ形の誤り)。上書きしない。
        """
        return self._call(self._export_result, form, kind, masked)

    def open_result(self, form: Any) -> dict[str, Any]:
        """「結果を開く…」。窓のファイルのダイアログで選んだ保存した結果を、読むだけで表示する(REQ-120)。"""
        return self._call(self._open_result, form)

    def close_result(self, form: Any) -> dict[str, Any]:
        """帯の「閉じる」。開いた結果の表示を消す(入力は残す。自動の比較は始めない)。"""
        return self._call(self._close_result, form)

    def open_batch(self) -> dict[str, Any]:
        """「一括比較…」。一括比較の窓を開く(開いていれば前に出す。REQ-106)。"""
        return self._call(self._open_batch)

    def open_log_view(self) -> dict[str, Any]:
        """「ログを見る…」。「ログを見る」の窓を開く(開いていれば前に出す。ADR-0248 決定2 / REQ-377)。"""
        return self._call(self._open_log_view)

    def split_devices(self, form: Any, confirmed: Any = False) -> dict[str, Any]:
        """「機器ごとに分けて一括比較で開く…」(ADR-0194 / REQ-267)。

        1 回目は、押せるかを確かめ、フォルダーを選ぶ前の確かめ(1 文)を split_confirm で返す(AI の窓が開いていると confirm は外されるため、別のキー)。
        社外秘の注意は書いた後の知らせに付く(ADR-0216 決定1)。
        画面が「フォルダーを選ぶ…」を押したときだけ confirmed=True で呼び直し、フォルダーを選んで書き、一括比較の窓で開く。
        """
        return self._call(self._split_devices, form, confirmed)

    def open_settings(self, tab: Any = None) -> dict[str, Any]:
        """「設定…」。設定の窓を開く(開いていれば前に出す)。

        tab は開くタブ(知らせの「更新…」は "update"。REQ-252 §5)。省けば今と同じ。None・"update" のほかは受け付けない。
        """
        return self._call(self._open_settings, tab)

    def dismiss_update_notice(self) -> dict[str, Any]:
        """新しい版の知らせの「閉じる」(REQ-252 §5)。その起動の間は、比較の窓にも一括比較の窓にも出さない。"""
        return self._call(self._dismiss_update_notice)

    def open_ai_pane(self) -> dict[str, Any]:
        """AI の面の「↗」と、結果のタブの行の「↗」。AI の窓を開く(開いていれば前に出す。ADR-0160 決定1・2)。"""
        return self._call(self._open_ai_pane)

    def close(self) -> dict[str, Any]:
        """窓を閉じる。実行中なら中止してから。"""
        return self._call(self._close)

    # --- 音声入力(ADR-0233 / REQ-341)。_call を通さない(compare.changed を送らず、状態は voice.changed で知らせる) ---

    def voice_state(self) -> dict[str, Any]:
        """音声入力のボタンの状態。最初の呼び出しで、裏で PartsPilot を探して起動する。読むだけ。"""
        return _guarded(self._voice_state)

    def voice_press(self, action: Any) -> dict[str, Any]:
        """マイクのボタンを押した・離した(action は "toggle"・"down"・"up")。押した面はこの窓。"""
        return _guarded(self._voice_press, action, VOICE_PANE_COMPARE)

    def voice_cancel(self) -> dict[str, Any]:
        """録音中の取り消し(Esc)。録音中でなければ何もしない。"""
        return _guarded(self._voice_cancel)

    # --- 呼び出しの共通 ---

    def _call(self, func: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            try:
                return func(*args)
            except _BadRequest:
                return _failure(gui_web_call_failed())

        result = _guarded(run)
        if getattr(func, "__func__", None) not in _READ_ONLY:
            # 呼んだ窓は返した view で描き直す。もう一方の窓(AI の窓が開いているときだけ)へは、ここで知らせて読み直させる
            # (組の切り替え・入れ替え・欄の変更など、ワーカーを通らない操作も別の窓に届ける。ADR-0160 決定5・7)
            self._notify_other(self._current_pane())
        return result

    def _notify_other(self, pane: str) -> None:
        """ロックの外で呼ぶ。pane の窓から操作した後に、AI の窓が開いていれば、もう一方の窓へ compare.changed を送る。

        AI の窓が無ければ何もしない(比較の窓だけのときの動きは今のまま)。閉じた窓への知らせの失敗は捨てる。
        """
        with self._lock:
            ai_window = self._ai_window
            other = ai_window if pane == PANE_COMPARE else self._window
        if ai_window is None or other is None:
            return
        try:
            notify(other, {"type": CHANGED_EVENT})
        except Exception:  # noqa: BLE001 - 閉じた窓への知らせの失敗は捨てる
            pass

    def _call_as(self, pane: str, func: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
        """pane の窓からの呼び出し(AI の窓の口が "ai" で呼ぶ。ADR-0160 決定3・6)。その間だけ、返す view を pane 向けに描く。"""
        previous = getattr(self._pane, "name", PANE_COMPARE)
        self._pane.name = pane
        try:
            return self._call(func, *args)
        finally:
            self._pane.name = previous

    def _current_pane(self) -> str:
        """今のスレッドの呼び出しの窓(比較の窓・ワーカーのスレッドは "compare")。"""
        return getattr(self._pane, "name", PANE_COMPARE)

    def _ok(self, **extra: Any) -> dict[str, Any]:
        pane = self._current_pane()
        if "confirm" in extra and pane == PANE_COMPARE and self._ai_window is not None:
            # 送り先の確認は AI の窓にだけ出す(ADR-0160 決定6)。比較の窓には返さない(送らない)
            extra = {key: value for key, value in extra.items() if key != "confirm"}
        return {"ok": True, "view": self._render(pane), **extra}

    def _reply(self, notice: dict[str, Any] | None) -> dict[str, Any]:
        """知らせがあれば "notice" を足した、今の状態。"""
        return self._ok(notice=notice) if notice is not None else self._ok()

    def _notice(self, body: str, title: str) -> dict[str, Any]:
        return {"title": title, "body": body, "ok": DIALOG_OK}

    def _ai_late_notice(self, body: str, title: str) -> dict[str, Any]:
        """ロックの中で呼ぶ。ワーカーから戻った AI の知らせ(印を付ける。AI の窓が開いていれば、そこにだけ出す。ADR-0160 決定6)。"""
        return {"id": self._next_serial(), **self._notice(body, title), NOTICE_PANE: PANE_AI}

    def _next_serial(self) -> int:
        self._serial += 1
        return self._serial

    def _take(self, form: Any) -> None:
        """画面の欄の値を受け取る。形が違えば _BadRequest。種類を show から自動か config に変えたときだけ、機種の選択を戻す。

        自動と config の間では機種の選択を保つ(どちらも機種を選ぶ欄を出すため。ADR-0151 決定4)。
        """
        if not isinstance(form, dict):
            raise _BadRequest
        previous = self._settings_key()  # 比較の設定が変わったら、待っている一括比較の答えを捨てる(下の _drop_handed_if_changed)
        mode, kind = form.get("mode"), form.get("kind")
        if not isinstance(mode, str) or mode not in MODE_VALUES or not isinstance(kind, str) or kind not in KIND_VALUES:
            raise _BadRequest
        if not isinstance(form.get("platform"), str) or not isinstance(form.get("command"), str):
            raise _BadRequest
        # form の llm は使わない(古い画面から来ても読まない。「AI に送る」のボタン。ADR-0080 決定1)
        if not _is_index(form.get("config_platform"), len(WEB_PLATFORM_CHOICES)):
            raise _BadRequest
        for side in SIDES:
            if not _is_index(form.get(f"{side}_segment"), len(segment_items(self._side_views[side]))):
                raise _BadRequest
        values = {name: form[name] for name in DEFAULT_FORM}
        if "raw_options" in form:
            # 単純比較の設定の欄(REQ-227 §11.3)。無いときは今の値のまま(古い画面の form もそのまま受ける)
            try:
                self._raw = read_raw_form(form["raw_options"])
            except ValueError:
                raise _BadRequest from None
            self._raw_values = dict(form["raw_options"])
            # 前後の行数(REQ-228 §2)。正しい値に変わったら結果の版を上げて表を描き直させる(比べ直さない。_settings_key に入れない)
            context = read_context_lines(form["raw_options"]["context_lines"])
            if context is not None and context != self._raw_context:
                self._raw_context = context
                self._result_changed()
        if kind != "show" and self._kind_shown == "show":
            # show の手入力の値を系統として持ち越さない(既定の選択から選び直す)
            values["config_platform"] = DEFAULT_FORM["config_platform"]
            self._fill += 1
        self._kind_shown = kind
        self._form = values
        self._drop_handed_if_changed(previous)
        if self._opened_saved is None and not self._input_unchanged():
            # 入力を変えたらやり取りを消す(元に戻しても消えたまま)。開いた保存の結果のやり取りは入力によらない
            # (新しい入力を入れると開いた結果の表示ごと消える。REQ-242 §4)
            self._clear_follow_up()
            self._reset_shown()  # 表示中の差分の知らせも消える(画面が次に知らせるまで既定とみなす。REQ-312 §2)

    def _drop_handed_if_changed(self, previous: tuple[Any, ...]) -> None:
        """ロックの中で呼ぶ。比較の設定(_settings_key)が previous から変わっていれば、待っている一括比較の答えを捨てる。

        比較方式・種類・機種・show のコマンド・区間・単純比較の設定のどれを、どの操作で変えても同じ(欄の値を受け取るどの呼び出しも、
        「既定に戻す」も)。比較中に変えたときも捨てるので、比べ終わっても答えは付かず、知らせも出ない(ADR-0170 決定4)。
        前後の行数は表示だけの値なので _settings_key に入っておらず、変えても捨てない。
        """
        if self._settings_key() != previous:
            self._handed = None

    def _side(self, side: Any) -> Side:
        if not isinstance(side, str) or side not in SIDES:
            raise _BadRequest
        return side  # type: ignore[return-value]

    def _changed(self) -> None:
        """画面に「状態が変わった」とだけ知らせる(ロックの外で呼ぶ)。窓が閉じた後の失敗は握りつぶす。

        比較の窓と AI の窓(開いていれば)の両方へ送る。片方の失敗で他方を止めない(ADR-0160 決定7)。
        """
        for window in (self._window, self._ai_window):
            if window is None:
                continue
            try:
                notify(window, {"type": CHANGED_EVENT})
            except Exception:  # noqa: BLE001 - 閉じた窓への知らせの失敗は捨てる
                pass

    def _notify_rule_ai(self, event: dict[str, Any]) -> None:
        """「AI に式を頼む…」の答えを、この窓(比較の窓)だけへ知らせる。AI の窓へは送らない。窓が閉じた後の失敗は呼ぶ側が握りつぶす。"""
        window = self._window
        if window is not None:
            notify(window, event)

    def _choose_file(self, kind: int, save_filename: str, file_types: tuple[str, ...]) -> Path | None:
        """窓のファイルのダイアログで選んだ場所。取り消した・窓が無いときは None。ロックの外で呼ぶ。

        選んだときは、Mac の保存のダイアログが文字列を、ほかは文字列の並びを返す(pywebview 6.2.1)。
        pywebview のダイアログには題を渡す口が無い(wx の「変更前のファイルを選ぶ」「結果を保存 — …」は出せない)。
        AI の窓からの呼び出しは、AI の窓のダイアログで開く(ADR-0160)。
        """
        window = self._window
        if self._current_pane() == PANE_AI and self._ai_window is not None:
            window = self._ai_window
        if window is None:
            return None
        chosen = window.create_file_dialog(
            kind, directory="", allow_multiple=False, save_filename=save_filename, file_types=file_types
        )
        if isinstance(chosen, (list, tuple)):
            chosen = chosen[0] if chosen else None
        return Path(chosen) if isinstance(chosen, str) and chosen else None

    def _choose_files(self, file_types: tuple[str, ...]) -> list[Path]:
        """窓のファイルのダイアログで複数を選んだ場所(REQ-412)。取り消した・窓が無いときは空。ロックの外で呼ぶ。

        AI の窓からの呼び出しは、AI の窓のダイアログで開く(_choose_file と同じ)。
        """
        window = self._window
        if self._current_pane() == PANE_AI and self._ai_window is not None:
            window = self._ai_window
        if window is None:
            return []
        chosen = window.create_file_dialog(DIALOG_OPEN, directory="", allow_multiple=True, file_types=file_types)
        if isinstance(chosen, str):
            chosen = [chosen]
        if not isinstance(chosen, (list, tuple)):
            return []
        return [Path(item) for item in chosen if isinstance(item, str) and item]

    # --- 状態(wx の ComparisonFrame と同じ判断) ---

    def _busy(self) -> bool:
        """比較中か、追加の質問を送っている間(どちらも門を持っている)。比較の順番待ちの間も、比較中と同じに扱う(ADR-0294 決定13)。"""
        return self._worker is not None or self._asking is not None or self._waiting is not None

    def _has_result(self) -> bool:
        """ロックの中で呼ぶ。消せる比較の結果があるか(1 組・まとめての比較・開いた保存の結果)。"""
        return (
            self._last is not None
            or self._multi is not None
            or self._mview is not None
            or self._outcome is not None
            or self._opened is not None
            or self._opened_saved is not None
        )

    def _has_conversation(self) -> bool:
        """ロックの中で呼ぶ。消せる AI の会話があるか(届いた答え・追加の質問のやり取り・途中の答え・考え・API のエラーの文・送る前の確認)。"""
        return (
            self._first_answer() is not None
            or bool(self._turns)
            or self._answer_progress.has_anything()
            or self._pending.waiting
        )

    def _clear_reason(self) -> str | None:
        """ロックの中で呼ぶ。「クリア」を押せない理由の文(押せるときは None。ADR-0254 決定1・4 / REQ-388 §5)。

        動いている間(比較・追加の質問・AI の答え待ち。「中止」を頼んだ後でまだ止まっていない間も)と、閉じている途中は押せない。
        消すもの(入力・結果・AI の会話のどれか)が無ければ押せない。比較の設定の行だけを変えた状態は「消すもの無し」(入力ではない)。
        """
        if self._busy() or self._closing:
            return COMPARE_CLEAR_BUSY
        if not any(self._sources.values()) and not self._has_result() and not self._has_conversation():
            return COMPARE_CLEAR_NOTHING
        return None

    def _clear_view(self) -> dict[str, Any]:
        """ロックの中で呼ぶ。view の can_clear・clear_reason・clear_confirm(確かめが要るのは、結果か AI の会話があるとき。入力だけなら要らない)。"""
        reason = self._clear_reason()
        return {
            "can_clear": reason is None,
            "clear_reason": reason,
            "clear_confirm": reason is None and (self._has_result() or self._has_conversation()),
        }

    def _busy_place(self) -> str | None:
        """ロックの中で呼ぶ。動いている処理の表示の場所(ADR-0164 決定5)。結果の面 "result"・AI の面 "ai"・無し None。

        比較だけのときは結果の面に重ね、AI に送る間(送信前の確認を作る・承認して送る・自動送信・追加の質問)は AI の面に出す。
        """
        if self._asking is not None:
            return "ai"
        if self._worker is None:
            if self._waiting is None:
                return None
            # 比較の順番待ちは結果の面。自動送信の比較の順番待ちは AI の面(ADR-0294 決定13)
            return "result" if self._waiting.kind in (RUN_COMPARE, RUN_HANDOFF, RUN_PAIRING) else "ai"
        if self._run_kind in (RUN_COMPARE, RUN_HANDOFF, RUN_PAIRING):
            return "result"
        return "ai"

    def _last_input(self) -> ScreenInput | None:
        """最後に比較したときの入力(1組の比較か、まとめての比較)。無ければ None。"""
        if self._last is not None:
            return self._last[0]
        return self._multi[0] if self._multi is not None else None

    def _devices_notice(self) -> DeviceNotice | None:
        """ロックの中で呼ぶ。比べたときの入力の文から求めた、複数の機器の知らせ(ファイルは読み直さない)。

        知らせは前と後の文だけで決まるので、覚えた入力と同じ物か、前と後の文が同じなら、覚えた知らせを使う
        (比べ直すたびに入力の物は新しくなるが、文は同じことが多い)。比べ終わったときは、ワーカーが先に求めて覚えている(_devices_ahead)。
        保存した結果を開いているときは入力が無いので出さない。
        """
        if self._opened is not None or self._opened_saved is not None:
            return None
        inp = self._last_input()
        if inp is None:
            return None
        cached = self._devices_cache
        if cached is None or not _same_log_texts(cached[0], inp):
            cached = (inp, device_notice(inp))
        self._devices_cache = (inp, cached[1])  # 次からは同じ物で当たる
        return cached[1]

    def _devices_ahead(self, inp: ScreenInput) -> tuple[ScreenInput, DeviceNotice | None]:
        """ロックの外(比較のワーカーのスレッド)で呼ぶ。比べ終わった入力 inp の、複数の機器の知らせ。_on_done に渡して覚えさせる。

        画面が比べた後に呼ぶ state() のロックの中で、大きなログの機器を探さないため。覚えた入力と文が同じなら、覚えた知らせを使う。
        入力と知らせは凍った値なので、ロックの外で読んでよい(覚えた物を読むときだけロックを取る)。
        """
        with self._lock:
            cached = self._devices_cache
        if cached is not None and _same_log_texts(cached[0], inp):
            return inp, cached[1]
        return inp, device_notice(inp)

    def _devices_blocked(self) -> bool:
        """ロックの中で呼ぶ。比較中・送信中・閉じている途中・一括比較が走っている(送信前の確認の待ちを含む)間は真。"""
        return self._busy() or self._closing or self._session.batch_running(self)

    def _devices_view(self) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。view の devices: {text, enabled, reason}。知らせが無ければ None。"""
        notice = self._devices_notice()
        if notice is None:
            return None
        reason = device_split_reason(notice, self._devices_blocked())
        return {"text": notice.text, "enabled": reason is None, "reason": reason}

    def _result_key(self) -> object | None:
        """最後の結果(届いた答えを残すか決めるときに、同じ結果かを比べる)。開いた保存の結果ではその中身(REQ-242 §4)。"""
        if self._opened_saved is not None:
            return self._opened_saved
        return self._last if self._last is not None else self._multi

    def _input_unchanged(self) -> bool:
        """最後の結果があり、いまの入力が比較したときと同じか。"""
        last_input = self._last_input()
        return last_input is not None and is_current(last_input, self._current_input())

    def _first_answer(self) -> LlmAnalysis | None:
        """追加の質問ができる最後の結果の AI 解析(送って答えが届いたもの)。無ければ None。

        まとめて比べたときは、全部の組をまとめて送った全体の AI 解析(ADR-0152 決定3。選んでいる行によらない)。
        開いた保存の結果では、保存の答え(.jsonl は全体の答えを入れた行)が送って届いたものならそれ(REQ-242 §4)。
        """
        llm = None
        if self._opened_saved is not None:
            llm = self._opened_saved.llm
        elif self._last is not None:
            llm = self._last[2].llm
        elif self._multi is not None:
            llm = self._held_llm(self._multi[2])
        return llm if _answered(llm) else None

    def _held_llm(self, outcome: MultiCompareOutcome) -> LlmAnalysis | None:
        """ロックの中で呼ぶ。まとめての結果の今の答え。組を選んで聞いた答えがあればその組の llm、無ければ全体の答え(REQ-312 §4.3)。"""
        holder = self._llm_holder
        if holder is not None and 0 <= holder[0] < len(outcome.pairs):
            return outcome.pairs[holder[0]].outcome.llm
        return outcome.llm

    def _restored(self, outcome: MultiCompareOutcome) -> MultiCompareOutcome:
        """ロックの中で呼ぶ。組を選んで聞いた答えを外し、その組の llm を聞く前に戻した結果(新しい解析の土台。REQ-312 §4.3)。

        ほかの組の行は変えない。答えを入れた組が無ければそのまま返す。
        """
        holder = self._llm_holder
        if holder is None or not 0 <= holder[0] < len(outcome.pairs):
            return outcome
        position, previous = holder
        pairs = [
            dataclasses.replace(p, outcome=dataclasses.replace(p.outcome, llm=previous)) if k == position else p
            for k, p in enumerate(outcome.pairs)
        ]
        return dataclasses.replace(outcome, pairs=pairs)

    # --- 隠している同じ変更・結果の表の列の絞り込み(値と処理は table_filters.TableFilters。REQ-389・REQ-391・REQ-403) ---

    def _reset_table_filters(self) -> None:
        """ロックの中で呼ぶ。隠している同じ変更と列の絞り込みを全部戻す(新しい結果・保存した結果を開く・別の組・結果を消す。REQ-389 §5・REQ-391 §2)。

        カテゴリのチップも外れるので、構造化比較のタブを表示中なら、答えの対象のカテゴリも「絞っていない」に合わせる。
        """
        self._table_filters.reset()
        self._list_view.reset()  # 一覧の絞り込みも戻す(見せ方は戻さない。REQ-409)
        self._sync_shown_category()

    def _hide_same(self, form: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            self._table_filters.hide_same(self._outcome, index)
            return self._ok()

    def _only_same(self, form: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            self._table_filters.only_same(self._outcome, index)
            return self._ok()

    def _show_all_same(self, form: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            self._table_filters.reset_same()
            return self._ok()

    def _hide_same_raw(self, form: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if self._table_filters.hide_same_raw(self._outcome, index):
                self._drop_hidden_shown_row()  # 1 行への質問の後にその行を隠したら、印の列で隠したときと同じ(続けての質問が止まる)
            return self._ok()

    def _only_same_raw(self, form: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if self._table_filters.only_same_raw(self._outcome, index):
                self._drop_hidden_shown_row()
            return self._ok()

    def _show_all_same_raw(self, form: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            self._table_filters.reset_raw_same()
            return self._ok()

    # --- 構造化比較のタブの「一覧と詳細」(値と処理は structured_list_view.StructuredListView。REQ-409) ---

    def _set_structured_view(self, form: Any, mode: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if self._list_view.set_mode(mode):  # 値が違えば形の誤り(_BadRequest)
                self._sync_shown_category()  # 答えの対象のカテゴリは、見せている方のチップに合わせる
            if self._list_view.mode != self._remembered_structured_view and self._write_layout(
                {COMPARE_STRUCTURED_VIEW_KEY: self._list_view.mode}
            ):
                self._remembered_structured_view = self._list_view.mode
            return self._ok()

    def _filter_structured_list(self, form: Any, ops: Any, category: Any, text: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if self._list_view.set_filters(self._outcome, ops, category, text):
                self._sync_shown_category()
            return self._ok()

    def _hide_same_item(self, form: Any, item: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            keys = self._list_view.item_keys(self._outcome, item)
            if keys is not None:
                self._table_filters.hide_keys(keys)
            return self._ok()

    def _only_same_item(self, form: Any, item: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            keys = self._list_view.item_keys(self._outcome, item)
            if keys is not None:
                self._table_filters.only_keys(keys)
            return self._ok()

    def _sync_shown_category(self) -> None:
        """ロックの中で呼ぶ。構造化比較のタブを表示中なら、答えの対象のカテゴリ(_shown の 2 つ目)をカテゴリの列の絞り込みに合わせる。
        1 つだけ選んでいればその値、それ以外は None。画面の知らせ(shown_changed)を待たずに、対象が 1 回で決まる。
        """
        tab, _category = self._shown
        if tab == "structured":
            # 一覧で見ているときは一覧の区分のチップ、表で見ているときは表のカテゴリのチップ(REQ-409 §3)
            self._shown = (tab, self._list_view.category() if self._list_view.is_list() else self._table_filters.chip())

    def _drop_hidden_shown_row(self) -> None:
        """ロックの中で呼ぶ。印の列・文字の絞り込みで、1 行だけを聞く対象の行(_shown_row)が隠れたら、選んでいない状態にする。"""
        view = self._outcome
        if self._shown_row is None or view is None or not self._table_filters.raw_hiding():
            return
        hidden = set(self._table_filters.raw_hidden_rows(view))
        for k, row in enumerate(view.raw_rows):
            if (row.before_no, row.after_no) == self._shown_row and k in hidden:
                self._shown_row = None
                return

    def _column_values(self, form: Any, table: Any, column: Any, search: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            listing = self._table_filters.column_values(self._outcome, table, column, search)
            if listing is None:
                return self._ok()
            return self._ok(column=listing)

    def _set_column_filter(self, form: Any, table: Any, column: Any, search: Any, values: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            sync = self._table_filters.set_column_filter(self._outcome, table, column, search, values)
            if sync == SYNC_CATEGORY:
                self._sync_shown_category()
            elif sync == SYNC_RAW:
                self._drop_hidden_shown_row()
            return self._ok()

    def _filter_category(self, form: Any, value: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if self._table_filters.filter_category(self._outcome, value):
                self._sync_shown_category()
            return self._ok()

    def _clear_column_filters(self, form: Any, table: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if self._table_filters.clear_columns(table):
                self._sync_shown_category()
            return self._ok()

    def _set_raw_text_filter(self, form: Any, text: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            # 文字でない・長すぎる・結果が無いときは絞り込みを変えずに今の状態を返す(誤りの知らせは出さない)
            if self._table_filters.set_raw_text(self._outcome, text):
                self._drop_hidden_shown_row()
            return self._ok()

    def _reset_shown(self) -> None:
        """ロックの中で呼ぶ。画面が知らせた表示中の差分(タブ・カテゴリ・1 行だけの対象)を、既定の「構造化比較のタブ・絞り込み無し」に戻す。"""
        self._shown = DEFAULT_SHOWN
        self._shown_row = None

    def _current_target(self) -> _Target | None:
        """ロックの中で呼ぶ。今表示している差分の対象(画面が知らせたタブとカテゴリを、今の結果で確かめた値)。読み取れなければ None。

        全コマンド比較結果のタブはまとめての比較のときだけ。構造化のタブのカテゴリは今の構造化比較の表にあるものだけ。
        ほかのタブにカテゴリは付かない。まとめての比較で構造化・単純のタブは、選んでいる組の位置も含む。
        """
        tab, category = self._shown
        multi = self._multi is not None
        if tab in (TAB_ALL, TAB_STATE):
            # 「状態の変化」のタブは「全部」のタブとまったく同じに扱う(REQ-407 §4。送る文は 2 つのタブで同じ)
            return (TAB_ALL, None, None) if multi and category is None else None
        if tab not in TAB_ORDER:
            return None
        if tab == "structured" and category is not None:
            view = self._outcome
            if view is None or category not in {name for name, _count in category_counts(view.structured_rows)}:
                return None
        elif category is not None:
            return None
        return (tab, category, self._pair if multi else None)

    def _follow_up_target_ok(self) -> bool:
        """ロックの中で呼ぶ。続けて質問できる対象か(REQ-312 §4.1)。表示の対象が今の答えと同じときだけ。開いた保存の結果は今のまま。"""
        if self._opened_saved is not None:
            return True
        target = self._current_target()
        if target is None:
            return False
        # 会話に入れた対象(最初の答えの対象と、足した差分の対象)のどれかと同じ表示なら、差分を足さずに続けて質問する(REQ-434 §6。同じかどうかだけで決める)
        shown = (target, self._shown_row)
        return shown == (self._answer_target, self._answer_row) or shown in self._added_targets

    def _follow_up_turns(self, first: LlmAnalysis) -> list[tuple[str, str]]:
        """送る文に入れるやり取り。最初の答えから始まり、答えと質問が交互に並び、答えで終わる(足した差分は質問の直前に入る。REQ-434)。"""
        assert first.answer is not None
        turns = [(ANSWER, first.answer)]
        for index, (question, answer) in enumerate(self._turns):
            added = self._added.get(index)
            if added is not None:
                turns.append((ADDED, added.section()))
            turns += [(QUESTION, question), (ANSWER, answer)]
        return turns

    def _can_ask(self) -> bool:
        """「質問する」を押せるか(REQ-118 §3)。最後の結果の AI 解析が送って答えが届いたもので、入力が比較したときと同じで、
        比較中・質問中でなく、閉じている途中でなく、一括比較が門を持っておらず、追加の質問が上限の回数に達していない。
        開いた保存の結果では入力を問わない(保存の答えと保存したやり取りから送る。上限には保存したやり取りも数える。REQ-242 §4)。
        """
        if self._busy() or self._closing or self._session.batch_running(self):
            return False
        if self._pending.analysis_waiting:
            return False  # 送る前の確認を待っている(前の答えは残しているが、確認に答えるまで続けて質問しない。ADR-0218 決定3 の追記)
        if self._first_answer() is None:
            return False
        if self._opened_saved is None and not self._input_unchanged():
            return False
        return len(self._turns) < MAX_TURNS

    def _clear_follow_up(self) -> None:
        """ロックの中で呼ぶ。追加の質問のやり取りを消す。送っている途中なら、届いた答えは捨てる(番号を変える)。"""
        if self._turns or self._asking is not None:
            self._turns = []
            self._follow_up_epoch += 1
            self._follow_up_revision += 1
        self._added = {}  # 足した差分・作り直しの記録・会話に入れた対象もやり取りと同じときに消す(REQ-434)
        self._continuations = []
        self._added_targets = set()
        self._first_request = None  # 最初の依頼の文もやり取りと同じときに消す(ADR-0179 決定1)
        self._others.reset_sent()  # 送信済みの印も会話と一緒に消える(REQ-449 §6)
        self._first_others = None
        self._first_added = None
        self._others_flight = None
        self._follow_up_files_sent = False  # ファイルのままの添付を渡した印もやり取りと同じときに消す(REQ-423)
        self._attachments.end_conversation()  # 最初の文に入った文字の添付・確認で見せたファイルも同じときに消す(REQ-412。一覧は残す)
        # 全文の節・確かめた印・待っている確認(質問の文を持つ)も消す(ADR-0158 決定6)
        self._after_sections = {}
        self._full_text_confirmed = set()
        self._pending.clear_follow_up()
        self._answer_progress.clear_partial()
        self._answer_progress.clear_thinking()
        self._answer_progress.clear_api_error()

    def _new_stream(self, target: str) -> AnswerStream:
        """要求の on_delta・on_thinking に付ける流れ。閉じている途中かはロックを取らずに読み、知らせは _partial_changed が送る。"""
        return AnswerStream(target, closing=lambda: self._closing, painted=self._partial_changed)

    def _new_sink(self, target: str) -> ApiErrorSink:
        """要求の on_api_error に付ける受け取り口(ADR-0168 決定5)。窓のロックの中で _api_error_arrived が受け取る。"""
        return ApiErrorSink(target, received=self._api_error_arrived)

    def _api_error_arrived(self, sink: ApiErrorSink, error: ApiErrorText) -> None:
        """ワーカーのスレッドから(窓のロックの外で呼ばれる)。窓のロックの中で、今の受け取り口のときだけ持たせる。"""
        with self._lock:
            if self._closing:
                return  # 閉じている途中に届いたものは捨てる(消した後・次の送信を始めた後のものは部品が捨てる)
            self._answer_progress.receive_api_error(sink, error)

    def _partial_changed(self, stream: AnswerStream, text: str, thinking: dict[str, Any] | None = None) -> None:
        """ワーカーのスレッドから。届いたところまでの答えと考えを持ち、ロックの外で画面に知らせる。知らせの失敗は握りつぶす。

        thinking は考えの形 {text, cut, cut_note} か None(ADR-0169 決定4)。答えの文字がまだ無いときの blocks は []。
        """
        with self._lock:
            if self._closing:
                return  # 閉じている途中に届いた文字は出さない
            event = self._answer_progress.painted(stream, text, thinking)
            if event is None:
                return  # 消した後に届いた文字は出さない
            # AI の窓が開いていればそこだけへ、無ければ比較の窓へ(ADR-0160 決定7)
            window = self._ai_window if self._ai_window is not None else self._window
        if window is None:
            return
        try:
            notify(window, event)
        except Exception:  # noqa: BLE001 - 閉じた窓への知らせの失敗は捨てる
            pass

    def _can_run(self) -> bool:
        """「比較実行」を押せるか。入力がそろい、実行中でなく、閉じている途中でなく、一括比較が走っていない(ADR-0029 決定9)。

        開いた保存の結果を表示している間も押せない(REQ-120。自動の比較も始めない)。
        """
        if self._opened is not None:
            return False
        return all(self._sources.values()) and not self._busy() and not self._closing and not self._session.batch_running(self)

    def _can_send_llm(self) -> bool:
        """「AI に送る」を押せるか(自動送信も同じ条件。ADR-0080 決定1・2)。

        最後の結果があり、いまの入力が比較したときと同じで、その結果に送る差分があり(構造化比較が動いて 0 件なら送らない)、
        実行中でなく、閉じている途中でなく、一括比較が走っていない。まとめて比べたときは、どれか1組に送る差分があること(REQ-122 §4)。
        """
        last_input = self._last_input()
        if last_input is None or self._busy() or self._closing or self._session.batch_running(self):
            return False
        if not is_current(last_input, self._current_input()):
            return False
        if self._last is not None:
            outcomes = [self._last[2]]
        else:
            assert self._multi is not None
            if self._send_candidates and not self._send_pairs:
                return False  # 送れる組があるのに、1つもチェックしていない(REQ-265 §3)
            outcomes = [pair.outcome for pair in self._multi[2].pairs]
        return any(source_of(o.structured, o.raw, o.show) is not None for o in outcomes)

    def _shown_info(self) -> _ShownInfo:
        """ロックの中で呼ぶ。表示中の差分に質問を押せるかと、押せない理由、送る値(REQ-312 §4.1・ADR-0218 決定2・3)。

        共通の条件は「AI に送る」と同じ: 比べた後で、いまの入力が比較したときと同じ、比較中・質問中でなく、閉じている途中でなく、
        一括比較が門を持っていない。開いた保存の結果では押せない(理由は出さない)。
        そのうえで、画面が知らせたタブとカテゴリから対象を決め、送れない表示には理由を返す(構造化不可の行のタブ・チェックを外した組・
        相手なし・1回だけの行・単純比較の結果が無い・表示している差分が 0 件・読み取れていない表示)。
        """
        last_input = self._last_input()
        if self._opened_saved is not None or self._opened is not None or last_input is None:
            return _ShownInfo(False)
        gate = (
            not self._busy()
            and not self._closing
            and not self._session.batch_running(self)
            and is_current(last_input, self._current_input())
        )
        info = self._shown_content()
        if gate and info.reason is None:
            return dataclasses.replace(info, ok=True)
        return dataclasses.replace(info, ok=False, reason=info.reason if gate else None)

    def _shown_content(self) -> _ShownInfo:
        """ロックの中で呼ぶ。今表示している差分の中身から、送る値か押せない理由を決める(ok は _shown_info が入れる)。"""
        target = self._current_target()
        if target is None:
            return _ShownInfo(False, COMPARE_AI_SHOWN_UNREAD)
        tab, category, _position = target
        if tab == "unparsed":
            return _ShownInfo(False, COMPARE_AI_SHOWN_UNPARSED, target=target)
        if self._last is not None:
            outcome: CompareOutcome | None = self._last[2]
            position = None
            command = _selected_command(outcome)
        else:
            assert self._multi is not None and self._mview is not None
            multi = self._multi[2]
            if tab == TAB_ALL:
                if self._send_none_checked():
                    return _ShownInfo(False, COMPARE_AI_NO_PAIRS, target=target)
                chosen = [multi.pairs[k].outcome for k in sorted(self._send_pairs) if k < len(multi.pairs)]
                text = compare_ai_target("whole")
                if not any(source_of(o.structured, o.raw, o.show) is not None for o in chosen):
                    return _ShownInfo(False, COMPARE_AI_SHOWN_NO_DIFF, target=target, text=text)
                return _ShownInfo(True, prefer=None, kind="whole", target=target, whole=True, text=text)
            position = self._pair
            if not 0 <= position < len(multi.pairs) or position not in self._send_pairs:
                return _ShownInfo(False, COMPARE_AI_SHOWN_ROW, target=target)
            outcome = multi.pairs[position].outcome
            command = self._mview.entries[position].row.name if position < len(self._mview.entries) else None
            if command is not None and self._mview.devices:
                command = self._tree_parts(self._mview)[1][position][0]  # 複数の機器のログでは「機器 / コマンド」(画面に出すだけで、送らない)
        assert outcome is not None
        if tab == "structured":
            # 構造化比較の表で隠している行は送らない(REQ-389 §5・REQ-391 §6。構造化差分の番号は表の行の番号と同じ)。
            # 同じ変更で隠した行と、列の絞り込み(カテゴリの列を含む)で隠した行を合わせる。カテゴリを 1 つに絞ったときは、
            # カテゴリの送り方(category)でもともと除かれる別のカテゴリの行を引くので、skip は付かず今と同じ送り方になる
            # 一覧で見ているときは、一覧で見えている件の行だけを送る(隠れた件の行は送らない。表で同じ行を見せたときと同じ送り方。REQ-409 §3)
            if self._list_view.is_list():
                skipped_rows = self._list_view.skip_rows(self._outcome, self._table_filters.same_hidden_set(self._outcome))
            else:
                skipped_rows = self._table_filters.structured_skip_rows(self._outcome)
            if outcome.structured is not None and category is not None:
                skipped_rows -= {i for i, d in enumerate(outcome.structured.diffs) if d["category"] != category}
            skip = tuple(sorted(skipped_rows)) if skipped_rows else None
            skipped = frozenset(skipped_rows)
            if outcome.structured is not None:
                count = sum(
                    1
                    for i, d in enumerate(outcome.structured.diffs)
                    if (category is None or d["category"] == category) and i not in skipped
                )
                kind, sent_category = "structured", category
            elif outcome.show is not None and outcome.show.method in ("structured", "both"):
                count = sum(1 for i, _d in enumerate(outcome.show.diffs) if i not in skipped)
                kind, sent_category = "show", None
            else:
                count, kind, sent_category = 0, "structured", None
            text = compare_ai_target("structured", category, command)
            if count == 0:
                return _ShownInfo(False, COMPARE_AI_SHOWN_NO_DIFF, target=target, text=text)
            return _ShownInfo(
                True,
                prefer="structured",
                category=sent_category,
                kind=kind,
                target=target,
                position=position,
                text=text,
                skip=skip,
            )
        raw = outcome.raw if outcome.raw is not None else (outcome.show.raw if outcome.show is not None else None)
        row = self._shown_row if tab == "raw" and category is None else None
        text = compare_ai_target("raw", None, command, row)
        if raw is None:
            return _ShownInfo(False, COMPARE_AI_SHOWN_NO_RAW, target=target, text=text)
        if row is not None:
            # 1 行だけを聞く(REQ-366 §6)。その行の差分が今の結果に無ければ、表示している差分が無いとして断る
            before_no, after_no = row
            kept = [
                d
                for d in raw.diffs
                if (d["op"] == "removed" and d["before_line_no"] == before_no)
                or (d["op"] == "added" and d["after_line_no"] == after_no)
            ]
            if not kept:
                return _ShownInfo(False, COMPARE_AI_SHOWN_NO_DIFF, target=target, text=text)
            return _ShownInfo(
                True, prefer="raw", kind="raw", target=target, position=position, text=text, raw_lines=row
            )
        # 印の列の絞り込みで隠した行の差分は送らない(REQ-391 §6)。0 件なら今の「表示している差分がありません」と同じ
        skip_raw = self._table_filters.raw_skip(self._outcome, raw)
        if len(raw.diffs) - len(skip_raw or ()) <= 0:
            return _ShownInfo(False, COMPARE_AI_SHOWN_NO_DIFF, target=target, text=text)
        return _ShownInfo(
            True, prefer="raw", kind="raw", target=target, position=position, text=text, skip_raw=skip_raw
        )

    def _current_input(self) -> ScreenInput | None:
        """いまの画面の入力。両側の入力がそろっていなければ None。

        llm はいつも偽(AI の有無で「入力が変わった」としない。AI を送った後も保存できる。ADR-0080 決定1)。
        """
        if self._raw.options is None:
            # 単純比較の設定に誤りがある間は、比べられる入力が無い(保存・AI に送る・追加の質問を止める)
            return None
        return self._input_with(self._raw.options)

    def _input_with(self, raw_options: RawOptions) -> ScreenInput | None:
        """今の欄の入力を、単純比較の設定 raw_options で作る。両側の入力がそろっていなければ None。

        _current_input は窓の設定で、結果を返す元の入力の覚え(_back。REQ-362)は既定の設定で作る
        (窓の設定に誤りがあっても作れる。設定の違いは入力の違いとして見ない)。
        """
        before, after = self._sources["before"], self._sources["after"]
        if before is None or after is None:
            return None
        form = self._form
        kind, platform = web_kind_platform(form["kind"], form["platform"], form["config_platform"])
        return ScreenInput(
            before=before,
            after=after,
            mode=form["mode"],
            kind=kind,
            platform=platform,
            # show のコマンドは種類が show のときだけ(自動・config では欄を使えない)
            show_command=form["command"] if kind == "show" else "",
            before_segment=segment_number(self._side_views["before"], form["before_segment"]),
            after_segment=segment_number(self._side_views["after"], form["after_segment"]),
            raw_options=raw_options,
            skip_columns=self._skip_columns,
        )

    def _summary_outcome(self) -> CompareOutcome | None:
        """ロックの中で呼ぶ。設定の要約に使う結果。表示中の結果が今の種類と機種で比べたものなら、1組の比較はその結果、
        まとめての比較は選んだ行の組の結果(相手なしの行は None)。開いた保存の結果や、種類・機種を変えた後は None。
        """
        if self._opened is not None:
            return None
        last = self._last_input()
        current = web_kind_platform(self._form["kind"], self._form["platform"], self._form["config_platform"])
        if last is None or (last.kind, last.platform) != current:
            return None
        if self._last is not None:
            return self._last[2]
        if self._mview is not None and 0 <= self._pair < len(self._mview.entries):
            return self._mview.entries[self._pair].outcome
        return None

    def _can_resave(self) -> bool:
        """ロックの中で呼ぶ。開いた保存の結果を保存し直せるか(REQ-242 §4)。開いた結果に送って届いた AI の答えがあり、
        比較中・質問中でなく、閉じている途中でないとき。
        """
        return self._opened_saved is not None and self._first_answer() is not None and not self._busy() and not self._closing

    def _can_export(self) -> bool:
        """「HTML・CSV で出力…」を押せるか(ADR-0156 決定7)。比較中でなく、保存できる(結果があり入力が比較したときと同じ)で、
        保存した結果を開いて読んでいないとき。
        """
        return not self._busy() and self._can_save and self._opened is None

    def _refresh_save(self) -> None:
        """保存は、表示中の結果がいまの入力の結果のときだけ。入力や設定を変えたら、比較し直すまで止める。"""
        if self._busy():
            return  # 実行中は押せない
        state = save_state(self._last_input(), self._current_input(), self._result_status, self._stale)
        self._can_save = state.enabled
        self._stale = state.stale
        if state.status is not None:
            self._status[0] = state.status
            self._reread_note = None  # 入力や設定を変えた(または元に戻した)ら、読み直しの文は出さない(ADR-0261 決定2)

    def _swap_in_source(self, side: Side, source: SideSource) -> None:
        """入力の中身を source に替え、選び直したときに捨てるものを捨てる(_set_source と読み直し _replace_reread の共通の部分)。"""
        self._voice_cancel_recording()  # 入力を変えたら、録音中の音声入力は取り消す(ADR-0233 決定3)
        self._sources[side] = source
        self._summaries[side] = input_summary(source)
        self._clear_follow_up()
        self._reset_shown()  # 入力を変えたら、画面が次に知らせるまで構造化比較のタブ・絞り込み無しとみなす(REQ-312 §2)
        self._handed = None  # 入力を変えたら一括比較の答えは捨てる(知らせは出さない。ADR-0170 決定4)
        self._back = None  # 結果を返す元の組も捨てる。その後に元の入力へ戻しても返さない(REQ-362 / ADR-0242 決定1)
        self._full_text = False  # 入力を変えたら「差分＋全文を送る」は外す(ADR-0158 決定1)
        self._send_masked = True  # 秘密語は伏せるに戻す(ADR-0270 決定2)
        self._reread_note = None

    def _set_source(self, side: Side, source: SideSource) -> None:
        self._swap_in_source(side, source)
        self._reread_failed.pop(side, None)  # 選び直したら、読めなかった知らせの覚えは消す(ADR-0261 決定3)
        # 入力を変えたら区間は「自動」に戻す(区間数は次の比較の結果で分かる)
        self._side_views[side] = None
        self._form[f"{side}_segment"] = 0
        self._fill += 1
        self._refresh_save()

    def _replace_reread(self, side: Side, source: SideSource) -> None:
        """ロックの中で呼ぶ。読み直したら中身が変わっていた側を、読み直した入力に替える(ADR-0261 決定2)。

        捨てるものは _set_source と同じ。ただし区間の選択(区間の一覧と選んでいる位置)には触らない。
        選んでいた番号が読み直した文の区間の数を超えたかは、比べ終わったとき(_on_done)に分かる。
        """
        self._swap_in_source(side, source)
        self._fill += 1  # 行数の要約を入れ直させる
        self._refresh_save()

    def _name(self, side: Side) -> str:
        source = self._sources[side]
        return source.name if source is not None else ""

    def _progress_view(self) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。view.progress(REQ-398 §3)。比べていない(または追加の質問の間)は None。"""
        progress = self._progress
        if progress is None or self._worker is None:
            return None
        elapsed_ms = max(0, int((_clock() - progress.started) * 1000))
        template = progress.template if progress.template is not None and self._status[0] == progress.plain else None
        return {"percent": progress.percent, "elapsed_ms": elapsed_ms, "template": template}

    def _status_main(self, pane: str, progress: dict[str, Any] | None) -> str:
        """ロックの中で呼ぶ。状態の行の左の文。比較の窓だけ、経過の印を描いた時点の経過に置き換える。
        別の窓の AI の面は 1 秒ごとに描き直さないので、止まった秒を出さないよう今の文のままにする(REQ-398 計画)。"""
        template = progress["template"] if progress is not None else None
        if template is None or pane != PANE_COMPARE:
            return self._status[0]
        return template.replace(COMPARE_ELAPSED_MARK, compare_elapsed(progress["elapsed_ms"] // 1000), 1)

    def _render(self, pane: str = PANE_COMPARE) -> dict[str, Any]:
        """画面に描く状態。結果の行と入力の本文は入れない。

        pane は描く窓(比較の窓 "compare" か AI の窓 "ai"。ADR-0160 決定6)。AI の窓が開いている間は、送信前の確認を
        AI の窓の view にだけ入れる(比較の窓の view では null)。AI の窓が無ければ今のまま比較の窓に入れる。
        """
        self._revision += 1
        busy = self._busy()
        busy_place = self._busy_place()
        is_show = self._form["kind"] == "show"
        worker = self._worker
        progress = self._progress_view()
        detached = self._ai_window is not None
        # 確認を出す窓(1つだけ)。AI の窓が無いときは比較の窓
        confirms_here = pane == (PANE_AI if detached else PANE_COMPARE)
        preview = self._pending.view(
            confirms_here=confirms_here, first_answer=self._first_answer, first_masked=self._first_masked
        )
        status_main = self._status_main(pane, progress)
        auto_send = self._auto_send_band()
        if self._auto_send_blocked and auto_send is not None:
            # フォルダーからまとめて開いたタブは、自動送信がオンでも送らない。そのことを状態の行に添える(REQ-448 §2)
            status_main = compare_status_with_reread(status_main, COMPARE_FOLDER_NO_AUTO_SEND)
            if progress is not None and progress["template"] is not None:
                progress["template"] = compare_status_with_reread(progress["template"], COMPARE_FOLDER_NO_AUTO_SEND)
        return {
            "revision": self._revision,
            # 半角の括弧を含む文と、画面の論理(model.py)の文。決まった文は data-text で messages から取る
            "labels": {
                "modes": [{"value": value, "label": label} for value, label in MODE_CHOICES],
                "kinds": [{"value": value, "label": label} for value, label in KIND_CHOICES],
                "config_platforms": [label for _value, label in WEB_PLATFORM_CHOICES],
                "save_note": compare_save_note(),
                "paste_titles": {side: compare_paste_title(SIDE_LABEL[side]) for side in SIDES},
                # 「HTML・CSV で出力…」の形の選択肢(ADR-0156 決定1。組の一覧はまとめて比べたときだけ)
                "export_choices": export_choices(self._multi is not None),
            },
            # 片側の名前(ファイルのパスか「貼り付け(変更前)」)と要約。本文は渡さない
            "inputs": {side: {"name": self._name(side), "summary": self._summaries[side]} for side in SIDES},
            "segments": {
                "title": self._segment_title,
                **{side: segment_items(self._side_views[side]) for side in SIDES},
            },
            # 上の3行目(REQ-206 §2): 比較の設定の要約の文と、区間の選択を出すか(どちらかの側に区間が複数あるとき)
            # 自動のときは、表示中の結果が今の種類と機種で作ったものなら、決まった種類と機種も出す(ADR-0151 決定7)
            "settings_summary": web_settings_summary(
                self._form["mode"],
                self._form["kind"],
                self._form["config_platform"],
                self._form["platform"],
                self._form["command"],
                self._summary_outcome(),
                self._raw.options,
                self._raw.disabled.count(),
            ),
            "segments_shown": self._segments_shown(),
            "form": dict(self._form),
            "fill": self._fill,
            "platform_is_choice": not is_show,
            # 入力の欄とボタンの押せる条件に使う(比較中か、AI に送っている間)
            "busy": busy,
            # 処理中の表示の場所(ADR-0164 決定5)。比較だけのときは結果の面のクルクル(#busy)
            "busy_result": busy_place == "result",
            # AI に送る間の AI の面のクルクルの文(ステータスの行と同じ)。途中の答えが出ている間と、ほかのときは null
            "ai_busy": {"text": self._status[0]} if busy_place == "ai" and not self._answer_progress.showing_partial() else None,
            # 「比較実行」は、入力がそろい、実行中でなく、一括比較が走っていないときだけ(ADR-0029 決定9)
            "can_run": self._can_run(),
            # 開いた保存の結果に AI の答えがあれば、やり取りを入れて新しいファイルに保存し直せる(REQ-242 §4)
            "can_save": not busy and (self._can_save or self._can_resave()),
            # 「HTML・CSV で出力…」は保存と同じ条件で、保存した結果を開いて読んでいる間は押せない(ADR-0156 決定7)
            "can_export": self._can_export(),
            # 「結果を開く…」は、実行中でなく、閉じている途中でないとき。「入れ替え」は開いた結果の表示中も押せない(REQ-120)
            "can_open": not busy and not self._closing,
            "can_swap": not busy and self._opened is None,
            # 「AI に送る」は、最後の結果がいまの入力の結果で、送る差分があり、実行中でないときだけ(ADR-0080 決定1)
            "can_send_llm": self._can_send_llm(),
            "can_cancel": (worker is not None and not worker.cancel_requested)
            or (self._asking is not None and not self._asking.cancelled)
            or self._waiting is not None,
            # 「クリア」(ADR-0254 / REQ-388)。押せるか・押せない理由(押せるときは null)・押したとき確かめが要るか(結果か AI の会話があるとき)
            **self._clear_view(),
            "command_enabled": is_show and not busy,
            "can_jump": self._outcome is not None and any(row.is_diff for row in self._outcome.raw_rows),
            # 単純比較の既定のファイルを読めないときの帯(RAW_DEFAULTS_UNREADABLE)は、結果の帯の後ろにつなぐ
            "banner": "\n".join(self._banner_lines()) or None,
            # 複数の機器の知らせとボタン(REQ-267 §3)。比べた文から求める。1 台のときと、結果が無いときは null
            "devices": self._devices_view(),
            # 自動送信がオンの間は常に出す帯(送り先の名前。ADR-0080 決定2)。オフなら null
            "auto_send": auto_send,
            "focus": self._focus,
            "focus_revision": self._focus_revision,
            "status": {"main": status_main, "side": self._status[1]},
            # 比べている間の進み具合 {percent, elapsed_ms, template}(ADR-0262・REQ-398)。比べていないときは null。
            # percent は % (AI だけの回は null=動いている形)、elapsed_ms は描いた時点の経過、template は経過の印({elapsed})入りの
            # 状態の行の文(状態の行が別の文に替わっていれば null)。窓の JS が 1 秒ごとに経過を描き直す
            "progress": progress,
            "result_revision": self._result_revision,
            # 表の中身の番号(result() の rows_revision と同じ値。ADR-0289)。画面は、AI の答えだけが変わったかどうかの見分けに使う
            "rows_revision": self._rows_revision,
            "preview": preview,
            "notice": self._notice_for(pane, detached),
            # 追加の質問(ADR-0081)。最後の結果の AI 解析が送って答えが届いたものでなければ null
            "follow_up": self._follow_up_view(),
            # AI の面の操作(REQ-206 §5)。選択肢は名前だけ。1つのボタンの判定の材料も Python が渡す
            "ai": self._ai_view(busy, pane),
            # 「差分＋全文を送る」(ADR-0158 決定1・9・10)。押せるか・押せない理由・案内も Python が決める
            "full_text": self._full_text_view(),
            "send_masked": self._send_masked_view(),
            # 開いた保存の結果(REQ-120)の帯の文と機密の注記。表示していなければ null
            "opened": {"text": self._opened, "note": compare_save_note()} if self._opened is not None else None,
            # まとめての比較(REQ-122)の一覧の行・選んでいる行・全体の文・「全部」のタブ・開くタブ。まとめて比べていなければ null
            "multi": self._multi_view(),
            # 届いたところまでの答え(ADR-0157 決定5〜7)。無ければ null。番号は消したときも進む(古い知らせを捨てるため)
            "partial": self._answer_progress.partial_view(),
            "partial_revision": self._answer_progress.partial_revision,
            # 全部の答えが届いた後に残す考え(ADR-0169 決定4)。{text, cut, cut_note, target, revision}。無ければ null。
            # 画面は textContent だけで描く。保存・コピー・やり取りには入れない
            "thinking": self._answer_progress.thinking_view(),
            # API が返したエラーの文の折りたたみ(ADR-0168 決定5)。{title, text, note, revision}。文が無ければ null。
            # 両方の窓の view に入れる(AI の面を描く窓だけが使う)。画面は textContent だけで描く
            "api_error": self._answer_progress.api_error_view(),
            # AI の面を別の窓で出しているか(ADR-0160 決定1)。真の間、比較の窓は右の面を隠し、タブの行の右端に「↗」を出す
            "ai_detached": detached,
            # AI の欄を隠しているか(ADR-0216 決定5)。別の窓で出していない間だけ、比較の窓が右の面と境目を隠し、「« AI」を出す
            "ai_hidden": self._ai_hidden,
            # 開いたときの左の面の割合(REQ-370。0.3〜0.9 の数。無い・範囲の外は null=初めの幅)。窓の間は変えない
            "split_left": self._split_left,
            # 「一覧で見る」の一覧と詳細の境目(REQ-430)。ratio は開いたときの一覧の割合(無い・範囲の外は null=半分ずつ)、range は動かせる範囲。窓の間は変えない
            "structured_list_split": {
                "ratio": self._structured_list_split,
                "range": [STRUCTURED_LIST_SPLIT_MIN, STRUCTURED_LIST_SPLIT_MAX],
            },
            # 単純比較の設定の欄(ADR-0166 / REQ-227 §11)。values は欄の値、problems は誤りの文、summary は折りたたみの見出しの
            # 要約、examples は例から足す選択肢、fill は変わったら画面が欄に値を入れ直す番号。
            # rules・rules_title は単純比較のタブの「効いているルール」の一覧の行と見出し(REQ-359。ルールが無ければ [] と null)
            "raw_options": {
                "values": dict(self._raw_values),
                "problems": list(self._raw.problems),
                "summary": raw_options_summary(self._raw.options, self._raw.disabled.count()),
                "examples": raw_examples(),
                "fill": self._raw_fill,
                **self._raw_rules_view(),
            },
            # この窓だけの「比べない列」(REQ-367 §3。大文字の名前の並び)。単純比較の設定の欄(raw_options)の値には入れない
            "skip_columns": list(self._skip_columns),
            # 構造化比較の表で隠している同じ変更(REQ-389 §3・§4)。隠していなければ null。
            # {rows_revision, hidden(隠す行の番号), only(だけ表示か), text(表の上の文)}。ui-state.json・設定・保存には入れない
            "same_changes": self._table_filters.same_view(self._outcome, self._rows_revision),
            # 単純比較の表で隠している同じ変更(REQ-443 §4)。隠していなければ null。{rows_revision, only(だけ表示か), text(表の上の文)}。
            # 隠す行の番号は column_filters.raw.hidden に入る(印の列 ∪ 文字 ∪ 同じ変更)。ui-state.json・設定・保存には入れない
            "raw_same_changes": self._table_filters.raw_same_view(self._outcome, self._rows_revision),
            # 構造化比較のタブの「一覧と詳細」の見せ方と絞り込み・隠す件の番号(REQ-409 §2・§3。件・組・チップは result の structured_list)。
            # {rows_revision, mode, ops, category, text, filtering, hidden, only, count_text}。ui-state.json に書くのは mode だけ
            "structured_list": self._list_view.view_state(
                self._outcome,
                self._rows_revision,
                self._table_filters.same_hidden_set(self._outcome),
                self._table_filters.same_only_active(),
            ),
            # 結果の表の列の絞り込み(REQ-391 §2・§3・§4・§5)。何も絞っていなければ null。
            # {rows_revision, structured: {hidden, active, chip, chips_none, text} | null, raw: {hidden, text, blocked_reason} | null}。
            # ui-state.json・設定・保存には入れない
            "column_filters": self._table_filters.filters_view(self._outcome, self._rows_revision),
            # 設定の窓で保存した設定を受けたとき・「いつも効く設定に足す」で足したときの帯 {text, load}(REQ-361)。無ければ null。
            # 前に出ていない間に保存されたタブでは {text, load, recompare: True}(ボタン「比べ直す」は run。ADR-0294 の 2026-12-25 の追記)
            "raw_follow": self._raw_follow_view(),
            # 窓の下の行に出す、使っている単純比較の設定の要約(ADR-0166 決定11-1)。既定なら null
            "raw_settings_line": self._raw_settings_line(),
            # キャラクターの絵を出すか(ADR-0174 決定1。設定の窓で保存したら読み直す。ADR-0245 決定2)。偽なら絵の要素は hidden のまま
            "character": self._character_for(pane),
            # 起動時の絵を出すか(ADR-0174 決定2)。真にするのは比較の窓の最初の state() だけ(_state)
            "splash": False,
            # 起動したときに見つけた新しい版の知らせの文(REQ-252 §5)。無ければ null。画面は textContent だけで描く
            "update_notice": self._session.update_notice_view(),
        }

    def _on_settings_change(self, change: SettingsChange, *, front: bool = True) -> None:
        """設定が変わった知らせを受ける(WebSession.publish がロックの外で呼ぶ。ADR-0250 決定2・REQ-379。画面からは呼べない)。

        種類ごとに、今の口の処理を RAW_DEFAULTS → PROFILES → SETTINGS → NOTICE の順に行い、描き直しは最後に多くても 1 回だけ送る。
        処理の失敗は(閉じかけの窓。今と同じく)捨てて、ほかの処理と描き直しを続ける。
        - raw_defaults: 変えた窓が自分でなければ _follow_raw_defaults。描き直す(自分が出した知らせでも)。front は、このタブが前に
          出ているか(偽なら比べ直さず帯を出す。タブの無い窓はいつも真)
        - profiles: 変えた窓が自分でなければ描き直す(自分のときは何もしない)
        - settings: キャラクターの覚えた値を捨て、音声入力の設定を読み直し、描き直す
        - notice: 描き直す
        """
        mine = change.origin is self
        redraw = False
        for kind in change.ordered():
            if kind == RAW_DEFAULTS:
                if not mine:
                    quietly(self._follow_raw_defaults if front else partial(self._follow_raw_defaults, front=False))
                redraw = True
            elif kind == PROFILES:
                redraw = redraw or not mine
            elif kind == SETTINGS:
                quietly(self._forget_characters)
                quietly(self._reload_voice_settings)
                redraw = True
            else:
                redraw = True
        if redraw:
            self._changed()

    def _forget_characters(self) -> None:
        """設定の窓でキャラクターの設定を保存した後に呼ぶ(_on_settings_change。ADR-0245 決定2・REQ-372)。

        覚えた値を捨てるだけ。次の state() で、比較の窓と AI の窓がそれぞれ今の設定を読み直す。
        送っている途中でも止めない(絵の出し方だけが変わる)。起動時の絵(splash)は変えない。
        """
        with self._lock:
            self._characters.clear()

    def _character_for(self, pane: str) -> bool:
        """ロックの中で呼ぶ。pane の窓のキャラクターの設定。描いたときに読んで覚え、設定の窓で保存したら読み直す(ADR-0245 決定2)。"""
        if pane not in self._characters:
            self._characters[pane] = character_enabled(
                env=self._where["env"], platform=self._where["platform"], home=self._where["home"]
            )
        return self._characters[pane]

    def _mark_compared(self, *, tell: bool = False) -> None:
        """ロックの中で呼ぶ。この窓で比べた(空の窓の絵を隠す)。

        比較を始めたとき・保存した結果を開いたときは結果の番号を変えない(画面は比較中の間も絵を隠し、開いたときは番号が進む)。
        tell は、比較も結果の表示もしないで受け取ったとき(一括比較の「比較画面で開く」で答えが無いとき)。初めてのときだけ
        結果の番号を進め、画面に result() を読み直させる(結果の行は変わらない。変わるのは never_compared だけ)。
        """
        if tell and not self._compared_once:
            self._result_changed()
        self._compared_once = True

    def _banner_lines(self) -> list[str]:
        """ロックの中で呼ぶ。帯の行(結果の帯と、単純比較の既定のファイルを読めないときの帯、「比較画面で開く」で組の設定と違ったときの帯)。"""
        return [
            *self._banner,
            *([self._raw_band] if self._raw_band is not None else []),
            *([self._handoff_raw_band] if self._handoff_raw_band is not None else []),
        ]

    def _raw_rules_outcome(self) -> CompareOutcome | None:
        """ロックの中で呼ぶ。「効いているルール」の一覧の当たった行の数に使う、表示中の結果。1 組の比較は最後の比較か開いた保存の結果、
        まとめての比較(開いた保存の .jsonl も)は選んでいる組の結果。無ければ None(まだ比べていない・相手なしの行)。
        """
        if self._mview is not None and 0 <= self._pair < len(self._mview.entries) and self._last is None:
            return self._mview.entries[self._pair].outcome
        if self._last is not None:
            return self._last[2]
        saved = self._opened_saved
        if self._opened is not None and saved is not None and not saved.multi and saved.records:
            return saved.records[0].outcome
        return None

    def _raw_rules_view(self) -> dict[str, Any]:
        """ロックの中で呼ぶ。state の raw_options.rules と rules_title(REQ-359 §4)。"""
        rows, title = raw_rule_rows(
            self._raw.all_options, self._raw.disabled, outcome_raw_options(self._raw_rules_outcome())
        )
        return {"rules": rows, "rules_title": title}

    def _raw_settings_line(self) -> str | None:
        """ロックの中で呼ぶ。窓の下の行の文。保存した結果を開いているときは保存の設定(「保存した結果の」を頭に付ける)、
        ほかは今の設定の要約。既定・誤りのある間は None。
        """
        if self._opened is not None:
            if self._mview is not None and 0 <= self._pair < len(self._mview.entries):
                return saved_raw_settings_line(self._mview.entries[self._pair].outcome)
            return self._outcome.raw_settings_saved if self._outcome is not None else None
        return raw_options_summary(self._raw.options, self._raw.disabled.count())

    def _notice_for(self, pane: str, detached: bool) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。pane の窓の view に入れる知らせ(ADR-0160 決定6)。形は今と同じ(印のキーは外す)。

        AI の知らせ(印の付いたもの)は、AI の窓が開いていれば AI の窓にだけ、無ければ比較の窓に出す。ほかは比較の窓だけ。
        """
        notice = self._late_notice
        if notice is None:
            return None
        target = PANE_AI if detached and notice.get(NOTICE_PANE) == PANE_AI else PANE_COMPARE
        if pane != target:
            return None
        return {key: value for key, value in notice.items() if key != NOTICE_PANE}

    def _full_text_state(self) -> tuple[bool, str | None]:
        """ロックの中で呼ぶ。「差分＋全文を送る」を押せるかと、押せない理由の文(ADR-0158 決定9・ADR-0175 決定2)。

        比較中・質問中・閉じている途中・開いた結果の表示中は押せない。1組の比較は最後の結果が config か show のとき、
        まとめての比較は選んでいる組が config か show で(ADR-0182 決定1)、全体の答えが届いていて(追加の質問ができる)、その組を送る文の本文に入れたときだけ
        押せる(ADR-0152 決定10。全文は選んでいる組の変更後の区間だけ)。
        押せないときは理由の文を必ず返す(チェックのすぐ下の注記と title に出す)。閉じている途中だけは理由も None。
        押せるときは (True, None)。
        """
        if self._closing:
            return False, None
        if self._busy():
            return False, COMPARE_FULL_TEXT_BUSY
        if self._opened is not None:
            return False, COMPARE_FULL_TEXT_OPENED
        if self._last is not None:
            outcome: CompareOutcome | None = self._last[2]
            multi = False
        elif self._multi is not None and self._mview is not None and 0 <= self._pair < len(self._mview.entries):
            outcome = self._mview.entries[self._pair].outcome
            multi = True
        else:
            return False, COMPARE_FULL_TEXT_NOT_YET
        if outcome is None:
            return False, COMPARE_FULL_TEXT_UNPAIRED
        if outcome.kind not in ("config", "show"):
            return False, COMPARE_FULL_TEXT_NOT_CONFIG  # 種類が決まらないなど(ADR-0182 決定1)
        if multi and self._first_answer() is None:
            return False, COMPARE_FULL_TEXT_MULTI_FIRST
        held = self._llm_holder
        if multi and held is not None and held[0] == self._pair:
            return True, None  # 組を選んで聞いた答えを入れた組(全体の送信の組の一覧は空になる。REQ-432)
        if multi and (self._multi is None or self._pair not in self._multi[2].llm_pairs):
            return False, COMPARE_FULL_TEXT_NOT_SENT  # 全体の送信の本文に入れていない組(差分なし・送れる差分が無い組)
        return True, None

    def _full_text_target(self, enabled: bool) -> str | None:
        """ロックの中で呼ぶ。全文を付ける組の名前(一覧の行の名前と同じ文。ADR-0175 決定2)。

        まとめての比較で押せるときだけ。1組の比較・押せないときは None。
        """
        if not enabled or self._last is not None or self._multi is None or self._mview is None:
            return None
        if not 0 <= self._pair < len(self._mview.entries):
            return None
        return self._mview.entries[self._pair].row.name

    def _send_masked_view(self) -> dict[str, Any]:
        """「秘密語を伏せて送る」の状態(ADR-0270 決定2)。外しているときは注意の文を出す。押せるのは「差分＋全文を送る」と同じとき以外も含めていつも
        (比較中・質問中・閉じている途中だけ押せない)。"""
        return {
            "checked": self._send_masked,
            "enabled": not self._closing and not self._busy(),
        }

    def _full_text_view(self) -> dict[str, Any]:
        """「差分＋全文を送る」の状態。注記には reason(押せないとき)か target_note(まとめての比較で押せるとき)を出す。"""
        enabled, reason = self._full_text_state()
        target = self._full_text_target(enabled)
        return {
            "checked": self._full_text,
            "enabled": enabled,
            "reason": reason,
            "target": target,
            "target_note": COMPARE_FULL_TEXT_PAIR(target) if target is not None else None,
        }

    def _multi_view(self) -> dict[str, Any] | None:
        """一覧の状態。行(名前・状態・差分の件数・相手なしか)は短いので view に入れる。revision が変わったら画面は行を作り直す。

        「全部」のタブ(ADR-0152 決定7)の題と行の番号(行は all_rows() で渡す。番号が変わったときだけ画面が呼ぶ)、
        開くタブ(決定8)とその番号(変わったときだけ画面がタブを移す)も入れる。
        """
        mv = self._mview
        if mv is None:
            return None
        return {
            "revision": self._multi_revision,
            "rows": [asdict(entry.row) for entry in mv.entries],
            "selected": self._pair,
            "overall": mv.overall,
            "all_title": all_tab_title(len(self._current_all_rows())),
            "all_revision": self._all_revision,
            # 「状態の変化」のタブ(REQ-407)の題(出さないときは null)と行の番号(行は state_rows() で渡す。番号が変わったときだけ画面が呼ぶ)
            "state_title": self._state_summary.title(),
            "state_revision": self._state_summary.revision,
            "tab": self._tab,
            "tab_revision": self._tab_revision,
            "send": self._send_view(mv),
            # 複数の機器のログの左の一覧の 2 段(ADR-0295 決定4。REQ-445)。1 台以下は null(今の一覧のまま)
            "tree": self._tree_view(mv),
            # 一覧の下の「相手を選ぶ…」「組を外す」(REQ-269)。開いた保存の結果と1つのログの中で組にしたときは null(出さない)
            "pairing": self._pairing_view(),
            # 比べる対象から外した区間と、外す・戻すを押せるか(REQ-367 §4)
            **self._exclude_view(),
        }

    def _tree_parts(self, mv: MultiView) -> tuple[list[DeviceGroup], list[tuple[str, str | None]]]:
        """ロックの中で呼ぶ。機器の見出しの並びと行の名前。一覧の番号(_multi_revision)ごとに 1 回だけ作る(描くたびに作り直さない)。"""
        cache = self._tree_cache
        if cache is None or cache[0] != self._multi_revision:
            cache = self._tree_cache = (self._multi_revision, device_groups(mv), row_names(mv))
        return cache[1], cache[2]

    def _tree_view(self, mv: MultiView) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。view の multi.tree。複数の機器のログでなければ None。

        groups は機器の見出しの並び: label(機器の名前)・side(片側にしか無いなら before か after)・side_text(その印の文)・diffs(差分の件数の合計)・
        open(開いているか)・rows(見出しの下の行の番号。一覧の行の番号のまま)・send(「AI に送る」の状態 on・some・off。
        送れる行が無ければ null)・check_label(チェックの読み上げの名前)。rows は行ごとの label(読み上げの名前)と partner(前と後の機器が違う
        組に添える変更後の機器の文。無ければ null)。
        """
        if not mv.devices:
            return None
        groups, names = self._tree_parts(mv)
        candidates = set(self._send_candidates) if self._multi is not None else set()
        return {
            "groups": [
                {
                    "label": g.label,
                    "side": g.side,
                    "side_text": g.side_text,
                    "diffs": g.diffs,
                    "open": g.device not in self._collapsed,
                    "rows": list(g.rows),
                    "send": send_state(g.rows, candidates, self._send_pairs) if self._multi is not None else None,
                    "check_label": device_send_label(g.device),
                }
                for g in groups
            ],
            "rows": [{"label": label, "partner": partner} for label, partner in names],
        }

    def _reveal_pair(self) -> None:
        """ロックの中で呼ぶ。Python の側で選ぶ行が変わったとき、その行の機器の見出しを開く(たたんだまま選んだ行が見えなくならないように)。"""
        mv = self._mview
        if mv is None or not mv.devices or not 0 <= self._pair < len(mv.entries):
            return
        entry = mv.entries[self._pair]
        if entry.has_device:
            self._collapsed.discard(entry.device)

    def _current_all_rows(self) -> list[AllRow]:
        """ロックの中で呼ぶ。「全部」のタブの行。番号ごとに1回だけ作る(描くたびに作り直さない)。"""
        mv = self._mview
        if mv is None:
            return []
        if self._all_rows is None or self._all_rows[0] != self._all_revision:
            self._all_rows = (self._all_revision, all_rows(mv.entries))
        return self._all_rows[1]

    def _current_all_marks(self) -> list[dict[str, Any]]:
        """ロックの中で呼ぶ。「全部」のタブの行の印。行を作り直したときだけ求め直す(REQ-226 §3)。"""
        rows = self._current_all_rows()
        if self._all_marks is None or self._all_marks[0] is not rows:
            self._all_marks = (rows, all_marks(rows))
        return self._all_marks[1]

    def _current_view_marks(self, view: OutcomeView) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """ロックの中で呼ぶ。表示中の結果の構造化比較と単純比較の印。結果が同じ間は使い回す(REQ-226 §3)。"""
        if self._view_marks is None or self._view_marks[0] is not view:
            self._view_marks = (view, structured_marks(view.structured_rows), raw_marks(view.raw_rows))
        return self._view_marks[1], self._view_marks[2]

    def _segments_shown(self) -> bool:
        """上の3行目に区間の選択を出すか。どちらかの側に区間が複数あるか、区間を選んでいるとき(REQ-206 §2)。"""
        for side in SIDES:
            view = self._side_views[side]
            if view is not None and (len(view.choices) > 1 or self._form[f"{side}_segment"] != 0):
                return True
        return False

    def _ai_view(self, busy: bool, pane: str) -> dict[str, Any]:
        """AI の面の操作の状態(REQ-206 §5)。描くたびにプロファイルのファイルを読む(設定の窓で変えた後に合わせる)。

        選択肢は名前と使用中の位置だけ(接続先の URL・キー・CLI の場所は入れない)。比較中・質問中・閉じている途中は選べない。
        1つのボタン(名前は3つ。REQ-312): 欄が空なら「定型の質問で解析」(can_send_llm が真のときだけ押せる)、文字があり can_follow_up が真なら
        「続けて質問」、そうでなければ「表示中の差分に質問」(can_ask_shown が真のときだけ押せる)。clear が変わったら画面は欄を空にする。
        """
        where = self._profile_where()
        profiles = llm_choices(**where)
        prompts = prompt_choices(**where)
        notes = [problem for problem in (profiles.problem, prompts.problem) if problem is not None]
        shown = self._shown_info()
        self._sync_others()
        others = self._others.view(
            self_opened=self._opened is not None or self._opened_saved is not None,
            enabled=not busy and not self._closing,
        )
        return {
            # ほかのタブも送る(REQ-449)。ほかに比べ終わったタブが無ければ、この欄は無い
            **({"others": others} if others is not None else {}),
            "profiles": list(profiles.names),
            "profile": profiles.active,
            "prompts": list(prompts.names),
            "prompt": prompts.active,
            "can_choose": not busy and not self._closing,
            "note": "\n".join(notes) if notes else None,
            "can_ask": self._can_ask(),
            "can_send_llm": self._can_send_llm(),
            # まとめて比べた結果のときだけ。送る組の数と、1つもチェックしていないときの押せない理由(REQ-265 §3・§4)
            "send_pairs": self._send_pairs_text(),
            "send_reason": COMPARE_AI_NO_PAIRS if self._send_none_checked() else None,
            # 送るボタン 1 つ(REQ-434 §3 / ADR-0285 決定2)。文字は 2 通りだけで、場面ごとに送る前の確認が出るか(confirms)で選ぶ。
            # 場面は画面が欄の文字と view の真偽(can_send_llm・can_follow_up・can_ask_shown)から決める(ADR-0074 決定3)。
            # send は欄が空で答えが無いときの解析、prompt は {{diff}} を含む文、shown は表示中の差分への質問、ask は続けての質問
            "button": {"confirm": COMPARE_AI_BUTTON_CONFIRM, "send": COMPARE_AI_BUTTON_SEND},
            "confirms": {"send": True, "prompt": True, "shown": True, "ask": self._ask_confirms()},
            "key_hints": {
                "confirm": compare_ai_key_hint(COMPARE_AI_BUTTON_CONFIRM),
                "send": compare_ai_key_hint(COMPARE_AI_BUTTON_SEND),
            },
            # 会話があって欄が空のときの押せない理由と、空のときの薄い文字(答えが無いときは使うプロンプトの名前を出す。REQ-434 §2.3)
            "blank_reason": COMPARE_AI_BLANK_REASON,
            "placeholder": (
                COMPARE_AI_PLACEHOLDER_FOLLOW_UP
                if self._first_answer() is not None
                else compare_ai_placeholder_empty(prompts.names[prompts.active] if prompts.names else "-")
            ),
            # 表示中の差分に質問を押せるか・押せない理由・今の対象の文(REQ-312 §4.1)。
            # shown は画面が最後に知らせた {tab, category}(画面は今のタブと比べ、違うときだけ shown_changed を呼ぶ)
            "can_ask_shown": shown.ok,
            "shown_reason": shown.reason,
            "can_follow_up": self._can_ask() and self._follow_up_target_ok(),
            "target": shown.text,
            # 「質問の対象」と太字の名前(REQ-434 §2)。右クリックで選んだ行があれば、行の印(題・− と + の行)と × の名前
            "target_label": COMPARE_AI_TARGET_LABEL,
            "target_name": shown.text.removeprefix(COMPARE_AI_TARGET_PREFIX) if shown.text is not None else None,
            "target_row": self._target_row_view(shown),
            # 印: いつもと違う送り方のときだけ(全文も送る・マスキングなし)。帯は 1 本にまとめる(REQ-434 §4)
            "marks": {"full_text": self._full_text and self._full_text_state()[0], "unmasked": not self._send_masked},
            "band": self._send_band(),
            "shown": {"tab": self._shown[0], "category": self._shown[1]},
            # 単純比較の 1 行だけを聞く合図(REQ-366 §6)。seq は行を覚えるたびに進む番号、text は入力欄に入れる決まった質問。
            # 画面は seq が変わったときだけ欄に入れ、欄に移る(最初に見た seq では入れない)。送るのは利用者が送ったときだけ
            "prefill": {"seq": self._row_prefill, "text": COMPARE_AI_ROW_QUESTION},
            # 開いた保存の結果では、送って届いた AI の答えがあるときだけ欄を使える(「質問する」だけ。REQ-242 §4)
            "input_enabled": not busy
            and not self._closing
            and (self._opened is None or self._first_answer() is not None),
            "clear": self._instruction_clear,
            # 添付の一覧と「添付…」(REQ-412 / ADR-0276 決定1・3)。各件に、今の AI プロファイルの送り先に送れるかの状態の文を入れる
            "attachments": self._attachments_view(busy),
        }

    def _ask_confirms(self) -> bool:
        """ロックの中で呼ぶ。続けての質問を押したとき、送る前の確認が出るか(送るボタンの文字を決める。REQ-434 §3)。

        _ask_follow_up と同じ判定を、送らずに求める: まだ確かめていない全文を足すとき(「差分＋全文を送る」がオンで押せて、最初の送信で全文を送っておらず、
        この組の全文をまだ確認で見せていない)、または確認でまだ見せていないファイルのままの添付を渡すとき。
        送り先が変わったときの「はい・いいえ」と保存の語の確かめは、送る前の確認に数えない。添付を渡せる送り先かは、キーを読まずに使用中のプロファイルの形から決める。
        """
        if self._first_answer() is None:
            return False
        self._sync_others()
        if self._others.pending(first=False):
            return True  # ほかのタブを足して送るときは、いつも確認を出す(REQ-449 §5)
        if (
            self._full_text
            and self._full_text_state()[0]
            and not self._first_full_text.get(self._pair)
            and self._pair not in self._full_text_confirmed
        ):
            return True
        if len(self._attachments) == 0:
            return False
        target = active_api_format(**self._profile_where())
        selected = follow_up_attachments(
            self._attachments.items(),
            target,
            accepts_files=target is not None,
            first_texts=self._attachments.first_texts,
            confirmed=self._attachments.shown,
            pick_from=self._follow_up_pick(None, None),  # 質問の文は持たない。差分の材料だけで選んだ結果で見る(REQ-438)
        )
        return selected.needs_confirm

    def _send_band(self) -> str | None:
        """ロックの中で呼ぶ。送信設定を閉じていても出す帯 1 本の文(REQ-434 §4)。マスキングありで添付なしは None。"""
        attached = len(self._attachments) > 0
        if not self._send_masked:
            return COMPARE_AI_BAND_UNMASKED_ATTACH if attached else COMPARE_AI_BAND_UNMASKED
        return COMPARE_AI_BAND_ATTACH if attached else None

    def _target_row_view(self, shown: _ShownInfo) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。右クリックで選んだ 1 行の印(題と、− と + の行。REQ-434 §6.8)。無ければ None。

        行は表を描くのと同じ単純比較の行の値(画面に出ている形。送る前の形でなく)から取る。
        """
        row, view = self._shown_row, self._outcome
        if row is None or view is None or self._opened_saved is not None:
            return None
        for item in view.raw_rows:
            if (item.before_no, item.after_no) == row:
                lines = []
                if item.before_no is not None:
                    lines.append({"op": "-", "no": item.before_no, "text": item.before_text})
                if item.after_no is not None:
                    lines.append({"op": "+", "no": item.after_no, "text": item.after_text})
                return {"title": compare_ai_row_title(row), "lines": lines, "clear": COMPARE_AI_ROW_CLEAR}
        return None

    def _attachments_view(self, busy: bool) -> dict[str, Any]:
        """ロックの中で呼ぶ。AI の面の添付の一覧(AttachmentList.view)。

        送り先の形は、添付があるときだけ、描くたびに llm-profiles.json の使用中のプロファイルから取る(設定の窓で保存した後・
        プロファイルを切り替えた後の次の描画で出し直される。ファイルが無ければ chat-completions。load_settings と同じ決め方)。
        API キーを読むと OS の保管庫を呼ぶので、窓のロックを持ったまま待つことがある。形だけで足りるので、キーは読まない。
        読めなければ文字だけ送れる扱い。
        会話があるのは、最初の答えが届いているとき(文字の添付が「この会話の間は送る文に入っています」か「次の新しい質問から」かを出す)。
        """
        target: str | None = None
        if len(self._attachments) > 0:
            target = active_api_format(**self._profile_where())  # キーは読まない。読めなければ None(文字だけ送れる扱い)
        return self._attachments.view(
            target, self._first_answer() is not None, can_change=not busy and not self._closing
        )

    def _send_none_checked(self) -> bool:
        """ロックの中で呼ぶ。まとめて比べた結果で、送れる組があるのに 1 つもチェックしていないか。"""
        return self._multi is not None and bool(self._send_candidates) and not self._send_pairs

    def _send_pairs_text(self) -> str | None:
        """ロックの中で呼ぶ。「送る組: 3 / 12」。まとめて比べた結果のときだけ(1つのコマンド・開いた保存の結果は None)。"""
        if self._multi is None:
            return None
        return compare_send_pairs(len(self._send_pairs), len(self._send_candidates))

    def _profile_where(self) -> dict[str, Any]:
        where = self._where
        return {"env": where["env"], "platform": where["platform"], "home": where["home"]}

    def _follow_up_view(self) -> dict[str, Any] | None:
        """追加の質問の枠の状態。やり取り(質問と回答を交互に)・押せるか・質問中か・上限の案内・描き直す番号・
        最初の依頼の文(first_request。文か None。ADR-0179 決定1。画面は最初の答えの上の右の吹き出しに textContent で出す)。
        """
        if self._first_answer() is None:
            return None
        turns: list[dict[str, Any]] = []
        for index, (question, answer) in enumerate(self._turns):
            added = self._added.get(index)
            if added is not None:
                # 会話に足した差分の吹き出し(REQ-434 §6.6)。題と送った形の差分。質問の吹き出しの前に並ぶ。round は往復の番号(最初の依頼と答えが 0)
                bubble = {"kind": "added", "label": COMPARE_AI_ADDED_LABEL, "title": added.title, "text": added.body, "round": index + 1}
                if added.compares:
                    # 別の比較は、足したタブの名前と件数だけを出す(長い全文は入れない。REQ-449 §6)
                    bubble["compares"] = [llm_preview_other_row(c.name, c.diffs, c.full) for c in added.compares]
                turns.append(bubble)
            # 回答だけ読み取ったブロック(blocks)とコピーの文(copy。<red> を外す)を添える。質問の文は今のまま文字で出す(REQ-204 §3)
            turns += [
                {"label": FOLLOW_UP_QUESTION_LABEL, "text": question, "round": index + 1},
                {
                    "label": FOLLOW_UP_ANSWER_LABEL,
                    "text": answer,
                    "blocks": answer_blocks(answer),
                    "copy": answer_copy_text(answer),
                    "round": index + 1,
                },
            ]
        first_added = self._first_added
        return {
            **(
                {}
                if first_added is None
                else {
                    "first_added": {
                        "label": COMPARE_AI_ADDED_LABEL,
                        "title": first_added.title,
                        "compares": [llm_preview_other_row(c.name, c.diffs, c.full) for c in first_added.compares],
                    }
                }
            ),
            "turns": turns,
            "can_ask": self._can_ask(),
            "asking": self._asking is not None,
            "note": follow_up_limit(MAX_TURNS) if len(self._turns) >= MAX_TURNS else None,
            "revision": self._follow_up_revision,
            "first_request": self._first_request,
            # 前のやり取りのたたみ(REQ-434 §5。見せ方だけ。送るやり取りと保存は変えない)
            "fold": self._fold_view(),
        }

    def _fold_view(self) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。会話が 3 往復を超えたら、新しい 2 往復を残して古い分をたたむ(往復は最初の依頼と答えで 1、続けての質問と答えで 1 ずつ)。

        返すのは {hidden: たたむ往復の数(往復 0 から数える), label: 「前のやり取り N 件 · 〈最初の質問の頭 30 字〉」}。たたまないときは None。
        頭の文字は最初の依頼の文(無ければ最初の続けての質問)の先頭 30 字。
        """
        rounds = 1 + len(self._turns)
        if rounds <= FOLD_AFTER_ROUNDS:
            return None
        hidden = rounds - FOLD_KEEP_ROUNDS
        head_source = self._first_request if self._first_request else (self._turns[0][0] if self._turns else "")
        return {"hidden": hidden, "label": compare_ai_fold(hidden, " ".join(head_source.split())[:FOLD_HEAD_CHARS])}

    def _auto_send_band(self) -> str | None:
        """自動送信の帯の文。描くたびに設定を読む(設定の窓で変えた後に合わせる)。オフなら None。"""
        where = self._where
        try:
            name = auto_send_target(env=where["env"], platform=where["platform"], home=where["home"])
        except SettingsError:
            return auto_send_band(None)  # プロファイルを読めない(load_settings も止まるので送らない)
        return None if name is None else auto_send_band(name)

    def _result_changed(self) -> None:
        """ロックの中で呼ぶ。結果の表も変わったとき(画面が表を描き直す)の番号を進める。"""
        self._result_revision += 1
        self._rows_revision += 1

    def _show(self, inp: ScreenInput, view: OutcomeView, llm: LlmAnalysis | None = None) -> None:
        """結果を表示する状態にする(wx の _show と同じ判断)。行は result() で渡す。

        llm は view の元の AI 解析(429 の待つ秒を AI の面の行に出すときだけ使う。ADR-0168 決定4)。
        """
        self._outcome = view
        # 新しい結果では、隠していた同じ変更を戻し(REQ-389 §5)、列の絞り込みも外す(REQ-391 §2)
        self._reset_table_filters()
        self._open_tab_revision += 1
        self._result_changed()
        # 窓の下の文は、差分ありの内訳を添えた pywebview の文(REQ-113 §3。wx は status_text のまま)
        self._result_status = view.status_text_web
        self._stale = False
        self._status = [self._noted(view.status_text_web), view.counts_text]
        if view.sides is not None:
            for side in SIDES:
                side_view = view.sides[side]
                self._side_views[side] = side_view
                self._form[f"{side}_segment"] = segment_index(side_view, None if side_view.waiting else inp.segment(side))
                self._summaries[side] = input_summary(inp.side(side), side_view.segment_count)
            self._fill += 1
        banner = list(view.banner)
        selection = view.selection
        self._segment_title = COMPARE_SEGMENTS + (COMPARE_SEGMENTS_WAITING if selection and selection.waiting else "")
        focus = None
        if selection is not None:
            # 選択待ちはダイアログにしない。帯とステータスで促し、選ぶ欄へ移す(ADR-0022 決定5)
            banner.append(selection.prompt)
            if selection.detail:
                banner.append(selection.detail)
            if selection.waiting:
                focus = f"{selection.waiting[0]}_segment"
            elif selection.focus_format_fields:
                focus = "platform"
        self._banner = banner
        self._focus = focus
        if focus is not None:
            self._focus_revision += 1
        self._set_llm(view, self._llm_notes, llm)

    def _show_answer(self, view: OutcomeView, llm: LlmAnalysis | None) -> None:
        """ロックの中で呼ぶ。1つのコマンドの結果に AI の答えだけを出し直す(REQ-264 §2。比較はやり直していない)。

        _show と違い、区間の欄・帯・フォーカスには触らず、表の番号(_rows_revision)も進めない(結果の番号だけ進め、画面は AI の答えだけ描き直す)。
        """
        self._outcome = view
        self._result_revision += 1
        self._result_status = view.status_text_web
        self._stale = False
        self._status = [self._noted(view.status_text_web), view.counts_text]
        self._set_llm(view, self._llm_notes, llm)

    def _noted(self, main: str) -> str:
        """ロックの中で呼ぶ。結果の文 main の後ろに、読み直しの文(あれば)を続けた、窓の下の左の文(ADR-0261 決定2)。"""
        return compare_status_with_reread(main, self._reread_note) if self._reread_note else main

    def _same_rows(self, mv: MultiView) -> bool:
        """ロックの中で呼ぶ。今出している一覧の行が、mv と同じ数か(AI の後に答えだけ出し直せるか)。"""
        return self._mview is not None and len(self._mview.entries) == len(mv.entries)

    def _show_whole_answer(self, mv: MultiView) -> None:
        """ロックの中で呼ぶ。まとめての結果に全体の AI の答えだけを出し直す(REQ-264 §2。比較はやり直していない)。

        _show_multi と違い、選んでいる組・組ごとの表示・一覧と「全部」のタブの番号・タブ・区間の欄には触らない
        (組の結果は変わらないので、一覧の行と表はそのまま)。入れ替えるのは一覧の持ち物(全体の答えを持つ)と、状態の文・AI の欄だけ。
        """
        self._mview = mv
        self._result_revision += 1  # 表の番号(_rows_revision)は進めない
        self._result_status = mv.overall
        self._stale = False
        self._status[0] = self._noted(mv.overall)  # 件数の文(右)は残す
        self._set_whole_llm(mv, self._llm_notes if self._opened is None else [])

    def _set_llm(self, view: OutcomeView, notes: list[str], llm: LlmAnalysis | None = None) -> None:
        """ロックの中で呼ぶ。AI の面の文とコピーの文。頭の行を除いた行(llm_screen_lines。ADR-0148 決定8)の前に注記を足す。

        llm があり、解析が 429 で API が待つ秒を返していれば、その秒を出した行にする(ADR-0168 決定4。秒は保存しない)。
        """
        lines = view.llm_screen_lines
        if lines is not None and (limited := self._answer_progress.rate_limit_lines(llm)) is not None:
            lines = limited
        self._llm_text = "\n".join([*notes, *lines]) if lines is not None else None
        self._llm_copy = view.llm_copy

    def _show_opened(self, view: OutcomeView, band: str) -> None:
        """ロックの中で呼ぶ。開いた保存の結果を表示する状態にする(REQ-120)。行は result() で渡す。

        区間の選択肢・区間の選択・入力・要約には触らない(開く前の入力のまま)。フォーカスも移さない。
        """
        self._opened = band
        self._reread_note = None
        self._failed = False
        self._outcome = view
        # 保存した結果を開くと、隠していた同じ変更を戻し(REQ-389 §5)、列の絞り込みも外す(REQ-391 §2)
        self._reset_table_filters()
        self._open_tab_revision += 1
        self._result_changed()
        self._result_status = view.status_text_web
        self._status = [view.status_text_web, view.counts_text]
        banner = list(view.banner)
        if view.selection is not None:
            banner.append(view.selection.prompt)
            if view.selection.detail:
                banner.append(view.selection.detail)
        self._banner = banner
        self._set_llm(view, [])

    def _show_multi(self, inp: ScreenInput | None, mv: MultiView, *, keep: bool = False, reveal: bool = True) -> None:
        """ロックの中で呼ぶ。まとめての比較の一覧を表示する状態にする(REQ-122 §2)。行の結果は result() で渡す。

        inp が None なのは開いた .jsonl(区間の選択肢・入力・要約には触らない。REQ-120)。比べた結果では、区間の選択欄に
        区間の一覧を入れ、選択は「自動」のままにする(「選んでください」は出さない)。keep が真で行の数が同じなら、選んでいる行を残す
        (AI に送った後など、同じ入力で比べ直したとき)。ほかは最初の差分ありの組を選ぶ。
        keep が偽(比べ終わった・開いた)なら「全部」のタブを開く(ADR-0152 決定7)。keep が真(AI の後)はタブを変えない(決定8)。
        """
        keep_pair = keep and self._mview is not None and len(self._mview.entries) == len(mv.entries)
        self._mview = mv
        self._pair = self._pair if keep_pair else mv.first
        self._pair_views = {}
        self._multi_revision += 1
        self._all_revision += 1
        if not keep:
            self._collapsed = set()  # たたんだ機器は、同じ結果の間だけ覚える(新しく比べ終えた・保存を開いた)。ADR-0295 決定4
            # 比べ終わったとき、状態の変化が 1 行以上あれば「状態の変化」のタブ、無ければ今と同じ「全部」のタブ(REQ-407 §3)。
            # 開いた保存の結果は要約が無いので今と同じ
            self._tab = TAB_STATE if self._state_summary.has_rows() else TAB_ALL
            self._tab_revision += 1
        self._result_status = mv.overall
        self._stale = False
        self._segment_title = COMPARE_SEGMENTS
        self._focus = None
        if inp is not None and self._multi is not None:
            views = segment_views(self._multi[2], self._multi[1])
            for side in SIDES:
                self._side_views[side] = views[side]
                self._form[f"{side}_segment"] = 0
                self._summaries[side] = input_summary(inp.side(side), views[side].segment_count)
            self._fill += 1
        if reveal and not keep_pair:
            # 選ぶ行を Python が決め直したとき(最初の行など)は、その行の機器の見出しを開く。呼んだ側が行を選び直すとき(reveal が偽)は、
            # 呼んだ側が最後に選んだ行の見出しだけを開く(最初の差分の行の機器が、たたんだまま勝手に開かないように)
            self._reveal_pair()
        self._show_pair()

    def _show_pair(self) -> None:
        """ロックの中で呼ぶ。選んでいる行の結果を表示する状態にする。窓の下の左は全体の文、右は選んだ組の REQ-113 の内訳。

        相手なしの行は表を空にし、区間の説明を出す。比較中・質問中は左の文(「AI に送っています」など)を変えない。
        AI の欄は全体の答え(MultiView.llm。ADR-0152 決定3)で、行によらず同じ。組ごとの理由の文は出さない。
        全体の答えが無い一覧(開いた一括比較の .jsonl・古い保存)だけ、今までどおり選んだ組の AI の欄を出す。
        """
        mv = self._mview
        assert mv is not None
        entry = mv.entries[self._pair]
        self._result_changed()
        main = self._status[0] if self._busy() else self._noted(mv.overall)
        notes = self._llm_notes if self._opened is None else []
        previous = self._outcome
        if entry.outcome is None:
            self._outcome = None
            self._reset_table_filters()
            self._unpaired_note = entry.note
            self._status = [main, entry.row.status]
            self._banner = []
            self._set_whole_llm(mv, notes)
            return
        view = self._pair_views.get(self._pair)
        if view is None:
            view = self._pair_views[self._pair] = view_outcome(entry.outcome)
        self._outcome = view
        if view is not previous:
            # 表示する組の結果が前と別のとき(同じ組を押し直しただけでは消さない。REQ-389 §5)。列の絞り込みも同じ(REQ-391 §2)
            self._reset_table_filters()
        self._unpaired_note = None
        self._status = [main, view.status_text_web]
        banner = list(view.banner)
        if view.selection is not None:
            banner.append(view.selection.prompt)
            if view.selection.detail:
                banner.append(view.selection.detail)
        self._banner = banner
        if mv.llm is None and self._multi is None:
            self._set_llm(view, notes)  # 全体の答えの無い開いた .jsonl は組ごと(今までどおり)
        else:
            self._set_whole_llm(mv, notes)

    def _set_whole_llm(self, mv: MultiView, notes: list[str]) -> None:
        """ロックの中で呼ぶ。AI の面に全体の答えを出す(頭の行を除いた行の前に注記を足す。_set_llm と同じ形)。"""
        # 組を選んで聞いた答えがあれば、その組の llm(REQ-312 §4.3)。無ければ全体の答え
        llm = self._held_llm(self._multi[2]) if self._multi is not None else mv.llm
        lines, copy = whole_answer_lines(llm)
        if lines is not None and (limited := self._answer_progress.rate_limit_lines(llm)) is not None:
            lines = limited  # 全体の送信が 429 で、API が待つ秒を返したとき(ADR-0168 決定4)
        self._llm_text = "\n".join([*notes, *lines]) if lines is not None else None
        self._llm_copy = copy

    def _drop_multi(self) -> None:
        """ロックの中で呼ぶ。まとめての比較の結果・一覧・「全部」のタブの行を消す。"""
        if self._mview is not None or self._multi is not None:
            self._multi_revision += 1
        self._multi = None
        self._mview = None
        self._collapsed = set()
        self._tree_cache = None
        self._send_candidates = ()
        self._send_pairs = frozenset()
        self._pair = 0
        self._pair_views = {}
        self._unpaired_note = None
        self._all_rows = None
        self._all_marks = None
        self._state_summary.reset()  # 「状態の変化」のタブの読みと要約も消える(REQ-407)

    def _leave_opened(self) -> bool:
        """ロックの中で呼ぶ。開いた保存の結果を表示していれば消して True(「結果なし」に戻す。入力は残す)。"""
        if self._opened is None:
            return False
        self._opened = None
        self._clear_result()
        return True

    # --- 開く・欄 ---

    def _state(self) -> dict[str, Any]:
        with self._lock:
            # 起動時の絵の番は、最初に読み込まれた窓が使う(キャラクターがオフでも使う。ADR-0174 決定2)
            first = self._session._take_splash()
            result = self._ok()
            if first and result["view"]["character"]:
                result["view"]["splash"] = True
        # 起動したときの新しい版の確かめ(REQ-252 §5)。1 つの起動で 1 回だけ(2 回目からは session が止める)。ロックの外で呼ぶ
        self._session.start_update_check(
            partial(auto_update_check_enabled, env=self._where["env"], platform=self._where["platform"], home=self._where["home"])
        )
        # --update-started で起動したときの started-ok(REQ-253 §7)。窓が出た後の印として、1 つの起動で 1 回だけ書く。ロックの外で呼ぶ
        mark_update_started = getattr(self._session, "mark_update_started", None)
        if mark_update_started is not None:
            mark_update_started()
        return result

    def _settings_key(self) -> tuple[Any, ...]:
        """自動の比較を始める比較の設定(比較方式・種類・実際の機種・show のコマンド・両側の区間の番号)。

        区間は選択欄の位置ではなく番号で比べる(結果で区間の欄を埋め直しても、古い位置の form_changed で始めない)。
        """
        form = self._form
        # 種類は欄の選択のまま比べる(自動と config を切り替えたら、比べる要求が同じでも比べ直す)
        _kind, platform = web_kind_platform(form["kind"], form["platform"], form["config_platform"])
        return (
            form["mode"],
            form["kind"],
            platform,
            form["command"],
            *(segment_number(self._side_views[side], form[f"{side}_segment"]) for side in SIDES),
            # 単純比較の設定(誤りのある間は None。自動の比較は始めない)。前後の行数は表示だけの値なので入れない
            # (前後の行数の誤りだけなら、読めた設定のまま。REQ-228 §2)
            self._raw.compare_options,
            # 比べない列(この窓だけの設定。REQ-367)。変えたら、欄を変えたときと同じく比べ直す
            self._skip_columns,
        )

    def _reset_raw_options(self) -> dict[str, Any]:
        """「いつも効く設定に戻す」(REQ-361。今までの「既定に戻す」)と、帯のボタン「いつも効く設定を読み込む」。同じ処理。"""
        with self._lock:
            loaded, band = raw_form_defaults(
                env=self._where["env"], platform=self._where["platform"], home=self._where["home"]
            )
            self._replace_raw_with(loaded, band, clear_skip=True)  # 利用者が押したときだけ、比べない列も空にする(REQ-367)
            self._raw_follow = None  # 帯(いつも効く設定を読み込みました・保存されました)は消す
            self._raw_pending = False
            return self._ok()

    def _replace_raw_with(self, loaded: RawSettings, band: str | None, *, clear_skip: bool = False) -> None:
        """ロックの中で呼ぶ。単純比較の設定の欄を、既定のファイルの中身 loaded で入れ替える(REQ-361 §3。_reset_raw_options と同じ処理)。

        「最後に既定を読んだときの値」も loaded にする。band は既定のファイルを読めないときの帯の文(読めたら None)。
        比べ直すかは呼ぶ側が決める(ここでは始めない)。比較の設定が変わったら、待っている一括比較の答えは捨てる
        (知らせは出さない。ADR-0170 決定4)。
        """
        previous = self._settings_key()
        if clear_skip:
            # 「いつも効く設定に戻す」(帯のボタンも同じ)だけ、この窓だけの比べない列も空にする。設定の窓で保存した後の読み直しでは空にしない
            self._skip_columns = ()
        self._raw_band = band
        context = loaded.context_lines
        if context != self._raw_context:
            self._raw_context = context
            self._result_changed()
        self._raw = raw_form_from_settings(loaded)
        self._raw_values = raw_form_values(loaded.options, context, loaded.disabled)
        self._raw_baseline = raw_baseline(loaded)
        self._raw_context_baseline = context
        self._raw_fill += 1
        self._drop_handed_if_changed(previous)
        self._refresh_save()

    def _raw_follow_view(self) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。いつも効く設定の帯(1 本だけ)。前の設定のままのタブの帯の文は、今の結果と AI の会話の有無で決める。"""
        if self._raw_pending:
            text = raw_follow_pending(self._has_result(), self._has_conversation())
            return {"text": text, "load": False, "recompare": True}
        return dict(self._raw_follow) if self._raw_follow is not None else None

    def _adopt_raw_defaults(self) -> bool:
        """ロックの中で呼ぶ。前の設定のままのタブなら、いつも効く設定を読み込んで帯を消すか替える(比べ直すかは呼ぶ側)。欄を入れ替えたら True。

        この窓だけの設定を直接書いていれば入れ替えず、「この窓だけの設定で比べています」の帯にする(_follow_raw_defaults と同じ)。
        """
        if not self._raw_pending:
            return False
        self._raw_pending = False
        loaded, band = raw_form_defaults(
            env=self._where["env"], platform=self._where["platform"], home=self._where["home"]
        )
        if band is not None:
            self._raw_band = band
            return False
        if raw_typed_differs(self._raw, self._raw_baseline):
            self._raw_follow = {"text": RAW_FOLLOW_KEPT, "load": True}
            return False
        self._replace_raw_with(loaded, None)
        self._raw_follow = {"text": RAW_FOLLOW_LOADED, "load": False}
        return True

    def _adopt_for_compare(self) -> None:
        """ロックの中で、比較の門を取った後に _start が呼ぶ。前の設定のままのタブなら、戻せるように覚えてから、いつも効く設定を読み込む。

        順番待ちの間とファイルの読み直しの間はまだ読み込まない(そこで終わったら、帯も結果も会話も前のまま残る)。
        """
        values = {name: getattr(self, name) for name in _RAW_UNDO_NAMES}
        self._raw_adopted = self._adopt_raw_defaults()
        if self._raw_undo is None:  # 比べ直しの途中のもう 1 回(区間を「自動」に戻した回)では、戻す先は最初の設定のまま
            self._raw_undo = values

    def _raw_unfinished(self) -> None:
        """ロックの中で呼ぶ。比較が中止・失敗で終わった。新しい設定で比べていた回なら、設定を前に戻して帯とボタンを出し直す。

        結果は前の設定のままなので。比べている間に利用者が欄を変えていれば、欄はそのままにして帯だけを出す。
        結果も会話も無ければ帯は要らないので、いつも効く設定を読み込む。
        """
        undo, self._raw_undo = self._raw_undo, None
        if undo is not None:
            if not raw_typed_differs(self._raw, self._raw_baseline):
                redraw = undo["_raw_context"] != self._raw_context
                for name, value in undo.items():
                    setattr(self, name, value)
                self._raw_fill += 1
                if redraw:
                    self._result_changed()
            self._raw_pending = True
            self._raw_follow = None
            self._refresh_save()
        if self._raw_pending and not self._has_result() and not self._has_conversation():
            self._adopt_raw_defaults()

    def _keeps_old_settings(self, front: bool) -> bool:
        """ロックの中で呼ぶ。設定の窓で違う設定が保存されたとき、入れ替えずに帯とボタン「比べ直す」を出すか(ADR-0294 の 2026-12-25 の追記)。

        前に出ていないタブで、結果か AI の会話があるか、比べている途中(前の設定の結果がこれから出る)のとき。自動の比較のオン・オフと
        一括比較の間かは問わない。保存した結果を開いた表示は今の設定の結果ではなく、比べ直せないので、入れない。
        前に出ているタブは、もう帯が出ていて動いている間(返事待ちなど)だけ(届く答えを捨てない)。
        """
        if front:
            return self._raw_pending and self._busy()
        if self._opened is not None:
            return False
        return self._has_result() or self._has_conversation() or self._worker is not None

    def _follow_raw_defaults(self, *, front: bool = True) -> None:
        """設定の窓の「単純比較」タブで既定を保存できた後に、_on_settings_change がロックの外で呼ぶ(REQ-361 §3。画面からは呼べない)。

        窓への「状態が変わった」は _on_settings_change が 1 回だけ送るので、ここでは送らない。
        - 既定のファイルが読めない: 入れ替えない。今の「読めない」の帯だけ
        - 直接書いた値なし(欄の値が「最後に既定を読んだときの値」と同じ): 既定を読み直して入れ替え、帯「いつも効く設定を読み込みました」。
          比べ直すかは欄の値を変えたときと同じ決まり(自動の比較がオンで、比較の設定が変わったときだけ。オフなら「入力か設定を変えました」の状態の文)
        - 直接書いた値あり: 入れ替えない。帯「いつも効く設定が保存されました。…」と、ボタン「いつも効く設定を読み込む」
        - 比較の設定が変わり、_keeps_old_settings が真(前に出ていない、結果か会話のあるタブ): 何も入れ替えず、帯とボタン「比べ直す」だけを
          出す(結果と AI の会話は前の設定のまま残り、返事待ちの答えも捨てない。ADR-0294 の 2026-12-25 の追記)
        """
        started = False
        plan: _Reread | None = None
        with self._lock:
            if self._closing:
                return
            loaded, band = raw_form_defaults(
                env=self._where["env"], platform=self._where["platform"], home=self._where["home"]
            )
            if band is not None:
                self._raw_band = band
                return
            keeps = self._keeps_old_settings(front)
            self._raw_pending = False  # もう一度保存されたら、帯は下で決め直す
            if raw_typed_differs(self._raw, self._raw_baseline):
                self._raw_follow = {"text": RAW_FOLLOW_KEPT, "load": True}
                return
            changes = raw_form_from_settings(loaded).compare_options != self._raw.compare_options
            if changes and keeps:
                self._raw_pending = True
                self._raw_follow = None
                return
            previous = self._settings_key()
            self._replace_raw_with(loaded, None)
            if self._settings_key() != previous:
                _notice, started, plan = self._auto_begin()
            # 帯は、比べ始めたとき(_start が前の帯を消す)より後に入れる
            self._raw_follow = {"text": RAW_FOLLOW_LOADED, "load": False}
        if plan is not None:
            # ファイルから選んだ側を読み直してから比べ始める(ロックの外で読む。ADR-0261)。読めなければ後から出す知らせに入れる
            notice, started = self._begin_after_read(plan)
            with self._lock:
                if notice is not None:
                    self._late_notice = {"id": self._next_serial(), **notice}
                if started:
                    self._raw_follow = {"text": RAW_FOLLOW_LOADED, "load": False}  # _start が消した帯を入れ直す
        if started:
            self._session.gate_changed(self)

    def add_raw_to_defaults(self, form: Any, confirmed: Any = False) -> dict[str, Any]:
        """「いつも効く設定に足す」(REQ-361 §5b)。窓の欄の有効なルールのうち、既定のファイルに無いものを、既定のファイルの最後に足す。

        1 回目は、足すものがあれば確認(raw_add_confirm。題・足す式の一覧・ボタン「足す」「やめる」)を返す(まだ何も書かない)。
        足すものが無ければ知らせて終わる。画面が「足す」を押したときだけ confirmed=True で呼び直し、書く。
        """
        return self._call(self._add_raw_to_defaults, form, confirmed)

    def _add_raw_to_defaults(self, form: Any, confirmed: Any) -> dict[str, Any]:
        if not isinstance(confirmed, bool):
            raise _BadRequest
        with self._lock:
            self._take(form)
            options = self._raw.options
            if options is None:
                # 欄に誤りがあるときは書かない(誤りの文は「比較実行」と同じ)
                return self._ok(notice=self._notice("\n".join(self._raw.problems), RAW_OPTIONS_INVALID_TITLE))
            where = self._where
            try:
                # 読み直す(設定の窓で書いた後・足す前に変わっていてもよいように)
                path, saved = raw_defaults_file(platform=where["platform"], env=where["env"], home=where["home"])
            except SettingsError as exc:
                return self._ok(notice=self._notice(str(exc), RAW_DEFAULTS_TITLE))
            additions = raw_additions(options, saved)
            # 前の設定のままのタブで何も直接書いていなければ、違いは保存した側の変更で、この窓だけのルールは無い
            only_old = self._raw_pending and not raw_typed_differs(self._raw, self._raw_baseline)
            if additions.count() == 0 or only_old:
                return self._ok(notice=self._notice(RAW_ADD_NONE, RAW_ADD_TITLE))
            if not confirmed:
                confirm = {
                    "title": RAW_ADD_CONFIRM_TITLE,
                    "body": raw_add_confirm_body(additions),
                    "yes": RAW_ADD_CONFIRM_YES,
                    "no": RAW_ADD_CONFIRM_NO,
                }
                # AI の窓が開いていると confirm は外されるため、別のキー(split_confirm と同じ)
                return self._ok(raw_add_confirm=confirm)
            appended = append_raw_rules(saved, additions)
            if appended.settings is None:
                return self._ok(
                    notice=self._notice(raw_add_over_limit(appended.ignore, appended.replace, MAX_PATTERNS), RAW_ADD_TITLE)
                )
            try:
                # 設定の窓の保存と同じ書き方(無効のルール・前後の行数はファイルのまま)
                write_raw_defaults_file(path, appended.settings)
            except SettingsError as exc:
                return self._ok(notice=self._notice(str(exc), RAW_DEFAULTS_TITLE))
            # 足した後の既定を「最後に既定を読んだときの値」にする(窓の値と同じなら「直接書いた値なし」になる)
            self._raw_baseline = raw_baseline(appended.settings)
            self._raw_follow = {"text": raw_added_band(additions.count()), "load": False}
            self._raw_pending = False
        # 設定の窓・一括比較の窓へ新しい既定を届け、この窓には描き直しを送る(1 回の知らせ。ADR-0250)。ロックの外で呼ぶ
        self._session.publish({RAW_DEFAULTS}, origin=self)
        with self._lock:
            return self._ok()

    def _form_changed(self, form: Any) -> dict[str, Any]:
        started = False
        plan: _Reread | None = None
        with self._lock:
            previous = self._settings_key()  # 前回の値(run・browse・paste・swap の _take でも変わる)
            blocked = self._raw.options is None  # 単純比較の設定の誤りで止まっていたか
            self._take(form)  # 比較の設定を変えたら一括比較の答えは捨てる(_take の中。知らせは出さない。ADR-0170 決定4)
            self._refresh_save()
            notice = None
            # 前後の行数の誤りだけを直したときは設定の値が同じ。その間に比べる設定を変えていて、最後に比べた入力と違うときだけ始める
            unblocked = blocked and self._raw.options is not None and not self._input_unchanged()
            if self._settings_key() != previous or unblocked:
                # 比較中は _can_run が偽なので始めない(終わった後にやり直さない)。選択待ちで区間を選んだときも、ここで1回だけ
                notice, started, plan = self._auto_begin()
            result = self._reply(notice) if plan is None else {}
        if plan is not None:
            notice, started = self._begin_after_read(plan)  # ファイルから選んだ側を、ロックの外で読み直してから比べ始める(ADR-0261)
            with self._lock:
                result = self._reply(notice)
        if started:
            self._session.gate_changed(self)
        return result

    def _swap(self, form: Any) -> dict[str, Any]:
        started = False
        plan: _Reread | None = None
        with self._lock:
            self._take(form)
            self._handed = None  # 入れ替えを押したら一括比較の答えは捨てる(知らせは出さない。ADR-0170 決定4)
            if self._busy() or self._closing or self._opened is not None:
                return self._ok()  # 開いた保存の結果の表示中も入れ替えない(REQ-120)
            self._back = None  # 入れ替えると入力が変わる。結果を返す元の組も捨てる(REQ-362)
            # 入力の中身と名前・区間の選択肢・要約・区間の選択を入れ替える(片方だけでも入れ替える)
            # 貼り付けの入力の名前は、入った側の名前に直す(REQ-199 §6)。ファイルの名前はそのまま動く
            self._sources = {
                side: _renamed_paste(self._sources[other], side) for side, other in (("before", "after"), ("after", "before"))
            }
            self._side_views = {"before": self._side_views["after"], "after": self._side_views["before"]}
            self._summaries = {"before": self._summaries["after"], "after": self._summaries["before"]}
            self._form["before_segment"], self._form["after_segment"] = self._form["after_segment"], self._form["before_segment"]
            self._fill += 1
            self._clear_follow_up()
            self._full_text = False  # 入力が変わったので「差分＋全文を送る」は外す(ADR-0158 決定1)
            self._send_masked = True  # 秘密語は伏せるに戻す(ADR-0270 決定2)
            self._reread_note = None
            self._reread_failed = {}  # 入れ替えたら、読めなかった知らせの覚えは消す(ADR-0261 決定3)
            notice, started, plan = self._auto_begin()
            if plan is None:
                if not started:
                    # 向きの違う結果を残さない(オフのときと、オンでも始められなかったとき)
                    self._clear_result()
                result = self._reply(notice)
        if plan is not None:
            # ファイルから選んだ側を、ロックの外で読み直してから比べ始める(ADR-0261)。始められなければ、同じ決まりで結果を消す
            notice, started = self._begin_after_read(plan)
            with self._lock:
                if not started and not self._busy():
                    self._clear_result()
                result = self._reply(notice)
        if started:
            self._session.gate_changed(self)
        return result

    def _clear_result(self) -> None:
        """ロックの中で呼ぶ。表示中の結果を消して「結果なし」に戻す(表・タブの題・AI の文・保存の可否)。区間の選択肢は残す。"""
        self._outcome = None
        self._reset_table_filters()
        self._last = None
        self._drop_multi()
        self._llm_text = None
        self._llm_copy = None
        self._llm_notes = []
        self._pending.clear_analysis()
        self._others.clear()  # ほかのタブのチェックは外れた形に戻す(REQ-449 §6)
        self._reset_shown()  # 結果を消すと、画面が次に知らせるまで構造化比較のタブ・絞り込み無しとみなす(REQ-312 §2)
        self._answer_target = None
        self._answer_row = None
        self._answer_shape = None
        self._llm_holder = None
        self._sent_profiles = {}
        self._sent_name_only = False
        self._destination_confirm = None
        self._clear_follow_up()
        # 開いた保存の中身と、伏せる語の確認も消す(開いた結果を閉じた・新しい入力・別の結果を開くもここを通る。REQ-242 §4)
        self._opened_saved = None
        self._words_confirm = None
        self._saved_words_confirmed = False
        self._handed = None  # 一括比較の答えも捨てる(「結果を開く…」もここを通る。ADR-0170 決定4)
        self._back = None  # 結果を返す元の組も捨てる(REQ-362)
        # 「差分＋全文を送る」は外す(開いた結果を閉じたときも。ADR-0158 決定1)
        self._full_text = False
        self._first_full_text = {}
        self._send_masked = True  # 秘密語は伏せるに戻す(ADR-0270 決定2)
        self._first_masked = True
        self._can_save = False
        self._result_status = ""
        self._reread_note = None
        self._stale = False
        self._status = ["", ""]
        self._banner = []
        self._segment_title = COMPARE_SEGMENTS
        self._focus = None
        self._result_changed()
        self._adopt_raw_defaults()  # 前の設定の結果はもう無い。帯「比べ直す」が出ていれば、いつも効く設定を読み込む

    # --- 入力 ---

    def _browse(self, form: Any, side: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            side = self._side(side)
            if self._busy() or self._closing:
                return self._ok()
        path = self._choose_file(DIALOG_OPEN, "", INPUT_FILE_TYPES)  # 開いている間はロックを持たない
        with self._lock:
            if path is None or self._closing:
                return self._ok()  # 取り消した・ダイアログの間に窓を閉じた(読まない)
        try:
            source = read_file(path)
        except InputReadError as exc:
            with self._lock:
                return self._ok(notice=self._notice(str(exc), COMPARE_READ_FAILED_TITLE))
        started = False
        plan: _Reread | None = None
        with self._lock:
            notice = None
            if not self._busy() and not self._closing:  # 読む間に窓を閉じたら入れない
                left = self._leave_opened()  # 開いた結果の表示を消したその入力では、自動の比較を始めない(REQ-120)
                self._set_source(side, source)
                if not left:
                    # form は受け取った今の値。選んだ今の側は読んだばかりなので、読み直さない(もう片方にパスがあれば読み直す。ADR-0261)
                    notice, started, plan = self._auto_begin(skip=(side,))
            if plan is None:
                result = self._reply(notice)
        if plan is not None:
            notice, started = self._begin_after_read(plan)
            with self._lock:
                result = self._reply(notice)
        if started:
            self._session.gate_changed(self)
        return result

    def _paste(self, form: Any, side: Any, text: Any) -> dict[str, Any]:
        started = False
        plan: _Reread | None = None
        with self._lock:
            self._take(form)
            side = self._side(side)
            if not isinstance(text, str):
                raise _BadRequest
            notice = None
            if not self._busy() and not self._closing:
                left = self._leave_opened()  # 開いた結果の表示を消したその入力では、自動の比較を始めない(REQ-120)
                self._set_source(side, pasted(text, side))
                if not left:
                    notice, started, plan = self._auto_begin(skip=(side,))  # form は受け取った今の値。貼り付けた側は読み直さない
            if plan is None:
                result = self._reply(notice)
        if plan is not None:
            notice, started = self._begin_after_read(plan)  # もう片方にパスがあれば、ロックの外で読み直してから比べ始める(ADR-0261)
            with self._lock:
                result = self._reply(notice)
        if started:
            self._session.gate_changed(self)
        return result

    # --- ファイルのドロップ(REQ-110 / ADR-0076 決定1。pywebview が事象のスレッドから呼ぶ。画面からは呼べない) ---

    def _on_drop(self, event: Any) -> None:
        """窓へのドロップ(app.watch_drop が印の要素(#drop-anchor)の drop に登録する。REQ-205)。想定外の例外は文面を出さない知らせにする。"""
        try:
            self._drop(event)
        except Exception:  # noqa: BLE001 - 事象のスレッドの例外は画面に届かないので、文面を出さない知らせにする
            with self._lock:
                self._late_notice = {"id": self._next_serial(), **self._notice(gui_web_call_failed(), COMPARE_DROP_TITLE)}
            self._changed()

    def _drop_notice(self, body: str, title: str) -> None:
        """入力を変えずに知らせを出す(ロックの外で呼ぶ。画面は番号で1回だけ出す)。"""
        with self._lock:
            self._late_notice = {"id": self._next_serial(), **self._notice(body, title)}
        self._changed()

    def _drop(self, event: Any) -> None:
        """ドロップ(REQ-110・REQ-412 / ADR-0276 決定2)。落としたファイルを種類で分ける。

        - 画像・PDF・Word・Excel(attachment_candidate。拡張子か先頭のバイトが添付の形)は添付へ
        - ほかの文字のファイルは、落とした順の 1 つ目と 2 つ目が変更前・変更後(2 つなら order_pair、1 つなら空いている側)、3 つ目からは添付へ
        - 読めない・添付にできないファイルは入れずに、名前と理由を知らせる。読めたファイルは入れる
        - 添付だけを落としたときは、変更前・変更後を変えず、開いた結果の表示も消さず、自動の比較も始めない
        読むのはロックの外。入れる前に、もう一度ロックの中で比較中・閉じている途中かを見る。
        """
        with self._lock:
            if self._busy() or self._closing:
                return  # 比較中・閉じている途中は受け付けない
            current = self._attachments.items()
        paths = dropped_paths(event)
        if not paths:
            self._drop_notice(COMPARE_DROP_NO_PATH, COMPARE_DROP_TITLE)
            return
        if any(path.is_dir() for path in paths):
            self._drop_notice(COMPARE_DROP_FOLDER, COMPARE_DROP_TITLE)
            return
        lines: list[str] = []  # 入れなかったファイルの知らせの行(名前: 理由)
        as_file: list[Path] = []  # 添付の形のファイル(落とした順)
        as_text: list[Path] = []  # 文字の候補(落とした順)
        for path in paths:
            head = _read_head(path)
            if head is None:
                lines.append(attach_refused_line(path.name or "?", UNREADABLE))  # 消えていた・開けなかった
            elif attachment_candidate(path.name, head):
                as_file.append(path)
            else:
                as_text.append(path)
        # 文字の候補は落とした順に読み、読めた物から 2 つまでを入力にする(読めない物が枠を取らない。ADR-0276 決定2)。
        # 2 つそろったら残りは読まずに添付へ回す。読めない物は、名前と理由に文字コードの案内(「参照…」と同じ文)を添えて知らせる
        read: list[tuple[Path, SideSource]] = []
        extra: list[Path] = []
        for path in as_text:
            if len(read) == len(SIDES):
                extra.append(path)
                continue
            try:
                read.append((path, read_file(path)))  # 読む間はロックを持たない
            except InputReadError as exc:
                lines.append(f"{attach_refused_line(path.name, UNSUPPORTED_KIND)}\n{exc}")
        if len(read) == len(SIDES):
            first, second = order_pair(read[0][0], read[1][0])  # 2つなら更新日時・語・数字・名前の順で決める(ADR-0078 決定1)
            by_path = dict(read)
            sources: list[SideSource] = [by_path[first], by_path[second]]
        else:
            sources = [source for _path, source in read]
        wanted = {*as_file, *extra}
        candidates, refused = _read_attachments([path for path in paths if path in wanted], current)  # 落とした順
        lines += [attach_refused_line(item.name, item.reason) for item in refused]
        started = False
        plan: _Reread | None = None
        with self._lock:
            if self._busy() or self._closing:
                return
            notice: dict[str, Any] | None = None
            if sources:
                left = self._leave_opened()  # 開いた結果の表示を消したその入力では、自動の比較を始めない(REQ-120)
                if len(sources) == len(SIDES):
                    dropped: tuple[Side, ...] = SIDES
                    for side, source in zip(SIDES, sources, strict=True):
                        self._set_source(side, source)
                else:
                    only: Side = "before" if self._sources["before"] is None else "after"
                    dropped = (only,)
                    self._set_source(only, sources[0])
                # 2つを同時に入れても、判断は入れ終わった後の1回だけ。form は Python が持っている最後の値。落とした側は読んだばかりなので読み直さない
                notice, started, plan = (None, False, None) if left else self._auto_begin(skip=dropped)
            _added, over = self._attachments.add(candidates)  # 数・合計の上限は今の並びでもう一度見る
            lines += [attach_refused_line(item.name, item.reason) for item in over]
            self._set_drop_notice(lines, notice)
        if plan is not None:
            # 落とさなかった側にパスがあれば、ロックの外で読み直してから比べ始める(ADR-0261)。読めなければ後から出す知らせに入れる
            notice, started = self._begin_after_read(plan)
            if notice is not None:
                with self._lock:
                    self._set_drop_notice(lines, notice)
        if started:
            self._session.gate_changed(self)
        self._changed()

    def _set_drop_notice(self, lines: list[str], notice: dict[str, Any] | None) -> None:
        """ロックの中で呼ぶ。ドロップの後の知らせを 1 つにする。入れなかったファイルがあれば題はドロップの題、その後ろに自動の比較の知らせの文を続ける。"""
        if lines:
            body = "\n".join(lines) if notice is None else "\n".join([*lines, "", notice["body"]])
            self._late_notice = {"id": self._next_serial(), **self._notice(body, COMPARE_DROP_TITLE)}
        elif notice is not None:
            self._late_notice = {"id": self._next_serial(), **notice}

    # --- 添付(REQ-412 / ADR-0276 決定1) ---

    def _attach_files(self, form: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if self._busy() or self._closing:
                return self._ok()
        paths = self._choose_files(ATTACH_FILE_TYPES)  # 開いている間はロックを持たない
        with self._lock:
            if not paths or self._busy() or self._closing:
                return self._ok()  # 取り消した・ダイアログの間に比較や閉じるが始まった(読まない)
            current = self._attachments.items()
        candidates, refused = _read_attachments(paths, current)  # 読む間はロックを持たない
        with self._lock:
            if self._busy() or self._closing:
                return self._ok()  # 読む間に比較や閉じるが始まった(入れない)
            _added, over = self._attachments.add(candidates)
            lines = [attach_refused_line(item.name, item.reason) for item in [*refused, *over]]
            notice = self._notice("\n".join(lines), ATTACH_NOT_ADDED_TITLE) if lines else None
            return self._reply(notice)

    def _remove_attachment(self, form: Any, attachment_id: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if isinstance(attachment_id, bool) or not isinstance(attachment_id, int):
                raise _BadRequest
            if self._busy() or self._closing:
                return self._ok()
            self._attachments.remove(attachment_id)
            return self._ok()

    def _set_attachment_pages(self, form: Any, attachment_id: Any, text: Any) -> dict[str, Any]:
        """「送るページ」の欄の値を入れる(REQ-438 §5)。欄の値は件を外すまで覚える(窓を閉じたら覚えない)。読めない書き方は状態にすぐ出す。"""
        with self._lock:
            self._take(form)
            if isinstance(attachment_id, bool) or not isinstance(attachment_id, int) or not isinstance(text, str):
                raise _BadRequest
            if self._busy() or self._closing:
                return self._ok()  # 比較中・質問中は変えない(画面は Python の値で描き直す)
            self._attachments.set_pages(attachment_id, text)
            return self._ok()

    # --- 実行(wx の _on_run と同じ順) ---

    def _run(self, form: Any) -> dict[str, Any]:
        plan: _Reread | None = None
        with self._lock:
            self._take(form)
            notice, started, plan = self._begin()
            if plan is None:
                result = self._reply(notice)
        if plan is not None:
            notice, started = self._begin_after_read(plan)  # ファイルから選んだ側を、ロックの外で読み直してから比べ始める(ADR-0261)
            with self._lock:
                result = self._reply(notice)
        if started:
            self._session.gate_changed(self)
        return result

    def _auto_begin(self, *, skip: tuple[Side, ...] = ()) -> tuple[dict[str, Any] | None, bool, _Reread | None]:
        """ロックの中で呼ぶ。入力を変えた後の自動の比較(ADR-0076 決定2)。返すのは (知らせ, 始めたか, 読み直しの予定)。

        「比較実行」を押せて、[gui] auto_compare がオンのときだけ、「比較実行」と同じ処理(_begin)で始める。
        設定は決めるたびに読む(設定の窓で変えると次の判断から効く。読めなければ始めない)。
        skip はその操作で読んだばかりの側(読み直さない)。
        """
        if not self._can_run():
            return None, False, None
        if self._raw.options is None:
            return None, False, None  # 単純比較の設定に誤りがある間は始めない(誤りは欄の帯に出ている)
        where = self._where
        if not auto_compare_enabled(env=where["env"], platform=where["platform"], home=where["home"]):
            return None, False, None
        return self._begin(auto=True, skip=skip)

    def _begin(
        self, *, auto: bool = False, skip: tuple[Side, ...] = ()
    ) -> tuple[dict[str, Any] | None, bool, _Reread | None]:
        """ロックの中で呼ぶ。「比較実行」の処理の前半。返すのは (知らせ, 始めたか, 読み直しの予定)。

        AI は呼ばない(「AI に送る」のボタンと自動送信だけが呼ぶ。ADR-0080 決定1)。門が取れなければ始めない。
        ファイルから選んだ側(パスのある側。skip の側を除く)があれば、比べ始めずに読み直しの予定を返す(ADR-0261 決定1)。
        読むのはロックを持たずにしたいので、呼んだ側がロックを出た後に _begin_after_read へ渡す(そこで入力が替わっていないかを確かめて比べ始める)。
        貼り付けた側だけ(読む側が無い)なら、その場で比べ始める。
        """
        if not self._can_run():
            return None, False, None
        if self._raw.options is None:
            # 単純比較の設定に誤りがあれば比べない(誤りの文を知らせる。REQ-227 §11.3)
            return self._notice("\n".join(self._raw.problems), RAW_OPTIONS_INVALID_TITLE), False, None
        reading = tuple(side for side in SIDES if side not in skip and (src := self._sources[side]) is not None and src.path is not None)
        if reading:
            sources = {side: source for side in SIDES if (source := self._sources[side]) is not None}
            return None, False, _Reread(sources, reading, auto)
        return None, self._begin_now(), None

    def _begin_now(self, *, reread: tuple[Side, ...] = (), retried: tuple[Side, ...] = ()) -> bool:
        """ロックの中で呼ぶ。今の入力で比べ始める(_can_run と単純比較の設定は呼ぶ側が確かめた後)。始めたら True。

        reread は読み直して替えた側、retried は区間の番号が無くなって「自動」に戻した側(空でなければ比べ直す回。_retry_auto_segment)。
        """
        inp = self._current_input()
        assert inp is not None
        self._llm_notes = []
        # 新しく比較を始めたら「差分＋全文を送る」は外す(前の config のつもりで別の config を送らない。ADR-0158 決定1)
        self._full_text = False

        def again() -> bool:
            # 順番が来たら、その時点の入力で比べる(ファイルの読み直しは押したときに済んでいる。ADR-0294 決定13)
            return self._can_run() and self._raw.options is not None and self._begin_now(reread=reread, retried=retried)

        return self._start(
            inp, build_request(inp), None, None, RUN_COMPARE, reread=reread, retried=retried, again=again
        )

    @staticmethod
    def _segment_gone(
        inp: ScreenInput,
        outcome: CompareOutcome | MultiCompareOutcome,
        reread: tuple[Side, ...],
        retried: tuple[Side, ...],
    ) -> Side | None:
        """読み直して替えた側で、選んでいた区間の番号が読み直した文に無くて、区間を選ぶ工程の誤りになったら、その側。違えば None。

        「自動」に戻して比べ直した側(retried)は見ない(誤りは 1 回に 1 側しか返らないので、両側とも番号が無くなったときは側ごとに 1 回ずつ戻す)。ほかの誤り・読み直していない側・区間を「自動」にしていた側は見ない(ADR-0261 決定2)。
        """
        if not reread or not isinstance(outcome, CompareOutcome) or outcome.status != "error":
            return None
        error = outcome.error
        if error is None or error.code != "selection_error":
            return None
        side = error.detail.get("side")
        if side not in reread or side in retried or inp.segment(side) is None:
            return None
        return side

    def _retry_auto_segment(self, side: Side, reread: tuple[Side, ...], retried: tuple[Side, ...]) -> bool:
        """ロックの中で呼ぶ。その側の区間を「自動」に戻し、今の欄の入力で比べ直す(側ごとに 1 回まで)。始めたら True。

        始められないとき(窓を閉じている途中・一括比較が走っている・単純比較の設定に誤り)は、区間を戻しただけで False
        (呼んだ側が誤りの結果をそのまま出す。区間を戻したので、入力が比べたときと違う形になる)。
        比べ直す前にファイルは読み直さない。自動で AI に送らない(_on_done が retried で見る)。
        """
        self._form[f"{side}_segment"] = 0
        self._fill += 1
        if self._closing or not self._can_run() or self._raw.options is None:
            return False
        return self._begin_now(reread=reread, retried=(*retried, side))

    def _begin_after_read(self, plan: _Reread) -> tuple[dict[str, Any] | None, bool]:
        """ロックの外で呼ぶ。読み直しの予定の側を read_file で読み(変更前、変更後の順。読む間はロックを持たない)、比べ始める。
        返すのは (知らせ, 始めたか)。ADR-0261。

        - 読んでいる間に入力が替わった(どちらかの側の入力が、予定に入れたものと同じものでなくなった)ときは、読んだ物を捨てて比べ始めない。
          替わった後の入力は、替えた操作が自分で自動の比較を判断する(古い読みで上書きしない)
        - 読めない側があれば(InputReadError)、何も替えず比べない。知らせは read_file の誤りの文の後ろに「ファイルを選び直してください」を添える。
          自動の比較では、同じ側・同じパス・同じ誤りの知らせを続けて出さない(「比較実行」はいつも出す)
        - 読めて中身(文と読み込みの知らせ)が前と同じ側は何も変えない。違う側は _replace_reread で替え、区間の選択は残す
        - 窓を閉じている途中・ほかの比較が始まっている・一括比較が走っている・単純比較の設定に誤りができた・保存した結果を開いたときは比べ始めない
        """
        read: dict[Side, SideSource] = {}
        failure: tuple[Side, Path, str] | None = None
        for side in plan.sides:
            path = plan.sources[side].path
            assert path is not None
            try:
                read[side] = read_file(path)
            except InputReadError as exc:
                failure = (side, path, str(exc))
                break
        with self._lock:
            if any(self._sources[side] is not plan.sources[side] for side in SIDES):
                return None, False  # 読んでいる間に入力が替わった
            for side in read:
                self._reread_failed.pop(side, None)  # 読めた側は、読めなかった知らせの覚えを消す
            if failure is not None:
                if self._closing or self._opened is not None:
                    return None, False
                side, path, text = failure
                if plan.auto and self._reread_failed.get(side) == (path, text):
                    return None, False  # 自動の比較で、同じ読めない状態を続けて知らせない
                self._reread_failed[side] = (path, text)
                return self._notice(compare_reread_failed(text), COMPARE_READ_FAILED_TITLE), False
            if not self._can_run() or self._raw.options is None:
                return None, False
            changed = tuple(
                side
                for side in plan.sides
                if read[side].text != plan.sources[side].text or read[side].notes != plan.sources[side].notes
            )
            for side in changed:
                self._replace_reread(side, read[side])
            return None, self._begin_now(reread=changed)

    def _llm_plan(self) -> tuple[LlmPlan, LlmSettings] | str:
        """ロックの中で呼ぶ。LLM の設定を読んで送り方と設定を返す(作業フォルダの無視の注記は _llm_notes に置く)。

        設定が読めなければ理由の文を返す(CLI と同じく、そのときは送らない)。設定はまとめての比較の全体の上限と確認の要約に使う。
        """
        loaded = self._load_plan()
        if isinstance(loaded, str):
            return loaded
        plan, notes, settings = loaded
        self._llm_notes = notes
        return plan, settings

    def _load_plan(self) -> tuple[LlmPlan, list[str], LlmSettings] | str:
        """LLM の設定を読んで、送り方と作業フォルダの無視の注記と設定を返す(状態は変えない)。読めなければ理由の文。"""
        try:
            settings = load_settings(**self._where)
        except SettingsError as exc:
            return str(exc)
        notes: list[str] = []
        workdir = (self._where["cwd"] or Path.cwd()) / WORKDIR_CONFIG
        if settings.ignored_workdir_api_key:
            notes.append(workdir_api_key_ignored(workdir.absolute()))
        if settings.ignored_workdir_limits:
            notes.append(workdir_limits_ignored(workdir.absolute(), settings.ignored_workdir_limits))
        if settings.ignored_user_prompt_template and settings.user_config is not None:
            notes.append(user_prompt_template_ignored(settings.user_config))
        # 1組の上限は設定の値(利用者ごとの設定ファイルか既定。ADR-0071 決定5)
        return plan_llm(settings, client_factory=self._client_factory), notes, settings

    def _send_llm(self, form: Any, instruction: Any) -> dict[str, Any]:
        started = False
        self._collect_others()
        with self._lock:
            self._take(form)
            if not isinstance(instruction, str) or instruction.strip():
                # 定型の質問だけ(REQ-312 / ADR-0218 決定3)。解析の前に打った文は送らない(欄に文字があるときは画面が
                # ask_shown か ask_follow_up を呼ぶ)。文は属性・知らせ・返す値に入れない
                raise _BadRequest
            if not self._can_send_llm():
                return self._ok()
            planned = self._llm_plan()
            if isinstance(planned, str):
                return self._ok(notice=self._notice(planned, COMPARE_LLM_SETTINGS_TITLE))
            plan, settings = planned
            others, reply = self._first_send_others(plan, settings)
            if reply is not None:
                return reply
            started = self._start_analysis_preview(plan, settings, others=others)
            result = self._ok()
        if started:
            self._session.gate_changed(self)
        return result

    def _prompt_text(self, form: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not self._can_send_llm():
                return self._ok(prompt_text=None)
            planned = self._llm_plan()
            if isinstance(planned, str):
                return self._ok(prompt_text=None, notice=self._notice(planned, COMPARE_LLM_SETTINGS_TITLE))
            plan, _settings = planned
            # 送る計画(差分＋全文・伏せずに送る選択・送る組)は「定型の質問で解析」と同じ入口で作り、本文の決め方も解析と同じ関数にする
            plan, _inp, _request, outcome = self._analysis_plan(plan)
            return self._ok(prompt_text=analysis_template(outcome, plan.first))

    def _send_prompt(self, form: Any, text: Any) -> dict[str, Any]:
        started = False
        self._collect_others()
        with self._lock:
            self._take(form)
            if not isinstance(text, str):
                raise _BadRequest
            if not self._can_send_llm():
                return self._ok()
            # 文は属性・知らせ・返す値・ログに入れない(断ったときも通ったときも、この関数のローカル変数と送る計画だけ)
            text = normalize_newlines(text)
            problem = check_prompt_template(text)
            if problem is not None:
                return self._follow_up_notice(compare_box_prompt_invalid(problem))
            planned = self._llm_plan()
            if isinstance(planned, str):
                return self._ok(notice=self._notice(planned, COMPARE_LLM_SETTINGS_TITLE))
            plan, settings = planned
            # 空と長さだけの確かめ(ADR-0287)。長さは ADR-0259 の送る文全体の上限(ひな形の 20,000 字は上で見た)
            limit = plan.first.max_prompt_chars
            refused = check_typed_text(text, max_chars=limit)
            if refused is not None:
                return self._follow_up_notice(prompt_refused_text(refused, limit))
            others, reply = self._first_send_others(plan, settings)
            if reply is not None:
                return reply
            started = self._start_analysis_preview(
                with_template(plan, text), settings, first_request=COMPARE_FIRST_REQUEST_BOX, others=others
            )
            result = self._ok()
        if started:
            self._session.gate_changed(self)
        return result

    def _analysis_plan(self, plan: LlmPlan, *, full_text: bool = True) -> tuple[LlmPlan, Any, Any, Any]:
        """ロックの中で呼ぶ。定型の質問の 1 回目に使う計画と、解析にかける結果の組(inp, request, outcome)を作る(状態は変えない)。

        _start_analysis_preview と prompt_text(欄に入れる本文を決める。REQ-410)の共通の入口。差分＋全文・伏せずに送る選択の付け方と、
        まとめて比べたときの送る組(チェックした組)の決め方を 1 か所にする。
        """
        if full_text and self._full_text and self._last is not None and self._full_text_state()[0]:
            # 「差分＋全文を送る」(ADR-0158 決定6)。1回目と2回目の両方に付ける(同じ文になり、承認の照合が一致する)。
            # まとめて比べたときの最初の解析では付けない(押せない。決定9)
            plan = with_full_text(plan)
        if full_text and not self._send_masked:
            plan = with_unmasked(plan)  # 「秘密語を伏せて送る」を外した(ADR-0270 決定2。自動送信には付けない)
        last = self._last if self._last is not None else self._multi
        assert last is not None
        inp, request, outcome = last
        if self._last is None:
            # まとめて比べたときは、チェックした組だけを送る(REQ-265 §3)。送る組は結果に持たせて渡す(1つのコマンドでは使わない)。
            # 組を選んで聞いた答えがあれば、その組の llm を聞く前に戻した結果を土台にする(REQ-312 §4.3)
            outcome = dataclasses.replace(self._restored(outcome), llm_chosen=tuple(sorted(self._send_pairs)))
        return plan, inp, request, outcome

    def _start_analysis_preview(
        self,
        plan: LlmPlan,
        settings: LlmSettings,
        *,
        full_text: bool = True,
        first_request: str | None = None,
        others: OtherCompares | None = None,
    ) -> bool:
        """ロックの中で呼ぶ。定型の質問の 1 回目(送らない。送る前の確認を作る)を始める。始めたら True。

        「定型の質問で解析」と、作業フォルダの設定の接続先へ自動で送る前の確認(ADR-0035 の追記)で使う。
        full_text が偽なら「差分＋全文を送る」を付けない(自動送信と同じ文にする)。
        first_request は最初の依頼の文(ADR-0179 決定1。答えが届いたときに窓に持つ)。省くと「プロンプト『名前』で解析」
        (送ったときのプロンプトの名前の文)。欄で直したプロンプトを送るとき(send_prompt。REQ-410)は、その文を渡す。
        """
        if first_request is None:
            first_request = COMPARE_FIRST_REQUEST_PROMPT(_prompt_name(settings))
        plan, inp, request, outcome = self._analysis_plan(plan, full_text=full_text)
        # 今の添付を、送らない 1 回目と送る 2 回目の両方に入れる(確認の文と承認の照合が一致する。REQ-412 / ADR-0276 決定5)
        plan = with_attachments(plan, self._attachments.items())
        # 1回目は送らない(dry_run)。送る内容があれば送信前のプレビューで止まる(ADR-0018 決定6。まとめて比べたときも
        # 全部の組をまとめた文の1件の確認。ADR-0152 決定3)。接続が使えない(send が無い)ときは1回で終わり、理由が AI 解析の枠に出る
        # 比較はやり直さず、持っている結果から AI の解析の工程だけを行う(REQ-264 §2)
        # 1回目の要求に、送る文の部分の受け取り口を付ける(確認で指示を直せるようにする。REQ-266)。2回目には付けない
        sink = self._pending.new_sink()
        plan = LlmPlan(first=dataclasses.replace(plan.first, on_prompt_parts=sink, on_attachments=sink.on_attachments), send=plan.send)
        if others is not None:
            plan = with_others(plan, others, sink.on_others)  # ほかのタブの写しを 1 回目と 2 回目の両方に(REQ-449)
        started = self._start(
            inp,
            request,
            plan.first,
            plan,
            RUN_PREVIEW,
            settings=settings,
            runner=partial(analyze_screen, outcome=outcome, max_total_diffs=settings.max_total_diffs),
            destination=destination_of(settings),
            first_request=first_request,
        )
        if not started:
            self._pending.forget_sink()
        return started

    @staticmethod
    def _read_row(tab: str, category: str | None, row: Any) -> _Row | None:
        """shown_changed の row を読む。row が None なら None。形が違えば _BadRequest(値の中身は文に入れない)。"""
        if row is None:
            return None
        if tab != "raw" or category is not None or not isinstance(row, dict) or set(row) != {"before_no", "after_no"}:
            raise _BadRequest
        numbers = (row["before_no"], row["after_no"])
        for number in numbers:
            if number is not None and (isinstance(number, bool) or not isinstance(number, int) or number < 1):
                raise _BadRequest
        if numbers[0] is None and numbers[1] is None:
            raise _BadRequest
        return numbers

    def _shown_raw_result(self) -> Any:
        """ロックの中で呼ぶ。今表示している単純比較の結果(1 組の比較は最後の結果、まとめての比較は選んでいる組)。無ければ None。"""
        if self._last is not None:
            outcome = self._last[2]
        elif self._multi is not None and 0 <= self._pair < len(self._multi[2].pairs):
            outcome = self._multi[2].pairs[self._pair].outcome
        else:
            return None
        if outcome is None:
            return None
        return outcome.raw if outcome.raw is not None else (outcome.show.raw if outcome.show is not None else None)

    def _is_diff_row(self, row: _Row) -> bool:
        """ロックの中で呼ぶ。row が今の単純比較の結果の差分の行か(変更前は削除の行、変更後は追加の行)。"""
        raw = self._shown_raw_result()
        if raw is None:
            return False
        before_no, after_no = row
        found_before = before_no is None or any(d["op"] == "removed" and d["before_line_no"] == before_no for d in raw.diffs)
        found_after = after_no is None or any(d["op"] == "added" and d["after_line_no"] == after_no for d in raw.diffs)
        return found_before and found_after

    def _shown_changed(self, form: Any, tab: Any, category: Any, row: Any = None) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(tab, str) or not (category is None or isinstance(category, str)):
                raise _BadRequest
            shown_row = self._read_row(tab, category, row)
            # 値の確かめは使うときに今の結果で行う(_current_target)。ここでは持つだけ。row が無ければ 1 行だけの対象は消える
            self._shown = (tab, category)
            self._shown_row = None
            if shown_row is not None and self._opened_saved is None and self._is_diff_row(shown_row):
                self._shown_row = shown_row
                self._row_prefill += 1
            return self._ok()

    def _clear_shown_row(self, form: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            self._shown_row = None  # 1 行だけの対象を外す(表示中の差分全体の質問に戻る。タブ・カテゴリは今のまま)
            return self._ok()

    def _ask_shown(self, form: Any, question: Any, confirm: Any = None) -> dict[str, Any]:
        started = False
        self._collect_others()
        with self._lock:
            self._take(form)
            if not isinstance(question, str):
                raise _BadRequest
            if confirm is not None and (isinstance(confirm, bool) or not isinstance(confirm, int)):
                raise _BadRequest
            info = self._shown_info()
            if not info.ok:
                return self._ok()
            if self._can_ask() and not self._follow_up_target_ok():
                # 会話があるとき(続けて質問できる状態)は、新しい会話にせず、今の会話に差分を足して続ける(REQ-434 §6)
                return self._ask_added(question, info, confirm)
            planned = self._llm_plan()
            if isinstance(planned, str):
                return self._ok(notice=self._notice(planned, COMPARE_LLM_SETTINGS_TITLE))
            plan, settings = planned
            # 質問の文は空と長さだけを確かめる(ADR-0287)。断ったら送らず、追加の質問の断りと同じ形で知らせる
            # (文は属性・知らせ・返す値に入れない。REQ-312 §3.4)
            refused = check_typed_text(question)
            if refused is not None:
                return self._follow_up_notice(follow_up_refused(refused, MAX_QUESTION_CHARS))
            assert info.kind is not None and info.target is not None
            plan = with_question(
                plan,
                question,
                info.prefer,  # type: ignore[arg-type]
                info.category,
                info.kind,
                info.raw_lines,
                info.skip,
                info.skip_raw,
            )
            # 差分＋全文は付けない(表示中の差分だけを聞く。ADR-0218 決定2)。自動送信の設定は読まず、いつも確認を出す(決定5)
            if not self._send_masked:
                plan = with_unmasked(plan)  # 「秘密語を伏せて送る」を外した(ADR-0270 決定2)
            plan = with_attachments(plan, self._attachments.items())  # 今の添付も確認と送信の両方に入れる(REQ-412)
            others, reply = self._first_send_others(plan, settings)
            if reply is not None:
                return reply
            sink = self._pending.new_sink()
            plan = LlmPlan(first=dataclasses.replace(plan.first, on_prompt_parts=sink, on_attachments=sink.on_attachments), send=plan.send)
            if others is not None:
                plan = with_others(plan, others, sink.on_others)
            shape = (
                None
                if info.whole
                else QuestionShape(
                    prefer=info.prefer,  # type: ignore[arg-type]
                    category=info.category,
                    skip_structured=info.skip,
                    skip_raw=info.skip_raw,
                    raw_lines=info.raw_lines,
                )
            )
            ask = _AskMeta(info.target, row=info.raw_lines, shape=shape)
            if self._last is not None:
                inp, request, outcome = self._last
                runner: Callable[..., Any] = partial(analyze_screen, outcome=outcome, max_total_diffs=settings.max_total_diffs)
            else:
                assert self._multi is not None
                inp, request, multi = self._multi
                base = self._restored(multi)
                if info.whole:
                    chosen = dataclasses.replace(base, llm_chosen=tuple(sorted(self._send_pairs)))
                    runner = partial(analyze_screen, outcome=chosen, max_total_diffs=settings.max_total_diffs)
                else:
                    assert info.position is not None
                    previous = base.pairs[info.position].outcome.llm
                    ask = _AskMeta(info.target, (info.position, previous), info.raw_lines, shape)
                    runner = partial(analyze_pair_screen, outcome=base, position=info.position)
            started = self._start(
                inp,
                request,
                plan.first,
                plan,
                RUN_PREVIEW,
                settings=settings,
                runner=runner,
                destination=destination_of(settings),
                first_request=question,  # 最初の依頼の吹き出しは質問の文(ADR-0179)。直して送ったときは承認で添える
                ask=ask,
            )
            if not started:
                self._pending.forget_sink()
            result = self._ok()
        if started:
            self._session.gate_changed(self)
        return result

    def _start(
        self,
        inp: ScreenInput,
        request: CompareRequest,
        llm: LlmRequest | None,
        plan: LlmPlan | None,
        kind: str,
        *,
        settings: LlmSettings | None = None,
        runner: Callable[..., Any] | None = None,
        destination: tuple[str, str] | None = None,
        max_total_diffs: int | None = None,
        first_request: str | None = None,
        ask: _AskMeta | None = None,
        reread: tuple[Side, ...] = (),
        retried: tuple[Side, ...] = (),
        again: Callable[[], bool] | None = None,
        sends: bool = False,
        cli: bool | None = None,
    ) -> bool:
        """ロックの中で呼ぶ。門を取れたら比較を始めて True。kind は始めた理由(RUN_*)。

        門(ADR-0294 決定5・13): 比較の回(RUN_COMPARE・RUN_HANDOFF・RUN_PAIRING・RUN_AUTO_SEND)は比較の門を取る。ほかの窓が比較中なら
        ワーカーを作らずに順番待ちの列に入り、True を返す(番が来たら again で今の状態から始め直す。_compare_turn)。
        送る文を作る回(RUN_PREVIEW)は何も取らずに「動いている」に数えるだけ(待たない)。承認して送る回(RUN_APPROVED)は AI の枠の札を作り、
        送る直前に待つ。自動送信の回は、比べ終わって AI の工程に入るときに比較の門を返して AI の枠を待つ。一括比較が走っていれば False。
        again は順番待ちから始め直す関数(始めたら True。省くと、結果が待つ前と同じ物のときだけ同じ引数で始め直す)。
        sends は自動送信の回が本当に AI へ送るか。cli は送る接続が CLI の形式か(省くと使用中の接続から読む)。

        比べる関数は既定で model.compare_screen(区間が複数で自動ならまとめて比べ、ほかは self._runner)。
        settings は「AI に送る」の1回目で読んだ設定(まとめて比べたときの全体の上限と知らせの文に使う)。
        destination は送り先の AI の接続のプロファイル (id, 名前)(答えが届いたら覚える。ADR-0148 決定7)。
        max_total_diffs はまとめて比べたときの全体の上限(省けば settings の値、それも無ければ既定)。
        first_request は最初の依頼の文(ADR-0179 決定1)。送信前の確認の1回目なら確認と組で持ち、承認した2回目と自動送信で
        答えが届いたら窓に持つ。
        ask は表示中の差分への質問の持ち物(REQ-312。答えが届いたら対象と、組を選んで聞いた組を覚える)。
        reread は読み直したら中身が変わっていた側(ADR-0261。比べ終わったら状態の行に文を出し、区間の番号が無くなったかを見る)。
        retried は区間の番号が無くなって「自動」に戻した側(空でなければ比べ直した回。自動で AI に送らない。側ごとに 1 回まで)。
        """
        held_before = self._session.owner is self
        ticket: AiTicket | None = None
        if kind in _COMPARE_RUNS:
            turn = self._session.begin_compare(self, self._compare_turn)
            if turn == TURN_REFUSED:
                return False  # 一括比較が走っている
            if turn == TURN_QUEUED:
                if again is None:
                    again = self._replay(
                        inp,
                        request,
                        llm,
                        plan,
                        kind,
                        settings=settings,
                        runner=runner,
                        destination=destination,
                        max_total_diffs=max_total_diffs,
                        first_request=first_request,
                        ask=ask,
                        reread=reread,
                        retried=retried,
                        sends=sends,
                        cli=cli,
                    )
                self._enter_queue(kind, again)
                return True
        elif kind == RUN_PREVIEW:
            self._session.leave_compare_queue(self)  # 順番が来て始め直した自動送信が確認だけになった回は、比較の門を持たない
            if not self._session.preview_hold(self):
                return False  # 一括比較が走っている
        else:
            self._session.leave_compare_queue(self)
            ticket = self._session.enter_ai(self, self._send_is_cli(cli))
            if ticket is None:
                return False  # 一括比較が走っている
            self._ai_ticket = ticket
        try:
            if kind == RUN_COMPARE and self._raw_pending:
                # 前の設定のままのタブ(帯の「比べ直す」・「比較実行」・入力の変更)は、ここで、いつも効く設定を読み込んでから比べる
                self._adopt_for_compare()
                current = self._current_input()
                assert current is not None
                inp, request = current, build_request(current)
            return self._start_acquired(
                inp,
                request,
                llm,
                plan,
                kind,
                settings=settings,
                runner=runner,
                destination=destination,
                max_total_diffs=max_total_diffs,
                first_request=first_request,
                ask=ask,
                reread=reread,
                retried=retried,
                ticket=ticket,
                sends=sends,
                cli=cli,
            )
        except BaseException:
            # 門を取った後、ワーカーを始める前に想定外の例外が出た。門を持ったまま止まらないよう、返してから上へ渡す
            self._worker = None
            self._progress = None
            self._ai_ticket = None
            if not held_before or ticket is not None:
                self._session.release(self)
            self._raw_unfinished()
            raise

    def _send_is_cli(self, cli: bool | None = None) -> bool:
        """ロックの中で呼ぶ。これから送る接続が CLI の形式(Claude Code CLI・Codex CLI)か。cli があればそれ、無ければ使用中の接続から読む(読めなければ偽)。"""
        if cli is not None:
            return cli
        api_format = active_api_format(**self._profile_where())
        return api_format is not None and is_cli(api_format)

    def _replay(self, *args: Any, **kwargs: Any) -> Callable[[], bool]:
        """番が来たときに、待つ前と同じ引数でもう一度始める関数(手で組にする・組を戻す回。ADR-0294 決定13)。

        結果が待つ前と同じ物のときだけ始める(その間に結果が入れ替わっていたら始めない)。
        """
        key = self._result_key()
        pairing_carry = self._pairing_carry

        def again() -> bool:
            if self._result_key() is not key or self._pairing_carry is not pairing_carry:
                return False
            return self._start(*args, **kwargs, again=lambda: False)

        return again

    def _enter_queue(self, kind: str, again: Callable[[], bool]) -> None:
        """ロックの中で呼ぶ。ほかの窓が比較中なので順番待ちに入る(ワーカーは作らない。ADR-0294 決定13)。

        待っている最初の解析の確認は、比較を始めたときと同じに捨てる(待つ間に古い確認へ答えられないように)。
        前の結果は残したまま、状態の行を「順番を待っています」にする。
        """
        self._pending.clear_analysis()
        self._waiting = _Waiting(kind, again)
        self._status[0] = COMPARE_QUEUED

    def _compare_turn(self) -> None:
        """比較の順番が来た(WebSession.gate_changed がロックの外で呼ぶ)。窓のロックの中で待ちを外し、今の状態から始め直す。

        始めなかったとき(閉じた・入力がそろわない・結果が替わった など)は、状態の行を空に戻して門を返し、次の番へ渡す。
        中止・閉じるで待ちが外れていたら何もしない(門は外した側が返している)。
        """
        with self._lock:
            waiting = self._waiting
            if waiting is None:
                return
            self._waiting = None
            started = False
            if not self._closing:
                try:
                    started = waiting.again()
                except Exception:  # noqa: BLE001 - 始め直しの想定外の例外でも、門を持ったまま止まらない
                    started = False
            if not started:
                self._status[0] = ""
                self._pairing_carry = None
                self._worker = None
                self._progress = None
                self._session.release(self)  # 次の番へ渡す(呼んだ gate_changed が続けて回す)
        self._changed()

    def _start_acquired(
        self,
        inp: ScreenInput,
        request: CompareRequest,
        llm: LlmRequest | None,
        plan: LlmPlan | None,
        kind: str,
        *,
        settings: LlmSettings | None,
        runner: Callable[..., Any] | None,
        destination: tuple[str, str] | None,
        max_total_diffs: int | None,
        first_request: str | None,
        ask: _AskMeta | None,
        reread: tuple[Side, ...],
        retried: tuple[Side, ...],
        ticket: AiTicket | None,
        sends: bool,
        cli: bool | None,
    ) -> bool:
        """ロックの中で、門を取った後に _start が呼ぶ。中身は _start の説明のとおり。ticket は承認して送る回の AI の枠の札。"""
        if max_total_diffs is None:
            max_total_diffs = settings.max_total_diffs if settings is not None else DEFAULT_MAX_TOTAL_DIFFS
        self._pending.clear_analysis()  # 待っている最初の解析の確認と組の値を全部捨てる(受け取り口は残す。ADR-0280 決定3)
        if kind not in AI_ONLY_RUNS and kind != RUN_AUTO_SEND:
            self._voice_cancel_recording()  # 比べ直すと、録音中の音声入力は取り消す(AI への送信だけの始まりでは取り消さない)
            self._others.clear()  # 比べ直すと、ほかのタブのチェックは外れた形に戻す(REQ-449 §6)
        if kind == RUN_PREVIEW:
            # 送る前の確認を作る回は、まだ何も送らない。前の答えとやり取りは、結果を入れ替えるとき(_on_done)まで残す
            # (「送信しない」・中止・失敗では残る。ADR-0218 決定3 の追記 2026-12-09)。待っている全文の確認だけは捨てる
            self._pending.clear_follow_up()
        else:
            self._clear_follow_up()  # 比較し直すと、追加の質問のやり取りは消える(ADR-0081 決定5)
        self._failed = False
        if kind not in AI_ONLY_RUNS and kind != RUN_AUTO_SEND:
            # 比べ直すと、画面が次に知らせるまで構造化比較のタブ・絞り込み無しとみなす(REQ-312 §2)。自動送信は表を作り直さない
            # (答えだけ出し直す)ので、画面が知らせた表示中の差分を残す
            self._reset_shown()
            self._reread_note = None  # 読み直しの文は次の比較で消える(AI だけの回・自動送信は同じ結果を送るだけなので残す。ADR-0261 決定2)
        self._late_notice = None
        if kind not in AI_ONLY_RUNS:
            # 比べ直したら、設定を受けたときの帯(読み込みました・足しました)と「組の設定と違います」の帯は消す(REQ-361。
            # ボタン付きの「保存されました」の帯は、ボタン・「いつも効く設定に戻す」・足すまで残す)。続けて入れる帯は、始めた後に入れる
            self._handoff_raw_band = None
            if self._raw_follow is not None and not self._raw_follow["load"]:
                self._raw_follow = {"text": RAW_FOLLOW_LOADED, "load": False} if self._raw_adopted else None
            self._raw_adopted = False
        self._run_kind = kind
        self._mark_compared()
        # 全文も付けた要求か(承認して送った回の答えなら、追加の質問でその全文を確かめ直さない。ADR-0158 決定6)
        full_text = llm is not None and llm.include_after_text
        # 秘密語を伏せた要求か(追加の質問で全文を作り直すときに、同じ伏せ方にする。ADR-0270 決定2)
        masked = llm is None or llm.mask_secrets
        # 送る要求に入れた添付のうち、最初の文に入る文字の添付とファイルのまま渡す添付の SHA-256(答えが届いたら会話の値にする。REQ-412)
        sent = _sent_attachments(llm)
        # 送るときに analyze が知らせる分け方(選んだページだけの PDF を含む。REQ-438)。送った添付の SHA-256 は、これから作る(差分を持つのは analyze だけ)
        tap: _AttachmentsTap | None = None
        if llm is not None and llm.attachments and llm.on_attachments is None:
            tap = _AttachmentsTap()
            llm = dataclasses.replace(llm, on_attachments=tap)
        compare_runner = (
            runner
            if runner is not None
            else partial(compare_screen, runner=self._runner, max_total_diffs=max_total_diffs)
        )
        # 「状態の変化」のタブの要約は、比べる関数を包んで同じ裏の処理の中で読む(REQ-407 §2)。比較だけの回は全部読み、
        # 手で組にする回・組を戻す回は、もう読んだ組(外す前の読み)を読み直さない。AI だけの回・自動送信は包まず、要約を今のまま残す
        if kind in (RUN_COMPARE, RUN_HANDOFF):
            compare_runner = summarizing(compare_runner)
        elif kind == RUN_PAIRING:
            compare_runner = summarizing(compare_runner, self._state_summary.known())

        def done(result: Any) -> None:
            outcome, readings = unwrap(result)
            sent_plan = tap.plan if tap is not None else None
            # 複数の機器の知らせは、ロックの外(このワーカーのスレッド)で先に求めておく(state() のロックの中で求めないため)
            devices = self._devices_ahead(inp)
            self._on_done(
                inp,
                request,
                outcome,
                plan,
                kind,
                settings,
                destination,
                full_text,
                max_total_diffs,
                first_request,
                ask,
                reread=reread,
                retried=retried,
                readings=readings,
                masked=masked,
                sent=_sent_from_plan(sent_plan) if sent_plan is not None else sent,
                sent_plan=sent_plan,
                devices=devices,
            )

        started: list[CompareWorker] = []  # このワーカー(後始末で、今のワーカーかを見分ける)

        def guarded(callback: Callable[[Any], None]) -> Callable[[Any], None]:
            def call(value: Any) -> None:
                try:
                    callback(value)
                except Exception as exc:  # noqa: BLE001 - 想定外の例外でも、門を持ったまま止まらないよう後始末する
                    self._on_callback_error(started[0] if started else None, exc)

            return call

        # AI の工程に入る前に、AI の枠を待つ(承認して送る回と、本当に送る自動送信の回。ほかは待たない。ADR-0294 決定5)
        before_llm: Callable[[], bool] | None = None
        if ticket is not None or (kind == RUN_AUTO_SEND and sends):
            before_llm = self._before_llm(started, ticket, self._send_is_cli(cli))
        self._worker = CompareWorker(
            request,
            llm=llm,
            post=self._post,
            on_progress=self._on_progress,
            on_done=guarded(done),
            on_cancelled=guarded(self._on_cancelled),
            on_failed=guarded(self._on_failed),
            runner=compare_runner,
            before_llm=before_llm,
        )
        started.append(self._worker)
        if kind == RUN_AUTO_SEND:
            # 結果は出したまま。状態の文は「AI に送っています」に固定し、件数の文は残す(ADR-0080 決定2)
            self._status[0] = COMPARE_AUTO_SENDING
        elif kind in AI_ONLY_RUNS:
            # 「AI で解析」は比較をやり直さない(REQ-264 §2)。結果は出したまま、状態の文は確認の前が「AI に送る内容を作っています」、
            # 承認の後が「AI に送っています」。比較の工程の名前は出さない。件数の文は残す(自動送信と同じ)。
            # 承認した回で枠がまだ取れていなければ「AI の順番を待っています」
            self._status[0] = COMPARE_AI_PREPARING if kind == RUN_PREVIEW else COMPARE_AUTO_SENDING
            if ticket is not None and not ticket.granted:
                self._status[0] = COMPARE_AI_QUEUED
        else:
            self._status[1] = ""
            if self._status[0] == COMPARE_QUEUED:
                self._status[0] = ""  # 順番待ちから始まった。最初の工程が届くまで、待ちの文を残さない
        # 進み具合(REQ-398)。経過は _start ごとに 0 から数える。AI だけの回は % を出さず経過だけ足す
        if kind == RUN_AUTO_SEND or kind in AI_ONLY_RUNS:
            plain = self._status[0]
            self._progress = _Progress(
                _clock(), True, None, plain, compare_ai_progress(plain, COMPARE_ELAPSED_MARK)
            )
        else:
            self._progress = _Progress(_clock(), llm is not None, 0)
        self._worker.start()
        return True

    def _set_ai_status(self, text: str) -> None:
        """ロックの中で呼ぶ。AI の枠を待つ間・取れた後の、状態の行(と AI の面のクルクル・経過の表示)の文を替える。"""
        self._status[0] = text
        progress = self._progress
        if progress is not None:
            progress.plain = text
            progress.template = compare_ai_progress(text, COMPARE_ELAPSED_MARK)

    def _before_llm(
        self, started: list[CompareWorker], ticket: AiTicket | None, cli: bool
    ) -> Callable[[], bool]:
        """ワーカーのスレッドで、AI の工程に入る前に呼ぶ関数(CompareWorker の before_llm)。枠が取れたら True、中止・閉じるで取れなければ False。

        ticket が無い(自動送信の回)ときは、ここで比較の門を返して AI の枠の札を作る(1 回のロックで。間に一括比較が入れない)。
        取れていなければ「AI の順番を待っています」を出して、合図(札の Event)で待つ。取れたら「AI に送っています」に戻す。
        """

        def before() -> bool:
            slot = ticket
            swapped = False
            with self._lock:
                worker = started[0] if started else None
                if self._closing or (worker is not None and worker.cancel_requested):
                    return False
                if slot is None:
                    slot = self._session.swap_to_ai(self, cli)
                    self._ai_ticket = slot
                    swapped = True
                if not slot.granted:
                    self._set_ai_status(COMPARE_AI_QUEUED)
                waiting = self._status[0] == COMPARE_AI_QUEUED  # 承認して送る回は、始めたときから待ちの文を出していることがある
            if swapped:
                self._session.gate_changed(self)  # 比較の門を返した。次の窓の番を回す
            if waiting and not slot.granted:
                self._changed()
            granted = slot.wait()
            with self._lock:
                worker = started[0] if started else None
                if self._closing or (worker is not None and worker.cancel_requested):
                    granted = False
                if granted and waiting:
                    self._set_ai_status(COMPARE_AUTO_SENDING)
            if granted and waiting:
                self._changed()
            return granted

        return before

    def _start_streaming(
        self, stream: AnswerStream, *args: Any, sink: ApiErrorSink | None = None, **kwargs: Any
    ) -> bool:
        """ロックの中で呼ぶ。_start で始め、始めたら stream を今の流れにする(_start が前の途中の答えを消した後に入れる)。

        sink は要求の on_api_error に付けた受け取り口(ADR-0168 決定5)。始めたら今の受け取り口にする(_start が前の文を消した後)。
        順番待ちに入ったとき(ワーカーが無い)は、流れも受け取り口も作り直す番まで持たない。
        """
        started = self._start(*args, **kwargs)
        if started and self._worker is not None:
            stream.worker = self._worker
            self._answer_progress.begin(stream, sink)
        return started

    def _auto_send(self) -> bool:
        """ロックの中で呼ぶ。自動送信を始める(_auto_send_start)。始めたら、隠していた AI の欄を出す(届いた答えを見落とさないため。ADR-0216 決定5)。"""
        started = self._auto_send_start()
        if started:
            self._ai_hidden = False
        return started

    def _auto_send_start(self) -> bool:
        """ロックの中で呼ぶ。比較だけの結果を出した後の自動送信(ADR-0080 決定2)。始めたら True。

        [gui] auto_send_llm がオン(決めるたびに読む)で、「AI に送る」を押せるときだけ、確認なしに送る比較を裏で始める
        (approve を通さない)。接続が使えない(send が無い)ときは first で1回だけ比べ、理由が AI 解析の枠に出る(送らない)。
        設定が読めなければ送らず、理由を AI 解析の枠に出す。
        まとめて比べたときは、全部の組をまとめて1回で送る(auto_send_all。全体の上限を超えれば送らない。ADR-0152 決定3)。
        送るときは1組と同じく届いたところから出す(ADR-0152 決定10)。
        """
        if self._auto_send_blocked:
            return False  # フォルダーからまとめて開いたタブは、自動では送らない(送る前の確認も出さない。REQ-448 §2)
        where = self._where
        if not auto_send_llm_enabled(env=where["env"], platform=where["platform"], home=where["home"]):
            return False
        if not self._can_send_llm():
            return False
        planned = self._llm_plan()
        if isinstance(planned, str):
            self._llm_text = auto_send_settings_unreadable(planned)
            self._llm_copy = None
            self._result_revision += 1
            return False
        # 解析の前に打った文は足さない(欄を読まない。REQ-206 §6)
        plan, settings = planned
        if plan.send is not None and must_confirm(self._attachments.items()):
            # 添付があるときは、自動送信でも確認なしには送らず、添付を入れた計画で送る前の確認を出す(ADR-0276 決定5。REQ-412)。
            # 文は自動送信と同じ(全文を付けない)。添付が無いときの動きは変えない
            return self._start_analysis_preview(plan, settings, full_text=False)
        workdir = workdir_destination_key(settings)
        if plan.send is not None and workdir is not None and workdir != self._workdir_destination_ok:
            # 接続先が作業フォルダの設定の値で、この窓でまだ確認して送っていない。確認なしには送らず、1 回は送る前の確認を出す
            # (ADR-0035 の追記 2026-12-09。安全側)。文は自動送信と同じ(全文を付けない)
            return self._start_analysis_preview(plan, settings, full_text=False)
        destination = destination_of(settings)
        # 最初の依頼の文は「自動で送りました（プロンプト『…』）」(ADR-0179 決定1。答えが届いたら窓に持つ)
        first_request = COMPARE_FIRST_REQUEST_AUTO(_prompt_name(settings))
        if self._multi is not None:
            inp, request, _multi = self._multi
            total = settings.max_total_diffs
            if plan.send is None:
                runner = partial(auto_send_all, plan=plan, max_total_diffs=total)
                return self._start(
                    inp, request, None, None, RUN_AUTO_SEND, runner=runner, destination=destination, again=self._auto_send
                )
            stream = self._new_stream(TARGET_ANALYSIS)
            sink = self._new_sink(TARGET_ANALYSIS)
            streaming = LlmPlan(
                first=plan.first,
                send=dataclasses.replace(plan.send, on_delta=stream, on_thinking=stream.thinking, on_api_error=sink),
            )
            runner = partial(auto_send_all, plan=streaming, max_total_diffs=total)
            return self._start_streaming(
                stream,
                inp,
                request,
                None,
                None,
                RUN_AUTO_SEND,
                runner=runner,
                destination=destination,
                sink=sink,
                first_request=first_request,
                again=self._auto_send,
                sends=True,
                cli=is_cli(settings.api_format),
            )
        assert self._last is not None
        inp, request, _outcome = self._last
        if plan.send is None:
            return self._start(
                inp, request, plan.first, None, RUN_AUTO_SEND, destination=destination, again=self._auto_send
            )
        # 送るときは届いたところから出す(ADR-0157 決定5)
        stream = self._new_stream(TARGET_ANALYSIS)
        sink = self._new_sink(TARGET_ANALYSIS)
        llm = dataclasses.replace(plan.send, on_delta=stream, on_thinking=stream.thinking, on_api_error=sink)
        return self._start_streaming(
            stream,
            inp,
            request,
            llm,
            None,
            RUN_AUTO_SEND,
            destination=destination,
            sink=sink,
            first_request=first_request,
            again=self._auto_send,
            sends=True,
            cli=is_cli(settings.api_format),
        )

    def _leave_waiting(self) -> None:
        """ロックの中で呼ぶ。比較の順番待ちを外す(中止・窓を閉じる)。列から抜け、番が来ていたら比較の門を次へ渡す(呼ぶ側が gate_changed を呼ぶ)。"""
        self._waiting = None
        self._pairing_carry = None
        self._session.leave_compare_queue(self)

    def _abandon_slot_wait(self, ticket: AiTicket | None) -> None:
        """ロックの中で呼ぶ。AI の枠を待っているなら、待つのをやめさせる(待っている送信は送らずに終わる)。取れた札は何もしない。"""
        if ticket is not None:
            self._session.abandon_ai(ticket)

    def _cancel(self) -> dict[str, Any]:
        with self._lock:
            if self._waiting is not None:
                # 比較の順番待ちの「中止」。列から外し、前の結果は残したまま「中止しました」にする
                self._leave_waiting()
                self._status[0] = CANCELLED
            if self._worker is not None:
                self._worker.cancel()
                self._abandon_slot_wait(self._ai_ticket)  # AI の枠を待っているなら待つのをやめる(送らずに中止の道で終わる)
            if self._asking is not None:
                # 送った要求は止められない。答えが届くまで門を持ち、届いた答えは捨てる(比較の「中止」が工程の境目まで待つのと同じ)
                self._asking.cancelled = True
                self._abandon_slot_wait(self._asking.ticket)
            return self._ok()

    def _clear(self) -> dict[str, Any]:
        with self._lock:
            if self._busy() or self._closing:
                return _failure(COMPARE_CLEAR_BUSY)  # 動いている間は何も変えない(先に「中止」)
            # 「AI に式を頼む…」の待っている確認と送信(元の行も)、録音中の音声入力も取り消す(比べ直すときと同じ口)
            self._rule_ai.close(None)
            self._voice_cancel_recording()
            self._set_start_state()
            self._others.open = False  # 「ほかのタブも送る」は閉じた形に戻す
            # 配置は ui-state.json の値(最後に読んだ・書いた値)に合わせる。ファイルは読まず、書かない。
            # 自動送信や一括比較の答えでひとりでに出した AI の欄(ファイルには書かない値)は、利用者の好みではないので隠し直す
            self._ai_hidden = self._remembered_hidden
            self._split_left = self._remembered_split
            # 番号は進める(戻さない)。画面は前より小さい番号を古いとして捨てるので、進めたものを見て描き直す
            self._fill += 1  # 比較方式・種類・機種・コマンド・区間の欄の入れ直し
            self._raw_fill += 1  # 単純比較の設定の欄の入れ直し
            self._result_changed()  # 結果の表と空の窓の絵(never_compared)の描き直し
            self._open_tab_revision += 1  # 構造化比較の並べ替えを元の順へ
            self._multi_revision += 1  # まとめての比較の一覧
            self._all_revision += 1  # 「全部」のタブ
            self._tab_revision += 1
            self._answer_progress.advance_for_clear()  # 途中の答え・考え・エラーの番号(後から届く古い知らせは捨てる)
            self._follow_up_epoch += 1  # 追加の質問のやり取り(後から届く古い答えは捨てる)
            self._follow_up_revision += 1
            self._instruction_clear += 1  # AI の質問の欄を空にする(比較の窓も別の窓の AI の欄も)
            return self._ok()

    # --- ワーカーのスレッドから(状態はロックの中だけ。知らせはロックの外) ---

    def _on_progress(self, stage: str) -> None:
        with self._lock:
            if self._closing:
                return
            if self._run_kind != RUN_AUTO_SEND and self._run_kind not in AI_ONLY_RUNS:
                # 自動送信の間は「AI に送っています」、「AI で解析」の間は _start で決めた文のまま(工程の名前を出さない)
                self._status[0] = stage_label(stage)
                progress = self._progress
                if progress is not None:
                    # % は工程に入った時点の値。done・知らない工程は None で、直前の値のまま(REQ-398 §2)
                    percent = progress_percent(stage, with_llm=progress.with_llm)
                    if percent is not None:
                        progress.percent = percent
                    progress.plain = self._status[0]
                    progress.template = progress_status(stage, progress.percent or 0, COMPARE_ELAPSED_MARK)
        self._changed()

    def _finish(self) -> bool:
        """ロックの中で呼ぶ。門を返し、実行中でなくする。窓を閉じた後なら True(結果は捨てる)。"""
        self._worker = None
        self._ai_ticket = None
        self._progress = None  # 結果・中止・誤りの文に替わった後は % も経過も出さない(REQ-398 §3)
        self._session.release(self)
        if self._closing:
            return True
        self._refresh_save()
        return False

    def _on_done(
        self,
        inp: ScreenInput,
        request: CompareRequest,
        outcome: CompareOutcome | MultiCompareOutcome,
        plan: LlmPlan | None,
        kind: str,
        settings: LlmSettings | None = None,
        destination: tuple[str, str] | None = None,
        full_text: bool = False,
        max_total_diffs: int = DEFAULT_MAX_TOTAL_DIFFS,
        first_request: str | None = None,
        ask: _AskMeta | None = None,
        reread: tuple[Side, ...] = (),
        retried: tuple[Side, ...] = (),
        readings: Any = NOT_READ,
        masked: bool = True,
        sent: _Sent = ((), ()),
        sent_plan: AttachmentPlan | None = None,
        devices: tuple[ScreenInput, DeviceNotice | None] | None = None,
    ) -> None:
        from driftpilot.core import llm_inputs
        back: tuple[BatchOrigin, CompareRequest, CompareOutcome | MultiCompareOutcome] | None = None
        with self._lock:
            if devices is not None:
                # ワーカーが先に求めた複数の機器の知らせ(_devices_ahead)。使うときに今の結果の入力と文が同じかを確かめるので、
                # 結果を出さない回(閉じた・捨てた)に覚えても、違う知らせは出ない
                self._devices_cache = devices
            if sent_plan is not None:
                self._attachments.record_plan(sent_plan)  # 送った回の、100 ページを超える PDF の件ごとの選んだ結果(一覧の状態の文。REQ-438)
            elif kind in (RUN_APPROVED, RUN_AUTO_SEND):
                self._attachments.forget_source()  # 添付なしで送った回。前の比較の差分の行を、続けての質問のページ選びに持ち越さない
            # 流れの考えは途中の答えを消す前に読む(結果に入れるときだけ残す。ADR-0169 決定4)
            thought = self._answer_progress.current_thought()
            self._answer_progress.clear_partial()  # 全部届いた答えは結果に入る(途中の答えは消す)
            # 待っている一括比較の答えは、どの比較が終わっても1回で消える(ADR-0170)。確かめるのは、比較だけの回(「比較実行」と
            # 「比較画面で開く」の後の比較)で、持ってきたときと同じ入力を比べたときだけ
            handed, self._handed = self._handed, None
            check = handed is not None and kind in (RUN_COMPARE, RUN_HANDOFF) and is_current(handed[0], inp)
            if not self._finish():
                # 一括比較の組から受け取った入力のまま比べ終わったら、結果を元の組の行へ返す(REQ-362)。送るのはロックの外
                back = self._back_for(inp, request, outcome, kind)
                gone = self._segment_gone(inp, outcome, reread, retried)
                restarted = gone is not None and self._retry_auto_segment(gone, reread, retried)
                if not restarted:
                    self._raw_undo = None  # 新しい設定の結果が出る。前の設定にはもう戻さない
                if reread and not restarted:
                    self._reread_note = compare_reread_note(reread)  # 結果を出すとき、状態の行に続ける(ADR-0261 決定2)
                if restarted:
                    # 読み直した文で、選んでいた区間の番号が無くなった。誤りの結果は出さず、その側を「自動」に戻して 1 回だけ比べ直している
                    # (前の結果は表示したまま。この比べ直しでは自動で AI に送らない。ADR-0261 決定2 / 判断の記録 2)
                    back = None
                elif kind == RUN_AUTO_SEND and not is_current(inp, self._current_input()):
                    pass  # 送っている間に入力を変えた。届いた答えは捨てる(保存の可否は _finish で見直した)
                elif kind == RUN_PREVIEW and self._hold_preview(
                    inp, request, outcome, plan, settings, destination, max_total_diffs, first_request, ask
                ):
                    pass  # 送る前の確認を出した(か長すぎて知らせた)。前の結果・答え・やり取りはそのまま(ADR-0218 決定3 の追記)
                elif isinstance(outcome, MultiCompareOutcome):
                    self._first_full_text = {}  # まとめての比較の最初の解析では全文を送らない(ADR-0158 決定9)
                    self._first_masked = masked
                    whole: MultiCompareOutcome | None = None
                    if check:
                        assert handed is not None
                        # ★ 一括比較で送った全体の答えだけを、比べ直した全体の本文を送ったときの語と件数の上限で伏せ直し、
                        # 送った文と同じときだけ付ける(REQ-241 §5。1組の答えは付けない。ADR-0170 決定3)
                        whole = attach_whole_answer(outcome, handed[1].llm)
                    if whole is not None:
                        assert handed is not None
                        outcome = whole
                        # 付けた答えは比較の窓で送った全体の答えと同じに扱う。注記は描く前に入れる(ADR-0170 決定5)
                        self._llm_notes = [compare_handed_answer_note(handed[1].profile[1], handed[1].prompt_name)]
                    if kind == RUN_PREVIEW:
                        self._clear_follow_up()  # 送る文ができず、結果を入れ替える。前のやり取りはここで消す(_start では残した)
                    # 組を選んで聞いた答えは、その組の llm に入っている(全体の答えは無い。REQ-312 §4.3)
                    self._llm_holder = ask.holder if ask is not None else None
                    self._answer_progress.keep_thinking(done_thought(thought, self._held_llm(outcome)), TARGET_ANALYSIS)
                    # 確かめた回は自動送信しない(ADR-0170 決定3)
                    auto_send = kind == RUN_COMPARE and not check and not retried  # 比べ直した回は自動で送らない(ADR-0261)
                    self._done_multi(
                        inp,
                        request,
                        outcome,
                        plan,
                        kind,
                        settings,
                        destination,
                        max_total_diffs,
                        auto_send=auto_send,
                        first_request=first_request,
                        ask=ask,
                        readings=readings,
                        sent=sent,
                    )
                    if whole is not None:
                        assert handed is not None
                        # 送り先は一括比較の送り先(全体で1つ。番号 0。ADR-0148 決定7・ADR-0152 決定3)
                        self._sent_profiles = {0: handed[1].profile}
                        self._ai_hidden = False  # 持ってきた答えが付いたので AI の欄を出す(ADR-0216 決定5)
                    elif check:
                        self._late_notice = self._ai_late_notice(COMPARE_HANDED_ANSWER_UNUSED, COMPARE_HANDED_ANSWER_TITLE)
                else:
                    attached: HandedAnswer | None = None
                    if check:
                        assert handed is not None
                        # ★ 比べ直した差分を一括比較で送ったときの語と件数の上限で伏せ直し、送った文と同じときだけ付ける(決定3)
                        if same_sent_body(
                            structured=outcome.structured,
                            raw=outcome.raw,
                            show=outcome.show,
                            inputs=llm_inputs(request, outcome),
                            first=handed[1].llm,
                        ):
                            attached = handed[1]
                            outcome = dataclasses.replace(outcome, llm=attached.llm)
                    if kind == RUN_PREVIEW:
                        self._clear_follow_up()  # 送る文ができず、結果を入れ替える。前のやり取りはここで消す(_start では残した)
                    self._drop_multi()
                    self._last = (inp, request, outcome)
                    # 承認して送った回で全文も付けたなら、その答えの送った文には確かめた全文が入っている
                    self._first_full_text = {0: True} if kind == RUN_APPROVED and full_text else {}
                    self._first_masked = masked
                    self._remember_destination(kind, destination, 1, [outcome.llm])
                    self._remember_first_request(kind, first_request, outcome.llm)
                    self._remember_attachments(kind, sent, outcome.llm)
                    self._remember_answer_target(ask)
                    self._remember_others(kind, outcome.llm)
                    if attached is not None:
                        # 付けた答えは比較の窓で送った答えと同じに扱う。送り先は一括比較の送り先(ADR-0170 決定5・ADR-0148 決定7)
                        self._sent_profiles = {0: attached.profile}
                        self._llm_notes = [compare_handed_answer_note(attached.profile[1], attached.prompt_name)]
                        self._ai_hidden = False  # 持ってきた答えが付いたので AI の欄を出す(ADR-0216 決定5)
                    self._answer_progress.keep_thinking(done_thought(thought, outcome.llm), TARGET_ANALYSIS)
                    if kind in AI_ONLY_RUNS or kind == RUN_AUTO_SEND:
                        # 比較はやり直していないので、結果の表示は作り直さず、答えだけ出し直す(REQ-264 §2)。
                        # 自動送信の答えも、入力が同じ回だけここに来る(上で確かめた)。表を作り直さず、待つ間に掛けた絞り込みを保つ
                        self._show_answer(view_outcome(outcome), outcome.llm)
                    else:
                        self._show(inp, view_outcome(outcome), outcome.llm)
                    self._refresh_save()  # 区間の欄を結果で埋め直した後の入力で判定する
                    if wants_preview(plan, outcome):
                        assert plan is not None and outcome.llm is not None and destination is not None
                        if self._instruction_too_long(plan, [outcome.llm]):
                            # 打った文と合わせた文が上限を超えた。確認を出さずに知らせる(送らない。REQ-206 §6)
                            body = with_prompt_limit_hint(instruction_too_long(plan.first.max_prompt_chars))
                            self._late_notice = self._ai_late_notice(body, COMPARE_FOLLOW_UP_NOTICE_TITLE)
                        else:
                            # 最初の依頼の文と質問の持ち物は承認した2回目に運ぶ(ADR-0179 決定1・REQ-312)。送る文を作った結果は
                            # 今の結果(承認した2回目は同じ結果からだけ送る。REQ-264 §2)。持っていた結果と注記は渡さない(ADR-0280 決定3)
                            self._pending.hold_analysis(
                                self._next_serial(),
                                plan,
                                inp,
                                request,
                                outcome.llm,
                                destination,
                                max_total_diffs,
                                settings=settings,
                                first_request=first_request,
                                ask=ask,
                                result=self._last,
                                attachments=self._shown_split(plan),
                                others=self._sink_others(),
                            )
                    elif check and attached is None:
                        # 差分が違うので使わなかった。★ 自動送信がオンでも、この比較の後には送らない(ADR-0170 決定3)
                        self._late_notice = self._ai_late_notice(COMPARE_HANDED_ANSWER_UNUSED, COMPARE_HANDED_ANSWER_TITLE)
                    elif kind == RUN_COMPARE and not check and not retried:
                        self._auto_send()  # 比較の結果を先に出してから、裏で送る(自動送信の結果からは始めない)
        self._session.gate_changed(self)
        if back is not None:
            self._session.compare_result_back(*back)  # 単一比較の窓には何も出さない(返したかどうかは知らせない)
        self._changed()

    def _shown_split(self, plan: LlmPlan | None) -> AttachmentPlan | None:
        """ロックの中で、確認を持たせる直前に呼ぶ。確認で見せる、送る添付・送らない添付の分け方(REQ-412・REQ-438)。

        確認を作った回に analyze が知らせた分け方(100 ページを超える PDF は、差分と質問で選んだページだけの PDF になっている)を使う。
        知らされていないときは、差分を使わない今の分け方(_attachment_split)に戻す。一覧の状態の文(選んだページ)にも反映する。
        """
        sink = self._pending.sink
        held = sink.attachments if sink is not None else None
        split = held if held is not None else _attachment_split(plan)
        if split is not None:
            self._attachments.record_plan(split)
        return split

    def _hold_preview(
        self,
        inp: ScreenInput,
        request: CompareRequest,
        outcome: CompareOutcome | MultiCompareOutcome,
        plan: LlmPlan | None,
        settings: LlmSettings | None,
        destination: tuple[str, str] | None,
        max_total_diffs: int,
        first_request: str | None,
        ask: _AskMeta | None,
    ) -> bool:
        """ロックの中で呼ぶ(送る前の確認を作る回 RUN_PREVIEW の完了)。送る文ができたら、結果を入れ替えずに確認を出して True。

        ADR-0218 決定3 の表は「届いたら今の答えとやり取りを置き換える」。確認を待つ間と「送信しない」では何も届いていないので、
        今の結果(_last・_multi)・答え・やり取り・答えの対象・AI の欄は前のままにする(ADR-0218 決定3 の追記 2026-12-09)。
        送る文を作った結果と、確認を作ったときの結果を、確認と組で _pending に持つ(承認したら送る文を作った結果から送る)。
        打った文と合わせて長すぎるときは、確認を出さずに知らせる(送らない。REQ-206 §6)。これも前のまま。
        送る文ができていない(差分なし・接続が使えない・長すぎるなど)なら False(呼ぶ側が今までどおり結果を入れ替えて理由を出す)。
        """
        if ask is not None and ask.holder is not None and isinstance(outcome, MultiCompareOutcome):
            position = ask.holder[0]
            llm = outcome.pairs[position].outcome.llm if 0 <= position < len(outcome.pairs) else None
        else:
            llm = outcome.llm
        # ほかのタブを足すと送れないときは、何も送らず、前の結果と会話を残して知らせる(REQ-449 §5)
        refused = (
            plan is not None
            and plan.first.others is not None
            and llm is not None
            and llm.detail is not None
            and "others" in llm.detail
        )
        if not refused and (plan is None or plan.send is None or llm is None or llm.reason != "dry_run" or llm.payload is None):
            return False
        base = self._last if self._last is not None else self._multi
        if base is None or destination is None:
            return False
        # 状態の文を「AI に送る内容を作っています」から、表示中の結果の文に戻す(件数の文はそのまま)
        self._status[0] = self._noted(self._result_status)
        # AI の欄は前の答えのまま。設定を読んだときに入れ直した注記(作業フォルダの設定の注記など)だけ、前に付けて描き直す
        self._result_revision += 1
        if self._last is not None and self._outcome is not None:
            self._set_llm(self._outcome, self._llm_notes, self._last[2].llm)
        elif self._multi is not None and self._mview is not None:
            self._set_whole_llm(self._mview, self._llm_notes)
        assert plan is not None and llm is not None
        if refused:
            assert llm.detail is not None
            body = refusal_text(llm.detail["others"])
            self._late_notice = self._ai_late_notice(body, COMPARE_OTHERS_NOTICE_TITLE)
            return True
        if self._instruction_too_long(plan, [llm]):
            # 打った文と合わせた文が上限を超えた。確認を出さずに知らせる(送らない。REQ-206 §6)
            body = with_prompt_limit_hint(instruction_too_long(plan.first.max_prompt_chars))
            self._late_notice = self._ai_late_notice(body, COMPARE_FOLLOW_UP_NOTICE_TITLE)
            return True
        number = self._next_serial()
        # 確認に出す注記: 設定を読んだときの注記(作業フォルダの設定の注記など)と、作業フォルダの設定の接続先の 1 行(ADR-0035 の追記)
        workdir = workdir_destination_key(settings) if settings is not None else None
        note = workdir_destination_note(settings) if settings is not None else None
        # 最初の依頼の文と質問の持ち物は承認した2回目に運ぶ(ADR-0179 決定1・REQ-312)。送る文を作った結果(承認した2回目は
        # 同じ結果からだけ送る。REQ-264 §2)と、確認を作ったときに持っていた結果も持つ
        self._pending.hold_analysis(
            number,
            plan,
            inp,
            request,
            llm,
            destination,
            max_total_diffs,
            settings=settings,
            first_request=first_request,
            ask=ask,
            result=(inp, request, outcome),
            base=base,
            notes=[*self._llm_notes, *([note] if note is not None else [])],
            workdir=workdir,
            attachments=self._shown_split(plan),  # 確認で見せる、送る添付・送らない添付(analyze が知らせた分け方。REQ-412・REQ-438)
            others=self._sink_others(),  # 確認で見せる、足すほかのタブの一覧(REQ-449)
        )
        return True

    def _back_for(
        self,
        inp: ScreenInput,
        request: CompareRequest,
        outcome: CompareOutcome | MultiCompareOutcome,
        kind: str,
    ) -> tuple[BatchOrigin, CompareRequest, CompareOutcome | MultiCompareOutcome] | None:
        """ロックの中で呼ぶ。比べ終わった結果を一括比較の窓へ返すなら (目印, 使った要求, 結果)、返さないなら None(REQ-362 / ADR-0242 決定1)。

        返すのは次の全部を満たすとき: 一括比較の組から受け取った覚え(_back)がある・比べた回が比較だけの回(RUN_COMPARE は「比較」・自動の比較・
        読み込みの後の比べ直し、RUN_HANDOFF は受け取った直後。AI の回と手で 1 組だけ組み直す回 RUN_PAIRING は比べ直していない・組の比べ方と
        違うので返さない)・比べた入力が、単純比較の設定を除いて受け取った入力と同じ・結果が誤りでない。
        1 つの比較の結果もまとめて比べた結果も返す。
        """
        if self._back is None or kind not in (RUN_COMPARE, RUN_HANDOFF):
            return None
        remembered, origin = self._back
        if outcome.status == "error":
            return None
        if dataclasses.replace(inp, raw_options=DEFAULT_RAW_OPTIONS, skip_columns=()) != remembered:
            return None
        return origin, request, outcome

    def _remember_destination(
        self, kind: str, destination: tuple[str, str] | None, count: int, analyses: list[LlmAnalysis | None]
    ) -> None:
        """ロックの中で呼ぶ。新しい結果に入れ替えたときの送り先の記録と、打った文の欄を空にする番号(ADR-0148 決定7・決定6)。

        承認して送った回と自動送信の回だけ、送り先を組ごと(count 組)に覚える。ほかの回(比較だけ・送らない1回目)は記録を消す。
        欄は、承認して送った回で答えが届いた(status=done)ときだけ空にする(「送信しない」・中止・失敗では文字を残す)。
        """
        self._destination_confirm = None
        if kind in (RUN_APPROVED, RUN_AUTO_SEND) and destination is not None:
            self._sent_profiles = {index: destination for index in range(count)}
        else:
            self._sent_profiles = {}
        if kind == RUN_APPROVED and any(llm is not None and llm.status == "done" for llm in analyses):
            self._instruction_clear += 1

    def _remember_first_request(self, kind: str, first_request: str | None, llm: LlmAnalysis | None) -> None:
        """ロックの中で呼ぶ。最初の依頼の文を窓に持つ(ADR-0179 決定1)。

        承認して送った回と自動送信の回で、送って答えが届いた(追加の質問ができる)ときだけ。ほかは消したまま(_start で消した)。
        一括比較から持ってきた答え(比較だけの回)には付けない。
        """
        if kind in (RUN_APPROVED, RUN_AUTO_SEND) and _answered(llm):
            self._first_request = first_request
        else:
            self._first_request = None

    def _remember_attachments(self, kind: str, sent: _Sent, llm: LlmAnalysis | None) -> None:
        """ロックの中で呼ぶ。最初の答えが届いたら、最初の文に入った文字の添付と確認で見せたファイルの SHA-256 を会話の値にする(REQ-412)。

        最初の依頼の文(_remember_first_request)と同じ決まり: 承認して送った回と自動送信の回で、送って答えが届いたときだけ。ほかは消したまま。
        """
        if kind in (RUN_APPROVED, RUN_AUTO_SEND) and _answered(llm):
            self._attachments.start_conversation(*sent)
        else:
            self._attachments.end_conversation()

    def _remember_answer_target(self, ask: _AskMeta | None) -> None:
        """ロックの中で呼ぶ。答えの対象を覚える(REQ-312 §4.2 / ADR-0218 決定3)。送って答えが届いていなければ None。

        表示中の差分への質問の答えは聞いたときのタブ・カテゴリ・組。定型の質問の答え(一括比較から持ってきた答えも)は、
        1組なら送った差分の種類のタブ(構造化・show の表は構造化比較のタブ、行の差分は単純比較のタブ。カテゴリ無し)、
        まとめてなら全コマンド比較結果のタブ。
        """
        first = self._first_answer()
        # 答えの行(REQ-366 §6)。1 行だけを聞いた答えだけが持つ
        self._answer_row = ask.row if ask is not None and first is not None else None
        self._answer_shape = ask.shape if ask is not None and first is not None else None  # REQ-432
        if first is None:
            self._answer_target = None
        elif ask is not None:
            self._answer_target = ask.target
        elif self._multi is not None:
            self._answer_target = (TAB_ALL, None, None)
        else:
            self._answer_target = ("raw" if first.source == "raw" else "structured", None, None)

    @staticmethod
    def _instruction_too_long(plan: LlmPlan, analyses: list[LlmAnalysis | None]) -> bool:
        """解析の前に打った文を足した送る文が、上限(追加の質問と同じ prompt_too_long。設定の値は plan から取る)を超えたか。

        文を足していなければ偽。
        """
        if plan.first.extra_instruction is None and plan.first.question is None:
            return False
        limit = plan.first.max_prompt_chars
        return any(
            llm is not None and isinstance(llm.payload, str) and prompt_too_long(llm.payload, limit) for llm in analyses
        )

    def _done_multi(
        self,
        inp: ScreenInput,
        request: CompareRequest,
        outcome: MultiCompareOutcome,
        plan: LlmPlan | None,
        kind: str,
        settings: LlmSettings | None,
        destination: tuple[str, str] | None = None,
        max_total_diffs: int = DEFAULT_MAX_TOTAL_DIFFS,
        *,
        auto_send: bool = True,
        first_request: str | None = None,
        ask: _AskMeta | None = None,
        readings: Any = NOT_READ,
        sent: _Sent = ((), ()),
    ) -> None:
        """ロックの中で呼ぶ。まとめて比べた結果を出す(REQ-122)。

        readings は「状態の変化」のタブの読み(REQ-407)。包んだ回(比較だけ・手で組にする)が読んだ組の読みか、読みを作れなかったとき(None)。
        包まない回(AI だけの回・自動送信)は NOT_READ で、要約を今のまま残す。

        「AI に送る」の1回目で、全部の組をまとめた送る文ができた(dry_run)なら、1組と同じ送信前の確認(_pending)を1回だけ出す
        (ADR-0152 決定3)。打った文と合わせて長すぎるときは確認を出さずに知らせる(REQ-206 §6)。全体の上限を超えた・送る内容が
        無いときは、一括比較と同じ文で知らせて送らない(理由は全体の AI の欄に残る)。
        auto_send が偽なら、比較だけの回でも自動送信しない(一括比較の答えを確かめた回。ADR-0170 決定3)。
        """
        self._last = None
        llm = self._held_llm(outcome)  # 組を選んで聞いたときは、その組の llm(REQ-312 §4.3)
        message = None
        pending = False
        if kind == RUN_PREVIEW and plan is not None and plan.send is not None and llm is not None:
            if llm.reason == "dry_run" and llm.payload is not None:
                if self._instruction_too_long(plan, [llm]):
                    # 打った文と合わせた文が上限を超えた。確認を出さずに知らせる(送らない。REQ-206 §6)
                    self._late_notice = self._ai_late_notice(
                        with_prompt_limit_hint(instruction_too_long(plan.first.max_prompt_chars)),
                        COMPARE_FOLLOW_UP_NOTICE_TITLE,
                    )
                else:
                    pending = True
            elif llm.reason == "over_total_limit":
                limits = limit_lines(settings) if settings is not None else []
                message = "\n".join([batch_llm_over_limit(llm.sent_diffs or 0, max_total_diffs), *limits])
            elif llm.reason in ("no_diff", "no_structured_diff", "nothing_to_send"):
                message = batch_llm_nothing_to_send()
        self._multi = (inp, request, outcome)
        # 「状態の変化」のタブの要約(読みは裏の処理で済んでいる。ここは値を入れるだけ。REQ-407)
        self._state_summary.finish(outcome, readings, merge=kind == RUN_PAIRING)
        carry = None
        if kind == RUN_PAIRING:
            carry, self._pairing_carry = self._pairing_carry, None
        if carry is not None:
            # 手で組にした回(REQ-269 §3): 結果を入れ替えるこの時点で、前の AI の答えにつながるものを消す(中止・失敗では残す)。
            # 前にチェックしていた組はそのまま、新しく作った組は送れる組ならチェックする。外した組は消える
            self._forget_answer()
            self._send_candidates = tuple(whole_candidates(outcome))
            old, checked, new_key = carry
            self._send_pairs = carry_send_checks(old, checked, outcome, new_key)
        elif kind not in AI_ONLY_RUNS or not self._send_candidates:
            # 新しく比べた結果は、送れる組をすべてチェックした既定にする。確認を作る回・承認して送る回は比較をやり直さないので、
            # 今のチェックを残す(REQ-265 §2)
            self._send_candidates = tuple(whole_candidates(outcome))
            self._send_pairs = frozenset(self._send_candidates)
        mv = multi_view(outcome)
        # 送り先は全体で1つ(番号 0。ADR-0152 決定3)
        self._remember_destination(kind, destination, 1, [llm])
        self._remember_first_request(kind, first_request, llm)  # 全体の答えに1つ(ADR-0179 決定1)
        self._remember_attachments(kind, sent, llm)
        self._remember_answer_target(ask)
        self._remember_others(kind, llm)
        if (kind in AI_ONLY_RUNS or kind == RUN_AUTO_SEND) and self._same_rows(mv):
            # 比較はやり直していないので、組の一覧・表・選んでいる組は作り直さず、全体の答えだけ出し直す(REQ-264 §2)
            self._show_whole_answer(mv)
        else:
            self._show_multi(inp, mv, keep=kind not in (RUN_COMPARE, RUN_HANDOFF), reveal=carry is None)
            if carry is not None:
                self._select_new_pair(outcome, carry[2])  # 手で作った組の行を選び、今の決まりでタブを開く(自動送信はしない)
        self._refresh_save()
        if pending:
            assert plan is not None and destination is not None
            # 全部の組をまとめた文の確認は1回だけ。「送信する」まで送らない(ADR-0018 決定6)
            # 最初の依頼の文と質問の持ち物は承認した2回目に運ぶ(ADR-0179 決定1・REQ-312)。送る文を作った結果は今の結果
            # (承認した2回目は同じ結果からだけ送る。REQ-264 §2)。持っていた結果と注記は渡さない(ADR-0280 決定3)
            self._pending.hold_analysis(
                self._next_serial(),
                plan,
                inp,
                request,
                llm,
                destination,
                max_total_diffs,
                settings=settings,
                first_request=first_request,
                ask=ask,
                result=self._multi,
                attachments=self._shown_split(plan),
                others=self._sink_others(),
            )
        elif message:
            self._late_notice = self._ai_late_notice(message, BATCH_NOT_SENT_TITLE)
        elif kind == RUN_COMPARE and auto_send:
            self._auto_send()  # 比較の結果を先に出してから、裏で送る(自動送信の結果からは始めない)

    def _on_cancelled(self, _exc: CompareCancelled) -> None:
        with self._lock:
            self._pairing_carry = None  # 手で組にした回を中止した。前の結果を残す(REQ-269)
            stream = self._answer_progress.stream
            if stream is not None:
                self._answer_progress.keep_stopped(stream)  # ためた文字があれば「中止しました」を付けて残す(保存しない)
            if not self._finish():
                self._raw_unfinished()
                self._status[0] = CANCELLED  # 前の結果は残したまま
        self._session.gate_changed(self)
        self._changed()

    def _on_failed(self, exc: BaseException) -> None:
        with self._lock:
            self._pairing_carry = None
            self._answer_progress.clear_partial()
            self._answer_progress.clear_thinking()  # 失敗は途中の答えも考えも消す(ADR-0169 決定6)
            if not self._finish():
                self._raw_unfinished()
                self._status[0] = ""
                # 例外の文は出さない(入力の中身や道のりが入りうる)。型の名前だけ(ほかの口と同じ決まり)
                body = type(exc).__name__
                self._late_notice = {"id": self._next_serial(), **self._notice(body, COMPARE_FAILED_TITLE)}
                self._failed = True
        self._session.gate_changed(self)
        self._changed()

    def _on_callback_error(self, worker: CompareWorker | None, exc: BaseException) -> None:
        """ワーカーのスレッドから。完了・中止・失敗の処理の中で想定外の例外が出たときの後始末(B26)。

        worker がまだ今のワーカーなら(門を返す前に止まった)、門を返して実行中でなくする。もう返した後(_finish の後)や、
        その後に次の処理(自動送信・比べ直し)を始めていたら、門と今のワーカーには触らない(二重に返さない・次の処理を止めない)。
        どちらでも、動いていなければ状態の行を戻し、失敗を型の名前だけで知らせ、画面を描き直させる。後始末そのものの失敗は捨てる。
        """
        try:
            with self._lock:
                if worker is not None and self._worker is worker:
                    self._worker = None
                    self._ai_ticket = None
                    self._progress = None
                    self._pairing_carry = None
                    self._session.release(self)
                    try:
                        self._answer_progress.clear_partial()  # 失敗と同じく、途中の答えと考えは消す(ADR-0169 決定6)
                        self._answer_progress.clear_thinking()
                    except Exception:  # noqa: BLE001 - 消せなくても門と知らせは戻す
                        pass
                if not self._closing:
                    if not self._busy():
                        self._status[0] = ""
                        self._progress = None
                    body = type(exc).__name__
                    self._late_notice = {"id": self._next_serial(), **self._notice(body, COMPARE_FAILED_TITLE)}
                    self._failed = True
                    try:
                        if not self._busy():
                            self._raw_unfinished()
                        self._refresh_save()
                    except Exception:  # noqa: BLE001 - 保存の可否を決められなくても、門と知らせは戻す
                        self._can_save = False
        finally:
            self._session.gate_changed(self)
            try:
                self._changed()
            except Exception:  # noqa: BLE001 - 閉じた窓への知らせの失敗は捨てる
                pass

    # --- 送信前のプレビュー(ADR-0018 決定6) ---

    def _answer_preview(self, form: Any, yes: Any, instructions: Any = None, number: Any = None) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(yes, bool):
                raise _BadRequest
            if instructions is not None and (
                not isinstance(instructions, (list, tuple)) or any(not isinstance(item, str) for item in instructions)
            ):
                raise _BadRequest
            if number is not None and (isinstance(number, bool) or not isinstance(number, int)):
                raise _BadRequest
            edited = None if instructions is None else tuple(instructions)
            if number is not None and number != self._pending_preview_number():
                # 答えた確認は、待っている確認と違う(古い・別の確認)。送らず、待っている確認も消さない
                if not yes:
                    return self._ok()
                return self._ok(notice=self._notice(LLM_PREVIEW_CHANGED, LLM_PREVIEW_TITLE))
            if self._pending.follow_up_waiting:
                # 追加の質問で全文を送る前の確認(ADR-0158 決定6)を先に見る。指示は直せない(読むだけの確認)ので渡された指示は使わない
                result, started = self._answer_follow_up_preview(yes)
            else:
                result, started = self._answer_analysis_preview(yes, edited)
        if started:
            self._session.gate_changed(self)  # 門を取った(ロックの外で知らせる)
        return result

    def _pending_preview_number(self) -> int | None:
        """ロックの中で呼ぶ。待っている送信前の確認の番号(画面の view.preview.id と同じ)。追加の質問の全文の確認を先に見る。無ければ None。"""
        return self._pending.number()

    def _answer_analysis_preview(
        self, yes: bool, instructions: tuple[str, ...] | None = None
    ) -> tuple[dict[str, Any], bool]:
        """ロックの中で呼ぶ。最初の解析の送信前の確認の答え。返すのは (返す値, 始めたか)。

        instructions は直せる部分(指示・質問・差分・全文)すべての文の並び(REQ-266 §3・REQ-431 §4。直していなければ None)。
        確認に出した部分と同じなら直していないのと同じ。
        """
        from driftpilot.llm_analyzer.masking import normalize_words
        pending = self._pending.take_analysis()  # 答えたら消す(1つのプレビューで送れるのは1回だけ。組の値も一緒に消える)
        if not yes or pending is None or self._busy() or self._closing:
            return self._ok(), False
        plan, inp, request, llm = pending.plan, pending.inp, pending.request, pending.llm
        destination, total = pending.destination, pending.total
        first_request = pending.first_request  # 確認と組の最初の依頼の文
        ask = pending.ask  # 確認と組の質問の持ち物(REQ-312)
        basis = pending.result  # 確認の送る文を作った結果
        base = pending.base  # 確認を作ったときに持っていた結果
        if not is_current(inp, self._current_input()):
            return self._ok(), False  # 比較したときと入力が違う
        # 送るのは、確認を作ったときと同じ結果(入力と要求が同じもの)から作る文だけ。違えば送らない(REQ-264 §2)。
        # 確認の間は前の結果を持ったまま(ADR-0218 決定3 の追記)なので、確認を作ったときに持っていた結果と同じ物かを見て、
        # 送る文は確認の送る文を作った結果(basis)から作る
        held = self._last if self._last is not None else self._multi
        if held is None or basis is None or held is not base:
            return self._ok(), False
        # 送る直前に設定を読み直して、確認を出したときと比べる(REQ-371 / ADR-0245 決定1)。違えば送らない
        confirmed = pending.settings_basis  # 確認を出したときの設定の値(確認の番号と組のものだけ。REQ-371)
        now, reply = self._reread_before_send(confirmed)
        if reply is not None:
            return reply, False
        assert confirmed is not None and now is not None
        held_parts = pending.parts  # 確認と組の送る文の部分
        edited_now = instructions is not None and held_parts is not None and instructions != held_parts.editables
        if not edited_now and prompt_limit_lowered(confirmed, now, len(llm.payload or "")):
            # 上限が確認のときより下がり、承認した文がその値を超える。送らない(ADR-0259 決定7。上げただけなら承認した文のまま送る)。
            # 直したときは、直す前の文ではなく直した後の文の長さを _check_edited_parts が見る
            return self._prompt_limit_changed_reply(BATCH_NOT_SENT_TITLE), False
        words_changed = basis_change(confirmed, now) == "secret_words"
        now_words = normalize_words(now.secret_words)
        if words_changed:
            # 今の秘密の語で、送る文を確認のときと同じ道で作り直す。1 字でも違えば送らない
            reply = self._check_rebuilt_first(plan, basis, request, ask, total, llm, now_words)
            if reply is not None:
                return reply, False
        edit: InstructionEdit | None = None
        if instructions is not None:
            parts = held_parts
            if parts is None or llm.payload is None:
                return self._ok(), False  # 直せない確認で指示を渡された。送らない
            if instructions != parts.editables:
                # 直した部分(直していなければ今の道を 1 字も変えずに通る)
                edited = self._check_edited_parts(plan, parts, instructions, now_words, confirmed, now)
                if isinstance(edited, dict):
                    return edited, False  # 断った(中身は出さない)。確認は答えた時点で消える
                edit = InstructionEdit(shown=llm.payload, parts=instructions, text=edited)
                if first_request is not None:
                    first_request = COMPARE_FIRST_REQUEST_EDITED(first_request)
        # 承認した内容だけを送る2回目(送る直前に、プレビューと同じ内容かを確かめる)。届いたところから出す(ADR-0157 決定5)。
        # まとめて比べたときも同じ(全部の組をまとめた文を1回だけ送る。全体の上限は確認のときと同じ値。ADR-0152 決定3)
        stream = self._new_stream(TARGET_ANALYSIS)
        sink = self._new_sink(TARGET_ANALYSIS)  # API が返したエラーの文(ADR-0168 決定5)
        # 前提の文は送る直前に読み直す。確認の後に書き換えた・消したときは承認した文と違うので送らない(ADR-0172 決定5)
        where = {key: self._where[key] for key in ("env", "platform", "home")}
        # 送る直前の今の添付を承認の照合に渡す(REQ-412 / ADR-0276 決定5)。確認の後に添付を足す・外す・中身を変えると、
        # 承認した内容と合わず(changed_after_approval)、接続には何も届かない
        # 確認を作ったときと同じ並びなら、approve には今の呼び方(添付を渡さない)のまま呼ぶ(添付が無いときの道は 1 字も変えない)
        now_attachments = self._attachments.items()
        held = {} if plan.send is None or now_attachments == tuple(plan.send.attachments) else {"attachments": now_attachments}
        if pending.attachments is not None:
            # 確認で見せた送るファイル(選んだページだけの PDF を含む)を承認に入れる(REQ-438。差分を持たない approve では作れない)
            held["shown_files"] = pending.attachments.files
        approved = dataclasses.replace(
            with_current_premise(
                approve(plan, llm, **held) if edit is None else approve(plan, llm, edit, **held),
                **where,
            ),
            on_delta=stream,
            on_thinking=stream.thinking,
            on_api_error=sink,
        )
        if words_changed:
            # 作り直した文が同じと確かめた今の語で送る(送る要求の語も今の語にそろえる)
            approved = dataclasses.replace(approved, extra_secret_words=tuple(now.secret_words))
        if ask is not None and ask.holder is not None:
            # まとめての比較で組を選んで聞いたときは、その組だけを送る(REQ-312 §4.3)。ほかの組の行は確認を作ったときのまま
            runner: Callable[..., Any] = partial(analyze_pair_screen, outcome=basis[2], position=ask.holder[0])
        else:
            # 比較はやり直さず、持っている結果から承認した文を送る(REQ-264 §2)
            # basis[2] は確認の送る文を作った結果で、そのとき使った組(llm_chosen)を持つ。確認と送信は同じ組から作る(REQ-265 §3)
            runner = partial(analyze_screen, outcome=basis[2], max_total_diffs=total)
        started = self._start_streaming(
            stream,
            inp,
            request,
            approved,
            None,
            RUN_APPROVED,
            runner=runner,
            destination=destination,
            max_total_diffs=total,
            sink=sink,
            first_request=first_request,
            ask=ask,
        )
        if started and pending.others is not None and plan.send is not None and plan.send.others is not None:
            # 答えが届いたら、足したタブを送信済みにする(_start が会話を消した後に持つ)
            self._others_flight = (plan.send.others, pending.others)
        if started and pending.notes is not None and pending.workdir is not None:
            # 作業フォルダの設定の接続先を確認で見て承認した。この窓の自動送信は、同じ接続先なら確認なしに送る(ADR-0035 の追記)
            self._workdir_destination_ok = pending.workdir
        return self._ok(), started

    def _reread_before_send(
        self, confirmed: SendBasis | None, title: str = BATCH_NOT_SENT_TITLE
    ) -> tuple[SendBasis | None, dict[str, Any] | None]:
        """ロックの中で呼ぶ。承認した送信の直前に設定を読み直し、確認を出したときの値と比べる(REQ-371 / ADR-0245 決定1)。

        返すのは (今の値, 返す値)。送ってよい(プロファイルと上限が同じ。秘密の語が違うときは呼ぶ側が送る文を作り直して確かめる)なら
        (今の値, None)。送らないなら (None, 知らせを付けた返す値)。確認の値を持っていない(起きないはずの形)ときも送らない。
        設定を読めないときは、今の「AI の設定を読めません」の題で理由を出す。AI は呼ばない。
        """
        if confirmed is None:
            return None, self._ok()
        try:
            now = current_send_basis(**self._where)
        except SettingsError as exc:
            return None, self._ok(notice=self._notice(str(exc), COMPARE_LLM_SETTINGS_TITLE))
        kind = basis_change(confirmed, now)
        if kind in ("profile", "limits"):
            return None, self._ok(notice=self._notice(REREAD_NOT_SENT[kind], title))
        return now, None

    def _check_rebuilt_first(
        self,
        plan: LlmPlan,
        held: tuple[ScreenInput, CompareRequest, Any],
        request: CompareRequest,
        ask: _AskMeta | None,
        total: int,
        shown: Any,
        words: tuple[str, ...],
    ) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。秘密の語が変わったとき、最初の解析の送る文を今の語で作り直して確認の文と比べる(REQ-371 §3)。

        送ってよければ None。送らないなら知らせを付けた返す値(AI は呼ばない)。
        打った質問・指示は空と長さだけを確かめ直す(秘密語では止めない。ADR-0287)。
        作り直しは承認で使うのと同じ工程(送らない1回目を、持っている結果から。比較はやり直さない)で、確認の文と 1 字でも違えば送らない。
        """
        refused: str | None = None
        if plan.first.question is not None:
            refused = check_typed_text(plan.first.question)
        elif plan.first.extra_instruction is not None:
            refused = check_typed_text(plan.first.extra_instruction)
        if refused is not None:
            return self._follow_up_notice(follow_up_refused(refused, MAX_QUESTION_CHARS))
        try:
            probe = dataclasses.replace(plan.first, extra_secret_words=tuple(words), on_prompt_parts=None, on_others=None)
            if ask is not None and ask.holder is not None:
                rebuilt = analyze_pair_screen(request, outcome=held[2], llm=probe, position=ask.holder[0])
                analysis = rebuilt.pairs[ask.holder[0]].outcome.llm
            else:
                rebuilt = analyze_screen(request, outcome=held[2], llm=probe, max_total_diffs=total)
                analysis = rebuilt.llm
            same = analysis is not None and analysis.payload is not None and analysis.payload == shown.payload
        except Exception:  # noqa: BLE001 - 作り直せないときも、送らない(文面は出さない)
            same = False
        if not same:
            return self._ok(notice=self._notice(REREAD_NOT_SENT["secret_words"], BATCH_NOT_SENT_TITLE))
        return None

    def _prompt_limit_changed_reply(self, title: str) -> dict[str, Any]:
        """ロックの中で呼ぶ。送る文全体の上限が確認の後に下がり、承認した文が収まらないときの返す値(ADR-0259 決定7)。"""
        return self._ok(notice=self._notice(REREAD_NOT_SENT["prompt_chars"], title))

    def _check_edited_parts(
        self,
        plan: LlmPlan,
        parts: PromptParts,
        edits: tuple[str, ...],
        words: tuple[str, ...],
        confirmed: SendBasis,
        now: SendBasis,
    ) -> str | dict[str, Any]:
        """ロックの中で呼ぶ。直した部分を確かめる(REQ-266 §3・REQ-431 §4)。送ってよければ直した後の送る文、送れないなら返す値(知らせ)。

        edits は直せる部分(指示・質問・差分・全文)すべての文の並び。数が合わない・文字列でないときは何も知らせず送らない。
        直した後の文が今の設定の上限(now.max_prompt_chars)を超えれば、打った文が長すぎるときと同じ知らせ
        (上限が確認の後に下がったためなら、決まった文。ADR-0259 決定7)。
        指示の部分か質問の部分を直したときだけ、指示と質問の部分(直した部分だけでなく全体)を、追加の質問と同じ
        check_typed_text(空と長さだけ。ADR-0287)で確かめる。差分・全文だけを直したときは、長さの上限だけを見る。
        ★ 差分・全文の部分は、マスキングの判定にも check_typed_text にも通さず、打ったまま送る(ADR-0284 決定3。決定者が選んだ)。
        ★ 長さの上限だけは追加の質問の 1 つの上限(4,000 字)ではなく、送る文全体の上限で見る(最初から入っている
        指示文だけで 4,000 字に近く、前提と追加の指示を足すと必ず超えるため。判断の記録 1)。断ったときは理由の種類だけを出す(中身は出さない)。
        """
        try:
            text = parts.compose(edits)
            checked = parts.checked_texts(edits)
        except ValueError:
            return self._ok()
        if prompt_limit_lowered(confirmed, now, len(text)):
            return self._prompt_limit_changed_reply(BATCH_NOT_SENT_TITLE)
        limit = now.max_prompt_chars
        if prompt_too_long(text, limit):
            return self._follow_up_notice(with_prompt_limit_hint(instruction_too_long(limit)))
        if checked != parts.checked_texts(parts.editables):
            # 指示か質問の部分を直したときだけ確かめる(差分・全文だけを直したときは、確認に出した指示と質問を確かめ直さない。
            # 利用者のひな形が `{{diff}}` だけなど、指示の部分が空や、元から check_typed_text に断られる形でも、差分だけは直して送れる)
            refused = check_typed_text("\n".join(checked), max_chars=limit)
            if refused is not None:
                return self._follow_up_notice(prompt_refused_text(refused, limit))
        return text

    def _answer_follow_up_preview(self, yes: bool) -> tuple[dict[str, Any], bool]:
        """ロックの中で呼ぶ。追加の質問で全文を送る前の確認の答え(ADR-0158 決定6)。答えたら確認(と質問の文)を消す。

        「送信する」で、質問できる状態のままで、結果・組・やり取りが確認を出したときと同じなら、確認に出した文のまま送り、
        その組の全文を確かめた印を付ける(同じやり取りの間は確かめ直さない)。「送信しない」は消すだけ(送らない)。
        返すのは (返す値, 始めたか)。
        """
        pending = self._pending.take_follow_up()  # 確認を出したときの設定の値(REQ-371)も一緒に渡り、消える
        assert pending is not None
        prompt, question, client, last = pending.prompt, pending.question, pending.client, pending.last
        pair, epoch, words = pending.pair, pending.epoch, pending.words
        if not yes or self._closing or not self._can_ask():
            return self._ok(), False
        if self._result_key() is not last or self._pair != pair or self._follow_up_epoch != epoch:
            return self._ok(), False  # 確認を出した後に結果・組・やり取りが変わった。送らない
        # 送る直前に設定を読み直して、確認を出したときと比べる(REQ-371 / ADR-0245 決定1)。違えば送らない
        confirmed = pending.settings_basis
        now, reply = self._reread_before_send(confirmed, COMPARE_FOLLOW_UP_NOTICE_TITLE)
        if reply is not None:
            return reply, False
        assert confirmed is not None and now is not None
        if prompt_limit_lowered(confirmed, now, len(prompt)):
            # 上限が確認のときより下がり、承認した文がその値を超える。送らない(ADR-0259 決定7)
            return self._prompt_limit_changed_reply(COMPARE_FOLLOW_UP_NOTICE_TITLE), False
        if basis_change(confirmed, now) == "secret_words":
            # 今の秘密の語で、送る文を追加の質問と同じ道で作り直す。1 字でも違えば送らない
            # 作り直しは、確認の文と同じになるかを見るだけ(上限では断らない)。長さは上の prompt_limit_lowered が見る
            # 選んだページだけの PDF の対応の 1 行は、確認で見せたファイルのもの(REQ-438)
            note = _pages_note(pending.files)
            if pending.added is not None:
                rebuilt_words = self._check_rebuilt_added(prompt, question, now.secret_words, pending.added, note)
            else:
                rebuilt_words = self._check_rebuilt_follow_up(prompt, question, now.secret_words, MAX_MAX_PROMPT_CHARS, note)
            if isinstance(rebuilt_words, dict):
                return rebuilt_words, False
            words = rebuilt_words
        # 今の添付の並びから、確認のときと同じ送り先で選び直す。渡すファイルの SHA-256 の並びが確認で見せた並びと 1 つでも違えば送らない
        # (確認の後に添付を足す・外す・中身を変えた。REQ-412 / ADR-0276 決定5)
        # (100 ページを超える PDF は、確認のときと同じ差分の材料と質問で選び直す。REQ-438)
        added_body = pending.added.turn.body if pending.added is not None and pending.added.source is not None else None
        added_picks = pending.added.picks if pending.added is not None else ()
        selected = self._follow_up_files(pending.target, client, self._follow_up_pick(added_body, question, added_picks))
        if attachment_digests(selected.files) != pending.shown:
            return self._follow_up_notice(FOLLOW_UP_ATTACH_CHANGED), False
        if not self._send_follow_up(client, prompt, question, last, words, selected.files, pending.added):
            return self._ok(), False  # 一括比較が走っている
        if pending.full_text:
            self._full_text_confirmed.add(pair)  # 全文を確かめたときだけ(添付だけが理由の確認では、全文は確かめていない)
        return self._ok(), True

    def _check_rebuilt_follow_up(
        self,
        prompt: str,
        question: str,
        secret_words: tuple[str, ...],
        max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS,
        pages_note: str | None = None,
    ) -> tuple[str, ...] | dict[str, Any]:
        """ロックの中で呼ぶ。秘密の語が変わったとき、追加の質問で全文を送る文を今の語で作り直して確認の文と比べる(REQ-371 §3)。

        送ってよければ、送るときに使う秘密の語(最初に送ったときの語と今の語を合わせたもの。_ask_follow_up と同じ)。
        送らないなら知らせを付けた返す値。作り直しは _ask_follow_up と同じ順(質問の確かめ → 全文の節 → 文を組む)で、
        確認の文と 1 字でも違えば送らない(作った全文の節は _after_sections に入れない)。
        """
        from driftpilot.llm_analyzer.masking import normalize_words
        refused_reply = self._follow_up_notice(REREAD_NOT_SENT["secret_words"])
        first = self._first_answer()
        if first is None or first.payload is None:
            return refused_reply
        try:
            words = normalize_words([*(first.secret_words or ()), *secret_words])
            refused = check_typed_text(question)
            if refused is not None:
                return self._follow_up_notice(follow_up_refused(refused, MAX_QUESTION_CHARS))
            built = self._build_full_section(first, secret_words, max_prompt_chars)
            if not isinstance(built, AfterText):
                return refused_reply
            base = with_after_text(first.payload, built)
            rebuilt = build_follow_up(base, self._follow_up_turns(first), question, full_text=True, pages_note=pages_note)
            same = rebuilt == prompt
        except Exception:  # noqa: BLE001 - 作り直せないときも、送らない(文面は出さない)
            return refused_reply
        return words if same else refused_reply

    # --- まとめての比較の一覧(REQ-122 §2) ---

    def _select_pair(self, form: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            mv = self._mview
            if mv is None or self._closing:
                return self._ok()
            if not _is_index(index, len(mv.entries)):
                raise _BadRequest
            if index != self._pair:
                # AI の答えと追加の質問のやり取りは全体で1つ(ADR-0152 決定3)。行を選び直しても、やり取りと途中の答えは消さない。
                # 待っている全文の確認は前の組の全文なので送らない(全文の確認は組ごと。ADR-0152 決定10)
                self._pending.clear_follow_up()
                if index != self._pair:
                    self._shown_row = None  # 組を選び直したら、1 行だけの対象は消える(行の番号は組ごと。REQ-366 §6)
                self._pair = index
                self._reveal_pair()
                self._show_pair()
                # 行に合うタブを開く(ADR-0152 決定8。相手なし・1回だけの行は今のタブのまま)
                tab = pair_tab(mv.entries[index].outcome)
                if tab is not None:
                    self._tab = tab
                    self._tab_revision += 1
            return self._ok()

    def _send_editable(self) -> bool:
        """ロックの中で呼ぶ。「AI に送る」のチェックを変えられるか(REQ-265 §2)。

        まとめて比べた結果(開いた保存の結果ではない)があり、比較中・送信中・質問中でなく、閉じている途中でなく、
        送る前の確認を待っておらず、一括比較が門を持っておらず、入力が比較したときと同じ。
        """
        return (
            self._multi is not None
            and self._opened is None
            and not self._busy()
            and not self._closing
            and not self._pending.analysis_waiting
            and not self._session.batch_running(self)
            and self._input_unchanged()
        )

    def _set_send_pair(self, form: Any, index: Any, checked: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            mv = self._mview
            if not isinstance(checked, bool) or not isinstance(index, int) or isinstance(index, bool):
                raise _BadRequest
            if mv is None:
                return self._ok()
            if not _is_index(index, len(mv.entries)):
                raise _BadRequest
            if self._send_editable() and index in self._send_candidates:
                self._send_pairs = self._send_pairs | {index} if checked else self._send_pairs - {index}
            return self._ok()

    def _group_at(self, group: Any) -> DeviceGroup | None:
        """ロックの中で呼ぶ。機器の見出しの番号(tree.groups の位置)から見出しを返す。番号が整数でない・範囲の外なら _BadRequest。
        複数の機器のログの一覧が無ければ None(何もしない)。"""
        mv = self._mview
        if mv is None or not mv.devices:
            if isinstance(group, bool) or not isinstance(group, int):
                raise _BadRequest
            return None
        groups, _names = self._tree_parts(mv)
        if not _is_index(group, len(groups)):
            raise _BadRequest
        return groups[group]

    def _set_device_open(self, form: Any, group: Any, open_: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(open_, bool):
                raise _BadRequest
            found = self._group_at(group)
            if found is not None:
                if open_:
                    self._collapsed.discard(found.device)
                else:
                    self._collapsed.add(found.device)
            return self._ok()

    def _set_send_device(self, form: Any, group: Any, checked: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(checked, bool):
                raise _BadRequest
            found = self._group_at(group)
            if found is not None and self._send_editable():
                rows = frozenset(found.rows) & frozenset(self._send_candidates)  # その機器の送れる行だけ
                self._send_pairs = self._send_pairs | rows if checked else self._send_pairs - rows
            return self._ok()

    def _set_send_all(self, form: Any, checked: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(checked, bool):
                raise _BadRequest
            if self._send_editable():
                self._send_pairs = frozenset(self._send_candidates) if checked else frozenset()
            return self._ok()

    # --- 組の手での選び直し(REQ-269) ---

    def _pairing_editable(self) -> bool:
        """ロックの中で呼ぶ。「相手を選ぶ…」「組を外す」を押せるか。

        「AI に送る」のチェックを変えられる場面(_send_editable)で、1つのログの中で組にした結果でないとき。
        """
        return self._send_editable() and self._multi is not None and not self._multi[2].single_log

    def _pairing_view(self) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。view の multi.pairing。まとめて比べた結果でないとき(開いた保存の結果)と、1つのログの中で組にした
        ときは None(ボタンを出さない)。ほかは {choose, unpair}(選んでいる行が相手なし・エラーの出力なら choose、組なら unpair を押せるか)。
        """
        if self._multi is None or self._opened is not None or self._multi[2].single_log:
            return None
        editable = self._pairing_editable()
        target = row_target(self._multi[2], self._pair)
        kind = target[0] if target is not None else None
        return {"choose": editable and kind == "segment", "unpair": editable and kind == "pair"}

    def _forget_answer(self) -> None:
        """ロックの中で呼ぶ。組を選び直したとき、前の AI の答えにつながるものを消す(REQ-269 §3)。

        追加の質問のやり取り・途中の答え・考え・API のエラーの文・最初の依頼の文・送り先の記録・「差分＋全文を送る」。
        答えが指している組の位置(llm_pairs)が、選び直した後の組とずれるため。新しく比較を始めたときと同じ消し方にそろえる。
        """
        self._clear_follow_up()
        self._answer_target = None
        self._answer_row = None
        self._answer_shape = None
        self._llm_holder = None
        self._sent_profiles = {}
        self._sent_name_only = False
        self._destination_confirm = None
        self._first_full_text = {}
        self._full_text = False
        self._send_masked = True  # 秘密語は伏せるに戻す(ADR-0270 決定2)
        self._first_masked = True
        self._llm_notes = []
        self._llm_text = None
        self._llm_copy = None

    def _partner_choices(self, index: Any) -> dict[str, Any]:
        with self._lock:
            mv = self._mview
            if mv is None:
                return self._ok(partners=None)
            if not _is_index(index, len(mv.entries)):
                raise _BadRequest
            if not self._pairing_editable():
                return self._ok(partners=None)
            assert self._multi is not None
            _inp, request, outcome = self._multi
            listed = model_partner_choices(request, outcome, index)
            if listed is None:
                return self._ok(partners=None)
            return self._ok(
                partners={
                    "title": listed.title,
                    "prompt": listed.prompt,
                    "choices": [{"number": c.number, "label": c.label, "state": c.state} for c in listed.choices],
                }
            )

    def _choose_partner(self, form: Any, index: Any, number: Any) -> dict[str, Any]:
        started = False
        with self._lock:
            self._take(form)
            for value in (index, number):
                if isinstance(value, bool) or not isinstance(value, int):
                    raise _BadRequest
            mv = self._mview
            if mv is None:
                return self._ok()
            if not _is_index(index, len(mv.entries)):
                raise _BadRequest
            if not self._pairing_editable():
                return self._ok()
            assert self._multi is not None
            inp, request, outcome = self._multi
            # 組を選んで聞いた答えは、組み直しの土台に残さない(その組の llm を聞く前に戻す。保存・出力に入れない。REQ-312 §4.3)。
            # self._multi は組み直しが終わるまで変えない(中止・失敗では前の結果と答えを残す)
            outcome = self._restored(outcome)
            target = row_target(outcome, index)
            if target is None or target[0] != "segment":
                return self._ok()
            listed = model_partner_choices(request, outcome, index)
            assert listed is not None
            if number not in {c.number for c in listed.choices}:
                raise _BadRequest
            _kind, side, own, _is_error = target
            before_number, after_number = (own, number) if side == "before" else (number, own)
            # 前の AI の答えにつながるものは、ここでは消さない(中止・失敗では前の結果と答えを残すため)。
            # 結果を入れ替えるとき(_done_multi)に消す。追加の質問のやり取りと最初の依頼の文は _start が今までどおり消す
            self._pairing_carry = (outcome, self._send_pairs, (before_number, after_number))
            started = self._start(
                inp,
                request,
                None,
                None,
                RUN_PAIRING,
                runner=partial(
                    pair_by_hand_screen, outcome=outcome, before_number=before_number, after_number=after_number
                ),
            )
            if not started:
                self._pairing_carry = None
            result = self._ok()
        if started:
            self._session.gate_changed(self)
        return result

    def _unpair(self, form: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if isinstance(index, bool) or not isinstance(index, int):
                raise _BadRequest
            mv = self._mview
            if mv is None:
                return self._ok()
            if not _is_index(index, len(mv.entries)):
                raise _BadRequest
            if not self._pairing_editable():
                return self._ok()
            assert self._multi is not None
            inp, request, outcome = self._multi
            outcome = self._restored(outcome)  # 組を選んで聞いた答えを外した土台から外す(REQ-312 §4.3)
            target = row_target(outcome, index)
            if target is None or target[0] != "pair":
                return self._ok()
            removed = outcome.pairs[target[1]]
            new = unpair_screen(request, outcome, target[1])  # 比べない
            # 外した組の変更前の側の区間の行を、状態を書き換える前に探す(見つからなければ何も変えない)
            rest = multi_rest(new)
            slot = next(
                (k for k, (u, _error) in enumerate(rest) if u.side == "before" and u.segment.number == removed.before_number),
                None,
            )
            if slot is None:
                return self._ok()
            self._forget_answer()
            self._multi = (inp, request, new)
            self._state_summary.rebuild(new)  # 読み直さず、まとめだけを作り直す(REQ-407)
            self._send_candidates = tuple(whole_candidates(new))
            self._send_pairs = carry_send_checks(outcome, self._send_pairs, new, None)
            self._show_multi(inp, multi_view(new), keep=True, reveal=False)
            # 外した組の変更前の側の区間の行を選ぶ(タブは変えない)
            self._pair = len(new.pairs) + slot
            self._reveal_pair()
            self._shown_row = None
            self._show_pair()
            self._refresh_save()
            return self._ok()

    # --- 比べる対象から外す・戻す(REQ-367 §4) ---

    def _exclude_editable(self) -> bool:
        """ロックの中で呼ぶ。区間を外す・戻すを押せるか。「AI に送る」のチェックを変えられる場面(_send_editable)と同じ。

        まとめて比べた結果があり、開いた保存の結果でなく、比較中・送信中でない。
        """
        return self._multi is not None and self._send_editable()

    def _exclude_view(self) -> dict[str, Any]:
        """ロックの中で呼ぶ。view の multi に足す、外した区間の欄(REQ-367 §4)。

        excluded は外した区間の名前の並び(外した順。一覧の行と同じ決まりの名前)、exclude は外せる行が 1 つでもあるか、
        exclude_rows は一覧の行ごとに外せるか(最後の1行は外せない)、restore は「戻す」を押せるか。
        """
        if self._multi is None:
            return {"excluded": [], "exclude": False, "exclude_rows": [], "restore": False}
        outcome = self._multi[2]
        editable = self._exclude_editable()
        rows = [editable and ok for ok in exclude_rows(outcome)]  # 行数に比例する時間で決める
        return {
            "excluded": [{"name": name} for name in excluded_names(outcome)],
            "exclude": any(rows),
            "exclude_rows": rows,
            "restore": editable,
        }

    def _exclude_row(self, form: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if isinstance(index, bool) or not isinstance(index, int):
                raise _BadRequest
            mv = self._mview
            if mv is None:
                return self._ok()
            if not _is_index(index, len(mv.entries)):
                raise _BadRequest
            if not self._exclude_editable():
                return self._ok()
            assert self._multi is not None
            inp, request, outcome = self._multi
            outcome = self._restored(outcome)  # 組を選んで聞いた答えを外した土台から外す(組を外すと同じ。REQ-312 §4.3)
            try:
                new = exclude_screen(outcome, index)  # 比べない
            except ValueError:
                return self._ok()  # 最後の1行など。何も変えない
            self._forget_answer()
            self._multi = (inp, request, new)
            self._state_summary.rebuild(new)  # 読み直さず、まとめだけを作り直す(REQ-407)
            self._send_candidates = tuple(whole_candidates(new))
            self._send_pairs = carry_send_checks(outcome, self._send_pairs, new, None)
            self._show_multi(inp, multi_view(new), keep=True, reveal=False)
            # 同じ位置の行(最後なら 1 つ上)を選ぶ。タブは変えない
            self._pair = min(index, len(new.pairs) + len(multi_rest(new)) - 1)
            self._reveal_pair()
            self._shown_row = None
            self._show_pair()
            self._refresh_save()
            return self._ok()

    def _restore_excluded(self, form: Any, k: Any) -> dict[str, Any]:
        started = False
        with self._lock:
            self._take(form)
            if isinstance(k, bool) or not isinstance(k, int):
                raise _BadRequest
            if self._multi is None:
                return self._ok()
            inp, request, outcome = self._multi
            if not _is_index(k, len(outcome.excluded)):
                raise _BadRequest
            if not self._exclude_editable():
                return self._ok()
            outcome = self._restored(outcome)
            target = outcome.excluded[k]
            if isinstance(target, Unpaired):
                # 区間は比べずに、その場で戻して、その行を選ぶ
                new = restore_screen(request, outcome=outcome, k=k)
                # 戻した区間の行を、状態を書き換える前に探す(見つからなければ何も変えない)
                rest = multi_rest(new)
                slot = next(
                    (
                        n
                        for n, (u, _error) in enumerate(rest)
                        if u.side == target.side and u.segment.number == target.segment.number
                    ),
                    None,
                )
                if slot is None:
                    return self._ok()
                self._forget_answer()
                self._multi = (inp, request, new)
                self._state_summary.rebuild(new)  # 読み直さず、まとめだけを作り直す(REQ-407)
                self._send_candidates = tuple(whole_candidates(new))
                self._send_pairs = carry_send_checks(outcome, self._send_pairs, new, None)
                self._show_multi(inp, multi_view(new), keep=True, reveal=False)
                self._pair = len(new.pairs) + slot
                self._reveal_pair()
                self._shown_row = None
                self._show_pair()
                self._refresh_save()
                result = self._ok()
            else:
                # 組は、手で組にする回(RUN_PAIRING)と同じ道で、その1組だけ比べ直す。終わったら(_done_multi)その組を選ぶ
                key = (target.before_number, target.after_number)
                self._pairing_carry = (outcome, self._send_pairs, key)
                started = self._start(
                    inp,
                    request,
                    None,
                    None,
                    RUN_PAIRING,
                    runner=partial(restore_screen, outcome=outcome, k=k),
                )
                if not started:
                    self._pairing_carry = None
                result = self._ok()
        if started:
            self._session.gate_changed(self)
        return result

    # --- 比べない列(REQ-367 §3) ---

    def _change_skip(self, columns: tuple[str, ...]) -> tuple[dict[str, Any] | None, bool, _Reread | None]:
        """ロックの中で呼ぶ。比べない列を columns にして、変わっていれば欄を変えたときと同じ扱いにする。返すのは (知らせ, 始めたか, 読み直しの予定)。

        自動の比較がオンなら比べ直す(_form_changed と同じ。オフなら「入力か設定を変えました」の状態の文のまま)。保存はしない。
        """
        previous = self._settings_key()
        self._skip_columns = columns
        self._drop_handed_if_changed(previous)
        self._refresh_save()
        if self._opened_saved is None and not self._input_unchanged():
            self._clear_follow_up()
            self._reset_shown()
        if self._settings_key() != previous:
            return self._auto_begin()
        return None, False, None

    def _skip_column(self, form: Any, name: Any) -> dict[str, Any]:
        started = False
        plan: _Reread | None = None
        with self._lock:
            self._take(form)
            if not isinstance(name, str) or _SKIP_COLUMN_NAME.fullmatch(name) is None:
                raise _BadRequest
            upper = name.upper()
            if upper in self._skip_columns:
                return self._ok(skip_column="duplicate")
            if len(self._skip_columns) >= SKIP_COLUMN_MAX:
                return self._ok(skip_column="full")
            notice, started, plan = self._change_skip((*self._skip_columns, upper))
            if plan is None:
                result = self._ok(skip_column="added", **({"notice": notice} if notice is not None else {}))
        if plan is not None:
            notice, started = self._begin_after_read(plan)  # ファイルから選んだ側を、ロックの外で読み直してから比べ始める(ADR-0261)
            with self._lock:
                result = self._ok(skip_column="added", **({"notice": notice} if notice is not None else {}))
        if started:
            self._session.gate_changed(self)
        return result

    def _unskip_column(self, form: Any, name: Any) -> dict[str, Any]:
        started = False
        plan: _Reread | None = None
        with self._lock:
            self._take(form)
            if not isinstance(name, str) or _SKIP_COLUMN_NAME.fullmatch(name) is None:
                raise _BadRequest
            upper = name.upper()
            if upper not in self._skip_columns:
                return self._ok()
            notice, started, plan = self._change_skip(tuple(c for c in self._skip_columns if c != upper))
            if plan is None:
                result = self._reply(notice)
        if plan is not None:
            notice, started = self._begin_after_read(plan)
            with self._lock:
                result = self._reply(notice)
        if started:
            self._session.gate_changed(self)
        return result

    # --- 元の行(REQ-367 §2) ---

    def _can_find_source(self) -> bool:
        """ロックの中で呼ぶ。構造化比較の行から元の行を探せるか(表示中の結果に単純比較の結果があるとき。保存した結果を開いたときも同じ)。"""
        return self._outcome is not None and self._outcome.find_source is not None

    def _structured_source(self, form: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if isinstance(index, bool) or not isinstance(index, int):
                raise _BadRequest
            row = None
            if self._outcome is not None and self._outcome.find_source is not None:
                # 表示中の組の結果と、result で渡したのと同じ単純比較の行(raw_rows)から探す
                row = self._outcome.find_source(index)
            return self._ok(source={"row": row})

    def _select_new_pair(self, outcome: MultiCompareOutcome, key: tuple[int, int]) -> None:
        """ロックの中で呼ぶ。手で作った組の行を選び、今の決まり(pair_tab)でタブを開く。"""
        mv = self._mview
        assert mv is not None
        position = next(
            (k for k, p in enumerate(outcome.pairs) if (p.before_number, p.after_number) == key), None
        )
        if position is None:
            self._reveal_pair()  # 選び直せなかったときは、今選んでいる行が隠れないようにする
            return
        self._pair = position
        self._reveal_pair()
        self._shown_row = None
        self._show_pair()
        tab = pair_tab(mv.entries[position].outcome)
        if tab is not None:
            self._tab = tab
            self._tab_revision += 1

    def _send_view(self, mv: MultiView) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。一覧の「AI に送る」のチェックの状態(REQ-265)。まとめて比べた結果だけ。開いた保存の結果では None(列を出さない)。

        rows は行ごとに True(チェック)・False(外している)・None(送れない組・相手なしの行。押せない)。
        """
        if self._multi is None:
            return None
        candidates = set(self._send_candidates)
        rows = [(index in self._send_pairs) if index in candidates else None for index in range(len(mv.entries))]
        return {"rows": rows, "enabled": self._send_editable()}

    # --- 追加の質問(REQ-118 / ADR-0081) ---

    def _follow_up_notice(self, body: str) -> dict[str, Any]:
        return self._ok(notice=self._notice(body, COMPARE_FOLLOW_UP_NOTICE_TITLE))

    def _ask_follow_up(self, form: Any, question: Any, confirm: Any) -> dict[str, Any]:
        from driftpilot.llm_analyzer.masking import normalize_words
        self._collect_others()
        with self._lock:
            self._take(form)
            if not isinstance(question, str):
                raise _BadRequest
            if confirm is not None and (isinstance(confirm, bool) or not isinstance(confirm, int)):
                raise _BadRequest
            self._pending.clear_follow_up()  # 待っている全文の確認は、新しい質問で置き換える
            if not self._can_ask():
                return self._ok()
            if not self._follow_up_target_ok():
                return self._ok()  # 表示の対象が今の答えと違う(画面は ask_shown を呼ぶ。REQ-312 §4.1)
            self._sync_others()
            if self._others.pending(first=False):
                return self._ask_added(question, None, confirm)  # ほかのタブを足して続ける(REQ-449 §6)
            loaded = self._load_plan()  # 質問のたびに設定を読む(作業フォルダの注記は書き換えない)
            if isinstance(loaded, str):
                return self._ok(notice=self._notice(loaded, COMPARE_LLM_SETTINGS_TITLE))
            plan, _notes, settings = loaded
            if plan.send is None or plan.send.client is None:
                return self._follow_up_notice(follow_up_unavailable(plan.first.unavailable))
            first = self._first_answer()  # まとめて比べたときは、選んでいる組の AI 解析(REQ-122 §4)
            assert first is not None and first.payload is not None and self._result_key() is not None
            # 秘密の語は、最初に送ったときの語と今の設定の語の両方(比較のときと同じ判定。ADR-0081 決定4)
            words = normalize_words([*(first.secret_words or ()), *plan.send.extra_secret_words])
            refused = check_typed_text(question)
            if refused is not None:
                return self._follow_up_notice(follow_up_refused(refused, MAX_QUESTION_CHARS))
            # 渡すファイルと送らない添付を選ぶ(会話の間は同じ添付を毎回渡し、外したら次から渡さない。REQ-412 / ADR-0276 決定4)。
            # 100 ページを超える PDF は、最初に送った差分の行と今の質問で選び直し、対応の 1 行を送る文に足す(REQ-438 / ADR-0288 決定4)
            client, last = plan.send.client, self._result_key()
            target = plan.send.attachment_target
            selected = self._follow_up_files(target, client, self._follow_up_pick(None, question))
            pages_note = _pages_note(selected.files)
            confirmed = True
            if self._full_text and self._full_text_state()[0]:
                # 「差分＋全文を送る」(ADR-0158 決定6・7)。最初の解析で全文を送っていれば、その文にもう入っている(足さない)
                pair = self._pair
                if self._first_full_text.get(pair):
                    base = first.payload
                else:
                    limit = plan.send.max_prompt_chars  # 質問のたびに読んだ設定の値(ADR-0259 決定3)
                    section = self._full_section(first, plan.send.extra_secret_words, limit)
                    if section == REBUILD_MISMATCH:
                        return self._follow_up_notice(COMPARE_FULL_TEXT_MISMATCH)
                    if section == REBUILD_TOO_LONG:
                        return self._follow_up_notice(with_prompt_limit_hint(full_text_too_long(full_text_limit(limit))))
                    assert isinstance(section, AfterText)
                    base = with_after_text(first.payload, section)  # 全文の節は最初に送った文の直後
                    confirmed = pair in self._full_text_confirmed
                prompt = build_follow_up(base, self._follow_up_turns(first), question, full_text=True, pages_note=pages_note)
            else:
                # 会話にほかのタブの全文を足していれば、終わりの文は全文にも触れる(REQ-449)
                prompt = build_follow_up(
                    first.payload,
                    self._follow_up_turns(first),
                    question,
                    full_text=self._others.sent_full_chars > 0,
                    pages_note=pages_note,
                )
            if prompt_too_long(prompt, plan.send.max_prompt_chars):
                # 古いやり取りは落とさない
                return self._follow_up_notice(with_prompt_limit_hint(follow_up_too_long(plan.send.max_prompt_chars)))
            # 保存に送ったときの伏せる語が無い開いた結果は、送る前に1回だけ確かめる(ADR-0179 決定3)。
            # 確かめに答えた番号は、送り先の確かめには使わない(confirm を None に戻す)
            words_confirm, confirm = self._saved_words_check(first, confirm)
            if words_confirm is not None:
                return self._ok(confirm=words_confirm)  # 「はい」で呼び直すまで送らない
            asking_confirm = self._destination_check(destination_of(settings), confirm)
            if asking_confirm is not None:
                return self._ok(confirm=asking_confirm)  # 送り先が変わった。「はい」で呼び直すまで送らない
            if not confirmed or selected.needs_confirm:
                # まだ確かめていない全文・まだ確認で見せていない添付は送らずに、送信前の確認を出す(ADR-0081 決定3 の例外。ADR-0158 決定6)。
                # 質問の文は確認を待っている間だけ持つ。添付だけが理由のときは、全文の帯を出さない
                self._pending.hold_follow_up(
                    self._next_serial(),
                    prompt,
                    question,
                    client,
                    last,
                    self._pair,
                    self._follow_up_epoch,
                    words,
                    settings=settings,  # 確認を出したときの設定の値も組で持つ(REQ-371)
                    files=selected.files,
                    refused=selected.refused,
                    full_text=not confirmed,
                    target=target,
                )
                return self._ok()
            if not self._send_follow_up(client, prompt, question, last, words, selected.files):
                return self._ok()  # 一括比較が走っている
            result = self._ok()
        self._session.gate_changed(self)
        return result

    def _follow_up_pick(
        self, added_body: str | None, question: str | None, added_lines: tuple[str, ...] = ()
    ) -> PickSource | None:
        """ロックの中で呼ぶ。続けての質問で、100 ページを超える PDF のページを選び直す材料(ADR-0288 決定4。REQ-438)。

        差分の行は、表示中の差分への質問なら足した差分(added_body の変わった行と、同じ範囲の単純比較の行 added_lines)、
        そうでなければ最初に送った差分の行。質問は今の質問。
        添付が無いときは None。
        """
        if len(self._attachments) == 0:
            return None
        if added_body is not None:
            lines = (*added_lines, *pick_body_lines(added_body))
        else:
            first = self._attachments.first_source
            lines = first.diff_lines if first is not None else ()
        return PickSource(lines, question)

    def _follow_up_files(
        self, target: str | None, client: LLMClient, pick_from: PickSource | None = None
    ) -> FollowUpAttachments:
        """ロックの中で呼ぶ。続けての質問で渡すファイルと送らない添付を、今の添付の並びから選ぶ(REQ-411 の follow_up_attachments)。

        最初の文に入った文字の添付は何もしない(送る文に入ったまま)。入っていない文字の添付は送る文に足さず、「次の新しい質問から送ります」で返す。
        確認で見せていないファイルがあれば needs_confirm が真(送る前の確認を出す)。
        """
        selected = follow_up_attachments(
            self._attachments.items(),
            target,
            accepts_files=accepts_files(client),
            first_texts=self._attachments.first_texts,
            confirmed=self._attachments.shown,
            pick_from=pick_from,
        )
        if pick_from is not None:
            self._attachments.record_selection(selected.files, selected.refused)  # 続けての質問で選んだ結果も一覧の状態に入れる(確認と食い違わない。REQ-438)
        return selected

    def _send_follow_up(
        self,
        client: LLMClient,
        prompt: str,
        question: str,
        last: object,
        words: tuple[str, ...] = (),
        files: tuple[Attachment, ...] = (),
        added: _AddedPending | None = None,
    ) -> bool:
        """ロックの中で呼ぶ。門を取れたら、質問を送るスレッドを始めて True。送る文と質問はスレッドの関数のローカル変数だけ。

        added は会話に足す差分(REQ-434)。答えが届いたとき、その質問の直前に足した差分として会話に入れる。

        words は質問を確かめた秘密の語(API が返したエラーの文をもう一度掃除するのに使う。ADR-0168 決定3)。
        files は毎回ファイルのまま渡す添付(REQ-412。あれば ask_with_attachments で送る。確認で見せたファイルとして覚える)。
        """
        ticket = self._session.enter_ai(self, self._send_is_cli())
        if ticket is None:
            return False  # 一括比較が走っている
        self._answer_progress.clear_partial()  # 次の送信では前の途中の答えを消す
        self._answer_progress.clear_thinking()  # 前の答えの考えも消す(ADR-0169 決定4)
        self._answer_progress.clear_api_error()  # 前の送信のエラーの文も消す
        self._failed = False
        stream = self._new_stream(TARGET_FOLLOW_UP)

        def run(asking: _Asking) -> None:
            self._ask_in_thread(asking, client, prompt, question, last, stream, words, files, added)

        self._attachments.add_shown(attachment_digests(files))  # 見せたファイルとして覚える(同じやり取りの間は見せ直さない)
        if files:
            # 伏せていない添付を渡した会話の印(REQ-423)。送る時点で立てる(答えが届かなくても、伏せる側に寄せる)
            self._follow_up_files_sent = True
        self._asking = _Asking(run, self._follow_up_epoch, self._status[0], self._pair)
        self._asking.ticket = ticket
        stream.asking = self._asking
        self._answer_progress.begin(stream)
        self._late_notice = None
        # AI の枠がまだ取れていなければ「AI の順番を待っています」(取れたら _ask_in_thread が「AI に質問しています」に戻す)
        self._status[0] = COMPARE_FOLLOW_UP_ASKING if ticket.granted else COMPARE_AI_QUEUED
        self._asking.start()
        return True

    def _rebuild_after_text(
        self, first: LlmAnalysis, extra_words: tuple[str, ...], max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS
    ) -> AfterText | str:
        """ロックの中で呼ぶ。選んでいる組の変更後の全文を、最初の送信と同じ入力・同じ順で作り直す(ADR-0158 決定7)。

        全文の上限は、そのとき読んだ設定の送る文全体の上限 max_prompt_chars から決める(ADR-0259 決定3)。

        まとめて比べたときは、全部の組をまとめた本文を新しい Masker で同じ順に作り直してから、選んでいる組の全文を作る
        (記号の番号を最初の送信とそろえる。ADR-0152 決定10)。

        最初の送信が表示中の差分への質問だったとき(_answer_shape がある。REQ-432)は、その送信と同じ絞り方・同じ送る差分の種類で
        作り直す。まとめて比べたときは、答えを入れた組(_llm_holder)が選んでいる組と同じときだけ、その組 1 つで作り直す
        (その組への最初の送信は、その組だけの差分で行ったため)。形が分からないとき(覚えた値が無いなど)は REBUILD_MISMATCH。
        """
        from driftpilot.core import llm_inputs
        shape = self._answer_shape
        if shape is not None and self._multi is not None and self._last is None:
            holder = self._llm_holder
            if holder is None or holder[0] != self._pair or not 0 <= holder[0] < len(self._multi[2].pairs):
                return REBUILD_MISMATCH
            pair = self._multi[2].pairs[holder[0]]
            return rebuild_after_text(
                structured=pair.outcome.structured,
                raw=pair.outcome.raw,
                show=pair.outcome.show,
                inputs=llm_inputs(pair.request, pair.outcome),
                first=first,
                extra_words=extra_words,
                max_full_text_chars=full_text_limit(max_prompt_chars),
                mask_secrets=self._first_masked,
                shape=shape,
            )
        if self._last is not None:
            _inp, request, outcome = self._last
        else:
            assert self._multi is not None
            # 送ったときと同じ組(チェックした組。REQ-265 §3)で作り直す
            positions, sections, unchanged = whole_sections(self._multi[2], self._multi[2].llm_chosen)
            if self._pair not in positions:
                return REBUILD_MISMATCH
            return rebuild_whole_after_text(
                sections=sections,
                unchanged=unchanged,
                selected=positions.index(self._pair),
                first=first,
                extra_words=extra_words,
                max_full_text_chars=full_text_limit(max_prompt_chars),
                mask_secrets=self._first_masked,
            )
        return rebuild_after_text(
            structured=outcome.structured,
            raw=outcome.raw,
            show=outcome.show,
            inputs=llm_inputs(request, outcome),
            first=first,
            extra_words=extra_words,
            max_full_text_chars=full_text_limit(max_prompt_chars),
            mask_secrets=self._first_masked,
            shape=shape,
        )

    # --- ほかのタブの比較(REQ-449 / ADR-0294 決定4・6〜8) ---

    def _set_others_open(self, form: Any, opened: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if type(opened) is not bool:
                raise _BadRequest
            self._others.open = opened  # 表示だけ。比較中・送信中でも変える
            return self._ok()

    def _set_other(self, form: Any, number: Any, checked: Any, full: bool) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if type(number) is not int or type(checked) is not bool:
                raise _BadRequest
            if self._closing or self._busy() or self._opened is not None or self._opened_saved is not None:
                return self._ok()  # 押せないときは変えない
            self._sync_others()
            (self._others.set_full if full else self._others.set_checked)(number, checked)
            return self._ok()

    def _other_row(self) -> TabRow:
        """このタブの写し(タブの入口が、ほかのタブへ配るときと送る直前に呼ぶ)。結果が同じ間は同じ物を返す。"""
        with self._lock:
            running = (RUN_COMPARE, RUN_HANDOFF, RUN_PAIRING)
            comparing = (self._waiting is not None and self._waiting.kind in running) or (
                self._worker is not None and self._run_kind in running
            )
            opened = self._opened is not None or self._opened_saved is not None
            inp = self._last_input()
            current = inp is not None and is_current(inp, self._current_input())
            key = (self._last, self._multi, self._pair, self._send_pairs, comparing, opened, current)
            cached = self._row_cache
            if cached is not None and cached[0][0] is key[0] and cached[0][1] is key[1] and cached[0][2:] == key[2:]:
                return cached[1]
            if opened:
                row = opened_row()
            elif comparing:
                row = comparing_row()
            elif not current or (self._last is None and self._multi is None):
                row = not_compared_row()
            elif self._last is not None:
                _inp, request, outcome = self._last
                row = single_row(request, outcome, _selected_command(outcome))
            else:
                assert self._multi is not None
                row = multi_row(
                    self._multi[2], self._send_pairs, self._pair, has_candidates=bool(self._send_candidates)
                )
            self._row_cache = (key, row)
            return row

    def _set_other_rows(self, revision: int, rows: tuple[tuple[int, str, TabRow], ...]) -> bool:
        """タブの入口が一覧の行を配る。ロックは取らない(2 つのタブのロックを同時に持たない)。変わっていれば True。"""
        old_revision, old = self._others_inbox
        if revision <= old_revision:
            return False
        self._others_inbox = (revision, rows)
        same = len(old) == len(rows) and all(
            a[0] == b[0] and a[1] == b[1] and a[2] is b[2] for a, b in zip(old, rows)
        )
        return not same

    def _sync_others(self) -> None:
        """ロックの中で呼ぶ。配られた一覧の行を、状態に入れる。"""
        revision, rows = self._others_inbox
        if revision != self._others_applied:
            self._others_applied = revision
            self._others.set_rows(rows)

    def _collect_others(self) -> None:
        """送る直前に、チェックしたタブの今の写しを取り直す(確認を作る瞬間の値で決める)。

        ★ このタブのロックを持たずに呼ぶ。ほかのタブのロックは 1 つずつ取るので、互いに待ち合って止まらない。
        """
        source = self._others_source
        if source is None:
            return
        with self._lock:
            self._sync_others()
            wanted = self._others.wanted()
        if not wanted:
            return
        fresh = source(wanted)
        with self._lock:
            self._sync_others()
            self._others.refresh(fresh, wanted)

    def _others_notice(self, body: str) -> dict[str, Any]:
        return self._ok(notice=self._notice(body, COMPARE_OTHERS_NOTICE_TITLE))

    def _first_send_others(
        self, plan: LlmPlan, settings: LlmSettings
    ) -> tuple[OtherCompares | None, dict[str, Any] | None]:
        """ロックの中で呼ぶ。最初の送信で足す写し。返すのは (写し, 返す値)。返す値があれば、送らずに返す。

        接続が使えない(送らない)ときと、開いた保存の結果では足さない。
        """
        if plan.send is None or self._opened is not None or self._opened_saved is not None:
            return None, None
        self._sync_others()
        others, unavailable = self._others.compares(
            first=True, max_diffs=plan.send.max_diffs, max_total_diffs=settings.max_total_diffs, rule=True
        )
        if unavailable:
            return None, self._others_notice(compare_others_unavailable(unavailable))
        return others, None

    def _sink_others(self) -> OtherBlock | None:
        """ロックの中で呼ぶ。送らない 1 回目が知らせた、足すほかのタブの節と集計。"""
        sink = self._pending.sink
        return sink.others if sink is not None else None

    def _remember_others(self, kind: str, llm: LlmAnalysis | None) -> None:
        """ロックの中で呼ぶ。承認して送った回の答えが届いたら、足したタブを送信済みにして会話に入れる(REQ-449 §6)。"""
        if kind != RUN_APPROVED:
            return
        flight, self._others_flight = self._others_flight, None
        if flight is None or not _answered(llm):
            return
        compares, block = flight
        self._sync_others()
        self._others.mark_sent(compares, block.diffs, block.full_chars)
        self._first_others = compares
        title = compare_others_bubble_title([row.name for row in block.rows])
        self._first_added = AddedCompares(title, block.text, block.sent)
        self._follow_up_revision += 1

    def _own_sent_diffs(self, first: LlmAnalysis) -> int:
        """ロックの中で呼ぶ。この会話でこのタブから送った差分の件数(最初の送信と、足した表示中の差分)。"""
        return (first.sent_diffs or 0) + sum(turn.sent_diffs for turn in self._added.values())

    def _own_full_chars(self, first: LlmAnalysis, adding: AfterText | None) -> int:
        """ロックの中で呼ぶ。この会話でこのタブから送る全文の文字数(最初の送信・確かめた組・今回足す組)。"""
        from driftpilot.llm_analyzer.masking import make_masker, normalize_words
        total = 0
        if self._first_full_text.get(self._pair):
            make = self._full_maker(self._pair)
            if make is not None:
                total += len(make(make_masker(normalize_words(first.secret_words or ()), self._first_masked)).body)
        for pair in self._full_text_confirmed:
            section = self._after_sections.get(pair)
            if section is not None and section is not adding:
                total += len(section.body)
        return total + (0 if adding is None else len(adding.body))

    # --- 会話に足した差分(REQ-434 / ADR-0285 決定6・7) ---

    def _replay_args(self, first: LlmAnalysis) -> tuple[SingleFirst | None, WholeFirst | None, bool] | None:
        """ロックの中で呼ぶ。最初の送信を同じ入力・同じ順に作り直す入力(_rebuild_after_text と同じ 3 つの形)と、最初の送信で全文を送ったか。

        最初の送信が表示中の差分への質問のまとめての比較は、答えを入れた組(_llm_holder)1 つで作り直す。形が分からなければ None。
        """
        from driftpilot.core import llm_inputs
        shape = self._answer_shape
        if shape is not None and self._multi is not None and self._last is None:
            holder = self._llm_holder
            if holder is None or not 0 <= holder[0] < len(self._multi[2].pairs):
                return None
            pair = self._multi[2].pairs[holder[0]]
            inputs = llm_inputs(pair.request, pair.outcome)
            return SingleFirst(pair.outcome.structured, pair.outcome.raw, pair.outcome.show, inputs, shape), None, False
        if self._last is not None:
            _inp, request, outcome = self._last
            single = SingleFirst(outcome.structured, outcome.raw, outcome.show, llm_inputs(request, outcome), shape)
            return single, None, bool(self._first_full_text.get(self._pair))
        if self._multi is None:
            return None
        _positions, sections, unchanged = whole_sections(self._multi[2], self._multi[2].llm_chosen)
        return None, WholeFirst(sections, unchanged), False

    def _full_maker(self, pair: int) -> Callable[[Masker], AfterText] | None:
        """ロックの中で呼ぶ。組 pair の変更後の全文を、与えられた Masker で作る関数(作り直しの記録に入れる)。作れなければ None。"""
        from driftpilot.core import llm_inputs

        def of(inputs: Any, structured: Any, show: Any) -> Callable[[Masker], AfterText] | None:
            if inputs is None:
                return None
            show_command = inputs.show_command if show is None or show.method != "structured" else None
            return lambda masker: build_after_text(
                before_lines=inputs.before_lines,
                after_lines=inputs.after_lines,
                before_source=inputs.before_source,
                after_source=inputs.after_source,
                show_command=show_command,
                masker=masker,
            )

        if self._answer_shape is not None and self._multi is not None and self._last is None:
            holder = self._llm_holder
            if holder is None or holder[0] != pair or not 0 <= holder[0] < len(self._multi[2].pairs):
                return None
            held = self._multi[2].pairs[holder[0]]
            return of(llm_inputs(held.request, held.outcome), held.outcome.structured, held.outcome.show)
        if self._last is not None:
            _inp, request, outcome = self._last
            return of(llm_inputs(request, outcome), outcome.structured, outcome.show)
        if self._multi is None:
            return None
        positions, sections, _unchanged = whole_sections(self._multi[2], self._multi[2].llm_chosen)
        if pair not in positions:
            return None
        section = sections[positions.index(pair)]
        show_command = (
            section.show_command if section.show is None or section.show.method != "structured" else None
        )
        return lambda masker: build_after_text(
            before_lines=section.before_lines,
            after_lines=section.after_lines,
            before_source=section.before_source,
            after_source=section.after_source,
            show_command=show_command,
            masker=masker,
        )

    def _build_full_section(self, first: LlmAnalysis, extra_words: tuple[str, ...], limit: int) -> AfterText | str:
        """ロックの中で呼ぶ。選んでいる組の変更後の全文を作り直す(覚えている値は使わず、入れもしない)。

        会話に足した差分が無ければ今の _rebuild_after_text のまま(REQ-432 の道。1 字も変えない)。足した差分があれば、記録の順に
        作り直した Masker の続きで作る(同じ値は会話の中でずっと同じ <secret:N>。REQ-434 §6.4)。
        """
        if self._first_others is None and not any(c.kind in (ADDED, "others") for c in self._continuations):
            return self._rebuild_after_text(first, extra_words, limit)
        replay = self._replay_args(first)
        make = self._full_maker(self._pair)
        if replay is None or make is None:
            return REBUILD_MISMATCH
        single, whole, first_full = replay
        masker = replay_masker(
            first=first,
            extra_words=extra_words,
            mask_secrets=self._first_masked,
            single=single,
            whole=whole,
            first_full_text=first_full,
            continuations=tuple(self._continuations),
            first_others=self._first_others,
        )
        if masker is None:
            return REBUILD_MISMATCH
        try:
            built = make(masker)
        except Exception:  # noqa: BLE001 - 作れないときは送らない
            return REBUILD_MISMATCH
        return REBUILD_TOO_LONG if len(built.body) > full_text_limit(limit) else built

    def _full_section(self, first: LlmAnalysis, extra_words: tuple[str, ...], limit: int) -> AfterText | str:
        """ロックの中で呼ぶ。選んでいる組の全文の節。作っていればそれを使い、無ければ作って覚える(_after_sections と作り直しの記録)。"""
        pair = self._pair
        section = self._after_sections.get(pair)
        if section is not None:
            return section
        built = self._build_full_section(first, extra_words, limit)
        if isinstance(built, AfterText):
            self._after_sections[pair] = built
            make = self._full_maker(pair)
            if make is not None:
                self._continuations.append(Continuation("full", built, make))
        return built

    def _added_input(self, info: _ShownInfo) -> AddedInput | None:
        """ロックの中で呼ぶ。表示中の差分(_shown_info が決めた範囲)から、足す差分の入力を作る。作れなければ None。"""
        from driftpilot.core import llm_inputs
        assert info.kind is not None
        if info.whole:
            if self._multi is None:
                return None
            _positions, sections, unchanged = whole_sections(self._multi[2], tuple(sorted(self._send_pairs)))
            return AddedInput(kind="whole", sections=sections, unchanged=unchanged)
        if self._last is not None:
            _inp, request, outcome = self._last
        elif self._multi is not None and info.position is not None and 0 <= info.position < len(self._multi[2].pairs):
            held = self._multi[2].pairs[info.position]
            request, outcome = held.request, held.outcome
        else:
            return None
        shape = QuestionShape(
            prefer=info.prefer,  # type: ignore[arg-type]
            category=info.category,
            skip_structured=info.skip,
            skip_raw=info.skip_raw,
            raw_lines=info.raw_lines,
        )
        return AddedInput(
            kind=info.kind,
            category=info.category,
            row=info.raw_lines,
            shape=shape,
            structured=outcome.structured,
            raw=outcome.raw,
            show=outcome.show,
            inputs=llm_inputs(request, outcome),
        )

    def _added_prompt(
        self,
        first: LlmAnalysis,
        extra_words: tuple[str, ...],
        limit: int,
        question: str,
        source: AddedInput | None,
        *,
        others: OtherCompares | None = None,
        store: bool,
        pages_note: str | None | Callable[[AddedDiff | None], str | None] = None,
    ) -> dict[str, Any] | tuple[str, AddedDiff | None, bool, OtherBlock | None]:
        """ロックの中で呼ぶ。会話に差分を足した続けての質問の送る文を組む(確かめの順は _ask_follow_up と同じ)。

        source は足す表示中の差分、others は足す別の比較(REQ-449)。どちらか片方は None でよい。
        返すのは (送る文, 足す差分, 全文をもう確かめたか, 足す別の比較の節) か、送らないときの知らせを付けた返す値。
        store が真なら、作った全文の節を覚える。偽(承認のときの作り直しの確かめ)は何も覚えない。
        """
        replay = self._replay_args(first)
        if replay is None:
            return self._follow_up_notice(COMPARE_ADDED_DIFF_MISMATCH)
        single, whole, first_full = replay
        continuations = list(self._continuations)
        base = first.payload
        confirmed = True
        added_full: AfterText | None = None
        full = self._full_text and self._full_text_state()[0]
        if full and not first_full:
            pair = self._pair
            section = self._after_sections.get(pair) if store else None
            if section is None:
                built_full = self._build_full_section(first, extra_words, limit)
                if built_full == REBUILD_MISMATCH:
                    return self._follow_up_notice(COMPARE_FULL_TEXT_MISMATCH)
                if built_full == REBUILD_TOO_LONG:
                    return self._follow_up_notice(with_prompt_limit_hint(full_text_too_long(full_text_limit(limit))))
                assert isinstance(built_full, AfterText)
                section = built_full
                make_full = self._full_maker(pair)
                if make_full is not None:
                    continuations.append(Continuation("full", section, make_full))
                    if store:
                        self._continuations.append(continuations[-1])
                if store:
                    self._after_sections[pair] = section
            base = with_after_text(first.payload, section)
            confirmed = pair in self._full_text_confirmed
            added_full = section
        rebuild: dict[str, Any] = {
            "first": first,
            "extra_words": extra_words,
            "mask_secrets": self._first_masked,
            "single": single,
            "whole": whole,
            "first_full_text": first_full,
            "continuations": tuple(continuations),
            "first_others": self._first_others,
        }
        if others is None:
            assert source is not None
            made = rebuild_added_diff(added=source, **rebuild)
            built = made if isinstance(made, str) else (made, None)
        else:
            built = rebuild_additions(added=source, others=others, **rebuild)
        if built == REBUILD_NOTHING:
            return self._follow_up_notice(COMPARE_AI_SHOWN_NO_DIFF)
        if isinstance(built, str):
            return self._follow_up_notice(COMPARE_ADDED_DIFF_MISMATCH)
        diff, block = built
        own_diffs = own_full = 0
        if block is not None:
            assert others is not None
            own_diffs = self._own_sent_diffs(first) + (0 if diff is None else diff.sent_diffs)
            own_full = self._own_full_chars(first, added_full)
            kind = over_limit(block, others, own_diffs=own_diffs, own_full_chars=own_full, max_prompt_chars=limit)
            if kind is not None:
                detail = refusal_detail(kind, block, own_diffs=own_diffs, own_full_chars=own_full)
                return self._others_notice(refusal_text(detail))
        section_text = "\n\n".join(
            text for text in (None if diff is None else diff.section, None if block is None else block.text) if text
        )
        # 選んだページだけの PDF の対応の 1 行(REQ-438)。足す差分を作った後で選ぶので、関数でも受ける
        note = pages_note(diff) if callable(pages_note) else pages_note
        full_closing = full or self._others.sent_full_chars > 0 or (block is not None and block.full_chars > 0)
        prompt = build_follow_up(
            base, self._follow_up_turns(first), question, full_text=full_closing, added=section_text, pages_note=note
        )
        if prompt_too_long(prompt, limit):
            if block is not None:
                detail = refusal_detail(OVER_PROMPT, block, own_diffs=own_diffs, own_full_chars=own_full)
                return self._others_notice(with_prompt_limit_hint(refusal_text(detail)))
            return self._follow_up_notice(with_prompt_limit_hint(follow_up_too_long(limit)))  # 古いやり取りは落とさない
        return prompt, diff, confirmed, block

    def _ask_added(self, question: str, info: _ShownInfo | None, confirm: int | None) -> dict[str, Any]:
        """ロックの中で呼ぶ。会話があるときの表示中の差分への質問。新しい会話にせず、今の会話に差分を足して続ける(REQ-434 §6)。

        確かめと送る文の組み立ては続けての質問と同じ順。新しい差分を送るので、送る前の確認はいつも出す(自動送信がオンでも。ADR-0218 の今の決まり)。
        ほかのタブにチェックがあれば、同じ道で一緒に足す(REQ-449 §6)。info が None なら表示中の差分は足さない(ほかのタブだけ)。
        """
        from driftpilot.llm_analyzer.masking import normalize_words
        self._pending.clear_follow_up()  # 待っている全文の確認は、新しい質問で置き換える
        loaded = self._load_plan()  # 質問のたびに設定を読む(作業フォルダの注記は書き換えない)
        if isinstance(loaded, str):
            return self._ok(notice=self._notice(loaded, COMPARE_LLM_SETTINGS_TITLE))
        plan, _notes, settings = loaded
        if plan.send is None or plan.send.client is None:
            return self._follow_up_notice(follow_up_unavailable(plan.first.unavailable))
        first = self._first_answer()
        assert first is not None and first.payload is not None and self._result_key() is not None
        words = normalize_words([*(first.secret_words or ()), *plan.send.extra_secret_words])
        refused = check_typed_text(question)
        if refused is not None:
            return self._follow_up_notice(follow_up_refused(refused, MAX_QUESTION_CHARS))
        source = None if info is None else self._added_input(info)
        if (info is not None and source is None) or first.max_diffs is None:
            return self._follow_up_notice(COMPARE_ADDED_DIFF_MISMATCH)
        self._sync_others()
        others, unavailable = self._others.compares(
            first=False,
            max_diffs=plan.send.max_diffs,
            max_total_diffs=settings.max_total_diffs,
            rule=self._first_others is None and not any(turn.compares for turn in self._added.values()),
        )
        if unavailable:
            return self._others_notice(compare_others_unavailable(unavailable))
        # 渡すファイルを、足す差分と今の質問で選び直す(REQ-438 / ADR-0288 決定4。足す差分の行は、差分を作る前に送る形で作り直せないので、
        # 差分を作った後の本文で選ぶ)。対応の 1 行は、足した差分の後ろ・「追加の質問」の前に入れる
        client, last = plan.send.client, self._result_key()
        target = plan.send.attachment_target
        chosen: list[FollowUpAttachments] = []

        def note_for(added_diff: AddedDiff | None) -> str | None:
            pick = (
                self._follow_up_pick(None, question)
                if added_diff is None
                else self._follow_up_pick(added_diff.body, question, added_diff.pick_lines)
            )
            chosen.append(self._follow_up_files(target, client, pick))
            return _pages_note(chosen[-1].files)

        made = self._added_prompt(
            first, plan.send.extra_secret_words, plan.send.max_prompt_chars, question, source,
            others=others, store=True, pages_note=note_for,
        )
        if isinstance(made, dict):
            return made
        prompt, diff, confirmed, block = made
        selected = chosen[-1]
        asking_confirm = self._destination_check(destination_of(settings), confirm)
        if asking_confirm is not None:
            return self._ok(confirm=asking_confirm)  # 送り先が変わった。「はい」で呼び直すまで送らない
        max_diffs = first.max_diffs
        continuations: list[Continuation] = []
        if diff is not None:
            assert source is not None

            def make(masker: Masker, source: AddedInput = source) -> object:
                added = build_added(masker, source, max_diffs)
                return None if added is None else added.section

            continuations.append(Continuation("added", diff.section, make))
        if block is not None:
            assert others is not None

            def make_others(masker: Masker, others: OtherCompares = others) -> object:
                return build_others(masker, others).text

            continuations.append(Continuation("others", block.text, make_others))
        if block is None:
            assert diff is not None
            turn = _AddedTurn(diff.title, diff.body, sent_diffs=diff.sent_diffs)
        else:
            title = compare_others_bubble_title([row.name for row in block.rows])
            turn = _AddedTurn(
                title if diff is None else compare_others_added_title(diff.title, title),
                "" if diff is None else diff.body,
                compares=block.sent,
                text="\n\n".join(str(item.value) for item in continuations),
                sent_diffs=0 if diff is None else diff.sent_diffs,
            )
        pending = _AddedPending(
            turn,
            tuple(continuations),
            None if info is None else info.target,
            None if info is None else info.raw_lines,
            source,
            () if diff is None else diff.pick_lines,
            others,
            block,
        )
        self._pending.hold_follow_up(
            self._next_serial(),
            prompt,
            question,
            client,
            last,
            self._pair,
            self._follow_up_epoch,
            words,
            settings=settings,
            files=selected.files,
            refused=selected.refused,
            full_text=not confirmed,
            target=target,
            added=pending,
            others=block,
        )
        return self._ok()

    def _check_rebuilt_added(
        self,
        prompt: str,
        question: str,
        secret_words: tuple[str, ...],
        pending: _AddedPending,
        pages_note: str | None = None,
    ) -> tuple[str, ...] | dict[str, Any]:
        """ロックの中で呼ぶ。秘密の語が変わったとき、足した差分つきの送る文を今の語で作り直して確認の文と比べる(REQ-371 §3 と同じ決まり)。

        送ってよければ送るときに使う秘密の語。作り直しは足す差分も全文も同じ道で行い、1 字でも違えば送らない(何も覚えない)。
        """
        from driftpilot.llm_analyzer.masking import normalize_words
        refused_reply = self._follow_up_notice(REREAD_NOT_SENT["secret_words"])
        first = self._first_answer()
        if first is None or first.payload is None:
            return refused_reply
        try:
            words = normalize_words([*(first.secret_words or ()), *secret_words])
            refused = check_typed_text(question)
            if refused is not None:
                return self._follow_up_notice(follow_up_refused(refused, MAX_QUESTION_CHARS))
            made = self._added_prompt(
                first,
                secret_words,
                MAX_MAX_PROMPT_CHARS,
                question,
                pending.source,
                others=pending.others,
                store=False,
                pages_note=pages_note,
            )
            if isinstance(made, dict):
                return refused_reply
            same = made[0] == prompt
        except Exception:  # noqa: BLE001 - 作り直せないときも、送らない(文面は出さない)
            return refused_reply
        return words if same else refused_reply

    def _where_user(self) -> dict[str, Any]:
        """利用者ごとの設定ファイルの場所を決める引数(env・platform・home)。"""
        return {key: self._where[key] for key in ("env", "platform", "home")}

    def _write_layout(self, values: dict[str, object]) -> bool:
        """ui-state.json の compare_split_left・compare_ai_hidden を書く(REQ-374)。書けたら真。失敗は捨てる(画面は止めず、知らせない)。"""
        try:
            save_compare_layout(ui_state_path(**self._where_user()), values)
        except (OSError, ValueError):
            return False
        return True

    def _set_ai_hidden(self, form: Any, hidden: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(hidden, bool):
                raise _BadRequest
            self._ai_hidden = hidden  # 表示だけ。門は見ない(比較中・送信中でも変える)
            if hidden != self._remembered_hidden and self._write_layout({COMPARE_AI_HIDDEN_KEY: hidden}):
                self._remembered_hidden = hidden
            return self._ok()

    def _remember_split(self, form: Any, ratio: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not math.isfinite(ratio):
                raise _BadRequest
            if self._ai_window is not None:
                return self._ok()  # AI を別の窓に出している間は、比較の窓の幅は意味が違うので書かない
            rounded = round(float(ratio), 3)
            if rounded != self._remembered_split and self._write_layout({COMPARE_SPLIT_LEFT_KEY: rounded}):
                self._remembered_split = rounded
            return self._ok()

    def _remember_structured_list_split(self, form: Any, ratio: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not math.isfinite(ratio):
                raise _BadRequest
            # 一覧と詳細の中だけの比なので、AI を別の窓に出している間も書く(左右の境目の割合とは意味が違う)
            rounded = round(float(ratio), 3)
            if rounded != self._remembered_structured_list_split and self._write_layout(
                {COMPARE_STRUCTURED_LIST_SPLIT_KEY: rounded}
            ):
                self._remembered_structured_list_split = rounded
            return self._ok()

    def _set_send_masked(self, form: Any, checked: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(checked, bool):
                raise _BadRequest
            if self._closing or self._busy():
                return self._ok()  # 押せないときは変えない(画面は Python の値で描き直す)
            self._send_masked = checked
            return self._ok()

    def _set_full_text(self, form: Any, checked: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(checked, bool):
                raise _BadRequest
            if checked and not self._full_text_state()[0]:
                return self._ok()  # 押せないときは入れない(画面は Python の値で描き直す)
            self._full_text = checked
            return self._ok()

    def _destination_check(self, current: tuple[str, str], confirm: int | None) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。追加の質問の送り先の確かめ(ADR-0148 決定7)。送ってよければ None、確かめるならその内容。

        最初の送信(と「はい」で送った後)の送り先の id と、今の使用中の id を比べる。同じなら聞かない。
        違えば番号を付けた確かめを返す。画面が同じ番号を返し、今の使用中もそのときと同じときだけ送ってよい
        (そのとき、この組の記録を今の送り先に替える。同じ送り先へは、このやり取りの間は聞かない)。
        番号が違う・古いときは、もう一度確かめる。記録が無いときは聞かない(答えが届いた結果には、いつも記録がある)。
        開いた保存の結果(ADR-0179 決定3)では、保存から戻した記録を名前で比べ、記録が無いときも確かめる(compare_saved_no_profile)。
        """
        # 送り先の記録は1つ(番号 0)。1組の比較も、全部の組をまとめて送ったまとめての比較も同じ(ADR-0152 決定3)
        key = 0
        sent = self._sent_profiles.get(key)
        if sent is None:
            if self._opened_saved is None:
                return None
            # 開いた保存の結果で、保存に送り先の記録が無い。今の使用中と違うときと同じに確かめる(ADR-0179 決定3)
            body = compare_saved_no_profile(current[1])
        elif self._sent_name_only and key == 0:
            # 保存から戻した記録は名前だけなので、名前で比べる(ADR-0179 の残っている穴)
            if sent[1] == current[1]:
                return None
            body = follow_up_destination_changed(sent[1], current[1])
        elif sent[0] == current[0]:
            return None
        else:
            body = follow_up_destination_changed(sent[1], current[1])
        pending = self._destination_confirm
        if confirm is not None and pending == (confirm, current[0], key):
            self._destination_confirm = None
            self._sent_profiles[key] = current
            self._sent_name_only = False  # 今の送り先(id と名前)に替えた
            return None
        number = self._next_serial()
        self._destination_confirm = (number, current[0], key)
        return {
            "id": number,
            "title": COMPARE_FOLLOW_UP_NOTICE_TITLE,
            "body": body,
            "yes": DIALOG_YES,
            "no": DIALOG_NO,
        }

    def _saved_words_check(self, first: LlmAnalysis, confirm: int | None) -> tuple[dict[str, Any] | None, int | None]:
        """ロックの中で呼ぶ。開いた保存の結果で、保存に送ったときの伏せる語(secret_words)が無いときの送る前の確認(ADR-0179 決定3)。

        返すのは (確認の内容か None, 送り先の確かめに渡す confirm)。開いた結果でない・語がある・もう確かめたときは (None, confirm)。
        画面が同じ番号で呼び直したら確かめた印を付け (None, None)(確かめは開いた結果1つにつき1回)。ほかは番号を付けた確認を返す。
        """
        if self._opened_saved is None or first.secret_words or self._saved_words_confirmed:
            return None, confirm
        if confirm is not None and confirm == self._words_confirm:
            self._words_confirm = None
            self._saved_words_confirmed = True
            return None, None
        number = self._next_serial()
        self._words_confirm = number
        return {
            "id": number,
            "title": COMPARE_FOLLOW_UP_NOTICE_TITLE,
            "body": COMPARE_SAVED_NO_WORDS,
            "yes": DIALOG_YES,
            "no": DIALOG_NO,
        }, None

    # --- AI の面の切り替え(REQ-206 §5 / ADR-0148 決定4) ---

    def _use_profile(self, form: Any, index: Any, label: Any, which: str) -> dict[str, Any]:
        """「AI プロファイル」(which=llm)か「プロンプト」(which=prompt)の使用中を変える。設定の窓と同じ保存先に書く。

        比較中・質問中・閉じている途中は断る(何も書かない)。Python が読み直した一覧で、位置と名前が合うときだけ書く
        (合わなければ一覧が変わったので、書かずに描き直させる)。失敗したら知らせる(選択は使用中の位置に戻る)。
        結果・答え・やり取りには触らない。書いたら、設定の窓が開いていれば読み直させ、一括比較の窓にも描き直しを知らせる(ロックの外。REQ-372)。
        """
        written = False
        with self._lock:
            self._take(form)
            if isinstance(index, bool) or not isinstance(index, int) or not isinstance(label, str):
                raise _BadRequest
            if self._busy() or self._closing:
                return self._ok()
            where = self._profile_where()
            choices: ProfileChoices = llm_choices(**where) if which == "llm" else prompt_choices(**where)
            if not _is_index(index, len(choices.ids)) or choices.names[index] != label:
                return self._ok()
            if index == choices.active:
                return self._ok()  # 使用中のまま(書かない)
            if which == "llm":
                action = use_selected(choices.ids[index], **where)
                title = COMPARE_AI_PROFILE_FAILED_TITLE
            else:
                action = use_prompt(choices.ids[index], **where)
                title = COMPARE_PROMPT_FAILED_TITLE
            written = action.ok
            result = self._ok() if action.ok else self._ok(notice=self._notice(action.message, title))
        if written:
            # 設定の窓へ読み直しを、一括比較の窓へ描き直しを知らせる(AI の窓へは _notify_other が届く。REQ-372・ADR-0250)
            self._session.publish({PROFILES}, origin=self)
        return result

    def _wait_follow_up_slot(self, asking: _Asking) -> bool:
        """ワーカーのスレッドで、追加の質問を送る前に AI の枠を待つ(合図で待つ。待つ間は「AI の順番を待っています」。ADR-0294 決定5)。
        取れたら True。中止・窓を閉じるで取れなければ False(送らない)。"""
        ticket = asking.ticket
        if ticket is None:
            return True
        granted = ticket.wait()
        shown = False
        with self._lock:
            if self._closing or asking.cancelled:
                return False
            if granted and self._asking is asking and self._status[0] == COMPARE_AI_QUEUED:
                self._status[0] = COMPARE_FOLLOW_UP_ASKING
                shown = True
        if shown:
            self._changed()
        return granted

    def _ask_in_thread(
        self,
        asking: _Asking,
        client: LLMClient,
        prompt: str,
        question: str,
        last: object,
        stream: AnswerStream | None = None,
        words: tuple[str, ...] = (),
        files: tuple[Attachment, ...] = (),
        added: _AddedPending | None = None,
    ) -> None:
        """ワーカーのスレッドで1回だけ送る。門はどの終わり方でも返す。失敗は理由の種類と型の名前・状態コードだけにする。

        added があれば、答えが届いて会話に入れるとき、その質問の直前に足した差分として覚える(足した差分・作り直しの記録・会話に入れた対象。REQ-434)。

        files があれば、ファイルのままの添付を毎回付けて送る(ask_with_attachments。REQ-412 / ADR-0276 決定4)。無ければ今の ask_with_deltas のまま。
        stream があれば届いたところから出す(ADR-0157)。StreamStopped(中止・閉じる)は失敗にせず、中止として扱う。
        API が返したエラーの文と秒は、words でもう一度掃除してから AI の面の折りたたみと知らせに使う(ADR-0168 決定5)。
        """
        answer: str | None = None
        failure: tuple[str, str, int | None] | None = None
        stopped = False
        raw_api_error: object = None
        shown: ApiErrorText | None = None
        try:
            try:
                if not self._wait_follow_up_slot(asking):
                    raise StreamStopped  # 枠を待つ間に中止・閉じた。送らずに終わる
                thinking = stream.thinking if stream is not None else None
                if files:
                    reply = ask_with_attachments(client, prompt, files, stream, thinking)
                else:
                    reply = ask_with_deltas(client, prompt, stream, thinking)
            except StreamStopped:
                stopped = True  # 中止した。途中の文字はやり取りに入れない
            except LLMConnectionError as exc:
                failure = ("connection_error", type(exc).__name__, None)
            except LLMResponseError as exc:
                failure = ("api_error", type(exc).__name__, exc.status_code)
                raw_api_error = getattr(exc, "api_error", None)
            except Exception as exc:  # noqa: BLE001 - 接続の実装の想定外の例外も、文面を出さない知らせにする
                failure = ("api_error", type(exc).__name__, None)
            else:
                if isinstance(reply, str):
                    answer = reply
                else:
                    failure = ("api_error", "InvalidAnswer", None)
            if isinstance(raw_api_error, ApiErrorText):
                shown = for_display(raw_api_error, words)  # except の外で掃除する
        finally:
            with self._lock:
                if self._asking is asking:
                    self._asking = None
                self._session.release(self)
                if not self._closing:
                    # 中止した・やり取りを消した(比較し直した・入力を変えた)・結果が変わった後に届いた答えは捨てる。
                    # まとめての比較のやり取りは全体で1つなので、行を選び直した後に届いた答えも残す(ADR-0152 決定3)。
                    # 開いた保存の結果は入力によらない(同じ開いた結果のままなら残す。REQ-242 §4)
                    opened = self._opened_saved is not None
                    keep = (
                        not asking.cancelled
                        and asking.epoch == self._follow_up_epoch
                        and self._result_key() is last
                        and (opened or self._multi is not None or asking.pair == self._pair)
                        and (opened or self._input_unchanged())
                    )
                    self._status[0] = CANCELLED if asking.cancelled or stopped else asking.status
                    # 流れの考えは途中の答えを消す前に読む(やり取りに入れるときだけ残す。ADR-0169 決定4)
                    thought = (
                        stream.thinking_view()
                        if stream is not None and self._answer_progress.stream is stream
                        else None
                    )
                    if stream is not None:
                        if (asking.cancelled or stopped) and self._answer_progress.stream is stream:
                            self._answer_progress.keep_stopped(stream)  # ためた文字か考えがあれば注記を付けて残す(保存しない)
                        elif self._answer_progress.stream is stream:
                            self._answer_progress.clear_partial()  # 全部届いた答えはやり取りに入る。失敗も消す
                    if keep and answer is not None:
                        # 考えは画面の状態にだけ持つ(_turns には質問と答えだけ。ADR-0169 決定5)
                        self._answer_progress.keep_thinking(thought, TARGET_FOLLOW_UP)
                        if added is not None:
                            # 足した差分は、その質問の直前に入れる(質問の位置 = 今の質問の数)。作り直しの記録と対象も足す
                            self._added[len(self._turns)] = added.turn
                            self._continuations.extend(added.continuations)
                            if added.target is not None:
                                self._added_targets.add((added.target, added.row))
                            if added.others is not None and added.block is not None:
                                self._sync_others()
                                self._others.mark_sent(added.others, added.block.diffs, added.block.full_chars)
                        self._turns.append((question, answer))
                        self._follow_up_revision += 1
                        self._answer_progress.clear_api_error()  # 答えがやり取りに入った
                    elif keep and failure is not None:
                        self._failed = True
                        self._answer_progress.set_api_error(shown, TARGET_FOLLOW_UP)
                        body = follow_up_failed(
                            *failure,
                            retry_after=shown.retry_after if shown is not None else None,
                            has_api_text=shown is not None and bool(shown.message),
                        )
                        self._late_notice = self._ai_late_notice(body, COMPARE_FOLLOW_UP_NOTICE_TITLE)
                    self._refresh_save()
            self._session.gate_changed(self)
            self._changed()

    # --- 結果 ---

    def _result(self) -> dict[str, Any]:
        with self._lock:
            view = self._outcome
            if view is None:
                # 結果が無いとき。まとめての比較で相手なしの行を選んだときは、空の表とその区間の説明(REQ-122 §2)。
                # AI の欄は全体の答え(行を選び直しても変わらない。ADR-0152 決定3)。結果が無い窓では _llm_text も None
                result: dict[str, Any] = {
                    "revision": self._result_revision,
                    "rows_revision": self._rows_revision,
                    "titles": dict(EMPTY_TITLES),
                    "warnings": None,
                    "structured_note": self._unpaired_note,
                    "structured_detail": None,
                    "structured_rows": [],
                    "structured_op_keys": [],
                    "structured_same_counts": [],
                    "structured_list": self._list_view.payload(None),
                    "structured_columns": [],
                    "can_find_source": False,
                    "raw_note": None,
                    "open_tab": None,
                    "open_tab_revision": self._open_tab_revision,
                    "raw_rows": [],
                    "raw_prompt": None,
                    "unparsed_note": None,
                    "unparsed_rows": [],
                    **self._answer_values(None),
                    **_filters(None),
                    # 結果が無いときはどのタブも押せる(ADR-0164 決定1)
                    **_tab_states(None),
                    # 違う文字の印(REQ-226)。結果が無いときは空
                    "structured_marks": [],
                    "raw_marks": [],
                    # 単純比較の設定で脇に置いた行(ADR-0166 決定11-2)。結果が無いときは無し
                    "raw_set_aside": None,
                    "raw_set_aside_rows": [],
                    "raw_line_rules": [],
                    "raw_same_counts": [],
                    "raw_mark_labels": dict(RAW_MARK_LABEL),
                    "raw_move_labels": [],
                }
            else:
                structured_ranges, raw_ranges = self._current_view_marks(view)
                result = {
                    "revision": self._result_revision,
                    "rows_revision": self._rows_revision,
                    "titles": {key: view.titles[key] for key in TAB_ORDER},
                    # 機種違いで失敗したときは短い文だけを出し、全文と警告は「詳しい内容」に入れる(ADR-0151 決定8)
                    "warnings": "\n".join(compare_warning_line(w) for w in (view.warnings if view.warnings_web is None else view.warnings_web)) or None,
                    "structured_note": view.structured_note_web,
                    "structured_detail": view.structured_detail_web,
                    "structured_rows": [
                        {
                            "op": row.op,
                            "category": row.category,
                            "target": row.target,
                            "item": row.item,
                            "before": row.before,
                            "after": row.after,
                        }
                        for row in view.structured_rows
                    ],
                    # 操作の列の印の鍵(REQ-276)。structured_rows と同じ数・同じ順。行の形は変えず、別のキーで渡す
                    "structured_op_keys": [row.op_key for row in view.structured_rows],
                    # 行ごとの「同じ変更」の行の数 N(REQ-389。structured_rows と同じ数・同じ順。鍵は Python が決め、窓は N だけを使う)
                    "structured_same_counts": same_change_counts(view.structured_rows),
                    # 一覧と詳細の件・組・チップ(REQ-409 §5。structured_rows と同じく表の番号 rows_revision が変わったときだけ画面が使う。
                    # 行の数が多いので view には入れない)。件の rows は structured_rows の番号
                    "structured_list": self._list_view.payload(view),
                    # 右クリックの項目(REQ-367)。structured_columns は構造化比較の行ごとの、show の表の変更の行の変わった列の名前
                    # (ほかの行は空。structured_rows と同じ数・同じ順)、can_find_source は単純比較の結果があって元の行を探せるか
                    "structured_columns": view.structured_columns,
                    "can_find_source": self._can_find_source(),
                    "raw_note": view.raw_note,
                    # 1組を比べたとき、結果を開いて選ぶタブ(REQ-282。show の both は structured、raw は raw、ほかは null)。
                    # まとめて比べているとき(一覧がある)は null(タブは今の決まりのまま。既存のキーの形は変えない)
                    "open_tab": view.open_tab if self._mview is None else None,
                    "open_tab_revision": self._open_tab_revision,
                    "raw_rows": [
                        {
                            "mark": row.mark,
                            "before_no": row.before_no,
                            "before_text": row.before_text,
                            "after_no": row.after_no,
                            "after_text": row.after_text,
                            "is_diff": row.is_diff,
                            # 移動の番号(REQ-228。移動元・移動先の行だけ。ほかは null)
                            "move": row.move,
                        }
                        for row in view.raw_rows
                    ],
                    # 単純比較のタブの表の一番上に出す、前と後の元の行(REQ-380。{before, after}。無ければ null。見せるだけ)。
                    # 既存のキーと raw_rows の形は変えず、別のキーで渡す
                    "raw_prompt": view.raw_prompt,
                    "unparsed_note": view.unparsed_note,
                    "unparsed_rows": [{"op": row.op, "line": row.line, "parents": row.parents} for row in view.unparsed_rows],
                    # llm は知らせの行と AI が返したままの答え(頭の行は除く。ADR-0148 決定8)。llm_blocks はそれを読み取った
                    # ブロック(画面は textContent だけで描く。REQ-204 §3・ADR-0146 決定4)。llm_copy はコピーの文(<red> を外した答え)
                    **self._answer_values(view),
                    # 差分の要約と絞り込み(ADR-0155 / REQ-215)。既存のキーの形は変えず、別のキーで渡す
                    **_filters(view, self._raw_context),
                    # 構造化比較が動いていない組で押せなくするタブ(ADR-0164 決定1・2)。別のキーで渡す
                    **_tab_states(view.structured_off),
                    # 変更の行で違う文字の範囲(ADR-0165 / REQ-226)。行の番号は structured_rows・raw_rows の番号。
                    # 位置は JavaScript の文字の位置。既存のキーの形は変えず、別のキーで渡す
                    "structured_marks": structured_ranges,
                    "raw_marks": raw_ranges,
                    # 単純比較の設定で無視した行・同じとみなした行の数の文と、その行の番号(raw_rows の番号。ADR-0166 決定11-2)。
                    # 印の文(x は「無視」、= は「同じ」)。既存のキーと raw_rows の形は変えず、別のキーで渡す
                    "raw_set_aside": view.raw_set_aside,
                    "raw_set_aside_rows": raw_set_aside_rows(view.raw_rows),
                    "raw_mark_labels": dict(RAW_MARK_LABEL),
                    # 移動元・移動先の行の印の文(「移動元 1」「移動先 1」。REQ-228 §8.2)。[{index, text}](index は raw_rows の番号)
                    "raw_move_labels": raw_move_labels(view.raw_rows),
                    # 行ごとに効いているルール(REQ-366 §5)。当たったルールのある行だけ。index は raw_rows の番号。
                    # 保存した結果で line_hits を持たない古い保存・ルールの無い結果は空
                    "raw_line_rules": raw_line_rules(view.raw_rows, outcome_raw_options(self._raw_rules_outcome())),
                    # 行ごとの「同じ変更」の行の数 N(REQ-443。raw_rows と同じ数・同じ順。鍵の無い行は 0。鍵は Python が決め、窓は N だけを使う)
                    "raw_same_counts": raw_same_counts(view.raw_rows),
                }
            # AI の答えの部分とキャラクターの絵の場面(no_diff・never_compared)は _answer_values が入れる
            return self._ok(result=result)

    def _answer_values(self, view: OutcomeView | None) -> dict[str, Any]:
        """result() と ai_result() が共に返す AI の答えの部分(ADR-0289)。ロックの中で呼ぶ。

        llm は知らせの行と AI が返したままの答え(頭の行は除く。ADR-0148 決定8)。llm_blocks はそれを読み取ったブロック(画面は textContent だけで
        描く。REQ-204 §3・ADR-0146 決定4)。llm_copy はコピーの文(<red> を外した答え)。
        no_diff・never_compared はキャラクターの絵の場面(ADR-0174 決定2)。差分なしの絵は、比べ終わって差分が 0 件のとき。
        空の窓の絵は、この窓でまだ一度も比べていないとき。
        """
        return {
            "llm": self._llm_text,
            "llm_blocks": answer_blocks(self._llm_text),
            "llm_copy": self._llm_copy,
            "no_diff": view is not None and view.status == "no_difference",
            "never_compared": not self._compared_once,
        }

    def _answer_result(self) -> dict[str, Any]:
        """ai_result()(ADR-0289)。結果の番号・表の番号と、AI の答えの部分だけ。結果の行は入れない。"""
        with self._lock:
            result = {
                "revision": self._result_revision,
                "rows_revision": self._rows_revision,
                **self._answer_values(self._outcome),
            }
            return self._ok(result=result)

    def _ai_result(self) -> dict[str, Any]:
        """AI の窓の ai_result()(ADR-0160 決定3 / REQ-220 §6.3)。結果の番号と AI の答えの部分だけ。結果の行は入れない。

        まとめての比較で相手なしの行を選んでいるときも、全体の答えを出す(result() と同じ。ADR-0152 決定3)。
        """
        with self._lock:
            shown = self._outcome is not None or self._mview is not None
            result = {
                "revision": self._result_revision,
                "llm": self._llm_text if shown else None,
                "llm_blocks": answer_blocks(self._llm_text) if shown else None,
                "llm_copy": self._llm_copy if shown else None,
            }
            return self._ok(result=result)

    def _all(self) -> dict[str, Any]:
        """「全部」のタブの行(ADR-0152 決定7)。読むだけ。文字は画面が textContent だけで描く。"""
        with self._lock:
            # op_key(言語によらない操作の鍵。操作の列の印の判定に使う)は、rows の形は変えず、行と同じ順の別の並び op_keys で渡す
            # (REQ-276。ADR-0190)。行の並びは1回だけ取り出し、rows と op_keys の数と順をそろえる
            all_rows = self._current_all_rows()
            # 複数の機器のログのときだけ、行に device(機器の名前)を足し、devices(真)を足す(ADR-0295 決定5。REQ-445)。1 台以下は今の形のまま
            devices = self._mview is not None and self._mview.devices
            skip = {"op_key"} if devices else {"op_key", "device"}
            rows = [{k: v for k, v in asdict(row).items() if k not in skip} for row in all_rows]
            op_keys = [row.op_key for row in all_rows]
            # marks は変更の行で違う文字の範囲(REQ-226)。rows の形は変えず、別のキーで渡す
            result = {"revision": self._all_revision, "rows": rows, "op_keys": op_keys, "marks": self._current_all_marks()}
            if devices:
                result["devices"] = True
            return self._ok(all=result)

    def _state_rows(self) -> dict[str, Any]:
        """「状態の変化」のタブの行(REQ-407)。読むだけ。文字は画面が textContent だけで描く。まとめて比べていなければ空の表。"""
        with self._lock:
            # まとめの結果が無いときは要約も無い(結果を消すと reset)ので、payload は空の表になる
            return self._ok(state=self._state_summary.payload())

    def _jump(self, current: Any, step: Any) -> dict[str, Any]:
        with self._lock:
            rows = self._outcome.raw_rows if self._outcome is not None else []
            if isinstance(current, bool) or not isinstance(current, int) or not -1 <= current < len(rows):
                raise _BadRequest
            if isinstance(step, bool) or step not in (1, -1):
                raise _BadRequest
            if self._table_filters.raw_hiding():
                # 印の列・文字・同じ変更で隠している間は、見えている差分の行の間だけで動く(REQ-391 §4・REQ-395 §4・REQ-443 §5)
                hidden = set(self._table_filters.raw_hidden_rows(self._outcome))
                return self._ok(row=find_visible_diff(rows, hidden, current, step))
            return self._ok(row=find_diff(rows, current, step))

    # --- 保存(ADR-0017。自動保存はしない) ---

    def _conversation(self) -> Conversation:
        """ロックの中で呼ぶ。保存に入れる AI とのやり取り(ADR-0179 決定2)。最初の依頼の文・送り先の名前・やり取り。

        送り先は名前だけ(接続先・キー・CLI の場所は入れない)。考えている内容は入れない。書くかは storage の決まり。
        """
        sent = self._sent_profiles.get(0)
        return Conversation(
            first_request=self._first_request,
            profile=sent[1] if sent is not None else None,
            turns=tuple(self._turns),
            added=tuple(
                (index, item.title, item.text if item.compares else item.body) for index, item in sorted(self._added.items())
            ),
            added_compares=tuple((index, item.compares) for index, item in sorted(self._added.items()) if item.compares),
            first_added=self._first_added,
        )

    def _save(self, form: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            multi = self._multi
            opened = self._opened_saved
        if opened is not None:
            return self._resave(opened)
        if multi is not None:
            return self._save_multi(multi)
        with self._lock:
            last = self._last
            if last is None or self._busy() or self._closing:
                return self._ok()
            inp, request, outcome = last
            if not is_current(inp, self._current_input()):
                # ボタンは止めてあるが、念のため保存の直前にも確かめる(古い結果を新しい入力の結果として残さない)
                self._refresh_save()
                return self._ok()
            # やり取りも入れる(AI の答えがあり、どれかに値があるときだけ書く。ADR-0179 決定2)
            if self._follow_up_files_sent:
                outcome = attachments_sent_outcome(outcome)  # 続けての質問でファイルを渡した印(REQ-423)
            record = build_save_record(inp, request, outcome, conversation=self._conversation())
            filename = suggested_filename(record)
        # 上書きの確認は付けない。storage が既存のファイルへの上書きを拒否する(ADR-0017 決定3)
        target = self._choose_file(DIALOG_SAVE, filename, SAVE_FILE_TYPES)  # 開いている間はロックを持たない
        with self._lock:
            if target is None:
                return self._ok()  # 取り消した
            if self._last is not last or self._busy() or not is_current(inp, self._current_input()):
                self._refresh_save()  # 選んでいる間に結果か入力が変わった
                return self._ok()
            failed = self._after_write(save_file(record, target, lines=False))
            return failed if failed is not None else self._ok()

    def _after_write(self, result: FileResult) -> dict[str, Any] | None:
        """ロックの中で呼ぶ。書いた結果の扱い。失敗なら知らせを付けた返事、書けたら状態の文を入れて None(呼んだ側が続ける)。"""
        if result.failure is not None:
            return self._ok(notice=self._notice(result.failure, COMPARE_SAVE_FAILED_TITLE))
        self._status[0] = result.status
        return None

    def _save_multi(self, multi: tuple[ScreenInput, CompareRequest, MultiCompareOutcome]) -> dict[str, Any]:
        """まとめて比べた結果の保存(REQ-122 §3)。JSON Lines(1行が1組)。相手なしは入れず、あれば知らせる。上書きしない。"""
        inp, _request, outcome = multi
        with self._lock:
            if self._busy() or self._closing:
                return self._ok()
            if not is_current(inp, self._current_input()):
                self._refresh_save()  # 古い結果を新しい入力の結果として残さない
                return self._ok()
            if not outcome.pairs:
                return self._ok(notice=self._notice(COMPARE_MULTI_NOTHING_TO_SAVE, COMPARE_SAVE_FAILED_TITLE))
            # やり取りは全体の答えを入れた行にだけ入れる(ADR-0179 決定2)
            # 組を選んで聞いた答えは、その組の行に入れる(REQ-312 §4.3)
            held = self._llm_holder[0] if self._llm_holder is not None else None
            if self._follow_up_files_sent:
                outcome = attachments_sent_multi(outcome, held)  # 続けての質問でファイルを渡した印(REQ-423)
            records = pair_records(outcome, inp, conversation=self._conversation(), holder=held)
            filename = suggested_multi_filename(records)
        target = self._choose_file(DIALOG_SAVE, filename, MULTI_SAVE_FILE_TYPES)  # 開いている間はロックを持たない
        with self._lock:
            if target is None:
                return self._ok()  # 取り消した
            if self._multi is not multi or self._busy() or not is_current(inp, self._current_input()):
                self._refresh_save()  # 選んでいる間に結果か入力が変わった
                return self._ok()
            failed = self._after_write(save_file(records, target, lines=True))
            if failed is not None:
                return failed
            if outcome.unpaired:
                # ファイルに残らない情報なので、保存した人がその場で気づけるように知らせる(決定者の判断。REQ-122)
                return self._ok(notice=self._notice(multi_unpaired_not_saved(len(outcome.unpaired)), BATCH_SAVED_TITLE))
            return self._ok()

    def _resave(self, opened: _OpenedSaved) -> dict[str, Any]:
        """開いた保存の結果を、やり取りを入れて新しいファイルに保存し直す(REQ-242 §4。開いたファイルは上書きしない)。

        保存日時は今にし(ダイアログの既定の名前もその日時)、ほかの項目は開いた保存のまま(storage.resaved_record)。
        .jsonl はどの行も同じ保存日時にし、やり取りは全体の答えの行にだけ入れる。押せるのは開いた結果に AI の答えがあるときだけ。
        """
        with self._lock:
            if self._opened_saved is not opened or not self._can_resave():
                return self._ok()
            saved_at = datetime.now(timezone.utc).astimezone()
            stamp = {"saved_at": saved_at.isoformat(timespec="seconds")}
            if opened.multi:
                filename, file_types = suggested_multi_filename([stamp]), MULTI_SAVE_FILE_TYPES
            else:
                filename, file_types = suggested_filename(stamp), SAVE_FILE_TYPES
        target = self._choose_file(DIALOG_SAVE, filename, file_types)  # 開いている間はロックを持たない
        with self._lock:
            if target is None:
                return self._ok()  # 取り消した
            if self._opened_saved is not opened or not self._can_resave():
                return self._ok()  # 選んでいる間に開いた結果が変わった・質問を始めた
            conversation = self._conversation()
            if opened.multi:
                records = resaved_lines(
                    opened.raw, opened.whole, conversation, saved_at, attachments_sent=self._follow_up_files_sent
                )
                failed = self._after_write(save_file(records, target, lines=True))
            else:
                record = resaved_record(opened.raw, conversation, saved_at, attachments_sent=self._follow_up_files_sent)
                failed = self._after_write(save_file(record, target, lines=False))
            return failed if failed is not None else self._ok()

    # --- HTML と CSV の出力(ADR-0156 / REQ-216。上書きしない。既定は伏せる。masked が偽のときだけ伏せない。ADR-0257) ---

    def _export_ready(self, inp: ScreenInput | None) -> bool:
        """ロックの中で呼ぶ。出力してよいか(押せる状態で、閉じている途中でなく、入力が比較したときと同じ)。"""
        return self._can_export() and not self._closing and inp is not None and is_current(inp, self._current_input())

    def _export_result(self, form: Any, kind: Any, masked: Any = True) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            if not isinstance(kind, str) or kind not in EXPORT_KINDS:
                raise _BadRequest
            if type(masked) is not bool:
                raise _BadRequest  # 伏せるかは真偽値だけ(ADR-0257)
            if kind == EXPORT_PAIRS and self._multi is None:
                raise _BadRequest  # 組の一覧はまとめて比べたときだけ(ADR-0156 決定1)
            key, inp = self._result_key(), self._last_input()
            if key is None or not self._export_ready(inp):
                return self._ok()
        # 秘密の語は今の設定の語と送った AI 解析の語。設定が読めなければ、語が足りないまま出さない(ADR-0156 決定2)。
        # 伏せずに出すときは語を使わないので、設定を読まない(読めなくても出せる。ADR-0257 決定2)
        settings = None
        if masked:
            try:
                settings = load_settings(**self._where, read_prompt=False)
            except SettingsError as exc:
                with self._lock:
                    return self._ok(notice=self._notice(export_settings_unreadable(str(exc)), COMPARE_SAVE_FAILED_TITLE))
        saved_at = datetime.now(timezone.utc).astimezone()
        filename = export_filename("compare", kind, saved_at, masked=masked)  # ホスト名は入れない
        # 上書きの確認は付けない。書き出しが既存のファイルを拒否する(ADR-0017 決定3)
        target = self._choose_file(DIALOG_SAVE, filename, EXPORT_FILE_TYPES[kind])  # 開いている間はロックを持たない
        with self._lock:
            if target is None:
                return self._ok()  # 取り消した
            if self._result_key() is not key or not self._export_ready(inp):
                self._refresh_save()  # 選んでいる間に結果か入力が変わった
                return self._ok()
            assert inp is not None
            # ロックの中で窓の値を写して、報告書の作り手を決める(やり取りは list の写し)。組み立ては下のロックの外
            plan = report_plan(
                inp,
                outcome=self._last[2] if self._last is not None else None,
                multi=self._multi[2] if self._multi is not None else None,
                turns=list(self._turns),
                first_request=self._first_request,
                held=self._llm_holder[0] if self._llm_holder is not None else None,
                masked=masked,
                attachments_sent=self._follow_up_files_sent,
            )
        # 大きいときも画面を止めないよう、組み立てと書き出しはロックの外で行う
        result = write_report(
            plan,
            kind,
            saved_at,
            target,
            masked=masked,
            settings_words=settings.extra_secret_words if settings is not None else None,
        )
        with self._lock:
            failed = self._after_write(result)
            return failed if failed is not None else self._ok()

    # --- 保存した結果を開く(REQ-120 / ADR-0083。読むだけ) ---

    def _open_result(self, form: Any) -> dict[str, Any]:
        reply, loaded = self._pick_saved(form)
        if loaded is None:
            return reply
        self._show_saved(loaded)
        with self._lock:
            return self._ok()

    def _pick_saved(self, form: Any) -> tuple[dict[str, Any], None] | tuple[None, _LoadedSaved]:
        """ファイルを選んで読む(表示はしない)。返すのは (そのまま画面に返す物, None) か (None, 読んだ物)。

        タブの入口は、読んだ物を見せるタブを決めてから _show_saved を呼ぶ(REQ-448 §4)。
        """
        with self._lock:
            self._take(form)
            if self._busy() or self._closing:
                return self._ok(), None
        path = self._choose_file(DIALOG_OPEN, "", OPEN_RESULT_FILE_TYPES)  # 開いている間はロックを持たない
        if path is None:
            with self._lock:
                return self._ok(), None  # 取り消した
        multi = path.suffix.casefold() == JSONL_SUFFIX  # まとめて比べた結果と一括比較の結果(1行が1組。REQ-122 §3)
        try:
            # 読む間はロックを持たない。読み込んだ JSON も持つ(保存し直すため。REQ-242 §4)
            saved: _OpenedSaved
            if multi:
                raw_lines, records = read_saved_lines_raw(path)
                opened = opened_multi(records)
                saved = _OpenedSaved(raw_lines, tuple(records), opened_answer_index(records), True)
            else:
                raw, record = read_saved_raw(path)
                opened = opened_view(record)
                saved = _OpenedSaved(raw, (record,), 0, False)
        except SavedResultError as exc:
            with self._lock:
                return self._ok(notice=self._notice(str(exc), COMPARE_OPEN_FAILED_TITLE)), None  # 画面の状態は変えない
        return None, _LoadedSaved(opened, saved)

    def _show_saved(self, loaded: _LoadedSaved, *, only_unused: bool = False) -> bool:
        """読んだ保存の結果を表示する。表示したら True。

        比較が始まっていれば何もしない。only_unused は、使っていない空のタブのときだけ表示する(REQ-448 §4)。
        """
        opened, saved = loaded.opened, loaded.saved
        with self._lock:
            if self._busy() or self._closing or (only_unused and not self._unused_locked()):
                return False  # 選んでいる間に比較が始まった
            self._clear_result()  # 今の結果・送信前のプレビュー・追加の質問を消す
            self._mark_compared()
            if isinstance(opened[0], MultiView):
                self._opened = opened[1]
                self._show_multi(None, opened[0])
            else:
                self._show_opened(opened[0], opened[1])
            self._restore_conversation(saved)
            return True

    def _restore_conversation(self, saved: _OpenedSaved) -> None:
        """ロックの中で呼ぶ。開いた保存の中身を持ち、送って届いた AI の答えがあれば、保存したやり取り・最初の依頼の文・
        送り先の記録(名前だけ。名前で比べる)を戻す(REQ-242 §4)。送り先の名前が保存に無ければ記録しない。
        保存の答えは送らない(続けて質問したときだけ送る)。
        """
        self._opened_saved = saved
        if self._first_answer() is None:
            return
        conversation = saved.conversation
        if conversation is not None:
            self._turns = list(conversation.turns)
            # 足した差分も戻す(開いた後も続けて質問でき、足した差分は送る文のやり取りに入る。REQ-434 §6.6)
            compares = dict(conversation.added_compares)
            self._added = {
                index: _AddedTurn(title, "", compares=compares[index], text=body)
                if index in compares
                else _AddedTurn(title, body)
                for index, title, body in conversation.added
            }
            # 最初の送信で足した物は「AI に送った文」に入っているので、吹き出しと保存し直しにだけ使う(REQ-449 §7)
            self._first_added = conversation.first_added
            self._first_request = conversation.first_request
            if conversation.profile is not None:
                self._sent_profiles = {0: ("", conversation.profile)}
                self._sent_name_only = True
        self._follow_up_revision += 1  # やり取りの欄を描き直させる

    def _close_result(self, form: Any) -> dict[str, Any]:
        with self._lock:
            self._take(form)
            self._leave_opened()  # 入力は残す。自動の比較は始めない
            return self._ok()

    # --- ほかの窓・閉じる ---

    def _open_batch(self) -> dict[str, Any]:
        self._session.open_batch()  # 窓を作る間はロックを持たない
        with self._lock:
            return self._ok()

    def _open_log_view(self) -> dict[str, Any]:
        self._session.open_log_view()  # 窓を作る間はロックを持たない
        with self._lock:
            return self._ok()

    def _split_ready(self) -> ScreenInput | None:
        """ロックの中で呼ぶ。機器ごとに分けて書き出せるなら、比べたときの入力。押せないときは None。"""
        notice = self._devices_notice()
        if notice is None or device_split_reason(notice, self._devices_blocked()) is not None:
            return None
        return self._last_input()

    def _split_devices(self, form: Any, confirmed: Any) -> dict[str, Any]:
        if not isinstance(confirmed, bool):
            raise _BadRequest
        with self._lock:
            self._take(form)
            inp = self._split_ready()
            if inp is None:
                return self._ok()
            if not confirmed:
                # フォルダーを選ぶ前の確かめ(注意は書いた後の知らせに付く)。「フォルダーを選ぶ…」のときだけ呼び直す
                confirm = {
                    "title": DEVICE_SPLIT_CONFIRM_TITLE,
                    "body": device_split_confirm_body(),
                    "yes": DEVICE_SPLIT_CONFIRM_YES,
                    "no": DIALOG_CANCEL,
                }
                return self._ok(split_confirm=confirm)
        # 書くのは比べたときの 2 つの文だけ(元のファイルは開かない)。ダイアログを開いている間はロックを持たない
        parent = self._choose_file(DIALOG_FOLDER, "", ())
        with self._lock:
            if parent is None:
                return self._ok()  # 選ばなかった(何も書かない)
            if self._last_input() is not inp or self._split_ready() is not inp:
                return self._ok()  # 選んでいる間に結果が変わった・比較が始まった
        try:
            written = write_device_files(inp.before.text, inp.after.text, parent)
        except DeviceSplitError as exc:
            # 書いた途中のものは残す(消さない)
            with self._lock:
                return self._ok(notice=self._notice(str(exc), DEVICE_SPLIT_CONFIRM_TITLE))
        with self._lock:
            self._status[0] = device_split_done(written.folder, written.before_count, written.after_count)
        opened = self._session._open_batch_folders(written.before_dir, written.after_dir)  # 窓を作る間はロックを持たない
        with self._lock:
            if not opened:
                return self._ok(notice=self._notice(device_split_not_opened(written.folder), DEVICE_SPLIT_CONFIRM_TITLE))
            return self._ok()

    def _open_settings(self, tab: Any) -> dict[str, Any]:
        if tab not in SETTINGS_TABS:
            raise _BadRequest
        # 窓を作る間はロックを持たない。tab を省いたときは今と同じく引数なしで呼ぶ
        if tab is None:
            self._session.open_settings()
        else:
            self._session.open_settings(tab)
        with self._lock:
            return self._ok()

    def _dismiss_update_notice(self) -> dict[str, Any]:
        self._session.dismiss_update_notice()  # 両方の窓へ知らせる。ロックの外で呼ぶ
        with self._lock:
            return self._ok()

    # --- AI の窓(ADR-0160 / REQ-220。窓は WebSession が開き、ここへ知らせる) ---

    def _open_ai_pane(self) -> dict[str, Any]:
        self._session.open_ai_pane()  # 窓を作る間はロックを持たない
        with self._lock:
            return self._ok()

    def _state_for(self, pane: str) -> dict[str, Any]:
        """pane の窓向けの今の状態(AI の窓の state()。読むだけ)。"""
        with self._lock:
            return {"ok": True, "view": self._render(pane)}

    def _form_copy(self) -> dict[str, Any]:
        """AI の窓からの操作に渡す form(比較の窓から受け取った最後の値。AI の窓に比較の設定の欄は無い。ADR-0160 決定3)。"""
        with self._lock:
            return dict(self._form)

    def _ai_attached(self, window: Any) -> None:
        """AI の窓を開いた(WebSession.open_ai_pane がロックの外で呼ぶ)。比較の窓の右の面を隠させる。

        比較の窓に出した AI の知らせが残っていれば消す(新しい窓でもう1回出さない)。
        """
        self._voice_cancel_recording()  # AI の窓を切り離すとき、録音中の音声入力は取り消す(ADR-0233 決定3)
        with self._lock:
            self._ai_window = window
            self._drop_ai_notice()
            # 開き直した AI の窓は、キャラクターの設定を読み直す(比較の窓の値は変えない。ADR-0174 決定1)
            self._characters.pop(PANE_AI, None)
        self._changed()

    def _ai_detached(self) -> None:
        """AI の窓が閉じた(WebSession がロックの外で呼ぶ)。比較の窓の右の面に戻す(ADR-0160 決定5)。

        ★ 待っている送信前の確認(全文の確認・まとめて比べたときの全体の確認も)は「送らない」と答えたのと同じにする。
        送り先の確認も消す。送っている途中なら止めない(答えは右の面に出る)。答えとやり取りは残す。
        AI の窓に出した知らせが残っていれば消す(比較の窓でもう1回出さない)。
        """
        self._voice_cancel_recording()  # AI の窓を戻すとき、録音中の音声入力は取り消す(ADR-0233 決定3)
        with self._lock:
            self._ai_window = None
            self._pending.clear_analysis()
            self._pending.clear_follow_up()  # 質問の文を持つ確認も消す(ADR-0158 決定6)
            self._destination_confirm = None
            self._words_confirm = None  # 伏せる語の確認も消す(ADR-0179 決定3)
            self._drop_ai_notice()
            closing = self._closing
        if not closing:
            self._changed()

    def _drop_ai_notice(self) -> None:
        """ロックの中で呼ぶ。AI の知らせ(印の付いたもの)が残っていれば消す(窓を移るときに2回出さない)。"""
        if self._late_notice is not None and self._late_notice.get(NOTICE_PANE) == PANE_AI:
            self._late_notice = None

    def _load_handoff(
        self, handoff: CompareHandoff, answer: HandedAnswer | None = None, *, only_unused: bool = False
    ) -> bool | None:
        """一括比較の「比較画面で開く」(WebSession.handoff がロックの外で呼ぶ。画面からは呼べない)。

        wx の load_handoff と同じ: 実行中なら何もしない。読めなければ「読み込めません」の知らせ。入力欄と設定を埋め、
        区間は自動にする(AI のチェックボックスは無い。ADR-0080 決定1)。
        埋めた後は、答えの有無によらず _begin_handoff でいつも比べる(ADR-0216 決定3。auto_compare は読まない)。比べ始めると、表示中の結果は
        新しい入力の結果に替わる。始められないとき(一括比較が門を持っている)は入力欄だけを埋め、表示中の結果には触らず(入力が変わるので、
        保存は比較し直すまで止まる。ADR-0029 決定8)、窓の下に HANDOFF_NOT_STARTED を出す。
        開いた保存の結果の表示は、ほかの新しい入力と同じく消す(REQ-120)。
        answer はその組の一括比較の答え(ADR-0170)。あれば待っている答えにしてから比べる。答えは比べ終わったときに、差分の本文が
        送ったときと同じなら付ける(決定3)。一括比較の結果は比較の窓へ渡さない。この比較の後に AI へは送らない(RUN_HANDOFF)。
        比較の窓を前に出すなら True(埋めたか、知らせを出した)。only_unused のときは、使っていない空のタブでなければ
        何もせず None(REQ-448 §3。タブの入口が別のタブを使う)。
        """
        with self._lock:
            if only_unused and not self._unused_locked():
                return None
            if self._busy() or self._closing:
                return False  # 待っている答えも変えない
            self._handed = None  # 前に持ってきた答えは、読めない知らせの道でも捨てる
            self._back = None  # 前の組に結果を返す覚えも捨てる(読めない知らせの道でも。REQ-362)
        try:
            sources = {"before": read_file(handoff.before), "after": read_file(handoff.after)}  # 読む間はロックを持たない
        except InputReadError as exc:
            with self._lock:
                self._late_notice = {"id": self._next_serial(), **self._notice(str(exc), COMPARE_READ_FAILED_TITLE)}
            self._changed()
            return True
        started = False
        with self._lock:
            if only_unused and not self._unused_locked():
                return None  # 読む間にこのタブが使われた
            if self._busy() or self._closing:
                return False
            values = dict(self._form)
            values["kind"] = handoff.kind
            self._kind_shown = handoff.kind
            names = [value for value, _label in WEB_PLATFORM_CHOICES]
            if handoff.kind == "config":
                # auto は自動(0)、空は指定なし。選択肢に無い名前は指定なしにする
                values["config_platform"] = names.index(handoff.platform) if handoff.platform in names else names.index("")
            elif handoff.kind == "auto" and handoff.platform in ("", AUTO_PLATFORM):
                values["config_platform"] = names.index(AUTO_PLATFORM)
            elif handoff.kind == "auto" and handoff.platform in names:
                values["config_platform"] = names.index(handoff.platform)
            elif handoff.kind == "auto":
                # 選択肢に無い名前は自動(0)にする(前の機種の選択を残さない。show の機種の欄にも入れない)
                values["config_platform"] = names.index(AUTO_PLATFORM)
            else:
                values["platform"] = handoff.platform
                values["command"] = handoff.show_command
            values["mode"] = handoff.mode
            self._form = values
            # 単純比較の設定は、この窓が今持っている設定のまま(組の設定で置き換えない。REQ-361 §2)。
            # 組の設定と違えば、比べ始めた後に帯で知らせる(下)
            self._adopt_raw_defaults()  # 前の設定のままのタブなら、先にいつも効く設定を読み込む
            self._handoff_raw_band = None
            self._leave_opened()  # 開いた保存の結果の表示は消す(REQ-120)
            # 一括比較から受け取った(空の窓の絵は隠す。ADR-0174 決定2)。比較を始めないときも画面へ伝える
            self._mark_compared(tell=True)
            for side in SIDES:
                self._set_source(side, sources[side])  # 区間は自動に戻し、欄を入れ直させ、保存を見直す
            # 受け取った入力(単純比較の設定は既定に替える。窓の設定に誤りがあっても作れる)
            remembered = self._input_with(DEFAULT_RAW_OPTIONS)
            if remembered is not None:
                # 比べない列(REQ-367)も、単純比較の設定と同じく既定(空)で覚える
                remembered = dataclasses.replace(remembered, skip_columns=())
            if handoff.origin is not None and remembered is not None:
                # 元の組の目印と受け取った入力を覚える。_set_source が捨てるので、その後で入れる。
                # 比べ終わったときに同じ入力なら結果を返す(REQ-362)
                self._back = (remembered, handoff.origin)
            if handoff.pair is not None:
                self._pair_mark = _PairMark(handoff, answer, remembered)
            inp = self._current_input()
            if inp is not None:
                if answer is not None:
                    # 欄を埋めた後の入力と一緒に待たせる(_set_source が捨てるので、その後で入れる)
                    self._handed = (inp, answer)
                # 答えの有無によらず、いつも比べる(ADR-0216 決定3)
                # 比べ始めたら、組の単純比較の設定と、この窓の設定(比べる設定)が違えば帯で知らせる(同じなら出さない。REQ-361 §2。_begin_handoff が入れる)。
                # 帯は次に比べるまで残す(_start が前の帯を消した後に入れる)
                started = self._begin_handoff(handoff.raw_options != self._raw.options)
                if not started:
                    # 始められなかった(一括比較が門を持っている)。入力欄だけ埋めて、まだ比べていないと窓の下で伝える
                    self._status[0] = HANDOFF_NOT_STARTED
            elif self._raw.options is None:
                # この窓の単純比較の設定に誤りがあるので、比べない(「比較実行」と同じ誤りの知らせ。REQ-361 §2)
                self._late_notice = {
                    "id": self._next_serial(),
                    **self._notice("\n".join(self._raw.problems), RAW_OPTIONS_INVALID_TITLE),
                }
        if started:
            self._session.gate_changed(self)
        self._changed()
        return True

    def _begin_handoff(self, differs: bool = False) -> bool:
        """ロックの中で呼ぶ。「比較画面で開く」の後の比較(ADR-0170 決定2・ADR-0216 決定3)。答えの有無によらず呼ぶ。始めたら True。

        「比較実行」を押せないとき(一括比較が門を持っている など)は始めない。待っている答えがあれば残し、次に「比較実行」を押した
        比較で確かめる。auto_compare の設定は読まない。AI は呼ばない。
        """
        if not self._can_run():
            return False
        inp = self._current_input()
        if inp is None:
            return False
        self._llm_notes = []
        self._full_text = False  # 新しく比較を始めたら「差分＋全文を送る」は外す(ADR-0158 決定1。_begin と同じ)
        self._send_masked = True  # 秘密語は伏せるに戻す(ADR-0270 決定2)
        started = self._start(inp, build_request(inp), None, None, RUN_HANDOFF, again=lambda: self._begin_handoff(differs))
        if started and self._waiting is None and differs:
            # 組の単純比較の設定と、この窓の設定(比べる設定)が違えば帯で知らせる。_start が前の帯を消した後に入れる(REQ-361 §2)
            self._handoff_raw_band = RAW_HANDOFF_DIFFERS
        return started

    # --- タブの入口が使う口(REQ-448。画面からは呼べない) ---

    def _unused(self) -> bool:
        """使っていない空のタブか。"""
        with self._lock:
            return self._unused_locked()

    def _unused_locked(self) -> bool:
        """ロックの中で呼ぶ。入力・結果・開いた保存・AI の会話・添付が無く、動いている処理が無く、比較の設定と
        「この窓だけの設定」が初めのまま。"""
        if self._busy() or self._closing or any(self._sources.values()):
            return False
        if self._has_result() or self._has_conversation() or self._attachments.items():
            return False
        return (
            self._form == DEFAULT_FORM
            and not self._skip_columns
            and not raw_typed_differs(self._raw, self._raw_baseline)
            and self._raw_context == self._raw_context_baseline
        )

    def _load_pair(self, sources: Mapping[Side, SideSource]) -> bool:
        """フォルダーからまとめて開く 1 組を入れる(REQ-448 §2)。使っていない空のタブでなければ何もせず False。

        2 つのファイルを同時に落としたときと同じく、自動の比較がオンなら比べる(ほかのタブが比較中なら順番待ち)。
        このタブは自動で AI に送らない。
        """
        with self._lock:
            if not self._unused_locked():
                return False
            self._auto_send_blocked = True
            for side in SIDES:
                self._set_source(side, sources[side])
            notice, started, _plan = self._auto_begin(skip=SIDES)  # どちらも読んだばかりなので、読み直しの予定は出ない
            if notice is not None:
                self._late_notice = {"id": self._next_serial(), **notice}
            if not started and self._session.batch_running(self):
                self._status[0] = HANDOFF_NOT_STARTED  # 入力だけ入れ、まだ比べていないと伝える
        if started:
            self._session.gate_changed(self)
        self._changed()
        return True

    def _same_pair(self, pair: BatchPair) -> bool:
        """このタブが、同じ一括比較の窓の同じ組を開いているか(入力を別のファイルに替えていたら違う)。"""
        with self._lock:
            mark = self._pair_mark
            if mark is None or mark.handoff.pair is None or self._opened is not None:
                return False
            known = mark.handoff.pair
            if known.owner is not pair.owner or known != pair:
                return False
            return all(
                (source := self._sources[side]) is not None and source.path == Path(path).absolute()
                for side, path in (("before", pair.before), ("after", pair.after))
            )

    def _revisit_handoff(self, handoff: CompareHandoff, answer: HandedAnswer | None) -> bool:
        """同じ組を開いているこのタブへ、もう一度「比較画面で開く」(REQ-448 §3)。移るだけでよければ True。

        比較中・返事待ちは止めずに移るだけ。次の全部を満たせば、結果と会話を残し、結果を返す先だけを今の一括比較の結果に
        合わせる。違えば False(呼ぶ側が読み直して比べ直す)。
        - 組の設定が前に受け取ったときと同じ
        - 新しく渡す一括比較の答えが無いか、前に受け取った物と同じ(答えが外れただけでは比べ直さない。このタブが返した結果で
          外れた答えは、読み直しても得られない)
        - 今のファイルの中身が、タブの今の入力とも、表示中の結果を出した入力とも同じ(タブで読み直して比べ直した後なら同じ)
        """
        with self._lock:
            mark = self._pair_mark
            if mark is None:
                return False
            same = mark.handoff == handoff and (answer is None or answer == mark.answer)
            if self._busy():
                if same:
                    self._return_to(mark, handoff)
                return True
            if not same or self._last_input() is None:
                return False
        try:
            on_disk = {"before": read_file(handoff.before), "after": read_file(handoff.after)}  # 読む間はロックを持たない
        except InputReadError:
            return False  # 読めない知らせは、読み直す道が出す
        with self._lock:
            if self._pair_mark is not mark:
                return False
            if self._busy():
                self._return_to(mark, handoff)  # 読む間に比較や質問が始まった。止めずに移るだけ
                return True
            compared = self._last_input()
            if compared is None:
                return False
            for side in SIDES:
                disk, current = on_disk[side], self._sources[side]
                if current is None or any(
                    (held.text, held.notes) != (disk.text, disk.notes) for held in (current, compared.side(side))
                ):
                    return False
            self._return_to(mark, handoff)
            return True

    def _return_to(self, mark: _PairMark, handoff: CompareHandoff) -> None:
        """ロックの中で呼ぶ。結果を返す先を、handoff の一括比較の結果に合わせる。

        入力は今のタブの物にする(タブで読み直した後も返るように)。比較の設定は受け取ったときのまま(タブで変えた設定の
        結果は返さない)。
        """
        remembered = mark.remembered
        before, after = self._sources["before"], self._sources["after"]
        if remembered is not None and before is not None and after is not None:
            remembered = dataclasses.replace(remembered, before=before, after=after)
        self._pair_mark = dataclasses.replace(mark, handoff=handoff, remembered=remembered)
        self._back = None
        if handoff.origin is not None and remembered is not None:
            self._back = (remembered, handoff.origin)

    # --- 音声入力の内側 ---

    def _voice_state(self) -> dict[str, Any]:
        hub = self._voice
        if hub is None:
            return {"ok": True, "voice": hidden_view()}
        hub.open()  # 最初の 1 回だけ、裏で探して起動する(画面の操作は止めない)
        return {"ok": True, "voice": hub.view()}

    def _voice_press(self, action: Any, pane: str) -> dict[str, Any]:
        hub = self._voice
        if hub is None:
            return {"ok": True, "voice": hidden_view()}
        correction: _Correction | None = None
        if hub.recording() and hub.wants_correction():
            with self._lock:  # 録音を止める押し方のときだけ。押したときの状態で、直してよいかを決める
                correction = self._voice_correction()
        hub.press(action, pane, correction)
        return {"ok": True, "voice": hub.view()}

    def _voice_correction(self) -> _Correction | None:
        """ロックの中で呼ぶ。押した面で、LLM で直してよいか(ADR-0233 決定4 / REQ-342 §3)。次のすべてを満たすときだけ持ち物を返す。

        - 閉じている途中でない
        - AI の答えがある(最初の送信が済んだ状態。保存した結果を開いて続きから質問できる状態も含む)
        - 開いた結果であるか、入力が比べたときと同じ(表示中の差分への質問に切り替わる状態〈_follow_up_target_ok が偽〉は直さない)
        - 開いた結果で、保存に送ったときの伏せる語が無いときは、追加の質問の確認に「はい」と答えた後(_saved_words_confirmed)
        - そのやり取りの送り先(_sent_profiles の 0。保存に profile が無ければ無い)がある
        - 使用中の AI プロファイルが送り先と同じ(保存から戻した記録は名前で、それ以外は id で比べる。設定を読めなければ直さない)
        送信中・MAX_TURNS・一括比較の門は問わない(直す送信はそれらに入れない)。
        """
        if self._closing:
            return None
        first = self._first_answer()
        if first is None or first.answer is None:
            return None
        if self._opened_saved is None and not self._input_unchanged():
            return None
        if not self._follow_up_target_ok():
            return None
        if self._opened_saved is not None and not first.secret_words and not self._saved_words_confirmed:
            return None
        sent = self._sent_profiles.get(0)
        if sent is None:
            return None
        try:
            current = destination_of(load_settings(**self._where, read_prompt=False))
        except SettingsError:
            return None
        if not same_destination(sent, current, self._sent_name_only):
            return None
        result_key = self._result_key()
        if result_key is None:
            return None
        return _Correction(
            context=voice_context(self._first_request, first.answer, self._turns),
            destination=sent,
            name_only=self._sent_name_only,
            words=tuple(first.secret_words or ()),
            epoch=self._follow_up_epoch,
            result_key=result_key,
            opened_saved=self._opened_saved,
        )

    def _voice_correction_valid(self, correction: _Correction) -> bool:
        """ロックの中で呼ぶ。押したときと同じやり取り・同じ結果・同じ開いた保存で、閉じていないか。"""
        return (
            not self._closing
            and self._follow_up_epoch == correction.epoch
            and self._opened_saved is correction.opened_saved
            and self._result_key() is correction.result_key
        )

    def _voice_correct(self, correction: _Correction, messages: list[Any], respond: Callable[[dict[str, Any]], None]) -> None:
        """llm_request を確かめて、やり取りの送り先の AI へ 1 回だけ送る(読みのスレッドから呼ばれる。hub のロックの外)。

        respond に {"content": 文字} か {"error": "failed"|"cancelled"|"refused"|"timeout"} を 1 回だけ渡す。
        送る文は messages の content を順に空行でつないだ 1 つの文(temperature・max_tokens・role は使わない)。
        _asking・_status・_turns・一括比較の門・保存の conversation には触らない。話した文字・送る文・返事は記録に出さない。
        """
        prompt: str | None = None
        client: LLMClient | None = None
        error: str | None = None
        with self._lock:
            if not self._voice_correction_valid(correction):
                error = "cancelled"
            else:
                # 追加の質問と同じ接続(やり取りの送り先のプロファイル)。ただし答えの見え方の決まり(LOOK_RULES)を足す包みは
                # 付けない(下の plan_llm の指定。rule_ai.py・組の案と同じ。送る文は messages の content をつないだものだけ。ADR-0177 決定4)
                try:
                    settings = load_settings(**self._where)
                except SettingsError:
                    settings = None
                if settings is None:
                    error = "failed"
                else:
                    plan = plan_llm(settings, client_factory=self._client_factory, look_rules=False)
                    if plan.send is None or plan.send.client is None:
                        error = "failed"
                    elif not same_destination(correction.destination, destination_of(settings), correction.name_only):
                        error = "cancelled"  # stop を書いた後に使用中のプロファイルが変わった
                    else:
                        prompt = voice_prompt(
                            messages, correction.words, plan.send.extra_secret_words, plan.send.max_prompt_chars
                        )
                        if prompt is None:
                            error = "refused"
                        else:
                            client = plan.send.client
        if prompt is None or client is None:
            respond({"error": error or "failed"})
            return

        def still_valid() -> bool:
            with self._lock:
                return self._voice_correction_valid(correction)

        self._voice_corrector.start(client, prompt, respond, still_valid)

    def _voice_cancel(self) -> dict[str, Any]:
        hub = self._voice
        if hub is None:
            return {"ok": True, "voice": hidden_view()}
        hub.cancel()
        return {"ok": True, "voice": hub.view()}

    def _voice_cancel_recording(self) -> None:
        """録音中なら取り消す(比べ直す・入力を変える・窓を閉じる・AI の窓を切り離す・戻すとき。ロックの中でも呼べる)。"""
        hub = self._voice
        if hub is not None:
            hub.cancel()
            hub.cancel_corrections()  # 直している最中の LLM の直しも取り消す(cancelled を返し、後から届いた返事は捨てる。REQ-342)
        self._voice_corrector.cancel_all()

    def _voice_deliver(self, destination: str, payload: dict[str, Any]) -> None:
        """hub の知らせを窓へ送る。両方か、押した面の窓(無ければ比較の窓)。片方の失敗で他方を止めない。"""
        compare_window, ai_window = self._window, self._ai_window
        if destination == VOICE_TARGET_BOTH:
            targets = [compare_window, ai_window]
        elif destination == VOICE_PANE_AI and ai_window is not None:
            targets = [ai_window]
        else:
            targets = [compare_window]
        for window in targets:
            if window is None:
                continue
            try:
                notify(window, payload)
            except Exception:  # noqa: BLE001 - 閉じた窓への知らせの失敗は捨てる
                pass

    def _reload_voice_settings(self) -> None:
        """設定の窓で保存した後(_on_settings_change がロックの外で呼ぶ)。音声入力の設定を読み直す。"""
        hub = self._voice
        if hub is not None:
            hub.settings_changed()

    # --- タブの行(ADR-0294 / REQ-447。画面からは呼べない) ---

    def _tab_facts(self) -> TabFacts:
        """タブの名前・印・閉じる前の確かめに要る事実。読むだけ(ファイルを読まない)。"""
        with self._lock:
            place = self._busy_place()
            confirm = self._pending.waiting
            saved_names = None
            if self._opened_saved is not None:
                inputs = self._opened_saved.records[0].meta.get("inputs") or {}
                before_name, after_name = (str((inputs.get(side) or {}).get("name") or "") for side in SIDES)
                saved_names = (before_name, after_name)
            first = self._first_answer()
            return TabFacts(
                before=self._sources["before"],
                after=self._sources["after"],
                saved_names=saved_names,
                failed=self._tab_failed(),
                comparing=self._worker is not None and place == "result",
                queued=self._waiting is not None and place == "result",
                ai_waiting=place == "ai" or confirm,
                confirm_waiting=confirm,
                diffs=self._tab_diffs(),
                answer=None if first is None else (first.asked_at, len(self._turns)),
                needs_confirm=self._has_result() or self._has_conversation(),
            )

    def _tab_failed(self) -> bool:
        """ロックの中で呼ぶ。結果が誤りか、最後の AI の送信が失敗したか。"""
        if self._failed or self._answer_progress.api_error_view() is not None:
            return True
        llm = None
        if self._mview is not None:
            if self._mview.status == "error":
                return True
            if self._multi is not None:
                llm = self._held_llm(self._multi[2])
        elif self._last is not None:
            if self._last[2].status == "error":
                return True
            llm = self._last[2].llm
        return llm is not None and llm.status == "skipped" and llm.reason in _SEND_FAILED_REASONS

    def _tab_diffs(self) -> int | None:
        """ロックの中で呼ぶ。表示している結果の差分の件数(まとめて比べたときは組の合計)。結果が無ければ None。"""
        if self._mview is not None:
            counts = [int(entry.row.diffs) for entry in self._mview.entries if entry.row.diffs.isdigit()]
            return sum(counts) if counts else None
        if self._opened_saved is not None:
            outcome = self._opened_saved.records[0].outcome
        elif self._last is not None:
            outcome = self._last[2]
        else:
            return None
        value = diff_count(outcome)
        return int(value) if value.isdigit() else None

    def _forget(self) -> None:
        """閉じたタブの入力・結果・会話・添付への参照を捨てる(_closed の後にだけ呼ぶ。REQ-447 §2-6)。"""
        with self._lock:
            self._reset_others()
            self._set_start_state()

    def _closed(self) -> None:
        """窓が閉じた(WebSession が窓の closed の知らせで呼ぶ)。実行中なら中止を頼み、戻ってきた結果は捨てる。"""
        self._rule_ai.closed()  # 「AI に式を頼む…」の確認と送信を捨てる(元の行も捨てる。REQ-314)
        self._voice_corrector.cancel_all()  # LLM の直しの送信は、子の標準入力を閉じる前に cancelled を返す(REQ-342)
        if self._voice is not None:
            self._voice.close()  # 録音中なら cancel を書き、子を止める(裏のスレッド。窓を閉じる処理は待たない)
        queued = False
        with self._lock:
            if self._waiting is not None:
                queued = True
                self._leave_waiting()  # 順番待ちの列から外す(番が来ていれば次へ渡す)
            if self._worker is not None:
                self._worker.cancel()  # 工程の境目で止まる。門はワーカーが戻ったときに返す
                self._abandon_slot_wait(self._ai_ticket)  # AI の枠を待っているなら送らずに終わらせる
            if self._asking is not None:
                self._asking.cancelled = True  # 送った要求は止められない。門は答えが届いたときに返す
                self._abandon_slot_wait(self._asking.ticket)
            self._closing = True
            self._pending.clear_analysis()
            self._opened = None
            self._opened_saved = None
            self._handed = None  # 窓を閉じたら一括比較の答えは捨てる(ADR-0170 決定4)
            self._back = None  # 結果を返す元の組も捨てる(REQ-362)
            self._clear_follow_up()
            self._attachments.clear()  # 添付の一覧と会話の値も捨てる(メモリだけに持つ。REQ-412)
        if queued:
            self._session.gate_changed(self)  # 順番待ちの列から外れたことで番が来る窓を動かす(ロックの外で)

    def _close(self) -> dict[str, Any]:
        self._closed()
        with self._lock:
            result = self._ok()
        if self._window is not None:
            self._window.destroy()
        return result


# AI の送信が失敗した理由(タブの印の「誤り」。送らないことにした・差分が無いなどは入れない)
_SEND_FAILED_REASONS = frozenset(
    {
        "no_api_key",
        "client_unavailable",
        "not_configured",
        "placeholder_base_url",
        "cli_not_found",
        "connection_error",
        "api_error",
        "internal_error",
    }
)


# 読むだけの処理(状態を変えない)。呼んだ後に、もう一方の窓へ知らせない(2つの窓が読み直しを送り合わないように。ADR-0160)
_READ_ONLY = frozenset(
    {
        CompareApi._state,
        CompareApi._state_for,
        CompareApi._result,
        CompareApi._answer_result,  # ai_result()(ADR-0289)。result() の AI の部分だけ
        CompareApi._ai_result,
        CompareApi._jump,
        CompareApi._all,
        CompareApi._state_rows,  # 「状態の変化」のタブの行(REQ-407。_all と同じく読むだけ)
        CompareApi._prompt_text,  # 欄に入れる本文を返すだけ(REQ-410。送らない。AI の窓からは直接呼ぶ)
        CompareApi._partner_choices,
        CompareApi._remember_split,
        CompareApi._remember_structured_list_split,
    }
)
