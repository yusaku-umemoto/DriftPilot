// AI の面を描く部品（ADR-0160 決定2 / REQ-220 §5.1）。比較の窓（compare.js）の右の面と、AI の窓（ai_pane.js）の両方が使う。
// REQ-206 で compare.js に書いた AI の面の部分（吹き出し・1つのボタン・Enter・コピー・選択肢・途中の答え・確認のダイアログ）を移した。
//
// ★ 受け取った文字は textContent だけで描く（dom.js の make・text と answer_view.js の renderAnswer）。HTML として解釈する書き方は使わない。
// 押せるか・送るか・確かめるかは Python が決める。ここで決めるのは1つのボタンの名前（Python が渡す材料と、欄の文字の有無だけで決める）。
// 打った文と質問の文は Python に渡すだけで、ここには残さない（窓を移ると消える。ADR-0160 決定5）。
//
// createAiView に渡すもの:
// - $: id で要素を取る関数
// - call(name, ...args): Python のメソッドを呼ぶ口。form（比較の設定の欄の値）は渡さない
//   （比較の窓は form が要るメソッドに form() を足す包みを渡し、AI の窓は Python が持つ form を使う）
// - act(name, ...args): call してから、その窓の handle（知らせを出して描き直す）に渡す口
// - on: 知らせの登録の口（受け取るだけ。"compare.changed"・"compare.partial" の登録は各ページが行う）
// - afterPreview(result): 確認のダイアログの答えを渡した後の返事を出す、その窓の handle
// 文はページが data-text・data-label で要素に入れたものを読む（吹き出しの名前は #ai-title、コピーの名前は #llm-copy の title）。
// 1つのページで1回だけ呼ぶ（状態はこのモジュールに持つ）。

import { make, text } from "./dom.js";
import { confirm, notice, sendPanel } from "./dialog.js";
import { renderAnswer } from "./answer_view.js";
import { renderAttachmentList } from "./attachments_view.js"; // 添付の一覧（REQ-412。確認の添付の枠は send_confirm.js）
import { buildSendConfirm } from "./send_confirm.js"; // 送る前の確認の本文（REQ-431）
import { updateAnswer } from "./answer_view.js"; // 届くたびの描き直しは、変わった所だけ
import { bubble, copyButton, copyIcon, copyText } from "./answer_copy.js";
import { revealCharacters } from "./character.js"; // キャラクターの絵（ADR-0174 / REQ-236）
import { createVoice } from "./voice.js"; // 入力欄の横のマイクのボタン（ADR-0233 / REQ-341）
import { createPlusMenu, fitInputHeight, foldedRounds } from "./ai_compose.js"; // 入力の面の部品（REQ-434）
import { renderOtherTabs } from "./other_tabs.js"; // 「ほかのタブも送る ▾」（REQ-449）

let $ = null;
let call = null;
let act = null;
let afterPreview = null;
let confirmDialog = confirm; // はい・いいえの確かめ（createAiView の options.confirm で替えられる。動きのテストで答えを決めるため）
let question = null;

// 欄の文にこの印があれば、欄の文を「この 1 回のプロンプト」として送る（send_prompt。REQ-410 / ADR-0275 決定2）。
// 印の数・知らない印の確かめと送るかどうかは Python が決める。ここで見るのは、印があるかどうかだけ
const DIFF_MARK = "{{diff}}";

let view = null; // いま描いている状態
// 描いたやり取りの番号と数・欄を空にした番号・出した確認の番号・描いた結果の番号
const shown = {
  followUp: null,
  turns: 0,
  clear: null,
  prefill: null, // 見た「決まった質問を入れる合図」の番号（view.ai.prefill.seq。REQ-366 §6）
  preview: null,
  result: 0,
  apiError: null, // 描いた API のエラーの文の番号（ADR-0168 決定5）
  character: false, // やり取りを描いたときの characterOn（変わったら番号が同じでも作り直す。ADR-0245 決定2）
};
let llmCopy = null; // 最初の答えのコピーの文（Python が渡した、赤字の印を外した答え）
// 届いたところまでの答え（ADR-0157 決定5〜7）。吹き出しの要素・描いた（か消した）番号・結果を読んだ後に消す印
let partialBubble = null;
let partialAvatar = null; // 途中の答えの吹き出しの上の顔と名前の行（キャラクターがオンのときだけ。ADR-0181 決定1）
let partialCharacter = false; // 途中の答えの吹き出しを作ったときの characterOn（変わったら足す・外す。ADR-0245 決定2）
let lastPartial = null; // 最後に描いた途中の答えの引数 [blocks, stoppedNote, thinking]（顔の行を足すときに描き直す）
let partialRevision = 0;
let partialDropAfterResult = false;
// AI が考えている内容（ADR-0169 決定4）。折りたたみの要素（1つを使い回す）・自動でたたんだか・
// 届いている途中の考えか（真の間はクルクルを隠す）・全部届いた後に描いた考えの番号（view.thinking.revision）
let thinkingBox = null;
let thinkingFolded = false;
let thinkingLive = false;
let thinkingRevision = null;
let plus = null; // 入力欄の中の「＋」のメニュー（REQ-434 決定9）
let fold = { rounds: [], open: false, revision: null }; // 前のやり取りのたたみ（決定5）。往復ごとの要素と、開いているか・描いたやり取りの番号
let voice = null; // 入力欄の横のマイクのボタン（最初の描画のときに状態を取り始める）
let aiPending = false; // AI の面のボタンの呼び出しを待っている間（Shift+Enter の二度押しで重ねて呼ばない）
// AI に送る間のクルクル（ADR-0164 決定5）。最後の view の ai_busy（{text} か null。出すかは Python が決める）
let aiBusy = null;
// キャラクターの絵を出すか（view.character。ADR-0174 決定1）。考え中の絵（スピナーの代わり）と警告の絵に使う
let characterOn = false;
const THINKING_IDS = ["character-ai-thinking", "character-ai-thinking-still"];

// 描くときに読む決まった文（ページが data-text・data-label で入れた文）
function answerLabel() {
  return $("ai-title").textContent;
}

function copyLabel() {
  return $("llm-copy").title;
}

// 答えの吹き出しの上の顔と名前の行（ADR-0181 決定1）。キャラクターがオンのときだけ呼ぶ。
// ページの #llm-avatar と同じ形を make（createElement と textContent）だけで作る。title と名前は、
// ページが data-title・data-text で #llm-avatar の中に入れた文を読む（顔の絵は文の代わりにしない。alt は空で読み上げない）。
// round は追加の質問の往復の番号（前のやり取りのたたみで、顔の行も吹き出しと一緒に隠すために付ける。最初の答えと途中の答えは付けない）
function avatarRow(round = null) {
  const source = $("llm-avatar");
  const face = make("img", "pilot-avatar", null);
  face.src = "character/avatar.png";
  face.alt = "";
  face.setAttribute("aria-hidden", "true");
  face.title = source.querySelector(".pilot-avatar").title;
  const row = make("div", "pilot-avatar-row", null);
  row.append(face, make("span", "pilot-avatar-name", source.querySelector(".pilot-avatar-name").textContent));
  if (round !== null) {
    row.dataset.round = String(round);
  }
  return row;
}

// 最初の答えの吹き出しの上の行（#llm-avatar）は、キャラクターがオンで、#llm-bubble が出ているときだけ出す。
function syncAvatar() {
  $("llm-avatar").hidden = !characterOn || $("llm-bubble").hidden;
}

function note(id, value) {
  $(id).hidden = value === null;
  text($(id), value);
}

// 選択の欄の選択肢を描く（並びが変わったときだけ作り直す）。names は文字の並び。
function renderChoices(select, names) {
  if (Array.from(select.options).map((option) => option.text).join("\n") === names.join("\n")) {
    return;
  }
  select.replaceChildren(
    ...names.map((name) => {
      const option = make("option", "", name);
      option.value = name;
      return option;
    }),
  );
}

// view の AI の面の部分を描く（確認のダイアログは番号が変わったときだけ出す）。
function render(next) {
  view = next;
  // 最初の描画（ページの文を入れた後）で、音声入力の状態を取り始める。送信中でも録音・挿入はできる（欄を書くだけ）
  voice.start();
  aiBusy = next.ai_busy;
  characterOn = next.character === true;
  // キャラクターがオンなら、空の面の案内を Mirarin の文に替える（ADR-0181 決定2）。
  // オフなら元の文に戻す（設定の窓で保存したら開いている窓も変わる。ADR-0245 決定2。元の文は隠した #ai-empty-plain から読む）
  if (characterOn) {
    text($("ai-empty"), $("ai-empty-character").textContent);
  } else {
    text($("ai-empty"), $("ai-empty-plain").textContent);
  }
  syncAvatar();
  renderFirstRequest(next.follow_up);
  renderFirstAdded(next.follow_up);
  renderFollowUp(next.follow_up);
  renderFold(next.follow_up);
  renderApiError(next.api_error ?? null);
  renderPartial(next);
  syncPartialCharacter();
  renderThinking(next);
  paintBusy();
  renderAi(next.ai);
  renderFullText(next.full_text);
  renderSendMasked(next.send_masked);
  // まとめて比べたときも、全部の組をまとめた送る文の全文を見せる1件の確認（ADR-0152 決定3。組のチェックは無い）
  if (next.preview !== null && next.preview.id !== shown.preview) {
    shown.preview = next.preview.id;
    showPreview(next.preview);
  }
  // 送っている間に話した文字は、欄を空にする処理（renderFollowUp・renderAi の clear）が済んだ後、送り終わった view で入れる（REQ-341）
  voice.flush();
}

// --- AI の面（ADR-0148 決定4・5・8） ---
// 吹き出し（bubble）・コピーのボタン（copyButton。title と aria-label は「コピー」）・アイコン（copyIcon）・
// クリップボードへのコピー（copyText）は answer_copy.js（一括比較の窓と同じ部品。REQ-213）

// 最初の依頼（ADR-0179 決定1）。#ai-empty と #llm-bubble の間の右の吹き出し（#first-request。追加の質問と同じ形）に、
// Python が渡した文（follow_up.first_request）を textContent だけで（dom.js の text で）入れる。null（と答えが無いとき）は隠す。
// ★ 最初の解析の考えの折りたたみは #llm-bubble の直前、途中の吹き出しは #follow-up-turns の後に置くので、
// どちらもこの吹き出しより下になる（placeThinking・paintPartial の置き場所は変えない）。
function renderFirstRequest(followUp) {
  const value = followUp === null ? null : (followUp.first_request ?? null);
  $("first-request").hidden = value === null;
  text($("first-request-text"), value);
}

// 最初の送信で足した別の比較の吹き出し（follow_up.first_added。REQ-449 §6）。最初の依頼の吹き出しの下に出す。無ければ隠す
function renderFirstAdded(followUp) {
  const added = followUp === null ? null : (followUp.first_added ?? null);
  const box = $("first-added");
  box.hidden = added === null;
  box.replaceChildren(...(added === null ? [] : [addedBubble(added)]));
}

// AI の答えへの追加の質問（ADR-0081）。やり取りは番号が変わったときだけ描き直し、質問は右・回答は左の吹き出しで、
// 1本のスクロールに順に並べる（文字は textContent だけ）。増えたら下まで送る。
// 追加の質問の文は、答えが届いてやり取りが増えたときだけ欄から消す（失敗・中止・断られたときは欄に残す）。
function renderFollowUp(followUp) {
  if (followUp === null) {
    if (shown.followUp !== null) {
      $("follow-up-turns").replaceChildren();
    }
    shown.followUp = null;
    shown.turns = 0;
    note("follow-up-note", null);
    return;
  }
  // キャラクターの設定が変わったときも作り直す（顔と名前の行を足す・外す。欄を空にする条件と下まで送る動きは変えない。ADR-0245 決定2）
  if (followUp.revision !== shown.followUp || shown.character !== characterOn) {
    shown.followUp = followUp.revision;
    shown.character = characterOn;
    const fragment = document.createDocumentFragment();
    for (const turn of followUp.turns) {
      let item;
      if (turn.blocks) {
        // 回答は答えの欄と同じ形で描く。質問の文は今のまま文字で描く（REQ-204 §3）
        const answer = make("div", "pilot-answer", null);
        renderAnswer(answer, turn.blocks);
        item = bubble("ai", turn.label);
        item.append(answer, copyButton(turn.copy, copyLabel()));
        // キャラクターがオンなら、回答の吹き出しの上に顔と名前の行を足す（ADR-0181 決定1。コピーの文は変えない）
        if (characterOn) {
          fragment.append(avatarRow(turn.round));
        }
      } else if (turn.kind === "added") {
        item = addedBubble(turn);
      } else {
        item = bubble("me", turn.label);
        item.append(make("p", "pilot-lines", turn.text));
      }
      markRound(item, turn.round);
      fragment.append(item);
    }
    $("follow-up-turns").replaceChildren(fragment);
    if (followUp.turns.length > shown.turns) {
      question.value = "";
      scrollChat();
    }
    shown.turns = followUp.turns.length;
  }
  note("follow-up-note", followUp.note);
}

// 会話に足した差分の吹き出し（REQ-434 §6.6）。題と、送った形の差分の行（等幅）。質問の吹き出しの前に右側へ並ぶ。文字は textContent だけ
function addedBubble(turn) {
  const item = bubble("me", turn.label);
  item.className += " pilot-bubble--added";
  item.append(make("p", "pilot-added-title pilot-lines", turn.title));
  // 別の比較は、足したタブの名前と件数の行だけを出す（長い全文は入れない。REQ-449）。表示中の差分も一緒に足したときは、その行も出す
  for (const line of turn.compares ?? []) {
    item.append(make("p", "pilot-added-compare pilot-lines", line));
  }
  if (turn.text) {
    item.append(make("pre", "pilot-added-lines pilot-mono", turn.text));
  }
  return item;
}

// やり取りの往復の番号を要素に付ける（前のやり取りのたたみが、吹き出しごとに隠すか決めるのに読む）
function markRound(el, round) {
  el.dataset.round = String(round);
}

// 前のやり取りのたたみ（REQ-434 §5 / ADR-0285 決定5）。Python が follow_up.fold（{hidden, label}。たたまないときは null）を渡すので、
// 往復の番号が hidden より小さい吹き出しに data-folded を付ける（CSS で隠す。開けば今の吹き出しのまま読め、コピーもできる）。
// 見せ方だけで、送るやり取り・保存は変えない。やり取りの番号（revision）が変わったら、閉じた形で描き直す。
// 往復 0 は最初の依頼と答え（#first-request・#llm-bubble・顔の行）、1 以降は追加の質問のやり取り（吹き出しの data-round）。
function renderFold(followUp) {
  const button = $("follow-up-fold");
  const info = followUp === null ? null : (followUp.fold ?? null);
  const revision = followUp === null ? null : followUp.revision;
  if (revision !== fold.revision) {
    fold.revision = revision;
    fold.open = false;
  }
  const items = [
    [0, $("first-request")],
    [0, $("first-added")],
    [0, $("llm-avatar")],
    [0, $("llm-bubble")],
    ...Array.from($("follow-up-turns").children).map((el) => [Number(el.dataset.round), el]),
  ];
  const flags = foldedRounds(
    info,
    items.map(([round]) => round),
    fold.open,
  );
  items.forEach(([, el], index) => {
    if (flags[index]) {
      el.dataset.folded = "true";
    } else {
      delete el.dataset.folded;
    }
  });
  button.hidden = info === null;
  button.setAttribute("aria-expanded", String(fold.open));
  text(button, info === null ? "" : `${fold.open ? "▼" : "▶"} ${info.label}`);
}

// API が返したエラーの文の折りたたみ（ADR-0168 決定5）。null なら隠す。題・文・注記は textContent だけで入れる。
// 既定は閉じる。番号（revision）が変わったときだけ閉じ直す（利用者が開いたままなら、ほかの描き直しでは閉じない）。
// キャラクターがオンなら、文を出している間だけ文の左に警告の絵を出す（ADR-0174 決定2。#api-error-row を横に並べる印を付ける）。
function renderApiError(apiError) {
  const box = $("api-error");
  const warning = characterOn && apiError !== null;
  revealCharacters(["character-warning"], warning);
  if (warning) {
    $("api-error-row").dataset.character = "on";
  } else {
    delete $("api-error-row").dataset.character;
  }
  if (apiError === null) {
    box.hidden = true;
    box.open = false;
    shown.apiError = null;
    return;
  }
  text($("api-error-title"), apiError.title);
  text($("api-error-text"), apiError.text);
  text($("api-error-note"), apiError.note);
  if (apiError.revision !== shown.apiError) {
    shown.apiError = apiError.revision;
    box.open = false;
  }
  box.hidden = false;
}

// AI の面の答えの欄を一番下まで送る。
function scrollChat() {
  const chat = $("ai-chat");
  chat.scrollTop = chat.scrollHeight;
}

// --- 届いたところまでの答え（ADR-0157 決定5〜7） ---
// 吹き出しはやり取りの最後（追加の質問のやり取りの後ろ）の左に1つだけ置き、Python が読み取ったブロックを renderAnswer で描く。
// コピーのアイコンは付けない（全部届いた答えだけ）。中止したときは注記を吹き出しの下に文字で出す。

// 答えの欄のスクロールが、いちばん下から 40px 以内か（そうなら描いた後も下に送る）。
function chatAtBottom() {
  const chat = $("ai-chat");
  return chat.scrollHeight - chat.scrollTop - chat.clientHeight <= 40;
}

// thinking は考えの形（{text, cut, cut_note} か null。ADR-0169 決定4）。答えのブロックが空なら吹き出しは作らない
// （考えだけのとき。中止の注記を出すときだけは、注記のために作る）。
function paintPartial(blocks, stoppedNote, thinking) {
  const follow = chatAtBottom();
  const hasAnswer = Array.isArray(blocks) && blocks.length > 0;
  lastPartial = [blocks, stoppedNote, thinking];
  if (hasAnswer || stoppedNote) {
    if (partialBubble === null) {
      partialBubble = bubble("ai", answerLabel());
      $("follow-up-turns").after(partialBubble);
      partialCharacter = characterOn;
      // キャラクターがオンなら、吹き出しの直前に顔と名前の行を足す（ADR-0181 決定1。外すときは一緒に外す）
      if (characterOn) {
        partialAvatar = avatarRow();
        partialBubble.before(partialAvatar);
      }
    }
    // 変わっていないブロック（と答えの欄・止めた知らせ）の要素は残す
    let answer = partialBubble.firstElementChild;
    if (answer === null || !answer.classList.contains("pilot-answer")) {
      answer = make("div", "pilot-answer", null);
      partialBubble.replaceChildren(answer);
    }
    updateAnswer(answer, blocks);
    const oldNote = answer.nextElementSibling;
    if (!stoppedNote) {
      if (oldNote !== null) {
        oldNote.remove();
      }
    } else if (oldNote === null || oldNote.textContent !== stoppedNote) {
      if (oldNote !== null) {
        oldNote.remove();
      }
      partialBubble.append(make("p", "pilot-note pilot-lines", stoppedNote));
    }
  } else if (partialBubble !== null) {
    // 考えだけの知らせで、前の流れの吹き出しが残っていれば外す
    partialBubble.remove();
    partialBubble = null;
    dropPartialAvatar();
    partialDropAfterResult = false;
  }
  if (thinking) {
    thinkingLive = true;
    thinkingRevision = null;
    paintThinking(thinking);
    // 置き場所: 途中の答えの吹き出しの直前、無ければやり取りの直後（吹き出しが入る場所）
    placeThinking(partialBubble, partialBubble === null);
    // 答えのブロックが初めて空でなくなったら1回だけたたむ（その後は利用者の操作に任せる）
    if (hasAnswer && !thinkingFolded) {
      thinkingBox.open = false;
      thinkingFolded = true;
    }
  } else {
    dropThinking();
  }
  // 途中の答えが出たらクルクルは隠す（知らせは view を伴わないので、ここでも同じ決まりで描く）
  paintBusy();
  if (follow) {
    scrollChat();
  }
}

// --- AI が考えている内容（ADR-0169 決定4〜6） ---
// 灰色の折りたたみ（details.pilot-thinking）を1つだけ JS が作って使い回す。中は題（summary）・考えの文・切ったときの断り書き・注記。
// どれも textContent だけで入れる（整形しない。answer_blocks に通さない）。題と注記はページの隠した要素の文を読む。

function paintThinking(thinking) {
  if (thinkingBox === null) {
    thinkingBox = make("details", "pilot-thinking", null);
    thinkingBox.open = true; // 作ったときは開いて出す
    thinkingFolded = false;
  }
  const parts = [make("summary", "", $("ai-thinking-title").textContent), make("p", "pilot-lines", thinking.text)];
  if (thinking.cut && thinking.cut_note) {
    parts.push(make("p", "pilot-note", thinking.cut_note));
  }
  parts.push(make("p", "pilot-note", $("ai-thinking-note").textContent));
  thinkingBox.replaceChildren(...parts);
}

// 折りたたみを anchor の直前に置く（移す必要があるときだけ動かす。開き具合はそのまま）。
// afterTurns が真なら、anchor が無くても #follow-up-turns の直後に置く。
// anchor（吹き出し）のすぐ上に顔と名前の行があれば、行のさらに上に置く（「顔の行 → 吹き出し」を離さない。ADR-0181 決定1）。
function placeThinking(anchor, afterTurns) {
  if (afterTurns) {
    const turns = $("follow-up-turns");
    if (turns.nextSibling !== thinkingBox) {
      turns.after(thinkingBox);
    }
    return;
  }
  const above = anchor ? anchor.previousElementSibling : null;
  if (above !== null && above.classList.contains("pilot-avatar-row")) {
    anchor = above;
  }
  if (anchor && thinkingBox.nextSibling !== anchor) {
    anchor.before(thinkingBox);
  }
}

function dropThinking() {
  thinkingLive = false;
  thinkingRevision = null;
  if (thinkingBox === null) {
    return;
  }
  thinkingBox.remove();
  thinkingBox = null;
  thinkingFolded = false;
}

// 全部の答えが届いた後の考え（view.thinking）。途中の答えがある間は知らせの側で描く。知らせより古い view は捨てる。
// 置き場所は、解析の答えなら #llm-bubble の直前、追加の質問なら最後の左の吹き出しの直前。
// 同じ番号なら開き具合を変えない。新しい番号で、まだ自動でたたんでいなければたたむ（答えはもう届いている）。
function renderThinking(next) {
  if (next.partial_revision < partialRevision || next.partial !== null) {
    return;
  }
  const thinking = next.thinking ?? null;
  if (thinking === null) {
    dropThinking();
    return;
  }
  thinkingLive = false;
  paintThinking(thinking);
  let anchor = $("llm-bubble");
  if (thinking.target === "follow_up") {
    const answers = $("follow-up-turns").querySelectorAll(".pilot-bubble--ai");
    anchor = answers.length > 0 ? answers[answers.length - 1] : null;
  }
  placeThinking(anchor, anchor === null);
  if (thinking.revision !== thinkingRevision) {
    thinkingRevision = thinking.revision;
    if (!thinkingFolded) {
      thinkingBox.open = false;
      thinkingFolded = true;
    }
  }
}

// キャラクターの設定が変わったとき、届いている途中の答えの吹き出しの上の顔と名前の行を外す・足す（ADR-0245 決定2）。
// 吹き出しの中身と送信には触らない（足すときは、同じ引数でもう一度描いて、吹き出しの前に行を作る）。
function syncPartialCharacter() {
  if (partialBubble === null || partialCharacter === characterOn) {
    return;
  }
  partialCharacter = characterOn;
  if (!characterOn) {
    dropPartialAvatar();
  } else if (lastPartial !== null) {
    partialBubble.remove();
    partialBubble = null;
    paintPartial(...lastPartial);
  }
  if (thinkingBox !== null && thinkingLive) {
    placeThinking(partialBubble, partialBubble === null);
  }
}

// 途中の答えの吹き出しの上の顔と名前の行を外す（吹き出しを外すときに一緒に呼ぶ）。
function dropPartialAvatar() {
  if (partialAvatar !== null) {
    partialAvatar.remove();
    partialAvatar = null;
  }
}

function dropPartial() {
  partialDropAfterResult = false;
  if (partialBubble === null) {
    return;
  }
  partialBubble.remove();
  partialBubble = null;
  dropPartialAvatar();
  paintBusy(); // 答えが無ければ案内に戻す（まだ送っている間ならクルクルに戻す）
}

// --- AI に送る間のクルクル（ADR-0164 決定5） ---
// 答えの欄の下（やり取りと途中の答えの後ろ）に、小さいクルクルとステータスの行と同じ文を出す。
// view.ai_busy が null のときと、途中の答えの吹き出しか届いている途中の考えがあるときは隠す。
// 隠れていたものを出したときだけ見える所まで送る。
function paintBusy() {
  const busy = $("ai-busy");
  const show = aiBusy !== null && partialBubble === null && !(thinkingLive && thinkingBox !== null);
  const appeared = show && busy.hidden;
  busy.hidden = !show;
  text($("ai-busy-text"), show ? aiBusy.text : "");
  // キャラクターがオンなら、スピナーを隠して考え中の絵を出す（文はそのまま。ADR-0174 決定2）
  $("ai-busy-spinner").hidden = characterOn;
  revealCharacters(THINKING_IDS, characterOn);
  syncEmpty();
  if (appeared) {
    busy.scrollIntoView({ block: "nearest" });
  }
}

// 答えが無いときの案内（#ai-empty）。答え・途中の答え・考えの折りたたみ・クルクルのどれかが出ている間は隠す。
function syncEmpty() {
  $("ai-empty").hidden =
    !$("llm-bubble").hidden || partialBubble !== null || thinkingBox !== null || !$("ai-busy").hidden;
}

// Python からの知らせ（"compare.partial"）。古い番号は捨てる。考え（thinking）も同じ知らせで届く（ADR-0169 決定4）。
function drawPartial(event) {
  if (event.revision <= partialRevision) {
    return;
  }
  partialRevision = event.revision;
  paintPartial(event.blocks, null, event.thinking ?? null);
}

// view の partial に合わせる。知らせより古い view は捨てる。null になったら吹き出しを消す
// （結果の番号が変わったときは、結果を読み終えてから消す。答えが一瞬消えないように）。
function renderPartial(next) {
  if (next.partial_revision <= partialRevision) {
    return;
  }
  partialRevision = next.partial_revision;
  if (next.partial === null) {
    if (next.result_revision !== shown.result) {
      partialDropAfterResult = true;
    } else {
      dropPartial();
    }
    return;
  }
  paintPartial(next.partial.blocks, next.partial.stopped ? next.partial.note : null, next.partial.thinking ?? null);
}

// AI の面の操作（ADR-0148 決定4・5）。選択肢は Python が渡した名前と使用中の位置で描き、描くたびに位置を合わせ直す。
function renderAi(ai) {
  // 選べるのは AI プロファイルだけ（見出しの右。プロンプトは入力欄の「＋」のメニューで選ぶ。REQ-434 決定9）
  const select = $("ai-profile");
  renderChoices(select, ai.profiles);
  select.selectedIndex = ai.profile;
  select.disabled = !ai.can_choose || ai.profiles.length === 0;
  note("ai-note", ai.note);
  // まとめて比べたとき: 送る組の数と、1 つもチェックしていないときの押せない理由（REQ-265。文は Python が決める）
  note("ai-send-pairs", ai.send_pairs ?? null);
  note("ai-send-reason", ai.send_reason ?? null);
  renderTarget(ai);
  // 印はいつもと違う送り方のときだけ、帯は 1 本にまとめた文（どちらも Python が決める。REQ-434 §4）
  const marks = ai.marks ?? { full_text: false, unmasked: false };
  $("ai-mark-full").hidden = marks.full_text !== true;
  $("ai-mark-unmasked").hidden = marks.unmasked !== true;
  note("ai-band", ai.band ?? null);
  question.placeholder = ai.placeholder ?? "";
  question.disabled = !ai.input_enabled;
  // 承認して送った答えが届いたら、解析の前に打った文を欄から消す（「送信しない」・中止・失敗では残す。REQ-206 §6）
  if (ai.clear !== shown.clear) {
    if (shown.clear !== null) {
      question.value = "";
    }
    shown.clear = ai.clear;
  }
  // 単純比較の 1 行だけを聞く合図（ai.prefill。REQ-366 §6）。番号が変わったときだけ、欄を決まった質問で置き換えて欄に移る。
  // 最初の描画で見た番号は使わない（窓を開いただけでは入れない）。送るのは利用者が送ったときだけ（ここでは送らない）。
  // 比較の窓と AI の窓のどちらも、この部品で同じに動く
  const prefill = ai.prefill ?? null;
  if (prefill !== null) {
    if (shown.prefill === null) {
      shown.prefill = prefill.seq;
    } else if (prefill.seq !== shown.prefill) {
      shown.prefill = prefill.seq;
      question.value = prefill.text;
      question.focus();
    }
  }
  renderAttachments(ai.attachments ?? null);
  renderOthers(ai.others ?? null);
  renderAsk();
}

// 質問の対象の行（REQ-434 §2 / ADR-0285 決定1）。「質問の対象」の文字はページに置いてあり、ここは太字の名前（ai.target_name）か、
// 右クリックで選んだ 1 行の印（ai.target_row: 題・「×」の名前・− と + の行）を、Python が渡した文のまま textContent だけで描く。
// 「×」は Python に頼むだけ（1 行の対象を外して表示中の差分全体に戻すのは Python。clear_shown_row）。対象が無いときは行ごと隠す。
function renderTarget(ai) {
  const name = ai.target_name ?? null;
  const row = ai.target_row ?? null;
  $("ai-target").hidden = name === null || row !== null;
  text($("ai-target"), name === null || row !== null ? "" : name);
  $("ai-target-chip").hidden = row === null;
  text($("ai-target-chip-text"), row === null ? "" : row.title);
  const clear = $("ai-target-clear");
  clear.title = row === null ? "" : row.clear;
  clear.setAttribute("aria-label", row === null ? "" : row.clear);
  const lines = $("ai-target-lines");
  lines.hidden = row === null;
  lines.replaceChildren(
    ...(row === null ? [] : row.lines).map((line) => {
      const item = make("li", "pilot-ai-target-line", null);
      // 行の頭に − と +（変更前・変更後）、行の番号、行の文字を並べる。文字は textContent だけ
      item.append(make("span", "pilot-ai-target-op", line.op), make("span", "pilot-ai-target-no", String(line.no)), make("span", "pilot-ai-target-text", line.text));
      return item;
    }),
  );
  const holder = $("ai-target").parentElement;
  if (holder) {
    holder.hidden = name === null && row === null;
  }
}

// 「ほかのタブも送る ▾」（REQ-449）。開け閉めとチェックは Python に渡すだけで、状態は次の view で描き直す
function renderOthers(others) {
  renderOtherTabs($, others, {
    onOpen: (open) => act("set_others_open", open),
    onCheck: (number, checked) => act("set_other_tab", number, checked),
    onFull: (number, checked) => act("set_other_full", number, checked),
  });
}

// 添付の一覧（REQ-412 / ADR-0276 決定1）。一覧は Python が渡した値（名前・大きさ・種類・状態の文・外すボタンの名前）を
// textContent だけで描く。外すは id を Python に渡すだけ。外せるか・添付できるかは Python が決める（view.ai.attachments.can_change）。
// 添付は入力欄の「＋」のメニューから入れる（plusItems）
function renderAttachments(attachments) {
  renderAttachmentList(
    $("ai-attachments"),
    attachments,
    (id) => act("remove_attachment", id),
    (id, value) => act("set_attachment_pages", id, value),
  );
}

// 「差分＋全文を送る」（ADR-0158 決定1・9・10）。チェック・押せるか・押せない理由（title）・案内は Python の値で描くだけ（判断はしない）。
function renderFullText(fullText) {
  const check = $("send-full-text");
  check.checked = fullText.checked;
  check.disabled = !fullText.enabled;
  // 押せない理由（fullText.reason）か、まとめての比較で全文を付ける組（fullText.target_note）を
  // チェックのすぐ下の注記と title に出す（ADR-0175 決定1・2）。文は Python が決め、ここでは textContent で入れるだけ
  const reason = fullText.reason !== null ? fullText.reason : fullText.target_note;
  note("send-full-text-reason", reason);
  check.title = reason === null ? "" : reason;
  check.parentElement.title = check.title;
  // 「差分＋全文を送る」の下の注意の文は出さない（REQ-434 §4・依頼書 §6 の 1）
}

// 「秘密語をマスキングして送る」（ADR-0270 決定2）。チェックと押せるかは Python の値で描くだけ。
// 外している間の注意は、送信設定を閉じていても出す帯 1 本（ai.band）と印（ai.marks）で出す（REQ-434 §4）
function renderSendMasked(sendMasked) {
  const check = $("send-masked");
  check.checked = sendMasked.checked;
  check.disabled = !sendMasked.enabled;
}

// 送るボタン 1 つ（REQ-434 §3 / ADR-0285 決定2。ADR-0148 決定5・REQ-312 §4.1 の 3 つの名前は 2 通りの文字に替わった）。
// どの場面か（scene）は、欄の文字の有無と {{diff}} の有無と、Python が渡した真偽（can_send_llm・can_follow_up・can_ask_shown）だけで決める（ADR-0074 決定3）:
// - 欄が空で答えが無い → send（定型の質問で解析。can_send_llm が真のときだけ押せる。押すと送る前の確認が出る）
// - 欄が空で会話がある → blank（押せない。理由は ai.blank_reason。会話の途中で解析し直さない。ADR-0218 決定3 の表の直し）
// - {{diff}} を含む → prompt（欄の文を 1 回のプロンプトとして送る。条件は send と同じ。REQ-410）
// - can_follow_up が真 → ask（今の会話への続けての質問）
// - それ以外 → shown（表示中の差分への質問。会話があれば Python が差分を足して続ける。can_ask_shown が真のときだけ押せ、理由は shown_reason）
// 文字は ai.button.confirm（「送信内容を確認 →」）か ai.button.send（「送信 →」）の 2 つで、場面ごとに送る前の確認が出るか（ai.confirms）で選ぶ。
// 文は Python が決めたものを出すだけ（確かめと送るかどうかも Python が決める）。
function scene() {
  if (question.value.trim() === "") {
    return view.follow_up === null ? "send" : "blank";
  }
  if (question.value.includes(DIFF_MARK)) {
    return "prompt";
  }
  return view.ai.can_follow_up ? "ask" : "shown";
}

// 場面ごとの、押せるか・押せない理由
function sceneState(name) {
  const ai = view.ai;
  switch (name) {
    case "send":
    case "prompt":
      // send_prompt は「定型の質問で解析」と同じ条件でしか始めないので、押せる条件と理由も send と同じ
      return { ready: ai.can_send_llm === true, reason: ai.send_reason ?? null };
    case "blank":
      return { ready: false, reason: ai.blank_reason ?? null };
    case "ask":
      return { ready: true, reason: null };
    default:
      return { ready: ai.can_ask_shown === true, reason: ai.shown_reason ?? null };
  }
}

function renderAsk() {
  if (view === null) {
    return;
  }
  const name = scene();
  const { ready, reason } = sceneState(name);
  // 送る前の確認が出る場面は「送信内容を確認 →」、すぐ送る場面は「送信 →」。blank（押せない）は、続けての質問の文字
  const confirms = view.ai.confirms[name === "blank" ? "ask" : name] === true;
  const kind = confirms ? "confirm" : "send";
  text($("ai-ask"), view.ai.button[kind]);
  text($("ai-key-hint"), view.ai.key_hints[kind]);
  $("ai-ask").disabled = aiPending || !ready;
  // 押せない理由があるときだけ、ボタンの title にも出す（ADR-0175 の出し方と同じ）
  $("ai-ask").title = !ready && reason !== null ? reason : "";
  fitQuestion();
}

// 入力欄の高さを文に合わせる（REQ-434 決定10。初めは 2 行、上限は 10 行か AI の欄の高さの 4 割の低い方。計算は ai_compose.js）。
// 文字の高さと余白は、いまの見た目から読む（読めない環境では決まった値を使う）。覚えない
function fitQuestion() {
  const styles = typeof globalThis.getComputedStyle === "function" ? globalThis.getComputedStyle(question) : null;
  const px = (name, fallback) => {
    const value = styles === null ? Number.NaN : Number.parseFloat(styles[name]);
    return Number.isNaN(value) ? fallback : value;
  };
  const size = px("fontSize", 14);
  const pane = $("ai-pane");
  fitInputHeight(question, {
    lineHeight: px("lineHeight", size * 1.5),
    padding: px("paddingTop", 8) + px("paddingBottom", 8) + px("borderTopWidth", 1) + px("borderBottomWidth", 1),
    paneHeight: pane !== null && pane !== undefined && pane.clientHeight ? pane.clientHeight : 600,
  });
}

// ボタン（と Shift+Enter）の動き。send は send_llm を呼ぶ（欄は空。送る前の確認は Python が出す。定型の質問を欄に入れて直したいときは「＋」から入れる）。
// prompt は send_prompt に欄の文を渡す（REQ-410 §3）。ask は ask_follow_up、shown は ask_shown に欄の文を渡す（確かめと送るかは Python が決める）。
// blank は押せないので何もしない。
async function aiAction() {
  if (view === null || $("ai-ask").disabled) {
    return;
  }
  voice.dismiss(); // 送信するときは、「直す前に戻す」「LLM の直しを使う」を消す（REQ-342）
  aiPending = true;
  renderAsk();
  try {
    const name = scene();
    if (name === "send") {
      await act("send_llm", "");
    } else if (name === "prompt") {
      await act("send_prompt", question.value);
    } else if (name === "ask") {
      await askFollowUp(question.value, null);
    } else if (name === "shown") {
      await askShown(question.value, null);
    }
  } finally {
    aiPending = false;
    renderAsk();
  }
}

// 表示中の差分への質問。会話があって送り先が変わっていれば Python が confirm を返すので、確かめて「はい」のときだけ番号を付けて呼び直す
// （追加の質問と同じ。差分を足すときの送る前の確認は Python が出す）
async function askShown(value, confirmId) {
  const result = await call("ask_shown", value, confirmId);
  if (result.ok && result.confirm) {
    await afterPreview({ ok: true, view: result.view });
    const yes = await confirmDialog(result.confirm.title, result.confirm.body, result.confirm.yes, result.confirm.no);
    if (yes) {
      await askShown(value, result.confirm.id);
    }
    return;
  }
  await afterPreview(result);
}

// 「定型の質問を入れる」。Python が選んでいるプロンプトの本文を返すので、欄に入れる（送らない）。
// 欄にフォーカスを移し、カーソルを先頭に置いて、先頭を見せる。本文は view に入れず、ここにも残さない（欄の値だけ）
async function insertPrompt() {
  const result = await call("prompt_text");
  await afterPreview(result);
  if (!result.ok || typeof result.prompt_text !== "string") {
    return;
  }
  question.value = result.prompt_text;
  question.focus();
  question.setSelectionRange(0, 0);
  question.scrollTop = 0;
  renderAsk();
}

// 入力欄の中の「＋」のメニュー（REQ-434 決定9）。「ファイルを添付…」・区切り・見出し「定型の質問」・プロンプトの名前（使用中に ✓）。
// 名前・見出し・使用中の位置は Python が渡した値（ai.prompts・ai.prompt。見出しと「ファイルを添付…」はページが data-text で入れた文）を使う。
// 押せるか・押せない理由も Python の値（attachments.can_change・can_send_llm・send_reason・can_choose）から決めるだけ。
function plusItems() {
  const ai = view.ai;
  const attachments = ai.attachments ?? null;
  const items = [
    {
      kind: "item",
      label: $("ai-plus-attach-text").textContent,
      disabled: attachments === null || attachments.can_change !== true,
      onSelect: () => act("attach_files"),
    },
    { kind: "separator" },
    { kind: "heading", label: $("ai-plus-prompts-text").textContent },
  ];
  // 名前を押して使用中を変えられるかは、消した選ぶ欄と同じ条件（can_choose。比べる前でも選べる）。本文を入れるかは別（choosePrompt）
  const usable = ai.can_choose === true;
  ai.prompts.forEach((name, index) => {
    items.push({
      kind: "item",
      label: name,
      radio: true,
      checked: index === ai.prompt,
      disabled: !usable,
      reason: null,
      onSelect: () => choosePrompt(index, name),
    });
  });
  return items;
}

// 「＋」で定型の質問を選んだとき。選んだプロンプトが使用中でなければ使用中を変える（今の選ぶ欄の変更と同じ動き）。
// 本文を欄に入れるのは Python が本文を返せるとき（can_send_llm が真）だけ（送らない。REQ-410 §2）。
// 欄に文があって入れるときは、置き換えてよいかを先に尋ねる（「置き換えない」なら何も変えない）
async function choosePrompt(index, name) {
  const inserts = view.ai.can_send_llm === true;
  if (inserts && question.value.trim() !== "") {
    const yes = await confirmDialog(
      $("ai-replace-title").textContent,
      $("ai-replace-body").textContent,
      $("ai-replace-yes").textContent,
      $("ai-replace-no").textContent,
    );
    if (!yes) {
      return;
    }
  }
  if (index !== view.ai.prompt) {
    await act("use_prompt_profile", index, name);
  }
  if (inserts) {
    await insertPrompt();
  }
}

function openPlus() {
  if (view === null) {
    return;
  }
  if (plus.isOpen) {
    plus.close(true);
    return;
  }
  plus.show(plusItems());
}

// 追加の質問。送り先のプロファイルが変わっていれば Python が confirm を返すので、確かめて「はい」のときだけ番号を付けて呼び直す。
async function askFollowUp(value, confirmId) {
  const result = await call("ask_follow_up", value, confirmId);
  if (result.ok && result.confirm) {
    await afterPreview({ ok: true, view: result.view });
    const yes = await confirmDialog(result.confirm.title, result.confirm.body, result.confirm.yes, result.confirm.no);
    if (yes) {
      await askFollowUp(value, result.confirm.id);
    }
    return;
  }
  await afterPreview(result);
}

// --- 結果の AI の答え ---

// AI の答えは AI の面の左の吹き出しに出す（頭の行は Python が除いた。ADR-0148 決定8）。答えは Python が読み取ったブロックを
// textContent だけで描く（REQ-204 §3）。答えが無いときは短い案内を出す（考えの折りたたみがあるときも隠す。syncEmpty）。
// result は result() か ai_result() の結果（llm の3つと番号）。
function drawResult(result) {
  shown.result = result.revision;
  $("llm-bubble").hidden = result.llm === null;
  syncAvatar(); // 顔と名前の行は吹き出しと一緒に出し入れする（ADR-0181 決定1）
  syncEmpty();
  renderAnswer($("llm-view"), result.llm === null ? null : result.llm_blocks);
  llmCopy = result.llm_copy;
  $("llm-copy").hidden = llmCopy === null;
  if (partialDropAfterResult) {
    dropPartial(); // 全部届いた答えを描いた後に、途中の答えの吹き出しを消す
  }
}

// --- 確認のダイアログ ---

// 送信前の確認（ADR-0018 決定6）。本文の並び・欄・カード・直したかどうかは send_confirm.js が作る（REQ-431 / ADR-0284）。
// 既定のフォーカスと Esc は「送信しない」。答えを Python に渡すだけで、送るかは Python が決める。
// 指示・質問・差分・全文のどれかを直したときだけ、直せる部分すべての文の並びを渡す（直さなければ null。Python が確かめて送るかを決める）。
async function showPreview(preview) {
  const built = buildSendConfirm(preview, { copy: copyText });
  // 窓の大きさを使う形（.pilot-dialog--preview）で開く
  const yes = await sendPanel(preview.title, built.body, preview.send, preview.dont_send, built.leading, "pilot-dialog--preview");
  const edits = yes ? built.collect() : null;
  // 答えた確認の番号も渡す（待っている確認と違えば Python は送らない。送り先の確認・伏せる語の確認と同じ照合）
  await afterPreview(await call("answer_preview", yes, edits, preview.id));
}

// --- 対象を替える（AI の窓が、比較の窓の別のタブに替わる。REQ-447 §5-1） ---

// 前の対象の打ちかけの文・カーソル・「欄を空にした番号」などを返し、next（前に返した値。初めての対象は null）を戻す。
// 前の対象の描いた文字は全部消す（次の render と drawResult が描き直す）。文は画面の中だけに控える（Python へは渡さない）。
// 戻した番号と違う番号が次の view にあれば、今の決まりで欄を空にする（待つ間に返事が届いていた）。
export function switchAiDraft(next) {
  const previous = {
    value: question.value,
    start: question.selectionStart ?? null,
    end: question.selectionEnd ?? null,
    turns: shown.turns,
    clear: shown.clear,
    prefill: shown.prefill,
    voice: voice.switchTarget(next?.voice ?? null),
  };
  view = null;
  shown.followUp = null;
  shown.turns = next?.turns ?? 0;
  shown.clear = next?.clear ?? null;
  shown.prefill = next?.prefill ?? null;
  shown.preview = null;
  shown.result = 0;
  dropPartial();
  dropThinking();
  lastPartial = null;
  partialRevision = 0;
  llmCopy = null;
  fold = { rounds: [], open: false, revision: null };
  aiBusy = null;
  aiPending = false;
  plus.close();
  $("follow-up-turns").replaceChildren();
  renderFirstRequest(null);
  renderFirstAdded(null);
  renderOthers(null);
  renderFold(null);
  note("follow-up-note", null);
  renderApiError(null);
  $("llm-bubble").hidden = true;
  syncAvatar();
  renderAnswer($("llm-view"), null);
  $("llm-copy").hidden = true;
  paintBusy();
  renderAttachments(null);
  renderTarget({ target_name: null, target_row: null });
  for (const id of ["ai-note", "ai-send-pairs", "ai-send-reason", "ai-band", "send-full-text-reason"]) {
    note(id, null);
  }
  $("ai-mark-full").hidden = true;
  $("ai-mark-unmasked").hidden = true;
  $("ai-ask").disabled = true;
  $("ai-ask").title = "";
  $("send-full-text").checked = false;
  question.value = next?.value ?? "";
  if (next !== null && next !== undefined && next.start !== null) {
    question.setSelectionRange?.(next.start, next.end);
  }
  return previous;
}

// --- 作る ---

export function createAiView(options) {
  ({ $, call, act, afterPreview } = options);
  confirmDialog = options.confirm ?? confirm;
  question = $("follow-up-question");
  // 送っている間かどうかは、AI の面に処理が動いているか（view.busy が真で、結果の面の処理でない）で決める。欄が押せないことだけでは決めない
  voice = createVoice({
    $,
    call,
    on: options.on,
    question,
    sending: () => view !== null && view.busy === true && view.busy_result === false,
  });
  $("llm-copy").append(copyIcon());
  // AI の面の1つのボタン（ADR-0148 決定5）。打った文と質問の文は Python に渡すだけ（確かめと送るかどうかは Python が決める）
  $("ai-ask").addEventListener("click", () => aiAction());
  // 「差分＋全文を送る」を変えたら Python に渡す（入れられるかは Python が決め、返した値で描き直す）
  $("send-full-text").addEventListener("change", () => act("set_full_text", $("send-full-text").checked));
  $("send-masked").addEventListener("change", () => act("set_send_masked", $("send-masked").checked));
  // 入力欄の中の「＋」のメニュー。「ファイルを添付…」は窓のファイルのダイアログで選ぶのも、読むのも、入れるかどうかも Python（ここは呼ぶだけ。REQ-412）
  plus = createPlusMenu({ button: $("ai-plus"), menu: $("ai-plus-menu") });
  $("ai-plus").addEventListener("click", () => openPlus());
  $("ai-plus").addEventListener("keydown", (event) => plus.onKey(event));
  $("ai-plus-menu").addEventListener("keydown", (event) => plus.onKey(event));
  document.addEventListener?.("mousedown", (event) => plus.outside(event.target));
  // 表示中の差分の質問の対象の「×」（右クリックで選んだ 1 行だけの対象を外す。外すのは Python）
  $("ai-target-clear").addEventListener("click", () => act("clear_shown_row"));
  // 窓の大きさが変わったら、入力欄の高さを合わせ直す（上限が AI の欄の高さに合わせて変わるため）
  globalThis.addEventListener?.("resize", () => fitQuestion());
  question.addEventListener("input", () => renderAsk());
  // Shift+Enter（Ctrl・Alt・⌘ なし）は、ボタンが押せるときだけボタンと同じ動き。押せないときは何もしない（改行も入れない）。
  // Enter だけは改行（ブラウザーの既定）。日本語の変換を確定する Enter（isComposing・229）では、Shift を押していても送らない（ADR-0216 決定5）
  question.addEventListener("keydown", (event) => {
    if (
      event.key !== "Enter" ||
      !event.shiftKey ||
      event.ctrlKey ||
      event.altKey ||
      event.metaKey ||
      event.isComposing ||
      event.keyCode === 229
    ) {
      return;
    }
    event.preventDefault();
    if (!$("ai-ask").disabled) {
      aiAction();
    }
  });
  // 前のやり取りのたたみの開け閉め（見せ方だけ。送るやり取りと保存は変えない）
  $("follow-up-fold").addEventListener("click", () => {
    fold.open = !fold.open;
    if (view !== null) {
      renderFold(view.follow_up);
    }
  });
  // AI プロファイルの切り替え。使用中を変えるかどうかは Python が決める（位置と名前を渡す）
  $("ai-profile").addEventListener("change", () => {
    const select = $("ai-profile");
    const option = select.options[select.selectedIndex];
    act("use_ai_profile", select.selectedIndex, option ? option.text : "");
  });
  $("llm-copy").addEventListener("click", () => {
    if (llmCopy !== null) {
      copyText(llmCopy, $("llm-copy"));
    }
  });
  return { render, drawResult, drawPartial };
}
