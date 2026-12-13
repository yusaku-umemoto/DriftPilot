// 構造化比較のタブの「一覧と詳細」（REQ-409 / ADR-0274 決定1・6・7）。対になる Python の側は gui_web/structured_list_view.py。
//
// 先頭の関数（buildOrder・nextItem・markOf・nextFilter・sourceLines・visibleProps・needsUnchanged・sameChoices）は DOM に触らない
// （node から import して確かめられる）。createStructuredList が DOM を動かす部分。
// createListSplit は一覧と詳細の間の境目（REQ-430 / ADR-0274 追記）。これも DOM に触るが、createStructuredList とは別の関数（compare.js の左右の
// 境目の作りには手を入れず、node から import して動きを確かめられるようにここに置く）。
// 文（題・チップ・見出し・ボタン）は全部 Python から受け取る（ここに文を持たない）。値は textContent だけで入れる（HTML として扱わない）。
// 一覧は見えている件だけを作る（js/raw_view.js の createRawView を使う。ADR-0272 の考え。1,000 件を超えても打鍵とスクロールを重くしない）。
// 絞り込み（チップ・文字）・隠す件・見せ方は Python が持つ。ここは Python が返した値を描き、押された操作を Python に渡すだけ。

import { make, text } from "./dom.js";
import { createRawView, stepPos } from "./raw_view.js";

// 操作の印（色だけで分けない。表の操作の列と同じ文字）。鍵は件の base_op
export const OP_MARKS = { added: "+", changed: "~", removed: "−" };
export const OP_KEYS = ["added", "changed", "removed"];
// 文字で絞る欄を待つ時間（打つのをやめてから効かせるまで。単純比較の「文字で絞る」と同じ 0.3 秒）
export const TEXT_WAIT_MS = 300;

// 一覧に出す並び（order）の 1 つは、0 以上なら件の番号、負なら組の題の行（-1 - 組の番号）
export function groupOfEntry(entry) {
  return -1 - entry;
}

// 件の操作の印の文字（鍵が無ければ空）
export function markOf(op) {
  return Object.hasOwn(OP_MARKS, op) ? OP_MARKS[op] : "";
}

// 組の題の行と件の並び。hidden（Set）に入る件は出さない。見える件が 1 つも無い組の題は出さない。
// order は Int32Array、posOf は件の番号から並びの位置を引く表（出さない件は -1）
export function buildOrder(groups, count, hidden) {
  const out = [];
  const posOf = new Int32Array(count).fill(-1);
  groups.forEach((group, g) => {
    const visible = group.items.filter((item) => !hidden.has(item));
    if (visible.length === 0) {
      return;
    }
    out.push(-1 - g);
    for (const item of visible) {
      posOf[item] = out.length;
      out.push(item);
    }
  });
  return { order: Int32Array.from(out), posOf };
}

// 見えている最初の件の番号（無ければ -1）
export function firstItem(order) {
  const pos = stepPos(order, -1, 1);
  return pos < 0 ? -1 : order[pos];
}

// 選んでいる件 selected から step（1 か -1）の向きの、見えている次の件の番号（無ければ -1）。組の題の行は飛ばす。
// 何も選んでいない（選んだ件が隠れた）ときは、次へは最初の件、前へは最後の件
export function nextItem(order, posOf, selected, step) {
  if (order.length === 0) {
    return -1;
  }
  let pos;
  if (selected < 0 || selected >= posOf.length || posOf[selected] < 0) {
    pos = step > 0 ? stepPos(order, -1, 1) : stepPos(order, order.length, -1);
  } else {
    pos = stepPos(order, posOf[selected], step);
  }
  return pos < 0 ? -1 : order[pos];
}

// 選んでいた件が隠れたあとに選ぶ件。今の位置のあとの最初の件、無ければ前の最後の件、無ければ -1
export function reselect(order, posOf, previousPos) {
  if (order.length === 0) {
    return -1;
  }
  const from = Math.max(-1, Math.min(order.length, previousPos));
  const after = stepPos(order, Math.min(from, order.length - 1) - 1, 1);
  if (after >= 0) {
    return order[after];
  }
  const before = stepPos(order, order.length, -1);
  return before < 0 ? -1 : order[before];
}

// 押されたチップ・文字から、Python の filter_structured_list に渡す 4 つの値 [ops, attention, category, text] を作る。
// state は view.structured_list（ops・attention・category・text）。change は次のどれか:
// { op: 鍵 }（押して入れる・外す）・{ attention: true }（入れる・外す）・{ category: 鍵か null }・{ text: 文字 }
export function nextFilter(state, change) {
  let ops = [...state.ops];
  let attention = state.attention;
  let category = state.category;
  let word = state.text;
  if (Object.hasOwn(change, "op")) {
    ops = ops.includes(change.op) ? ops.filter((op) => op !== change.op) : [...ops, change.op];
    ops = OP_KEYS.filter((op) => ops.includes(op));
  } else if (Object.hasOwn(change, "attention")) {
    attention = !attention;
  } else if (Object.hasOwn(change, "category")) {
    category = change.category;
  } else if (Object.hasOwn(change, "text")) {
    word = change.text;
  }
  return [ops, attention, category, word];
}

// 元の設定の行: 見つかった単純比較の行の番号（hits）と、その前後 1 行の、番号の昇順の [{index, hit}]（hit は見つかった行）。count は単純比較の行の数
export function sourceLines(hits, count) {
  const found = new Map();
  for (const row of hits) {
    if (!Number.isInteger(row) || row < 0 || row >= count) {
      continue;
    }
    for (let index = Math.max(0, row - 1); index <= Math.min(count - 1, row + 1); index += 1) {
      if (!found.has(index)) {
        found.set(index, false);
      }
    }
  }
  for (const row of hits) {
    if (found.has(row)) {
      found.set(row, true);
    }
  }
  return Array.from(found.keys())
    .sort((a, b) => a - b)
    .map((index) => ({ index, hit: found.get(index) }));
}

// 元の行を探す構造化比較の行の番号。入れ替えの件（削除と追加の 2 行）は 2 行とも、ほかは最初の行だけ
export function sourceRowsOf(item) {
  if (item.op_key === "replaced") {
    return [...item.rows];
  }
  return item.rows.length === 0 ? [] : [item.rows[0]];
}

// 変わらない項目（changed が偽の行）があるか。ある件だけ「変わらない項目も見る」を出す
export function needsUnchanged(props) {
  return props.some((prop) => prop.changed === false);
}

// 詳細の表に出す項目。変更の件は変わった項目だけ、showAll なら全部
export function visibleProps(props, showAll) {
  return showAll ? props : props.filter((prop) => prop.changed !== false);
}

// 「同じ変更を隠す」「同じ変更だけ表示」を出すか・押せるか。まとめた件（同じ鍵の組が 2 件以上）だけ出し、だけ表示の間は押せない
export function sameChoices(item, only) {
  const shown = item.same_count >= 2;
  return { shown, enabled: shown && !only };
}

// 件の「探す」用の文字（印・文・区分と対象の道。セルの textContent と同じ並び）
export function findText(item) {
  return `${markOf(item.base_op)}${item.title}${item.where}`;
}

// 一覧と詳細を動かす。deps:
// $ は getElementById、texts() は画面の文、act(name, ...args) は Python の操作を呼んで描き直す、
// lookup(index) は構造化比較の行の番号から単純比較の行の番号（見つからなければ null）を返す、
// canFindSource() は元の行を探せるか、rawCount() は単純比較の行の数、rawCells(i) は単純比較の行の 5 つの文字、
// openRaw(row) は単純比較のタブでその行を選んで開く、onChange() は見える件が変わったとき（「探す」の探し直し）、
// onRepaint() は行を描き直したとき（「探す」の印の付け直し）
export function createStructuredList(deps) {
  const { $, texts, act, lookup, canFindSource, rawCount, rawCells, openRaw, onChange, onRepaint } = deps;
  const wrap = $("structured-list-wrap");
  const table = $("structured-list-table");
  let data = { items: [], groups: [], chips: { ops: [], attention: null, categories: [], all: "" } };
  let state = null; // view.structured_list
  let hidden = new Set();
  let hiddenKey = "";
  let stateKey = ""; // 描いた view.structured_list の印（同じ値なら描き直さない）
  let order = new Int32Array(0);
  let posOf = new Int32Array(0);
  let selected = -1;
  let showAll = false; // 詳細で「変わらない項目も見る」を開いているか
  let sourceToken = 0;
  let sourceHits = [];
  let textSent = "";
  let textTimer = null;
  let textComposing = false;
  let textPending = 0;

  // --- 一覧の行 ---

  function opLabel(op) {
    return texts()[`compare.structured.op.${op}`] || "";
  }

  function makeRow(entry, pos) {
    let tr;
    if (entry < 0) {
      // 組の題の行（選べない行。件の行と同じ高さにそろえる）
      tr = make("tr", "pilot-slist-group", null);
      tr.append(make("td", "", data.groups[groupOfEntry(entry)].label));
    } else {
      const item = data.items[entry];
      tr = document.createElement("tr");
      tr.dataset.index = String(entry);
      tr.dataset.op = item.base_op;
      tr.id = `structured-list-row-${entry}`;
      tr.setAttribute("aria-selected", String(entry === selected));
      const cell = document.createElement("td");
      const head = make("div", "pilot-slist-head", null);
      const mark = make("span", "pilot-slist-mark", markOf(item.base_op));
      mark.setAttribute("role", "img");
      mark.setAttribute("aria-label", opLabel(item.base_op));
      mark.title = opLabel(item.base_op);
      head.append(mark, make("span", "pilot-slist-title", item.title));
      cell.append(head, make("div", "pilot-slist-where", item.where));
      tr.append(cell);
    }
    tr.setAttribute("aria-rowindex", String(pos + 1));
    return tr;
  }

  const rawView = createRawView({
    wrap,
    table,
    makeRow,
    onRender: () => {
      markSelectedRows();
      onRepaint();
    },
    selecting: () => false,
    columns: 1,
  });

  // 描いている行の選びの印（aria-selected）を今の選びに合わせ、枠の「選んでいる行」を示す
  function markSelectedRows() {
    const { rows } = rawView.shown();
    let active = "";
    for (const tr of rows) {
      if (tr.dataset.index === undefined) {
        continue;
      }
      const on = Number(tr.dataset.index) === selected;
      tr.setAttribute("aria-selected", String(on));
      if (on) {
        active = tr.id;
      }
    }
    if (active === "") {
      wrap.removeAttribute("aria-activedescendant");
    } else {
      wrap.setAttribute("aria-activedescendant", active);
    }
  }

  function rebuildOrder() {
    const built = buildOrder(data.groups, data.items.length, hidden);
    order = built.order;
    posOf = built.posOf;
    rawView.setItems(order, posOf, rawView.topIndex());
    $("structured-list-empty").hidden = data.items.length === 0 || order.length > 0;
    const none = firstItem(order) < 0;
    $("structured-prev").disabled = none;
    $("structured-next").disabled = none;
  }

  // --- 選び ---

  function select(item, mode = null) {
    const changed = item !== selected;
    selected = item;
    if (changed) {
      showAll = false;
    }
    markSelectedRows();
    if (mode !== null && item >= 0 && posOf[item] >= 0) {
      rawView.scrollToPos(posOf[item], mode);
      markSelectedRows();
    }
    if (changed) {
      drawDetail();
    }
  }

  // 次・前の件を選び、見える所まで動かす。選べたら true
  function step(delta) {
    const next = nextItem(order, posOf, selected, delta);
    if (next < 0) {
      return false;
    }
    select(next, "nearest");
    return true;
  }

  // --- 詳細 ---

  function fillRows(tbody, rows) {
    tbody.replaceChildren(
      ...rows.map((values) => {
        const tr = document.createElement("tr");
        for (const value of values.cells) {
          const td = make("td", "pilot-cell-wrap", value);
          tr.append(td);
        }
        if (values.unchanged) {
          tr.dataset.unchanged = "true";
        }
        return tr;
      }),
    );
  }

  function drawDetail() {
    const item = selected >= 0 ? data.items[selected] : null;
    $("structured-item-pick").hidden = item !== null || data.items.length === 0 || order.length === 0;
    $("structured-item-body").hidden = item === null;
    sourceToken += 1;
    sourceHits = [];
    $("structured-item-source-box").hidden = true;
    if (item === null) {
      return;
    }
    const label = opLabel(item.base_op);
    const mark = $("structured-item-mark");
    text(mark, markOf(item.base_op));
    mark.setAttribute("aria-label", label);
    mark.title = label;
    text($("structured-item-title"), item.title);
    text($("structured-item-where"), item.where);
    // 項目の表（項目｜変更前｜変更後）。値は textContent だけ
    const unchanged = needsUnchanged(item.props);
    const button = $("structured-item-unchanged");
    button.hidden = !unchanged;
    button.setAttribute("aria-pressed", String(showAll));
    text(button, texts()[showAll ? "compare.structured.detail.changed_only" : "compare.structured.detail.unchanged"]);
    fillRows(
      $("structured-item-props").tBodies[0],
      visibleProps(item.props, showAll).map((prop) => ({
        cells: [prop.item, prop.before, prop.after],
        unchanged: prop.changed === false,
      })),
    );
    // まとめた件の対象の一覧
    $("structured-item-members-box").hidden = item.members.length === 0;
    $("structured-item-members").replaceChildren(...item.members.map((name) => make("li", "", name)));
    drawSameButtons(item);
    loadSource(item);
  }

  function drawSameButtons(item) {
    const choice = sameChoices(item, state !== null && state.only === true);
    for (const [id, key] of [
      ["structured-item-hide", "compare.structured.detail.hide_same"],
      ["structured-item-only", "compare.structured.detail.only_same"],
    ]) {
      const button = $(id);
      button.hidden = !choice.shown;
      button.disabled = !choice.enabled;
      text(button, texts()[key].replace("{count}", String(item.same_count)));
    }
  }

  // 元の設定の行。探せるときだけ、見つかった行と前後 1 行を行番号つきで出す。古い答え（選び直した後）は番号で見分けて捨てる
  async function loadSource(item) {
    const token = sourceToken;
    if (!canFindSource()) {
      return;
    }
    const found = [];
    for (const row of sourceRowsOf(item)) {
      const index = await lookup(row);
      if (token !== sourceToken) {
        return;
      }
      if (Number.isInteger(index)) {
        found.push(index);
      }
    }
    const lines = sourceLines(found, rawCount());
    if (lines.length === 0) {
      return;
    }
    sourceHits = found;
    const rows = lines.map(({ index, hit }) => ({ cells: rawCells(index), hit }));
    const tbody = $("structured-item-source").tBodies[0];
    tbody.replaceChildren(
      ...rows.map((row) => {
        const tr = document.createElement("tr");
        for (const value of row.cells) {
          tr.append(make("td", "", value));
        }
        if (row.hit) {
          tr.dataset.hit = "true";
        }
        return tr;
      }),
    );
    $("structured-item-source-box").hidden = false;
  }

  // --- チップ・文字 ---

  function chipButton(label, pressed, change) {
    const button = make("button", "pilot-chip", label);
    button.type = "button";
    button.setAttribute("aria-pressed", String(pressed));
    button.addEventListener("click", () => requestFilter(change));
    return button;
  }

  function drawChips() {
    const chips = data.chips;
    const current = state === null ? { ops: [], attention: false, category: null } : state;
    const first = [
      ...chips.ops.map((chip) => chipButton(chip.label, current.ops.includes(chip.key), { op: chip.key })),
      ...(chips.attention === null ? [] : [chipButton(chips.attention.label, current.attention, { attention: true })]),
    ];
    const box = $("structured-list-chips");
    box.hidden = first.length === 0;
    box.replaceChildren(...first);
    const categoryBox = $("structured-list-categories");
    categoryBox.hidden = chips.categories.length === 0;
    categoryBox.replaceChildren(
      ...(chips.categories.length === 0
        ? []
        : [
            chipButton(chips.all, current.category === null, { category: null }),
            ...chips.categories.map((chip) => chipButton(chip.label, current.category === chip.key, { category: chip.key })),
          ]),
    );
  }

  function requestFilter(change) {
    if (state === null) {
      return Promise.resolve();
    }
    return act("filter_structured_list", ...nextFilter(state, change));
  }

  // 欄の文字を Python に渡す。空白だけは空として扱い、前に送った文字と同じなら呼ばない（先に送った文字を覚えてから呼ぶ）
  async function applyText() {
    clearTimeout(textTimer);
    textTimer = null;
    const value = $("structured-list-filter").value;
    const next = value.trim() === "" ? "" : value;
    if (next === textSent) {
      return;
    }
    textSent = next;
    textPending += 1;
    try {
      await requestFilter({ text: next });
    } finally {
      textPending -= 1;
    }
  }

  function scheduleText() {
    clearTimeout(textTimer);
    textTimer = null;
    if (textComposing) {
      return;
    }
    textTimer = setTimeout(applyText, TEXT_WAIT_MS);
  }

  // 欄を Python が返した今の文字に合わせる。打っている途中の文字は、遅れて届いた答えで消さない
  function syncText(query) {
    const field = $("structured-list-filter");
    field.disabled = data.items.length === 0;
    if (data.items.length === 0) {
      field.value = "";
      textSent = "";
      clearTimeout(textTimer);
      textTimer = null;
      return;
    }
    if (textComposing || textPending > 0 || query === textSent) {
      return;
    }
    clearTimeout(textTimer);
    textTimer = null;
    field.value = query;
    textSent = query;
  }

  // --- 外から呼ぶ ---

  function setResult(next) {
    data = next || { items: [], groups: [], chips: { ops: [], attention: null, categories: [], all: "" } };
    hidden = new Set();
    hiddenKey = "";
    stateKey = "";
    selected = -1;
    showAll = false;
    textSent = "";
    clearTimeout(textTimer);
    textTimer = null;
    drawChips();
    rebuildOrder();
    wrap.scrollTop = 0;
    selected = firstItem(order); // 比べ終わったときは最初の件を選ぶ
    markSelectedRows();
    drawDetail();
  }

  function setState(next) {
    const key = JSON.stringify(next);
    if (key === stateKey) {
      return;
    }
    stateKey = key;
    state = next;
    drawChips();
    text($("structured-list-count"), next.count_text === null ? "" : next.count_text);
    $("structured-list-count").hidden = next.count_text === null;
    syncText(next.text || "");
    const hiding = JSON.stringify(next.hidden);
    if (hiding !== hiddenKey) {
      hiddenKey = hiding;
      hidden = new Set(next.hidden);
      const previousPos = selected >= 0 ? posOf[selected] : -1;
      rebuildOrder();
      if (selected < 0 || posOf[selected] < 0) {
        const keep = selected >= 0 ? reselect(order, posOf, previousPos) : firstItem(order);
        select(keep, keep >= 0 ? "nearest" : null);
      }
      onChange();
    }
    if (selected >= 0) {
      drawSameButtons(data.items[selected]); // だけ表示に変わったときのボタンの押せる・押せない
    }
  }

  // 「探す」の行に渡す、一覧のデータ（js/find_bar.js の dataSource。描いていない件も探す）
  const findSource = {
    count: () => order.length,
    cells: (pos) => (order[pos] >= 0 ? [findText(data.items[order[pos]])] : null),
    key: (pos) => `s${order[pos]}`,
    shown: () => {
      const { first, rows } = rawView.shown();
      return [first, first + rows.length];
    },
    row: (pos) => rawView.rowAt(pos),
    reveal: (pos) => rawView.scrollToPos(pos, "center"),
  };

  // --- 操作の結び付け ---

  table.tBodies[0].addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const tr = target === null ? null : target.closest("tr");
    if (tr === null || tr.dataset.index === undefined) {
      return;
    }
    select(Number(tr.dataset.index), null);
    wrap.focus();
  });
  wrap.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) {
      return;
    }
    let next = -1;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      next = nextItem(order, posOf, selected, event.key === "ArrowDown" ? 1 : -1);
    } else if (event.key === "Home") {
      next = firstItem(order);
    } else if (event.key === "End") {
      next = nextItem(order, posOf, -1, -1);
    } else {
      return;
    }
    event.preventDefault();
    if (next >= 0) {
      select(next, "nearest");
    }
  });
  $("structured-prev").addEventListener("click", () => {
    step(-1);
    wrap.focus();
  });
  $("structured-next").addEventListener("click", () => {
    step(1);
    wrap.focus();
  });
  $("structured-item-unchanged").addEventListener("click", () => {
    showAll = !showAll;
    drawDetail();
  });
  $("structured-item-hide").addEventListener("click", () => selected >= 0 && act("hide_same_item", selected));
  $("structured-item-only").addEventListener("click", () => selected >= 0 && act("only_same_item", selected));
  $("structured-item-source-open").addEventListener("click", () => {
    if (sourceHits.length > 0) {
      openRaw(sourceHits[0]);
    }
  });
  const field = $("structured-list-filter");
  field.addEventListener("compositionstart", () => {
    textComposing = true;
    clearTimeout(textTimer);
    textTimer = null;
  });
  field.addEventListener("compositionend", () => {
    textComposing = false;
    scheduleText();
  });
  field.addEventListener("input", (event) => {
    if (event.isComposing || textComposing) {
      return;
    }
    if (field.value === "") {
      applyText();
      return;
    }
    scheduleText();
  });
  field.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing || event.keyCode === 229) {
      return;
    }
    event.preventDefault();
    applyText();
  });

  return {
    setResult,
    setState,
    step,
    select,
    findSource,
    redraw: () => rawView.render(true),
    // 見えている件があるか（前の差分・次の差分を押せるか）
    hasItems: () => firstItem(order) >= 0,
    // 描いた件の選び（テストと「探す」の確かめ用）
    selected: () => selected,
    focus: () => wrap.focus(),
    // 隠れた件の中のフォーカスを枠へ戻す
    keepFocus: () => {
      const active = document.activeElement;
      if (active instanceof Element && !active.isConnected) {
        wrap.focus();
      }
    },
  };
}

// --- 一覧と詳細の境目（REQ-430 / ADR-0274 追記） ---

// 動かせる範囲の初めの値（Python が最初の状態で range を渡す。これは渡されなかったときだけ）。一覧の割合
export const LIST_SPLIT_RANGE = [0.2, 0.8];

// 一覧の幅の割合を、小数 3 桁に丸めて範囲の中に収める
export function rememberableRatio(ratio, [low, high]) {
  return Math.min(Math.max(Math.round(ratio * 1000) / 1000, low), high);
}

// 一覧の幅 px を、全体（一覧＋詳細）の幅 total の中の、動かせる範囲に収める。
// 下の端は「最小の幅」と「割合の下の端」の大きいほう、上の端は「全体から最小の幅を引いた幅」と「割合の上の端」の小さいほう。
// 上の端が下の端より小さいとき（全体が狭いとき）は下の端（createListSplit は、そこまで狭いときは動かさない）
export function clampListWidth(px, total, paneMin, [low, high]) {
  const lower = Math.max(paneMin, total * low);
  const upper = Math.max(lower, Math.min(total - paneMin, total * high));
  return Math.min(Math.max(px, lower), upper);
}

// deps: root（#structured-list-view）・handle・list・detail、paneMin・step（px。compare.js の左右の境目と同じ値を受け取る）、
// narrow()（窓が 900px 未満で、詳細を一覧の下に出しているか）、window、onRemember(割合)（動かし終えたときに 1 回呼ぶ）。
// 幅は root の CSS 変数 --pilot-slist-list・--pilot-slist-detail に fr の値で入れる（合計が 1 未満の fr は余りの一部しか使わないので 100 倍する）。
// 割合は「一覧の幅 ÷（一覧の幅 + 詳細の幅）」。窓の幅が変わっても CSS の側で比が保たれ、最小の幅は CSS の minmax が守る
export function createListSplit(deps) {
  const { root, handle, list, detail, paneMin, step, narrow, onRemember } = deps;
  const win = deps.window;
  let range = LIST_SPLIT_RANGE;
  let ratio = null; // 利用者が動かした後（開いたときに覚えた割合があればその値）の割合。無ければ null=半分ずつ
  let started = false;
  let dragging = null;

  function widths() {
    const listWidth = list.getBoundingClientRect().width;
    return { listWidth, total: listWidth + detail.getBoundingClientRect().width };
  }

  function usable() {
    return handle.offsetParent !== null && !narrow();
  }

  function paint() {
    if (ratio === null || narrow()) {
      root.style.removeProperty("--pilot-slist-list");
      root.style.removeProperty("--pilot-slist-detail");
      return;
    }
    root.style.setProperty("--pilot-slist-list", `${ratio * 100}fr`);
    root.style.setProperty("--pilot-slist-detail", `${(1 - ratio) * 100}fr`);
    handle.setAttribute("aria-valuenow", String(Math.round(ratio * 100)));
  }

  // 一覧の幅を px で決める。境目が隠れている・一段に積んでいる・全体の幅が 0 のときは何もしない（null を返す）。決めた割合を返す
  function setWidth(px) {
    const { total } = widths();
    // 両方の最小の幅を入れられない狭さのときは動かさない（CSS が半分ずつに譲る。覚えた割合も書き換えない）
    if (!usable() || !(total >= 2 * paneMin)) {
      return null;
    }
    ratio = clampListWidth(px, total, paneMin, range) / total;
    paint();
    return ratio;
  }

  function remember(value) {
    if (value !== null) {
      onRemember(rememberableRatio(value, range));
    }
  }

  // 開いたときの割合。最初の状態が届いたときの 1 回だけ使う。{ratio, range}。使えない値・範囲の外は使わない
  function start(state) {
    if (started) {
      return;
    }
    started = true;
    if (state === null || typeof state !== "object") {
      return;
    }
    const given = state.range;
    if (Array.isArray(given) && given.length === 2 && given.every((n) => typeof n === "number" && Number.isFinite(n)) && given[0] < given[1]) {
      range = [given[0], given[1]];
    }
    const value = state.ratio;
    if (typeof value !== "number" || !Number.isFinite(value) || value < range[0] || value > range[1]) {
      return;
    }
    ratio = value;
    paint();
  }

  handle.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) {
      return;
    }
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    dragging = { x: event.clientX, width: list.getBoundingClientRect().width, moved: false };
  });
  handle.addEventListener("pointermove", (event) => {
    if (dragging !== null && setWidth(dragging.width + event.clientX - dragging.x) !== null) {
      dragging.moved = true;
    }
  });
  for (const name of ["pointerup", "pointercancel"]) {
    handle.addEventListener(name, (event) => {
      const moved = dragging !== null && dragging.moved;
      dragging = null;
      if (handle.hasPointerCapture(event.pointerId)) {
        handle.releasePointerCapture(event.pointerId);
      }
      if (moved) {
        remember(ratio); // ドラッグを離したときだけ覚える（動かしていなければ覚えない）
      }
    });
  }
  handle.addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      remember(setWidth(list.getBoundingClientRect().width + (event.key === "ArrowLeft" ? -step : step)));
    }
  });
  // 窓の幅が変わったとき: 一段に積むなら変数を外し、広がったら覚えた割合を当て直す（割合そのものは書き換えない）
  win.addEventListener("resize", paint);

  return { start, ratio: () => ratio };
}
