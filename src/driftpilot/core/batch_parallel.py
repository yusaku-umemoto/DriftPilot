"""一括比較を別のプロセスで並べて比べる部品(ADR-0291 / REQ-441)。`--jobs N`(N が 2 以上)のときだけ読む。

並べるのは、core.batch の「1 組を比べる」(_run_one)だけ。結果を出す順・件数の数え方・終了コードは core.batch.run_batch のまま
(結果は親のプロセスで、組の順に deliver に渡す)。子プロセスの中の 1 組の比較は、1 つずつの道と同じ関数を通す。

- 子プロセスで動く関数(_init_worker・_compare_job)は、この上の階層に置く(spawn の子プロセスが名前で探す。閉包にしない)。
  この部品は、窓(gui_web・webview)・更新・音声を読まない
- 子プロセスは SIGINT を無視する(Ctrl+C は親だけが受け、親が止め方を決める)
- 子プロセスを立てられない・途中で落ちた(BrokenProcessPool・OSError・pickle の失敗など)ときは、まだ出していない最初の組の位置を
  返す。親がそこから 1 つずつ比べ直す。1 組の失敗は子プロセスの中で status=error の結果になるので、ここへは来ない
- 終わるとき・例外のときは、子プロセスを残さない
"""

import multiprocessing
import signal
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
from typing import Any

from driftpilot.core.batch import Job, JobResult, ParallelPlan, _run_one

# 結果を待つ 1 回の長さ(秒)。Windows でも、待っている間に Ctrl+C の処理が回るように区切る
WAIT_SLICE_SECONDS = 0.2

# 子プロセスの中の prepare(_init_worker が作る)
_prepare: Callable[[Job], Any] | None = None


def install_prepare(make_prepare: Callable[[Any], Callable[[Job], Any]], material: Any) -> None:
    """材料から prepare(ファイルを開く部品)を作り直して置く。子プロセスの中で 1 回だけ呼ぶ。"""
    global _prepare
    _prepare = make_prepare(material)


def _init_worker(make_prepare: Callable[[Any], Callable[[Job], Any]], material: Any) -> None:
    """子プロセスの最初の準備。SIGINT を無視して、prepare を材料から作り直す。"""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    install_prepare(make_prepare, material)


def _compare_job(job: Job) -> JobResult:
    """子プロセスの中で 1 組を比べる。1 つずつの道と同じ _run_one を通す(例外は status=error の結果になる)。"""
    assert _prepare is not None
    return _run_one(job, _prepare)


def _process_pool(workers: int, initializer: Callable[..., None], initargs: tuple[Any, ...]) -> ProcessPoolExecutor:
    """本物の実行役。立て方は spawn(OS による違いをなくす)。"""
    return ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=initializer,
        initargs=initargs,
    )


@dataclass(frozen=True)
class ParallelEnd:
    """run_parallel の終わり方。cancelled は取り消しで止めたこと。resume は、別のプロセスを使えず、親が 1 つずつ比べ直す
    最初の組の位置(0 始まり。None なら並べた道で最後まで進んだ)。

    handed_out は、取り消しを受けた後に別のプロセスが使えなくなったときだけ入る(None でなければ「取り消しの後」)。
    resume から handed_out の手前までは、子プロセスに渡した組なので、取り消しを確かめずに親が 1 つずつ比べて出す
    (今の 1 つずつの道で、動いている組を終えてから止めるのと同じ)。この場合は「1 つずつ比べます」の知らせを出さない。
    """

    cancelled: bool
    resume: int | None
    handed_out: int | None = None


@contextmanager
def _sigint_blocked():
    """子プロセスを立てる間だけ、親の SIGINT を止める(POSIX)。

    止めた状態は子プロセスに引き継がれるので、子プロセスが _init_worker で SIGINT を無視し始める前(材料を戻し、部品を読んでいる間)
    に Ctrl+C を受けても落ちない(受けた分は、無視を始めたときに捨てられる)。親に届いた Ctrl+C は、止めを外すときに届くので失われない。
    pthread_sigmask が無い OS(Windows)では何もしない。
    """
    block = getattr(signal, "pthread_sigmask", None)
    if block is None:
        yield
        return
    previous = block(signal.SIG_BLOCK, {signal.SIGINT})
    try:
        yield
    finally:
        block(signal.SIG_SETMASK, previous)


def _release(executor: Any) -> None:
    """子プロセスを残さない。止められないときは、待たずに閉じる。"""
    terminate = getattr(executor, "terminate_workers", None)
    try:
        if terminate is not None:
            terminate()
        else:
            executor.shutdown(wait=False, cancel_futures=True)
    except Exception:  # noqa: BLE001 - 片付けの失敗で、本来の結果や例外を隠さない
        pass


def run_parallel(
    jobs: Sequence[Job],
    plan: ParallelPlan,
    deliver: Callable[[int, JobResult], None],
    should_cancel: Callable[[], bool] | None,
) -> ParallelEnd:
    """jobs を plan.workers 個までの子プロセスで比べ、結果を組の順に deliver(位置, 結果) へ渡す。

    動いている組は workers 個まで(子プロセスの手前に順番待ちを作らない)。1 組が終わるたびに次を渡す。後ろの組が先に終わったら
    手元に持ち、先頭から続けて出せる所まで出す。should_cancel が真になったら、新しい組を渡さず、動いている組を待って順に出して止める。
    deliver が出す例外(出力先に書けないなど)と KeyboardInterrupt は、子プロセスを片付けてからそのまま上へ。
    """
    total = len(jobs)
    factory = plan.executor_factory or _process_pool
    pending: dict[Future, int] = {}
    ready: dict[int, JobResult] = {}
    submitted = 0  # 次に渡す位置
    delivered = 0  # 次に出す位置
    cancelled = False
    executor: Any = None
    try:
        try:
            with _sigint_blocked():
                executor = factory(plan.workers, _init_worker, (plan.make_prepare, plan.material))
        except Exception:  # noqa: BLE001 - 子プロセスを使えない(OSError など)。1 つずつに戻す
            if should_cancel is not None and should_cancel():
                return ParallelEnd(True, 0, 0)  # 取り消しを受けた後は、比べ直さずに止める
            return ParallelEnd(False, 0)
        while delivered < total:
            try:
                with _sigint_blocked():  # 子プロセスは、最初の組を渡すときに立つ
                    while submitted < total and len(pending) < plan.workers:
                        # 新しい組を渡す前に毎回、取り消しを確かめる(取り消しの後は 1 組も渡さない)
                        if not cancelled and should_cancel is not None and should_cancel():
                            cancelled = True
                        if cancelled:
                            break
                        pending[executor.submit(_compare_job, jobs[submitted])] = submitted
                        submitted += 1
                if not pending:
                    break  # 取り消しで、動いている組も無い
                if plan.on_wait is not None:
                    plan.on_wait()
                finished, _ = wait(list(pending), timeout=WAIT_SLICE_SECONDS, return_when=FIRST_COMPLETED)
                for future in finished:
                    ready[pending.pop(future)] = future.result()
            except Exception:  # noqa: BLE001 - 仕組みの失敗(BrokenProcessPool・OSError・pickle の失敗など)。出していない所から戻す
                if cancelled or (should_cancel is not None and should_cancel()):
                    # 取り消しを受けた後(組を渡す所で気づく前に壊れたときも含む)。新しい組は比べないが、渡した組は
                    # 今の 1 つずつの道と同じく終えてから止める。知らせは出さない(取り消しで止まるだけ)
                    return ParallelEnd(submitted < total, delivered, submitted)
                return ParallelEnd(False, delivered)
            while delivered in ready:
                deliver(delivered, ready.pop(delivered))
                delivered += 1
        return ParallelEnd(cancelled, None)
    finally:
        if executor is not None:
            _release(executor)
