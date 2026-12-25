// 比較の窓の左の一覧の「機器 → コマンド」の 2 段（ADR-0295 決定4。REQ-445）。対になる Python の側は screen_model/device_tree.py と
// compare_api.py の view.multi.tree。
//
// ここですることは、Python が渡した値（multi.rows と multi.tree）で行を作ること・開閉と中間の印を描くこと・キーで次にすることを返すことだけ。
// 見出しの並び・件数の合計・片側だけの印・チェックの状態（on・some・off）は Python が決める。文字は make（textContent）だけで入れる。
// 1 台以下のログ（multi.tree が null）は、今と同じ行だけを作る（行の番号は今の「一覧の行の番号」。見出しは番号に数えない）。
//
// 行の番号は tr.dataset.row（一覧の行の番号）、見出しの番号は tr.dataset.group（tree.groups の位置）。tr.sectionRowIndex は使わない
// （見出しの行が混ざるため）。

// 見出しの開く印（読み上げには出さない。開いているかは aria-expanded で伝える）
const SIGN_OPEN = "▾";
const SIGN_CLOSED = "▸";
const SHOW_METHOD_MARKS = { raw: "compare.multi.show_raw", both: "compare.multi.show_both" };

function checkCell(make, label, title) {
  const td = make("td", "pilot-check-cell", null);
  td.dataset.cell = "check";
  const check = make("input", "pilot-check", null);
  check.type = "checkbox";
  check.setAttribute("aria-label", label);
  check.title = title;
  td.append(check);
  return td;
}

// 状態の列の文字の後ろに足す印（手で組にした印・show の比べ方の印。REQ-269・REQ-282）
function statusCell(make, row, texts) {
  const status = make("td", "", row.status);
  if (row.manual) {
    status.append(" ", make("span", "pilot-manual-mark", texts["compare.multi.paired_by_hand"]));
  }
  if (Object.hasOwn(SHOW_METHOD_MARKS, row.show_method)) {
    status.append(" ", make("span", "pilot-show-method-mark", texts[SHOW_METHOD_MARKS[row.show_method]]));
  }
  return status;
}

function commandRow(make, multi, index, withSend, texts, group) {
  const row = multi.rows[index];
  const info = group === null ? null : multi.tree.rows[index];
  const tr = make("tr", group === null ? "" : "pilot-tree-row", null);
  tr.dataset.row = String(index);
  if (group !== null) {
    tr.dataset.under = String(group);
  }
  const label = info === null ? row.name : info.label;
  if (withSend) {
    // チェックの状態は描くたびに Python の値で入れる（drawSendChecks）。チェックのセルのクリックでは行を選ばない
    tr.append(checkCell(make, `${texts["compare.multi.col.send"]}: ${label}`, texts["compare.multi.col.send"]));
  }
  const name = make("td", group === null ? "" : "pilot-tree-name", row.name);
  if (info !== null && info.partner !== null) {
    name.append(" ", make("span", "pilot-tree-partner", info.partner));
  }
  tr.append(name, statusCell(make, row, texts), make("td", "pilot-num", row.diffs));
  tr.title = info === null ? row.name : info.partner === null ? label : `${label} ${info.partner}`;
  if (info !== null) {
    tr.setAttribute("aria-label", tr.title);
  }
  if (row.unpaired) {
    tr.dataset.unpaired = "true";
  }
  return tr;
}

function headRow(make, group, number, withSend, texts) {
  const tr = make("tr", "pilot-tree-head", null);
  tr.dataset.group = String(number);
  tr.setAttribute("aria-expanded", String(group.open));
  if (withSend) {
    tr.append(checkCell(make, group.check_label, texts["compare.multi.col.send"]));
  }
  const name = make("td", "", null);
  name.dataset.cell = "name";
  name.append(make("span", "pilot-tree-sign", group.open ? SIGN_OPEN : SIGN_CLOSED), make("span", "", group.label));
  const sign = name.children[0];
  sign.setAttribute("aria-hidden", "true");
  if (group.side !== null && group.side_text !== null) {
    name.append(" ", make("span", "pilot-tree-mark", group.side_text));
  }
  // 見出しには状態の文が無いので、機器の名前を「状態」の列まで広げる（似た名前の機器が「…」で同じに見えないようにする）
  name.colSpan = 2;
  tr.append(name, make("td", "pilot-num", group.diffs));
  tr.title = group.label;
  return tr;
}

// 一覧の tbody の行を作る。withSend は「AI に送る」の列を出すか（開いた保存の結果では出さない）。
// make は dom.js の make（文字は textContent だけで入れる）、texts は messages.py から取った文。multi.tree が null なら今と同じ行だけ。
export function buildMultiRows(make, multi, withSend, texts) {
  const tree = multi.tree ?? null;
  if (tree === null) {
    return multi.rows.map((_row, index) => commandRow(make, multi, index, withSend, texts, null));
  }
  const rows = [];
  tree.groups.forEach((group, number) => {
    rows.push(headRow(make, group, number, withSend, texts));
    for (const index of group.rows) {
      rows.push(commandRow(make, multi, index, withSend, texts, number));
    }
  });
  return rows;
}

function cellOf(tr, kind) {
  return Array.from(tr.children).find((cell) => cell.dataset.cell === kind) ?? null;
}

// 開閉・チェックの状態・矢印のキーの印を、Python の値（multi.tree）で描く（行は作り直さない）。rows は tbody の行の並び。
// enabled は「AI に送る」のチェックを変えられるか（multi.send.enabled）、cursor は矢印のキーで見出しに来ている見出しの番号（無ければ null。
// 窓の中だけに持つ描くための状態）。たたんだ機器の行は hidden にする（行そのものは残す。選んでいる行の aria-selected は呼ぶ側が付ける）。
export function drawTreeState(rows, multi, enabled, cursor) {
  const tree = multi.tree ?? null;
  if (tree === null) {
    return;
  }
  for (const tr of rows) {
    if (tr.dataset.group !== undefined) {
      const number = Number(tr.dataset.group);
      const group = tree.groups[number];
      tr.setAttribute("aria-expanded", String(group.open));
      const name = cellOf(tr, "name");
      name.children[0].textContent = group.open ? SIGN_OPEN : SIGN_CLOSED;
      if (cursor === number) {
        tr.setAttribute("aria-current", "true");
      } else {
        tr.removeAttribute("aria-current");
      }
      const holder = cellOf(tr, "check");
      if (holder !== null) {
        const check = holder.children[0];
        check.checked = group.send === "on";
        check.indeterminate = group.send === "some";
        check.disabled = group.send === null || !enabled;
      }
    } else if (tr.dataset.under !== undefined) {
      tr.hidden = !tree.groups[Number(tr.dataset.under)].open;
    }
  }
}

// 「全部」「状態の変化」の表の「機器」の列（複数の機器のログのときだけ。REQ-445 §3）。列の組み立ては Python が渡した devices で決め、
// 機器の列が付くとき、後ろの列の番号が 1 つずつ後ろにずれる。1 台以下のときは今と同じ列・同じ番号。
//
// 「全部」: [機器,] コマンド・操作・分類・対象・変更前・変更後。operation=操作の列、wrap=折り返す列、before/after=違う文字の印を付ける列。
export function allTableLayout(devices) {
  const shift = devices ? 1 : 0;
  return {
    deviceAt: 0,
    operation: 1 + shift,
    wrap: [3 + shift, 4 + shift, 5 + shift],
    before: 4 + shift,
    after: 5 + shift,
  };
}

export function allTableCells(row, devices) {
  return [...(devices ? [row.device] : []), row.command, row.op, row.category, row.target, row.before, row.after];
}

// 「状態の変化」: 種類・対象・変更前・変更後・[機器,] コマンド。wrap=折り返す列
export function stateTableLayout(devices) {
  return { deviceAt: 4, wrap: devices ? [1, 2, 3, 4, 5] : [1, 2, 3, 4] };
}

export function stateTableCells(row, devices) {
  return [row.kind, row.target, row.before, row.after, ...(devices ? [row.device] : []), row.command];
}

// 機器の列（col と見出しの th）を、表の列の並び（colgroup）と見出しの行の at 番目の前に足す・外す。外した列は持っておき（呼ぶ側）、戻すときに同じ物を使う
export function placeDeviceColumn(colgroup, headRow, col, head, at, visible) {
  if (visible) {
    colgroup.insertBefore(col, colgroup.children[at] ?? null);
    headRow.insertBefore(head, headRow.children[at] ?? null);
  } else {
    col.remove();
    head.remove();
  }
}

// Python に渡す操作。押された行・見出しとチェック・キーの結果から、呼ぶ操作の名前と番号を決める（compare.js は戻り値で act を呼ぶだけ）。
// 行の番号は dataset.row（一覧の行の番号）、見出しの番号は dataset.group（tree.groups の位置）。tr.sectionRowIndex は使わない。
//
// チェックを変えたとき: 見出しなら ["set_send_device", 見出しの番号, checked]、行なら ["set_send_pair", 行の番号, checked]。どちらでもなければ null
export function checkCall(dataset, checked) {
  if (dataset.group !== undefined) {
    return ["set_send_device", Number(dataset.group), checked];
  }
  if (dataset.row !== undefined) {
    return ["set_send_pair", Number(dataset.row), checked];
  }
  return null;
}

// 見出しを開く・たたむ操作。open を省くと今と逆にする。範囲の外の見出しは null
export function deviceCall(groups, group, open) {
  if (!Number.isInteger(group) || group < 0 || group >= groups.length) {
    return null;
  }
  return ["set_device_open", group, open ?? !groups[group].open];
}

// 行・見出しを押したとき: 見出しなら開閉、行なら ["select_pair", 行の番号]。どちらでもなければ null
export function clickCall(dataset, groups) {
  if (dataset.group !== undefined) {
    return deviceCall(groups, Number(dataset.group));
  }
  if (dataset.row !== undefined) {
    return ["select_pair", Number(dataset.row)];
  }
  return null;
}

// treeKey の結果から呼ぶ操作を決める。行を選ぶ・開閉は操作を返し、見出しに印を置くだけ（cursor）や何もしないときは null
export function keyCall(next, groups) {
  if (next === null) {
    return null;
  }
  if (next.action === "select") {
    return ["select_pair", next.row];
  }
  if (next.action === "toggle") {
    return deviceCall(groups, next.group, next.open);
  }
  return null;
}

// 矢印のキーで見出しに置いた印（cursor。見出しの番号か null）を、描き直した後も持つか。
// 持たないのは、1 台以下のログ（見出しが無い）・Python が選ぶ行を変えた・行を作り直した（新しい結果・保存を開いた・組を直した）とき。
// 前の結果の見出しの番号のまま aria-current が付いたり、次のキーがそこから動き出したりしないようにする。描くための状態だけ
export function keepCursor(cursor, multi, selectedChanged, rebuilt) {
  if (multi.tree === null || selectedChanged || rebuilt) {
    return null;
  }
  return cursor;
}

// 見える順の並び。見出しと、開いている機器の行（たたんだ機器の行は入れない）。1 台以下のログは行だけ。
// 見出し: {kind: "group", group, open}、行: {kind: "row", row, group}（group は 1 台以下のとき null）。row は一覧の行の番号
export function treeItems(multi) {
  const tree = multi.tree ?? null;
  if (tree === null) {
    return multi.rows.map((_row, row) => ({ kind: "row", row, group: null }));
  }
  const items = [];
  tree.groups.forEach((group, number) => {
    items.push({ kind: "group", group: number, open: group.open });
    if (group.open) {
      for (const row of group.rows) {
        items.push({ kind: "row", row, group: number });
      }
    }
  });
  return items;
}

function actionFor(item) {
  return item.kind === "row" ? { action: "select", row: item.row } : { action: "cursor", group: item.group };
}

// キーで次にすることを返す。cursor は見出しに来ている見出しの番号（無ければ null）、selected は Python が選んでいる行の番号。
// 返す値: {action: "select", row}（行を選ぶ。select_pair を呼ぶ）・{action: "cursor", group}（見出しへ移る。印だけ）・
// {action: "toggle", group, open}（開く・たたむ。set_device_open を呼び、印は見出しに置く）・null（何もしない）。
// 上下は項目を移る（見出しも通る。両端でとまる）、左は見出しをたたむ（行では、その機器をたたんで見出しへ移る）、右は見出しを開く、
// Enter とスペースは押したのと同じ（見出しなら開閉、行なら選ぶ）。ほかのキーは null。
export function treeKey(items, cursor, selected, key) {
  const at = items.findIndex((item) =>
    cursor !== null ? item.kind === "group" && item.group === cursor : item.kind === "row" && item.row === selected,
  );
  const current = at >= 0 ? items[at] : null;
  if (key === "ArrowDown" || key === "ArrowUp") {
    const step = key === "ArrowDown" ? 1 : -1;
    const next = at >= 0 ? items[at + step] : step === 1 ? items[0] : items[items.length - 1];
    return next === undefined ? null : actionFor(next);
  }
  if (current === null) {
    return null;
  }
  if (key === "ArrowLeft") {
    if (current.kind === "group") {
      return current.open ? { action: "toggle", group: current.group, open: false } : null;
    }
    return current.group === null ? null : { action: "toggle", group: current.group, open: false };
  }
  if (key === "ArrowRight") {
    return current.kind === "group" && !current.open ? { action: "toggle", group: current.group, open: true } : null;
  }
  if (key === "Enter" || key === " ") {
    return current.kind === "group" ? { action: "toggle", group: current.group, open: !current.open } : actionFor(current);
  }
  return null;
}
