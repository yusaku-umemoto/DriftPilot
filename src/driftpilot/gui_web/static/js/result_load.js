// 結果の受け取り方の部品（ADR-0289 / REQ-439）。比較の窓（compare.js）が使う。日本語の文字列は持たない。
//
// 結果の番号（view.result_revision）が変わったとき、表も変わったのか、AI の答えだけが変わったのかで受け取る口を分ける:
// - 画面が表を持っていて、最後に描いた state の rows_revision が描いた表の番号（shown.rows）と同じ → ai_result()（AI の答えの部分だけ）
// - それ以外（最初の受け取り・番号が違う）→ result()（行も入る）
// ai_result() が返した rows_revision が描いた表の番号と違えば（受け取る間に表が変わった）、result() を呼び直す。
// どちらの口の返事も draw(result) に渡す。表を描き直すか答えだけを描くかは draw（compare.js の drawResult）が rows_revision で決める。
// 受け取りの順が入れ替わっても古い値で上書きしない（revision が描いた番号と違うときだけ描く）。

// opts:
// - call(name): Python のメソッドを呼ぶ口。返事は {ok, result, view} / {ok: false, message}。呼ぶのは "result" と "ai_result" だけ
// - shown: {result, rows}。描いた結果の番号と描いた表の番号（rows は最初は null）
// - getView(): 最後に描いた state（まだ無ければ null）。その rows_revision を見る
// - draw(result): 結果を描く
// - render(view): 返事に付いてきた state を描く
// - fail(message): ok でない返事の文を出す
// load() を返す。呼んでいる途中なら、終わってからもう 1 回だけ呼ぶ。
export function createResultLoader({ call, shown, getView, draw, render, fail }) {
  let loading = false;
  let again = false;

  async function fetchOnce() {
    const view = getView();
    if (shown.rows !== null && view !== null && view.rows_revision === shown.rows) {
      const answer = await call("ai_result");
      if (!answer.ok || answer.result.rows_revision === shown.rows) {
        return answer;
      }
      // 答えを待つ間に表が変わった。行が要るので result() を呼び直す
    }
    return call("result");
  }

  async function load() {
    if (loading) {
      again = true;
      return;
    }
    loading = true;
    try {
      do {
        again = false;
        const answer = await fetchOnce();
        if (!answer.ok) {
          fail(answer.message);
          break;
        }
        if (answer.result.revision !== shown.result) {
          shown.result = answer.result.revision;
          draw(answer.result);
        }
        render(answer.view);
      } while (again);
    } finally {
      loading = false;
    }
  }

  return { load };
}
