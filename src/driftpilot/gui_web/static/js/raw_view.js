// 単純比較の表は、見えている行だけを作る（ADR-0272）。
//
// 先頭の関数（buildItems・keepMask・visibleRange・scrollTopFor・stepPos）は DOM に触らない（node から import して確かめられる）。
// createRawView が tbody の中身を動かす部分で、行の要素は呼び側が渡す makeRow で作る（行の中身・印は compare.js が決める）。
// tbody の中は、上の余白の行（縞をそろえるための高さ 0 の行を含む）・描く範囲の行・下の余白の行だけ。
// 文字は呼び側が textContent で入れる（ここでは文字を HTML として扱わない）。

// 表に出す行の並びの、元の行でないもの。0 以上は raw_rows の番号。PROMPT は表の一番上のプロンプトの行、
// 折りたたみの行 k は FOLD_BASE - k（差分のみ表示のときだけ入る）
export const PROMPT = -1;
export const FOLD_BASE = -2;

// 描く範囲の上下に余分に作る行の数
export const OVERSCAN = 20;
// 文字を選んでいる間、行を消さずに足すだけにする上限（これを超えたら、選択より速さを取る）
export const KEEP_WHILE_SELECTING = 5000;

export function foldOf(item) {
  return FOLD_BASE - item;
}

// 折りたたみの範囲の外の行（差分の行と前後の行。差分のみ表示で残す行）なら 1。folds は [{start, count}]
export function keepMask(count, folds) {
  const keep = new Uint8Array(count).fill(1);
  for (const fold of folds) {
    keep.fill(0, Math.max(0, fold.start), Math.min(count, fold.start + fold.count));
  }
  return keep;
}

// 表に出す行の並び（items）と、元の行の番号から並びの位置を引く表（posOf。出さない行は -1）。
// diffOnly は差分のみ表示（折りたたみの範囲の行の代わりに折りたたみの行を 1 つ入れる）、setAsideOnly は脇に置いた行だけ、
// hidden は印の列・文字で隠す番号（Set）、setAside は脇に置いた行の番号（Set）、prompt はプロンプトの行があるか。
// 差分のみ表示・脇に置いた行だけ・絞り込みは、画面の決まりで同時には効かない（重なっても、全部の条件を満たす行だけを出す）
export function buildItems({ count, folds, keep, diffOnly, setAsideOnly, hidden, setAside, prompt }) {
  const out = new Int32Array(count + folds.length + 1);
  const posOf = new Int32Array(count).fill(-1);
  let n = 0;
  if (prompt) {
    out[n] = PROMPT;
    n += 1;
  }
  const foldAt = new Map(folds.map((fold, k) => [fold.start, k]));
  for (let i = 0; i < count; i += 1) {
    if (diffOnly && foldAt.has(i)) {
      out[n] = FOLD_BASE - foldAt.get(i);
      n += 1;
    }
    if (hidden.has(i) || (diffOnly && !keep[i]) || (setAsideOnly && !setAside.has(i))) {
      continue;
    }
    posOf[i] = n;
    out[n] = i;
    n += 1;
  }
  return { items: out.subarray(0, n), posOf };
}

// 描く範囲 [from, to)（並びの位置）。scrollTop・枠の高さ・見出しの高さ・行の高さ・行の数から決め、上下に overscan 行を足す
export function visibleRange({ scrollTop, viewHeight, headHeight, rowHeight, total, overscan = OVERSCAN }) {
  if (total <= 0 || rowHeight <= 0) {
    return [0, 0];
  }
  const first = Math.floor(Math.max(0, scrollTop) / rowHeight);
  const last = Math.ceil((Math.max(0, scrollTop) + Math.max(0, viewHeight - headHeight)) / rowHeight);
  return [Math.max(0, first - overscan), Math.min(total, last + overscan)];
}

// 位置 pos の行を見せる scrollTop（動かさなくてよいときは null）。mode は "center"（縦の真ん中）か "nearest"（見える所まで最小に動かす）。
// 行の上端は、見出しの下から pos × 行の高さ。見える所は scrollTop + 見出しの高さ 〜 scrollTop + 枠の高さ（固定の見出しの下）
export function scrollTopFor({ pos, rowHeight, viewHeight, headHeight, scrollTop, mode }) {
  const top = pos * rowHeight; // 見出しの下端からの位置（scrollTop と同じ尺度）
  const room = Math.max(rowHeight, viewHeight - headHeight);
  if (mode === "center") {
    return Math.max(0, Math.round(top + rowHeight / 2 - room / 2));
  }
  if (top < scrollTop) {
    return top;
  }
  if (top + rowHeight > scrollTop + room) {
    return top + rowHeight - room;
  }
  return null;
}

// 並びの位置 pos から step の向きに進んで、元の行（0 以上）が出る最初の位置。無ければ -1
export function stepPos(items, pos, step) {
  let at = pos + step;
  while (at >= 0 && at < items.length && items[at] < 0) {
    at += step;
  }
  return at >= 0 && at < items.length ? at : -1;
}

// 余白の行（列を全部またぐ 1 つのセル。読み上げでは読まない）
function spacer(columns) {
  const tr = document.createElement("tr");
  tr.className = "pilot-raw-spacer";
  tr.setAttribute("aria-hidden", "true");
  const td = document.createElement("td");
  td.colSpan = columns;
  tr.append(td);
  return tr;
}

// 表を動かす部分。wrap はスクロールする枠、table は表。makeRow(item, pos) は並びの 1 つの行の tr を作る。
// onRender() は描いた後に呼ぶ（「探す」の印の付け直しなど）。selecting() は文字を選んでいる間か（行を消さずに足すだけにする）。
// columns は表の列の数（余白の行がまたぐ列。単純比較の表は 5。構造化比較の一覧は 1。REQ-409）
export function createRawView({ wrap, table, makeRow, onRender, selecting, columns = 5 }) {
  const tbody = table.tBodies[0];
  const top = spacer(columns);
  const parity = spacer(columns); // 縞をそろえるための高さ 0 の行（描く範囲の始まりが偶数のときだけ入れる）
  const bottom = spacer(columns);
  let items = new Int32Array(0);
  let rows = []; // 描いている行の tr（位置 first から順）
  let first = 0;
  let rowHeight = 0;
  let queued = false;

  function headHeight() {
    return table.tHead === null ? 0 : table.tHead.getBoundingClientRect().height;
  }

  // 行の高さを描いた行から測る（枠が見えていないとき・行が無いときは 0 のまま）
  function measure() {
    const tr = rows.find((row) => row.dataset.index !== undefined) || rows[0];
    if (tr !== undefined) {
      const height = tr.getBoundingClientRect().height;
      if (height > 0) {
        rowHeight = height;
      }
    }
  }

  function guessHeight() {
    // まだ行を測っていないとき（最初の描画）。見出しの高さを 1 行の目安にする（描いた後に測り直す）
    return rowHeight > 0 ? rowHeight : Math.max(16, headHeight());
  }

  function placeSpacers(from, to) {
    const height = guessHeight();
    top.firstChild.style.height = `${from * height}px`;
    bottom.firstChild.style.height = `${(items.length - to) * height}px`;
    // 並びの位置 p の行は、tbody の子の番号が p + 1 と同じ偶奇になるようにする（:nth-child(even) の縞が位置で決まる）
    const wantParity = from % 2 === 0;
    if (wantParity && !parity.isConnected) {
      top.after(parity);
    } else if (!wantParity && parity.isConnected) {
      parity.remove();
    }
  }

  function anchorOfRows() {
    return parity.isConnected ? parity : top;
  }

  function rebuild(from, to) {
    const fragment = document.createDocumentFragment();
    fragment.append(top);
    rows = [];
    for (let pos = from; pos < to; pos += 1) {
      const tr = makeRow(items[pos], pos);
      rows.push(tr);
      fragment.append(tr);
    }
    fragment.append(bottom);
    tbody.replaceChildren(fragment);
    first = from;
  }

  // 描く範囲を [from, to) にする。重なる行は消さずに残す
  function update(from, to) {
    const oldFrom = first;
    const oldTo = first + rows.length;
    if (rows.length === 0 || to <= oldFrom || from >= oldTo) {
      if (selecting() && rows.length > 0 && Math.max(to, oldTo) - Math.min(from, oldFrom) <= KEEP_WHILE_SELECTING) {
        // 選んでいる間は、離れていても間を埋めて足す（選択の端の行を消さない）
        update(Math.min(from, oldFrom), Math.max(to, oldTo));
        return;
      }
      rebuild(from, to);
      placeSpacers(from, to);
      return;
    }
    let keepFrom = from;
    let keepTo = to;
    if (selecting() && Math.max(to, oldTo) - Math.min(from, oldFrom) <= KEEP_WHILE_SELECTING) {
      keepFrom = Math.min(from, oldFrom);
      keepTo = Math.max(to, oldTo);
    }
    while (first < keepFrom && rows.length > 0) {
      rows.shift().remove();
      first += 1;
    }
    while (first + rows.length > keepTo && rows.length > 0) {
      rows.pop().remove();
    }
    placeSpacers(keepFrom, keepTo); // 縞の行を先に合わせてから、前に足す
    if (keepFrom < first) {
      const fragment = document.createDocumentFragment();
      const added = [];
      for (let pos = keepFrom; pos < first; pos += 1) {
        const tr = makeRow(items[pos], pos);
        added.push(tr);
        fragment.append(tr);
      }
      anchorOfRows().after(fragment);
      rows = added.concat(rows);
      first = keepFrom;
    }
    if (first + rows.length < keepTo) {
      const fragment = document.createDocumentFragment();
      for (let pos = first + rows.length; pos < keepTo; pos += 1) {
        const tr = makeRow(items[pos], pos);
        rows.push(tr);
        fragment.append(tr);
      }
      bottom.before(fragment);
    }
  }

  function range() {
    return visibleRange({
      scrollTop: wrap.scrollTop,
      viewHeight: wrap.clientHeight,
      headHeight: headHeight(),
      rowHeight: guessHeight(),
      total: items.length,
    });
  }

  // 今の scrollTop で描く。force なら描いている行を全部作り直す（行の中身が変わったとき）
  function render(force = false) {
    queued = false;
    if (force) {
      rows = [];
    }
    if (items.length === 0) {
      rows = [];
      first = 0;
      tbody.replaceChildren();
      onRender();
      return;
    }
    const before = rowHeight;
    let [from, to] = range();
    update(from, to);
    measure();
    if (rowHeight > 0 && rowHeight !== before) {
      // 測った高さが目安と違えば、範囲と余白を測った高さで決め直す
      [from, to] = range();
      update(from, to);
    }
    onRender();
  }

  function schedule() {
    if (queued) {
      return;
    }
    queued = true;
    requestAnimationFrame(() => render(false));
  }

  wrap.addEventListener("scroll", schedule, { passive: true });
  if (typeof ResizeObserver === "function") {
    // 枠の大きさが変わった（タブを開いた・窓を動かした・拡大した）ら、行の高さを測り直して描く
    new ResizeObserver(() => {
      rowHeight = 0;
      render(true);
    }).observe(wrap);
  }

  return {
    // 表に出す行の並びを入れ替える。anchor（元の行の番号）があれば、その行（無ければその後ろの最初の行）が上端に来るようにする
    setItems(next, posOf = null, anchor = -1) {
      items = next;
      table.setAttribute("aria-rowcount", String(items.length + 1));
      rows = [];
      if (posOf !== null && anchor >= 0) {
        let pos = -1;
        for (let index = anchor; index < posOf.length && pos < 0; index += 1) {
          pos = posOf[index];
        }
        if (pos >= 0) {
          wrap.scrollTop = pos * guessHeight();
        }
      }
      render(true);
    },
    // 描いている行の中で、上端に見えている元の行の番号（無ければ -1）
    topIndex() {
      const height = guessHeight();
      const pos = Math.floor(wrap.scrollTop / height);
      for (let at = Math.max(0, pos); at < items.length; at += 1) {
        if (items[at] >= 0) {
          return items[at];
        }
      }
      return -1;
    },
    // 位置 pos の行を見せる（mode は "center" か "nearest"）。動かした後すぐに描くので、続けて rowAt で行を引ける
    scrollToPos(pos, mode) {
      if (pos < 0 || pos >= items.length) {
        return;
      }
      if (rowHeight <= 0) {
        render(false); // まだ測っていなければ、先に描いて測る
      }
      const next = scrollTopFor({
        pos,
        rowHeight: guessHeight(),
        viewHeight: wrap.clientHeight,
        headHeight: headHeight(),
        scrollTop: wrap.scrollTop,
        mode,
      });
      if (next !== null) {
        wrap.scrollTop = next;
      }
      render(false);
    },
    // 位置 pos の行の tr（描いていなければ null）
    rowAt(pos) {
      return pos >= first && pos < first + rows.length ? rows[pos - first] : null;
    },
    // 描いている行（位置の範囲と tr の並び）
    shown() {
      return { first, rows };
    },
    items() {
      return items;
    },
    render,
  };
}
