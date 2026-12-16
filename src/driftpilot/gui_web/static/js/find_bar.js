// 比較の窓の「探す」の行（REQ-396 / ADR-0260 決定2・3）。ログビューアーのキー（js/log_view.js）も、先頭の関数を使い回す。
//
// 先頭の関数は DOM に触らない（node から import して確かめられる）。createFindBar が行を動かす部分で、行の要素
// （#find-bar ほか。compare.html）は作るときに 1 度だけ引く。見せ方だけで、Python には何も渡さない・状態を持たせない。
// ★ 探すために DOM の文字は書き換えない（文字列を HTML として解釈する書き方も使わない）。当たった所の印は、CSS の Custom Highlight API
//   （CSS.highlights）で付ける。使えない表示部品では、当たった行にクラスを付けるだけにする（文字の中の印は無し）。

import { text } from "./dom.js";

// 打つのをやめてから探し直すまでの待ち（ミリ秒。とても大きい表でも、続けて打ったときは最後の 1 回だけ探す）
export const FIND_DELAY_MS = 150;

// 当たりの印の名前（CSS の ::highlight(…) と同じ。全部の当たりと、今の当たり）
export const HIGHLIGHT_ALL = "pilot-find";
export const HIGHLIGHT_CURRENT = "pilot-find-current";
// 印を付けられないときに、行に付けるクラス（当たった行と、今の当たりの行）
export const ROW_CLASS = "pilot-find-row";
export const ROW_CURRENT_CLASS = "pilot-find-row-current";

// Mac か。navigator.platform か userAgent に "Mac" を含むか（今の画面に Mac の見分けは無いので、ここで決める）
export function isMacPlatform(nav) {
  if (nav === null || nav === undefined) {
    return false;
  }
  const platform = typeof nav.platform === "string" ? nav.platform : "";
  const agent = typeof nav.userAgent === "string" ? nav.userAgent : "";
  return platform.includes("Mac") || agent.includes("Mac");
}

// 押されたキーが何をするか: "open"（開く・欄へ移る）・"next"・"prev"、関係ないキーは null。
// Mac 以外は Ctrl+F・F3・Shift+F3、Mac は ⌘F・⌘G・⇧⌘G。Mac の Ctrl+F は取らない（文字の欄の「1 字進む」のまま）。Alt が付いたキーは取らない。
// キーは key（文字は小文字にして比べる）か code（KeyF・KeyG）で見分ける（日本語の入力のときは key が別の値になるため）
export function findKeyAction(event, mac) {
  if (event.altKey === true) {
    return null;
  }
  const key = typeof event.key === "string" ? event.key.toLowerCase() : "";
  const code = typeof event.code === "string" ? event.code : "";
  const shift = event.shiftKey === true;
  if (mac) {
    if (event.metaKey !== true || event.ctrlKey === true) {
      return null;
    }
    if (key === "f" || code === "KeyF") {
      return shift ? null : "open";
    }
    if (key === "g" || code === "KeyG") {
      return shift ? "prev" : "next";
    }
    return null;
  }
  if (event.metaKey === true) {
    return null;
  }
  if (event.ctrlKey === true) {
    if (shift) {
      return null;
    }
    return key === "f" || code === "KeyF" ? "open" : null;
  }
  if (key === "f3" || code === "F3") {
    return shift ? "prev" : "next";
  }
  return null;
}

// 日本語の変換を確定する Enter か（isComposing が真、または keyCode 229）。このときは Enter で動かさない
export function composingEnter(event) {
  return event.isComposing === true || event.keyCode === 229;
}

// 当たりを集める上限。超えたら集めるのをやめる
const MAX_HITS = 10000;

function escapePattern(query) {
  return query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

// query の当たりを探す関数 (value) => 当たり を返す。当たりの形と探し方は findRanges と同じ。
// 式は query ごとに 1 回だけ作り、表のセルごとに使い回す（セルごとに作ると、とても大きい表で探すのが遅いため）。
// g の付いた式の exec は、次に探し始める位置を式の lastIndex に残す。探し始める前に 0 に戻し、当たりが無くなるまで回す
// （最後に null を返すとき exec が lastIndex を 0 に戻すので、次のセルは頭から探す）。query は空でないので当たりの長さは 1 以上で、
// lastIndex は当たるたびに進む（同じ位置で止まらない）
export function rangeFinder(query) {
  if (typeof query !== "string" || query === "") {
    return () => [];
  }
  const pattern = new RegExp(escapePattern(query), "gi");
  return (value) => {
    const found = [];
    if (typeof value !== "string" || value === "") {
      return found;
    }
    pattern.lastIndex = 0;
    let match = pattern.exec(value);
    while (match !== null) {
      found.push([match.index, match.index + match[0].length]);
      match = pattern.exec(value);
    }
    return found;
  };
}

// value の中の query の当たり（[始まり, 終わり] を前から順に。重ならない）。大文字と小文字は区別せず、式ではなくそのままの文字。空の文字は当たりなし。
// ログビューアーの findHits と同じ探し方。同じ query で何度も探すときは rangeFinder を使う
export function findRanges(value, query) {
  return rangeFinder(query)(value);
}

// いくつかの文字の部品（文字の長さの並び。違う文字の印の span の中の文字など）をつなげた文字の中の [start, end) が、
// どの部品のどの位置から、どの部品のどの位置までかを返す。部品をまたぐ当たりも求まる。範囲の外・空の範囲は null
export function locate(lengths, start, end) {
  const total = lengths.reduce((sum, length) => sum + length, 0);
  if (!(start >= 0) || !(end > start) || end > total) {
    return null;
  }
  let from = null;
  let at = 0;
  for (let part = 0; part < lengths.length; part += 1) {
    const length = lengths[part];
    if (from === null && start < at + length) {
      from = { part, offset: start - at };
    }
    if (from !== null && end <= at + length) {
      return { startPart: from.part, startOffset: from.offset, endPart: part, endOffset: end - at };
    }
    at += length;
  }
  return null;
}

// 次へ・前へ（最後の次は最初へ、最初の前は最後へつなぐ）。当たりが無いときは -1
export function stepIndex(current, total, step) {
  if (total <= 0) {
    return -1;
  }
  return (((current + step) % total) + total) % total;
}

function visible(element) {
  return element instanceof HTMLElement && element.isConnected && element.getClientRects().length > 0;
}

// tbody の行が今見えているか（hidden でなく、display: none でもない）。折りたたみの行とプロンプトの行は探さない
function visibleRow(tr) {
  if (tr.hidden || tr.classList.contains("pilot-raw-fold") || tr.classList.contains("pilot-raw-prompt")) {
    return false;
  }
  return getComputedStyle(tr).display !== "none";
}

// セルの中の文字の部品（Text）を前から順に集める
function textNodesOf(cell) {
  const nodes = [];
  const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    nodes.push(walker.currentNode);
  }
  return nodes;
}

function canHighlight() {
  return typeof CSS !== "undefined" && CSS.highlights !== undefined && typeof Highlight === "function";
}

// 行を作る。overlayOpen() は重ねて出る面が開いているか、shownTable() は今探す表（表示中のタブの表の 1 つ。無ければ null）、
// getTexts() は画面の文（log_view.find.count・log_view.find.none の入った鍵と文の組）を返す。
// dataSource(table) は、見えている行だけを作る表（単純比較の表。ADR-0272 決定4）のデータを返す（ほかの表は null で、DOM を探す）。
// データは { count() 行の数, cells(pos) 5 つのセルの文字（探さない行は null）, key(pos), shown() 描いている位置の [始め, 終わり),
// row(pos) 描いている行の tr か null, reveal(pos) その行を真ん中に出して描く }。描き直したら repaint() を呼んでもらう
export function createFindBar({ overlayOpen, shownTable, getTexts, dataSource = () => null }) {
  const $ = (id) => document.getElementById(id);
  const bar = $("find-bar");
  const input = $("find-input");
  const count = $("find-count");
  const prev = $("find-prev");
  const next = $("find-next");
  const close = $("find-close");
  const mac = isMacPlatform(navigator);

  // 今の当たり（{tr, cell, start, end, key, pos, nth, range}。表の前から順）と、今の当たりの番号
  let hits = [];
  let current = -1;
  let timer = null;
  let refreshing = false;
  let composing = false;
  // 開く前にフォーカスのあった要素（閉じたら戻す）
  let opener = null;
  // 印を付けているか（付けた行のクラスを外すため、行も持つ）
  let markedRows = [];

  function pending() {
    return timer !== null;
  }

  function clearTimer() {
    clearTimeout(timer);
    timer = null;
  }

  function clearMarks() {
    if (canHighlight()) {
      CSS.highlights.delete(HIGHLIGHT_ALL);
      CSS.highlights.delete(HIGHLIGHT_CURRENT);
    }
    for (const tr of markedRows) {
      tr.classList.remove(ROW_CLASS, ROW_CURRENT_CLASS);
    }
    markedRows = [];
  }

  // 当たりの Range（セルの中の文字の部品をたどって作る。部品をまたいでもよい）。部品は呼び側が 1 セルに 1 度だけ集める
  function rangeFor(nodes, lengths, start, end) {
    const at = locate(lengths, start, end);
    if (at === null) {
      return null;
    }
    const range = document.createRange();
    range.setStart(nodes[at.startPart], at.startOffset);
    range.setEnd(nodes[at.endPart], at.endOffset);
    return range;
  }

  // 上限 MAX_HITS 件で集めるのをやめ、数の表示に + を足す
  let capped = false;
  // 今の当たりがデータから探したものなら、そのデータ（描いている行の当たりだけ、tr と range を付ける）
  let source = null;
  // tr と range を付けた当たり（描き直したら外して付け直す）
  let attached = [];

  // データの表の、描いている行の当たりに tr と range を付ける（当たりは位置の順なので、始めの位置を二分探索で探す）
  function attach() {
    for (const hit of attached) {
      hit.tr = null;
      hit.cell = null;
      hit.range = null;
    }
    attached = [];
    if (source === null || hits.length === 0) {
      return;
    }
    const [from, to] = source.shown();
    let low = 0;
    let high = hits.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (hits[mid].pos < from) {
        low = mid + 1;
      } else {
        high = mid;
      }
    }
    const highlight = canHighlight();
    let cellOf = null;
    let nodes = [];
    let lengths = [];
    for (let at = low; at < hits.length && hits[at].pos < to; at += 1) {
      const hit = hits[at];
      const tr = source.row(hit.pos);
      if (tr === null || tr.cells[hit.column] === undefined) {
        continue;
      }
      hit.tr = tr;
      hit.cell = tr.cells[hit.column];
      if (highlight) {
        if (cellOf !== hit.cell) {
          cellOf = hit.cell;
          nodes = textNodesOf(hit.cell);
          lengths = nodes.map((node) => node.data.length);
        }
        hit.range = rangeFor(nodes, lengths, hit.start, hit.end);
      }
      attached.push(hit);
    }
  }

  // データの表から、query の当たりを集める（描いていない行も。位置の順）
  function collectData(data, query) {
    const found = [];
    const find = rangeFinder(query);
    const total = data.count();
    for (let pos = 0; pos < total && !capped; pos += 1) {
      const cells = data.cells(pos);
      if (cells === null) {
        continue;
      }
      const key = data.key(pos);
      let nth = 0;
      for (let column = 0; column < cells.length && !capped; column += 1) {
        for (const [start, end] of find(cells[column])) {
          if (found.length >= MAX_HITS) {
            capped = true;
            break;
          }
          found.push({ tr: null, cell: null, column, start, end, key, pos, nth, range: null });
          nth += 1;
        }
      }
    }
    return found;
  }
  // 今の表の見えている行のセルから、query の当たりを集める。文字（DOM）は読むだけ
  function collect(query) {
    const found = [];
    capped = false;
    attached = [];
    const table = shownTable();
    source = table === null ? null : dataSource(table);
    if (query === "" || table === null || table.tBodies.length === 0) {
      return found;
    }
    if (source !== null) {
      return collectData(source, query);
    }
    const highlight = canHighlight();
    const find = rangeFinder(query);
    const rows = Array.from(table.tBodies[0].rows);
    rows.forEach((tr, pos) => {
      if (capped || !visibleRow(tr)) {
        return;
      }
      const key = tr.dataset.index !== undefined ? `i${tr.dataset.index}` : `p${pos}`;
      let nth = 0;
      for (const cell of tr.cells) {
        const ranges = find(cell.textContent);
        if (ranges.length === 0) {
          continue;
        }
        let nodes = [];
        let lengths = [];
        if (highlight) {
          nodes = textNodesOf(cell);
          lengths = nodes.map((node) => node.data.length);
        }
        for (const [start, end] of ranges) {
          if (found.length >= MAX_HITS) {
            capped = true;
            break;
          }
          const range = highlight ? rangeFor(nodes, lengths, start, end) : null;
          found.push({ tr, cell, start, end, key, pos, nth, range });
          nth += 1;
        }
        if (capped) {
          break;
        }
      }
    });
    return found;
  }

  function paintCurrent() {
    const hit = hits[current];
    if (canHighlight()) {
      CSS.highlights.delete(HIGHLIGHT_CURRENT);
      if (hit !== undefined && hit.range !== null) {
        CSS.highlights.set(HIGHLIGHT_CURRENT, new Highlight(hit.range));
      }
    }
    for (const tr of markedRows) {
      tr.classList.toggle(ROW_CURRENT_CLASS, hit !== undefined && tr === hit.tr);
    }
  }

  // データの表を描き直した後: 当たりを探し直さず、描いている行の印だけ付け直す
  function repaint() {
    if (bar.hidden || source === null || hits.length === 0) {
      return;
    }
    paint();
  }

  function paint() {
    clearMarks();
    if (hits.length === 0) {
      return;
    }
    attach();
    if (canHighlight()) {
      const all = new Highlight();
      for (const hit of hits) {
        if (hit.range !== null) {
          all.add(hit.range);
        }
      }
      CSS.highlights.set(HIGHLIGHT_ALL, all);
    } else {
      markedRows = Array.from(new Set(hits.map((hit) => hit.tr).filter((tr) => tr !== null)));
      for (const tr of markedRows) {
        tr.classList.add(ROW_CLASS);
      }
    }
    paintCurrent();
  }

  function showCount() {
    const texts = getTexts();
    const query = input.value;
    let label = "";
    if (query !== "") {
      label =
        hits.length === 0
          ? texts["log_view.find.none"]
          : texts["log_view.find.count"].replace("{current}", String(current + 1)).replace("{total}", String(hits.length) + (capped ? "+" : ""));
    }
    text(count, label);
    prev.disabled = hits.length === 0;
    next.disabled = hits.length === 0;
  }

  // 今の当たりの行を表の縦の真ん中に出す（ADR-0256 決定1）。横に長い行は、当たった所が見える向きに枠を動かす。行は選ばない
  function reveal() {
    const hit = hits[current];
    if (hit === undefined) {
      return;
    }
    if (source !== null) {
      source.reveal(hit.pos); // 真ん中に出して描く（描いた後の repaint で、この当たりにも tr と range が付く）
      if (hit.tr === null) {
        return;
      }
    } else {
      if (!hit.tr.isConnected) {
        return;
      }
      hit.tr.scrollIntoView({ block: "center", inline: "nearest" });
    }
    const wrap = hit.tr.closest(".pilot-table-wrap");
    if (wrap === null) {
      return;
    }
    const box = wrap.getBoundingClientRect();
    const rect = (hit.range !== null ? hit.range : hit.cell).getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      return;
    }
    const pad = 8;
    if (rect.left < box.left) {
      wrap.scrollLeft -= box.left - rect.left + pad;
    } else if (rect.right > box.right) {
      // 当たりが枠より広いときは、左の端を見せる
      wrap.scrollLeft += Math.min(rect.right - box.right + pad, rect.left - box.left - pad);
    }
  }

  // 探す。keep が真なら、前の今の当たりの近くの当たりを今の当たりにする（描き直しのとき）。偽なら最初の当たり。go が真なら今の当たりを出す
  function run({ keep, go }) {
    clearTimer();
    const before = hits[current];
    hits = collect(input.value);
    if (hits.length === 0) {
      current = -1;
    } else if (keep && before !== undefined) {
      const same = hits.filter((hit) => hit.key === before.key);
      if (same.length > 0) {
        current = hits.indexOf(same[Math.min(before.nth, same.length - 1)]);
      } else {
        const later = hits.findIndex((hit) => hit.pos > before.pos);
        current = later >= 0 ? later : 0;
      }
    } else {
      current = 0;
    }
    paint();
    showCount();
    if (go && current >= 0) {
      reveal();
    }
  }

  // 待っている探し直しがあれば、すぐやる（Enter・F3 のとき）
  function flush() {
    if (pending()) {
      run({ keep: false, go: true });
      return true;
    }
    return false;
  }

  function step(delta) {
    if (flush() || hits.length === 0) {
      return;
    }
    current = stepIndex(current, hits.length, delta);
    paintCurrent();
    showCount();
    reveal();
  }

  function schedule() {
    clearTimer();
    if (composing) {
      return;
    }
    timer = setTimeout(() => run({ keep: false, go: true }), FIND_DELAY_MS);
  }

  function open() {
    if (bar.hidden) {
      const active = document.activeElement;
      opener = active instanceof HTMLElement && active !== document.body ? active : null;
      bar.hidden = false;
      if (input.value !== "") {
        run({ keep: false, go: false });
      }
    }
    input.focus();
    input.select();
  }

  // 閉じる。印を消し、フォーカスを開く前の要素へ戻す（その要素が無い・見えないときは表示中の表の枠へ）
  function shut(restore) {
    clearTimer();
    composing = false;
    clearMarks();
    hits = [];
    attached = [];
    source = null;
    current = -1;
    if (bar.hidden) {
      return;
    }
    bar.hidden = true;
    if (!restore) {
      return;
    }
    const target = opener;
    opener = null;
    if (target !== null && visible(target)) {
      target.focus({ preventScroll: true });
      return;
    }
    const table = shownTable();
    const wrap = table === null ? null : table.closest(".pilot-table-wrap");
    if (wrap !== null) {
      wrap.focus({ preventScroll: true });
    }
  }

  // 描き直したあとに呼ぶ。何度呼ばれても 1 回にまとめて、同じ文字で探し直す（スクロールはしない）。行が閉じているとき・文字を打っている途中は何もしない
  function refresh() {
    if (bar.hidden || refreshing) {
      return;
    }
    refreshing = true;
    queueMicrotask(() => {
      refreshing = false;
      if (bar.hidden || composing || pending()) {
        return;
      }
      run({ keep: true, go: false });
    });
  }

  // 「クリア」・結果を消したとき: 行を閉じて文字も空にする
  function reset() {
    const active = document.activeElement;
    shut(bar.contains(active));
    input.value = "";
    opener = null;
    showCount();
  }

  input.addEventListener("input", (event) => {
    if (composing || event.isComposing === true) {
      return;
    }
    schedule();
  });
  input.addEventListener("compositionstart", () => {
    composing = true;
    clearTimer();
  });
  input.addEventListener("compositionend", () => {
    composing = false;
    schedule();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || composingEnter(event)) {
      return;
    }
    event.preventDefault();
    if (flush()) {
      return;
    }
    step(event.shiftKey ? -1 : 1);
  });
  bar.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || composingEnter(event)) {
      return;
    }
    event.preventDefault(); // 検索の欄の「文字を消す」動きは止める（次に開いたとき、文字が残って全部選ばれる）
    event.stopPropagation();
    shut(true);
  });
  next.addEventListener("click", () => step(1));
  prev.addEventListener("click", () => step(-1));
  close.addEventListener("click", () => shut(true));

  // どこにフォーカスがあっても効くよう、document の capture で受ける（絞り込みのボタンなどは keydown を止める）。
  // 重ねて出る面が開いているときは何もしない（preventDefault もしない）。開くキーはいつでも、次へ・前へは行が開いているときだけ取る
  document.addEventListener(
    "keydown",
    (event) => {
      const action = findKeyAction(event, mac);
      if (action === null || overlayOpen()) {
        return;
      }
      if (action === "open") {
        event.preventDefault();
        open();
        return;
      }
      if (bar.hidden) {
        return;
      }
      event.preventDefault();
      step(action === "next" ? 1 : -1);
    },
    true,
  );

  // 最初から、当たりが 0 のときの形（「前へ」「次へ」を押せない）にしておく
  showCount();

  return { refresh, reset, open, repaint };
}
