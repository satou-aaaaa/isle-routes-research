"""MCTS の葉の評価の重みを自己対戦から学ぶ（R-018、段階4の最初の形）。

1世代の流れ（carcassonne-research の自己対戦ループと同じ「自己対戦→学習→判定」）:

1. 自己対戦: チャンピオンの重みの MCTS 4人で打ち、手番の初め（サイコロの前）ごとに
   4人の特徴量と、その局で最後に勝った人を記録する（`snapshots`）。
2. 学習: 「4人のうち誰が勝つか」を softmax(重み・特徴量) で当てる条件付きロジット
   （McFadden 1974）を、チャンピオンの重みへの L2 正則化つきでニュートン法で解く
   （`fit_conditional_logit`）。
   MCTS の葉の値（`mcts.leaf_value`、温度1）と同じ式なので、当てる力がそのまま葉の値の正しさになる。
   正則化の強さは、局ごとに分けた検証データの対数損失で選ぶ。
3. 判定: 学んだ重みを葉だけに使う MCTS 1人 対 チャンピオンの MCTS 3人を、席を入れ替えて打つ
   （scripts/r018_gen.py gate）。95% の幅の下の端が 25% を超えたら交代。

候補手の並べ方と読みの中の打ち手（貪欲AI）はチャンピオンの重みのまま変えない。
勝ち負けとの相関で学んだ重みを手の選び方に使うと大きく弱くなった（2026-11-12、勝率 0.5%）ので、
学んだ重みは「局面の勝ちやすさの見積もり」にだけ使う。

numpy を使わない（依存を増やさない）。特徴量は 23 個なので、
ニュートン法の 23×23 の連立方程式で足りる。
"""

from __future__ import annotations

import math

from .features import features
from .game import PRE_ROLL, Game

ROW = list[list[float]]  # 1つの局面の4人分の特徴量


def snapshots(agents, seed: int, max_actions: int = 20000) -> tuple[list[ROW], int | None]:
    """1局打ち、手番の初めごとの4人の特徴量と、勝った人を返す。"""
    g = Game(n_players=len(agents), seed=seed)
    rows: list[ROW] = []
    last = None
    for _ in range(max_actions):
        if g.is_over():
            break
        if g.phase == PRE_ROLL and (g.turns, g.current) != last:
            last = (g.turns, g.current)
            rows.append([features(g, q) for q in range(g.n)])
        g.apply(agents[g.to_act].act(g))
    return rows, g.winner


def _probs(row: ROW, w) -> list[float]:
    s = [sum(a * b for a, b in zip(w, f, strict=True)) for f in row]
    m = max(s)
    e = [math.exp(x - m) for x in s]
    t = sum(e)
    return [x / t for x in e]


def log_loss(data: list[tuple[ROW, int]], w) -> float:
    """勝った人に付けた確率の、対数の平均の符号を変えたもの（小さいほどよく当たる）。"""
    if not data:
        return 0.0
    return -sum(math.log(max(1e-12, _probs(row, w)[y])) for row, y in data) / len(data)


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """a x = b をガウスの消去法（部分ピボット）で解く。"""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        piv = m[c][c]
        if abs(piv) < 1e-15:
            raise ValueError("特異な行列")
        for r in range(c + 1, n):
            k = m[r][c] / piv
            if k:
                for j in range(c, n + 1):
                    m[r][j] -= k * m[c][j]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][j] * x[j] for j in range(r + 1, n))) / m[r][r]
    return x


def fit_conditional_logit(
    data: list[tuple[ROW, int]], w0, ridge: float, iters: int = 25, tol: float = 1e-7
) -> list[float]:
    """平均の対数損失 + ridge/2·|w − w0|² を最小にする重み（ニュートン法、直線探索つき）。

    data は (4人の特徴量, 勝った人の席) の列。ridge は1件あたりの強さ。
    """
    d = len(w0)
    w = list(w0)
    n = len(data)

    def objective(v) -> float:
        reg = 0.5 * ridge * sum((a - b) ** 2 for a, b in zip(v, w0, strict=True))
        return log_loss(data, v) + reg

    cur = objective(w)
    for _ in range(iters):
        grad = [ridge * (a - b) for a, b in zip(w, w0, strict=True)]
        hess = [[ridge if i == j else 0.0 for j in range(d)] for i in range(d)]
        for row, y in data:
            p = _probs(row, w)
            mean = [sum(p[q] * row[q][i] for q in range(len(row))) for i in range(d)]
            for i in range(d):
                grad[i] += (mean[i] - row[y][i]) / n
            for q, f in enumerate(row):
                if p[q] < 1e-9:
                    continue
                diff = [f[i] - mean[i] for i in range(d)]
                pq = p[q] / n
                for i in range(d):
                    if diff[i]:
                        di = pq * diff[i]
                        hi = hess[i]
                        for j in range(i, d):
                            hi[j] += di * diff[j]
        for i in range(d):
            for j in range(i):
                hess[i][j] = hess[j][i]
        step = _solve(hess, grad)
        t = 1.0
        while True:
            cand = [a - t * s for a, s in zip(w, step, strict=True)]
            val = objective(cand)
            if val <= cur or t < 1e-4:
                break
            t *= 0.5
        done = cur - val < tol
        if val <= cur:
            w, cur = cand, val
        if done:
            break
    return w
