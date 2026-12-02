// 比較の窓の状態の行の、進み具合の棒と経過時間（ADR-0262 / REQ-398 / REQ-400）。
//
// 窓が受けた view.progress（{percent, elapsed_ms, template} か null）を描く。
// 経過時間はここが 1 秒ごとに描き直す（Python は呼ばない。始めてからの経過は、受けた時刻からの時間を足して出す）。
// 文の元は Python が渡す: template（経過の印の入った文）と、秒・分秒の形の文（messages の鍵）。ここでは文を作らない。

// 経過を入れる場所の印（messages.py の COMPARE_ELAPSED_MARK と同じ文字）。最初の 1 つだけを置き換える
const ELAPSED_MARK = "{elapsed}";
// 経過の文の鍵（compare.js が messages から取って渡す）
export const PROGRESS_TEXT_KEYS = ["compare.progress.seconds", "compare.progress.minutes"];

const TICK_MS = 1000;

// 経過（ミリ秒）を、秒・分秒の形の文にする。60 秒未満は「{n} 秒」、60 秒からは「{m} 分 {s} 秒」
export function elapsedText(elapsedMs, texts) {
  const total = Math.max(0, Math.floor(elapsedMs / 1000));
  if (total < 60) {
    return texts["compare.progress.seconds"].replace("{n}", String(total));
  }
  return texts["compare.progress.minutes"].replace("{m}", String(Math.floor(total / 60))).replace("{s}", String(total % 60));
}

// 状態の行（#status-main。role="status" なので、中の文が変わると読み上げソフトが読む）の描き方を 1 か所にまとめる（REQ-400 / ADR-0262 決定4）。
// 経過の秒は 1 秒ごとに変わるので、読み上げない部品（aria-hidden="true" の span）に分ける。
// 比べている間は、印の前の文・経過・印の後の文の 3 つの span で描く。1 秒ごとの描き直しは経過の span だけを書き換える。
// 前と後の文は、文が変わったときだけ書き換える（同じ文のときは書き換えない。読み上げソフトが読み直さないように）。
export function createStatusLine(el) {
  let parts = null; // { before, elapsed, after }（作った span）
  let kept = null; // { before, after }（いま描いている前と後の文。部品が外されたときに作り直すためにしまう）

  function write(node, value) {
    if (node.textContent !== value) {
      node.textContent = value;
    }
  }

  // 作った 3 つの span が、まだ el の中にそのまま並んでいるか
  function stillPlaced() {
    if (parts === null || el.childNodes.length !== 3) {
      return false;
    }
    return el.childNodes[0] === parts.before && el.childNodes[1] === parts.elapsed && el.childNodes[2] === parts.after;
  }

  // 文だけで描く。経過の部品は残さない
  function plain(value) {
    const next = value === null || value === undefined ? "" : String(value);
    const hadParts = parts !== null;
    parts = null;
    kept = null;
    if (hadParts || el.textContent !== next) {
      el.textContent = next;
    }
  }

  // 印の前の文・経過・印の後の文の 3 つで描く
  function split(before, elapsed, after) {
    kept = { before, after };
    if (stillPlaced()) {
      write(parts.before, before);
      write(parts.elapsed, elapsed);
      write(parts.after, after);
      return;
    }
    const doc = el.ownerDocument;
    const made = { before: doc.createElement("span"), elapsed: doc.createElement("span"), after: doc.createElement("span") };
    made.before.className = "pilot-status-before";
    made.elapsed.className = "pilot-status-elapsed";
    made.elapsed.setAttribute("aria-hidden", "true");
    made.after.className = "pilot-status-after";
    made.before.textContent = before;
    made.elapsed.textContent = elapsed;
    made.after.textContent = after;
    el.replaceChildren(made.before, made.elapsed, made.after);
    parts = made;
  }

  // 1 秒ごとの描き直し。経過の span の文だけを書き換える。状態の行に別の文が書かれて部品が外れていたら、しまっておいた前後の文で作り直す
  function tick(elapsed) {
    if (kept === null) {
      return;
    }
    if (stillPlaced()) {
      write(parts.elapsed, elapsed);
      return;
    }
    split(kept.before, elapsed, kept.after);
  }

  return { plain, split, tick };
}

// bar は <progress>。getTexts は今の messages の文を返す関数。line は createStatusLine の部品（状態の行）。
// writers は、状態の行のほかに経過入りの全文を書き込む先を返す関数（重ねた面の #busy-text の書き込み先の並び）
export function createStatusProgress(bar, getTexts, line, writers) {
  let timer = null;
  let before = "";
  let after = "";
  let baseMs = 0;
  let receivedAt = 0;

  function paint() {
    const elapsed = elapsedText(baseMs + (performance.now() - receivedAt), getTexts());
    line.tick(elapsed);
    const full = before + elapsed + after;
    for (const write of writers()) {
      write(full);
    }
  }

  function stop() {
    if (timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  }

  // view.progress と、状態の行の文（Python の status.main）を受けたときに呼ぶ。
  // null なら棒を隠して 1 秒ごとの描き直しを止め、状態の行は文だけで描く
  function update(progress, mainText) {
    stop();
    const main = mainText === null || mainText === undefined ? "" : String(mainText);
    if (progress === null || progress === undefined) {
      bar.hidden = true;
      bar.removeAttribute("value");
      line.plain(main);
      return;
    }
    bar.hidden = false;
    if (progress.percent === null || progress.percent === undefined) {
      bar.removeAttribute("value"); // 値の無い形（動いている形）。AI だけの回
    } else {
      bar.value = progress.percent;
    }
    const template = progress.template;
    const at = template === null || template === undefined ? -1 : template.indexOf(ELAPSED_MARK);
    if (at < 0) {
      line.plain(main);
      return;
    }
    before = template.slice(0, at);
    after = template.slice(at + ELAPSED_MARK.length);
    // 描き始めの経過の文は、Python の文（status.main）から前後を除いた真ん中。文が前後で挟まれた形でなければ、文だけで描く
    if (main.length >= before.length + after.length && main.startsWith(before) && main.endsWith(after)) {
      line.split(before, main.slice(before.length, main.length - after.length), after);
    } else {
      line.plain(main);
    }
    baseMs = progress.elapsed_ms;
    receivedAt = performance.now();
    timer = setInterval(paint, TICK_MS);
  }

  return { update };
}
