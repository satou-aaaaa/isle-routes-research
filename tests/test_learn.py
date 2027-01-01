"""葉の評価の重みを学ぶ部品（src/isle/learn.py、R-018）のテスト。"""

from __future__ import annotations

import math
import random

from isle.agents import make_agent
from isle.features import DEFAULT_WEIGHTS, FEATURES
from isle.learn import _solve, fit_conditional_logit, log_loss, snapshots
from isle.mcts import MCTSAgent


def test_solve_small_system():
    x = _solve([[2.0, 1.0], [1.0, 3.0]], [3.0, 5.0])
    assert math.isclose(x[0], 0.8) and math.isclose(x[1], 1.4)


def test_snapshots_one_row_per_turn_start():
    agents = [make_agent("greedy", seed=j) for j in range(4)]
    rows, winner = snapshots(agents, seed=3)
    assert winner in range(4)
    assert len(rows) > 20
    assert all(len(r) == 4 and len(r[0]) == len(FEATURES) for r in rows)


def _synthetic(true_w, n, rng):
    data = []
    for _ in range(n):
        row = [[rng.gauss(0, 1) for _ in true_w] for _ in range(4)]
        s = [sum(a * b for a, b in zip(true_w, f, strict=True)) for f in row]
        e = [math.exp(x) for x in s]
        u, acc, y = rng.random() * sum(e), 0.0, 3
        for q, x in enumerate(e):
            acc += x
            if u <= acc:
                y = q
                break
        data.append((row, y))
    return data


def test_fit_recovers_weights_and_lowers_loss():
    rng = random.Random(1)
    true_w = [1.5, -1.0, 0.5]
    data = _synthetic(true_w, 3000, rng)
    w0 = [0.0, 0.0, 0.0]
    w = fit_conditional_logit(data, w0, ridge=1e-4)
    assert all(abs(a - b) < 0.2 for a, b in zip(w, true_w, strict=True))
    assert log_loss(data, w) < log_loss(data, w0) - 0.1


def test_strong_ridge_stays_at_start():
    rng = random.Random(2)
    data = _synthetic([1.0, 1.0], 300, rng)
    w0 = [0.3, -0.2]
    w = fit_conditional_logit(data, w0, ridge=1e6)
    assert all(abs(a - b) < 1e-3 for a, b in zip(w, w0, strict=True))


def test_leaf_weights_default_to_weights():
    a = MCTSAgent(seed=0)
    assert a.leaf_w == DEFAULT_WEIGHTS
    b = MCTSAgent(seed=0, leaf_weights=[0.0] * len(FEATURES))
    assert b.leaf_w == (0.0,) * len(FEATURES) and b.w == DEFAULT_WEIGHTS
