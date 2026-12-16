// 単純比較の表の「同じ変更」（REQ-443 / ADR-0292）の、窓の側の小さな部品。node で動きを確かめるために分けてある（ADR-0278）。
// 鍵・数 N・隠す行・表の上の文は全部 Python が決める（view.raw_same_changes・result.raw_same_counts・view.column_filters.raw.hidden）。
// ここは返ってきた値で、右クリックの項目に出す N を決める・表の上の 1 行を出す／隠すだけ。文字は textContent だけで入れる。

// 右クリックの 2 つの項目（同じ変更を隠す・だけ表示）に出す N。counts は行ごとの N（result.raw_same_counts。鍵の無い行は 0）、
// index は右クリックした行（無ければ選んだ文字の行）の番号、only は「だけ表示」をしている間か。
// N が 2 以上で、だけ表示でないときだけ N を返す。ほかは 0（2 つの項目を出さない）
export function sameMenuCount(counts, index, only) {
  if (only === true || !Array.isArray(counts) || !Number.isInteger(index) || index < 0) {
    return 0;
  }
  const count = counts[index];
  return Number.isInteger(count) && count >= 2 ? count : 0;
}

// 表の上の 1 行。box は行の要素（hidden で出し入れ）、label は文を入れる要素。
// render(same, rowsRevision): same は view.raw_same_changes（隠していなければ null）、rowsRevision は今描いている表の番号。
// 表の番号が違う値は使わない（新しい表を描いたあとにもう一度呼ばれる）。使ったら true、使わなかったら false を返す
export function createRawSame({ box, label }) {
  let only = false;
  return {
    render(same, rowsRevision) {
      if (same !== null && same !== undefined && same.rows_revision !== rowsRevision) {
        return false;
      }
      const on = same !== null && same !== undefined;
      box.hidden = !on;
      label.textContent = on ? same.text : "";
      only = on && same.only === true;
      return true;
    },
    // だけ表示をしている間か（右クリックの 2 つの項目を出さない）
    only() {
      return only;
    },
  };
}
