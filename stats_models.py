# -*- coding: utf-8 -*-
"""
双色球 统计/概率/机器学习 数学模型预测模块

基于历史开奖数据，用纯 Python 标准库（random/math/statistics/collections/itertools）
实现 10 种数学模型，每种输出 4 组参数变体预测，输出结构与预测模型完全一致，
可被 generate_ai_prediction.py 集成并统一进入归档/排行/邮件/前端。

特性:
  - 确定性：除蒙特卡洛模拟（固定种子）外全部纯计算，结果可复现
  - 零依赖：不消耗 API / token，无需 pip 安装新包
  - 独立 CLI：`python3 stats_models.py --output stats_test.json` 可单独验证

模型清单（10 种 × 4 变体）:
  1. markov-chain            马尔可夫链       （转移矩阵 + 平稳分布）
  2. bayesian                贝叶斯推断       （Beta 收缩估计）
  3. normal-distribution     正态分布(Z-score)（标准化偏离 + 和值正态约束）
  4. poisson                 泊松分布         （出现次数 ~ Poisson，P(出现) 评分）
  5. monte-carlo             蒙特卡洛模拟     （加权抽样 + 约束筛选，固定种子）
  6. frequency-hot           频率热号         （多窗口加权频率）
  7. cold-miss               遗漏回补         （当前遗漏 vs 平均遗漏）
  8. ewma                    指数平滑(EWMA)   （0/1 序列指数加权）
  9. apriori                 关联规则         （共现置信度 / 提升度）
  10. ensemble               集成投票         （前 9 模型评分融合）
"""

import itertools
import json
import math
import os
import random
import re
import statistics
import zlib

RED_POOL = [f"{i:02d}" for i in range(1, 34)]
BLUE_POOL = [f"{i:02d}" for i in range(1, 17)]


# ==================== 共享工具 ====================

def _chrono(history):
    """转为时间正序（旧→新）。lottery_history.data 为降序（最新在前）。"""
    return list(reversed(list(history)))


def _recent(chrono, n):
    """最近 n 期，最新在前。"""
    return list(reversed(chrono))[:n]


def _red_counts(draws):
    c = {r: 0 for r in RED_POOL}
    for d in draws:
        for r in d.get("red_balls", []):
            if r in c:
                c[r] += 1
    return c


def _blue_counts(draws):
    c = {b: 0 for b in BLUE_POOL}
    for d in draws:
        b = d.get("blue_ball")
        if b in c:
            c[b] += 1
    return c


def _zones(n):
    """区间: 1-11 → 0, 12-22 → 1, 23-33 → 2"""
    if n <= 11:
        return 0
    if n <= 22:
        return 1
    return 2


def _sort_reds(reds):
    "去重、排序、取前 6，返回两位字符串列表"
    out = sorted({r for r in reds if r in RED_POOL}, key=int)
    return out[:6]


def _normalize(d):
    """min-max 归一化到 [0,1]"""
    vals = list(d.values())
    mn, mx = min(vals), max(vals)
    if mx - mn < 1e-12:
        return {k: 0.5 for k in d}
    return {k: (v - mn) / (mx - mn) for k, v in d.items()}


def _pick_reds(score, avoid=set()):
    """按分数降序取 6 个红球"""
    ranked = sorted(score, key=lambda n: score[n], reverse=True)
    picked = []
    for n in ranked:
        if n in avoid:
            continue
        picked.append(n)
        if len(picked) == 6:
            break
    return _sort_reds(picked)


def _pick_blue(score, avoid=""):
    """按分数取蓝球"""
    ranked = sorted(score, key=lambda n: score[n], reverse=True)
    for n in ranked:
        if n != avoid:
            return n
    return ranked[0] if ranked else "01"


# ==================== 随机性增强（基本模型评分不变） ====================
# 这 7 个模型确定性取 Top6 时各组高度重叠、4 球以上命中偏少：
# 保留原模型评分作为权重，改为「评分加权随机抽样」，并用期号+模型确定种子保证可复现。
RANDOMIZED_MODEL_IDS = {
    "markov-chain", "bayesian", "normal-distribution", "monte-carlo",
    "frequency-hot", "cold-miss", "ewma",
}
RED_SAMPLE_FLOOR = 0.2     # 红球抽样权重地板：越大随机性越强
BLUE_SAMPLE_FLOOR = 0.25   # 蓝球抽样权重地板


def _make_rngs(target_period, model_id, count=4):
    """按「期号 + 模型」派生每组稳定随机数生成器（同参数重跑结果一致）。"""
    base = zlib.crc32(f"{target_period}|{model_id}".encode("utf-8"))
    return [random.Random((base + 1009 * i + 17) & 0xFFFFFFFF) for i in range(count)]


def _rng_at(rngs, idx):
    return rngs[idx] if rngs and idx < len(rngs) else None


def _weighted_sample(weights, k, rng):
    """按权重无放回抽取 k 个号码。"""
    pool = list(weights)
    picked = []
    while pool and len(picked) < k:
        total = sum(max(0.0, weights[x]) for x in pool)
        if total <= 0:
            pick = rng.choice(pool)
        else:
            r = rng.random() * total
            acc = 0.0
            pick = pool[-1]
            for x in pool:
                acc += max(0.0, weights[x])
                if r <= acc:
                    pick = x
                    break
        picked.append(pick)
        pool.remove(pick)
    return picked


def _random_weights(score, floor):
    """评分归一化后与均匀分布混合：floor + (1-floor)*norm，保留模型偏置。"""
    norm = _normalize(score)
    return {k: floor + (1.0 - floor) * norm[k] for k in score}


def _pick_reds_random(score, rng, avoid=set()):
    """评分加权无放回随机抽 6 个红球；rng 为 None 时退化为原确定性 Top6。"""
    if rng is None:
        return _pick_reds(score, avoid)
    weights = {k: v for k, v in _random_weights(score, RED_SAMPLE_FLOOR).items()
               if k not in avoid}
    return _sort_reds(_weighted_sample(weights, 6, rng))


def _pick_blue_random(score, rng, avoid=""):
    """评分加权随机抽 1 个蓝球；rng 为 None 时退化为原确定性首选。"""
    if rng is None:
        return _pick_blue(score, avoid)
    weights = {k: v for k, v in _random_weights(score, BLUE_SAMPLE_FLOOR).items()
               if k != avoid}
    picked = _weighted_sample(weights, 1, rng)
    return picked[0] if picked else _pick_blue(score, avoid)


def _zone_balanced_reds_random(score, rng):
    """每区间按评分加权随机取 2 个红球，共 6 个。"""
    if rng is None:
        return _zone_balanced_reds(score)
    picked = []
    for zone in (0, 1, 2):
        cand = [r for r in RED_POOL if _zones(int(r)) == zone]
        weights = _random_weights({r: score.get(r, 0) for r in cand}, RED_SAMPLE_FLOOR)
        picked.extend(_weighted_sample(weights, 2, rng))
    return _sort_reds(picked)


def _top_score_subset_random(score, rng, pool_size=12, pick=6, lo=95, hi=115):
    """Top 候选内枚举满足和值约束的组合，按组合总分加权随机抽取一组。"""
    if rng is None:
        return _top_score_subset(score, pool_size=pool_size, pick=pick, lo=lo, hi=hi)
    tops = sorted(score, key=lambda n: score[n], reverse=True)[:pool_size]
    combos, vals = [], []
    for comb in itertools.combinations(tops, pick):
        s = sum(int(n) for n in comb)
        if lo <= s <= hi:
            combos.append(comb)
            vals.append(sum(score[n] for n in comb))
    if not combos:
        return _pick_reds_random(score, rng)
    mn, mx = min(vals), max(vals)
    if mx - mn < 1e-12:
        weights = [1.0] * len(combos)
    else:
        weights = [RED_SAMPLE_FLOOR + (1.0 - RED_SAMPLE_FLOOR) * (v - mn) / (mx - mn)
                   for v in vals]
    r = rng.random() * sum(weights)
    acc = 0.0
    for comb, w in zip(combos, weights):
        acc += w
        if r <= acc:
            return _sort_reds(comb)
    return _sort_reds(combos[-1])


# ==================== 蓝球预测策略（重构，关联规则除外） ====================

BLUE_COOC_WINDOW = 50      # 红球共现观察窗口


def _blue_rebound_score(chrono, window=30):
    """蓝球冷号回补评分：近 window 期出现次数越少得分越高。"""
    draws = _recent(chrono, min(window, len(chrono)))
    counts = _blue_counts(draws)
    n = len(draws)
    return {b: n / len(BLUE_POOL) - counts[b] for b in BLUE_POOL}


def _blue_primary_score(chrono, variant=1):
    """蓝球主策略评分（按策略组号 1-4 切换，均为蓝球专项统计信号）：
    1 = 冷号回补 30 期（近 30 期出现越少越高）
    2 = 冷号回补 20 期
    3 = 遗漏差值回补（当前遗漏 − 平均遗漏）
    4 = EWMA 平滑热号（α=0.2）
    """
    if variant == 1:
        return _blue_rebound_score(chrono, 30)
    if variant == 2:
        return _blue_rebound_score(chrono, 20)
    if variant == 3:
        bg, bm = _gap_stats(chrono, lambda d: [d.get("blue_ball")] if d.get("blue_ball") else [])
        return {b: bg.get(b, 0) - bm.get(b, 16) for b in BLUE_POOL}
    return _ewma(chrono, 0.2, BLUE_POOL)


def _blue_cooc_score(chrono, reds_chosen, window=BLUE_COOC_WINDOW):
    """与所选红球共现（历史期次中至少同现 1 个红球）的蓝球频次。"""
    chosen = set(reds_chosen)
    draws = _recent(chrono, min(window, len(chrono)))
    score = {b: 0.0 for b in BLUE_POOL}
    for d in draws:
        if chosen & set(d.get("red_balls", [])):
            b = d.get("blue_ball")
            if b in score:
                score[b] += 1.0
    return score


# 各策略组的主策略权重（其余权重给红球共现分）
_BLUE_PRIMARY_WEIGHT = {1: 0.75, 2: 0.6, 3: 0.6, 4: 0.6}


def _blue_score(chrono, reds_chosen, variant=1):
    """重构后的蓝球综合评分 = 主策略分 × 权重 + 与所选红球共现分 × 权重。

    主策略按组号取 4 种蓝球专项信号之一；红球共现分使不同模型/策略的
    蓝球与其自身预测红球保持关联。关联规则（apriori）沿用自身蓝球策略。
    """
    wp = _BLUE_PRIMARY_WEIGHT.get(variant, 0.6)
    primary = _normalize(_blue_primary_score(chrono, variant))
    cooc = _normalize(_blue_cooc_score(chrono, reds_chosen))
    return {b: wp * primary[b] + (1.0 - wp) * cooc[b] for b in BLUE_POOL}


def _pick_blue_for_reds(chrono, reds_chosen, variant=1, rng=None):
    """按重构后的蓝球综合评分为所选红球取蓝球（rng 提供时按评分加权随机抽取）。"""
    return _pick_blue_random(_blue_score(chrono, reds_chosen, variant), rng)


def _zone_balanced_reds(score):
    """每个区间取分数最高前 2，共 6 个"""
    picked = []
    for zone in (0, 1, 2):
        cand = [r for r in RED_POOL if _zones(int(r)) == zone]
        top = sorted(cand, key=lambda n: score.get(n, 0), reverse=True)[:2]
        picked.extend(top)
    return _sort_reds(picked)


def _top_score_subset(score, pool_size=12, pick=6, lo=95, hi=115):
    """Top-pool_size 中枚举 C(pool,6) 组合，选和值在 [lo,hi] 且总分数最高者"""
    tops = sorted(score, key=lambda n: score[n], reverse=True)[:pool_size]
    best, best_v = [], -1.0
    for comb in itertools.combinations(tops, pick):
        s = sum(int(n) for n in comb)
        if lo <= s <= hi:
            v = sum(score[n] for n in comb)
            if v > best_v:
                best_v, best = v, comb
    return _sort_reds(best) if best else _sort_reds(tops[:pick])


def _make_group(gid, strategy, reds, blue, extra):
    """构建单组预测 dict，自动生成描述（总和/奇偶/蓝球）"""
    reds = _sort_reds(reds)
    total = sum(int(r) for r in reds) if reds else 0
    odd = sum(1 for r in reds if int(r) % 2 == 1)
    return {
        "group_id": gid,
        "strategy": strategy,
        "red_balls": reds,
        "blue_ball": blue,
        "description": f"总和{total}；奇偶{odd}:{6 - odd}；蓝{blue}；{extra}",
    }


def _describe(reds, blue, extra):
    reds = _sort_reds(reds)
    total = sum(int(r) for r in reds) if reds else 0
    odd = sum(1 for r in reds if int(r) % 2 == 1)
    return f"总和{total}；奇偶{odd}:{6 - odd}；蓝{blue}；{extra}"


def _regroup(group, reds, blue):
    """在保持策略与算法文案不变的前提下，按新号码重建该组（重算总和/奇偶）"""
    desc = group.get("description", "")
    extra = desc.split("；", 3)[-1] if desc.count("；") >= 3 else ""
    return {
        "group_id": group.get("group_id"),
        "strategy": group.get("strategy"),
        "red_balls": _sort_reds(reds),
        "blue_ball": blue,
        "description": _describe(reds, blue, extra),
    }


def _diversify_groups(groups, red_score, blue_score, rng):
    """互补分组：同一模型内 4 组尽量不重复号码。

    后一组与前一组重叠的红球，替换为未使用号码中按模型评分加权随机选出的
    同区间号码（同区间无候选时退化为全池）；蓝球重复时替换为未使用的加权随机蓝球。
    使 4 组红球尽量覆盖 24 个不同号码、蓝球互不相同，提高「至少一组命中 5 球以上」概率。
    """
    red_w = (_random_weights(red_score, RED_SAMPLE_FLOOR) if red_score
             else {r: 1.0 for r in RED_POOL})
    blue_w = (_random_weights(blue_score, BLUE_SAMPLE_FLOOR) if blue_score
              else {b: 1.0 for b in BLUE_POOL})
    used_reds, used_blues = set(), set()
    out = []
    for g in groups:
        reds = list(g.get("red_balls", []))
        blue = g.get("blue_ball", "")
        orig_sum = sum(int(r) for r in reds)
        kept = [r for r in reds if r not in used_reds]
        overlaps = [r for r in reds if r in used_reds]
        for old in overlaps:
            current = set(kept)
            pool = [r for r in RED_POOL if r not in used_reds and r not in current]
            if not pool:
                break
            same_zone = [r for r in pool if _zones(int(r)) == _zones(int(old))]
            if same_zone:
                near = [r for r in same_zone if abs(int(r) - int(old)) <= 4]
                cand = near or same_zone
            else:
                cand = pool
            # 优先保持原组合和值稳定（兼顾和值约束策略）
            cur_sum = sum(int(x) for x in kept)
            min_drift = min(abs(cur_sum + int(r) - orig_sum) for r in cand)
            cand = [r for r in cand
                    if abs(cur_sum + int(r) - orig_sum) <= min_drift + 2]
            weights = {r: red_w.get(r, 0.0) + 1e-6 for r in cand}
            pick = _weighted_sample(weights, 1, rng)
            if pick:
                kept.append(pick[0])
        reds = _sort_reds(kept)
        # 若策略描述带和值约束，替换后仍保证和值落在区间内
        m_range = re.search(r"和值\[(\d+),(\d+)\]", g.get("description", ""))
        if m_range:
            lo, hi = int(m_range.group(1)), int(m_range.group(2))
            if not (lo <= sum(int(x) for x in reds) <= hi):
                for idx in range(len(reds)):
                    others = [x for j, x in enumerate(reds) if j != idx]
                    taken = set(others) | used_reds
                    base_sum = sum(int(x) for x in others)
                    valid = [r for r in RED_POOL
                             if r not in taken and lo <= base_sum + int(r) <= hi]
                    if valid:
                        weights = {r: red_w.get(r, 0.0) + 1e-6 for r in valid}
                        pick = _weighted_sample(weights, 1, rng)
                        if pick:
                            reds = _sort_reds(others + pick)
                            break
        if not blue or blue in used_blues:
            pool = [b for b in BLUE_POOL if b not in used_blues]
            if pool:
                weights = {b: blue_w.get(b, 0.0) + 1e-6 for b in pool}
                pick = _weighted_sample(weights, 1, rng)
                if pick:
                    blue = pick[0]
        used_reds.update(reds)
        if blue:
            used_blues.add(blue)
        out.append(_regroup(g, reds, blue))
    return out


def _dedup_groups(groups, red_score, blue_score):
    """保证一个模型内 4 组 (红球,蓝球) 组合互不相同。
    某变体与既有组相同时，用评分表替换组内最低分号码 / 换蓝球，重建该组。"""
    seen = set()
    out = []
    for g in groups:
        key = (tuple(g["red_balls"]), g["blue_ball"])
        reds, blue = list(g["red_balls"]), g["blue_ball"]
        guard = 0
        while key in seen and guard < 64:
            guard += 1
            used = set(reds)
            ranked_pool = sorted(RED_POOL, key=lambda r: red_score.get(r, 0), reverse=True)
            repl = next((r for r in ranked_pool if r not in used), None)
            if repl is not None:
                low = min(reds, key=lambda r: red_score.get(r, 0))
                reds = [repl if r == low else r for r in reds]
                reds = _sort_reds(reds)
            key = (tuple(reds), blue)
            if key in seen:
                ranked_blue = sorted(BLUE_POOL, key=lambda b: blue_score.get(b, 0), reverse=True)
                nxt = next((b for b in ranked_blue if b != blue), None)
                if nxt is not None:
                    blue = nxt
                key = (tuple(reds), blue)
        if key not in seen:
            out.append(_regroup(g, reds, blue))
            seen.add(key)

    # 极端情况下补足到 4 组（上一个 template 变体）
    while len(out) < 4 and len(out) > 0:
        tpl = out[-1]
        reds = list(tpl["red_balls"])
        used = set(reds)
        ranked_pool = sorted(RED_POOL, key=lambda r: red_score.get(r, 0), reverse=True)
        repl = next((r for r in ranked_pool if r not in used), None)
        if repl is not None:
            low = min(reds, key=lambda r: red_score.get(r, 0))
            reds = [repl if r == low else r for r in reds]
            reds = _sort_reds(reds)
        blue = tpl["blue_ball"]
        key = (tuple(reds), blue)
        if key in seen:
            ranked_blue = sorted(BLUE_POOL, key=lambda b: blue_score.get(b, 0), reverse=True)
            blue = next((b for b in ranked_blue if b != blue), "01")
            key = (tuple(reds), blue)
        if key not in seen:
            widened = {"group_id": len(out) + 1, "strategy": tpl["strategy"], "red_balls": reds,
                       "blue_ball": blue, "description": _describe(reds, blue, "自动补足变体")}
            out.append(widened)
            seen.add(key)
        else:
            break

    # 重新编号 1..4
    for i, g in enumerate(out, start=1):
        g["group_id"] = i
    return out


# ==================== 模型 1: 马尔可夫链 ====================

def _model_markov(chrono, history, rngs=None):
    n = len(chrono)
    trans = {x: {y: 0.0 for y in RED_POOL} for x in RED_POOL}
    appear = {x: 0.0 for x in RED_POOL}
    for i in range(n - 1):
        cur, nxt = chrono[i], chrono[i + 1]
        for x in cur.get("red_balls", []):
            if x not in RED_POOL:
                continue
            appear[x] += 1.0
            for y in nxt.get("red_balls", []):
                if y in RED_POOL:
                    trans[x][y] += 1.0

    def prob_rows():
        rows = {}
        for x in RED_POOL:
            if appear[x] > 0:
                rows[x] = {y: trans[x][y] / appear[x] for y in RED_POOL}
            else:
                rows[x] = {y: 1.0 / len(RED_POOL) for y in RED_POOL}
        return rows

    def stationary():
        rows = prob_rows()
        pi = {s: 1.0 / len(RED_POOL) for s in RED_POOL}
        for _ in range(100):
            nxt = {s: 0.0 for s in RED_POOL}
            for x in RED_POOL:
                for y in RED_POOL:
                    nxt[y] += pi[x] * rows[x][y]
            pi = nxt
        return pi

    def trans_from_seeds(seeds, weights):
        score = {y: 0.0 for y in RED_POOL}
        for x, w in zip(seeds, weights):
            if x not in RED_POOL or appear[x] <= 0:
                continue
            for y in RED_POOL:
                score[y] += w * trans[x][y] / appear[x]
        return score

    last = chrono[-1]
    lr = last.get("red_balls", [])
    prev = chrono[-2] if n >= 2 else None

    # G1 一阶
    g1r = trans_from_seeds(lr, [1.0] * len(lr))
    g1_reds = _pick_reds_random(g1r, _rng_at(rngs, 0))
    g1b = _blue_score(chrono, g1_reds, 1)
    g1 = _make_group(1, "一阶马尔可夫", g1_reds, _pick_blue_random(g1b, _rng_at(rngs, 0)),
                     "相邻期红→红转移矩阵；从上期6红出发转移概率加和取Top6")

    # G2 二阶
    seeds2, w2 = [], []
    if prev:
        seeds2 += prev.get("red_balls", [])
        w2 += [0.6] * len(prev.get("red_balls", []))
    seeds2 += lr
    w2 += [1.0] * len(lr)
    g2r = trans_from_seeds(seeds2, w2)
    g2_reds = _pick_reds_random(g2r, _rng_at(rngs, 1))
    g2 = _make_group(2, "二阶马尔可夫", g2_reds,
                     _pick_blue_for_reds(chrono, g2_reds, 2, rng=_rng_at(rngs, 1)),
                     "上两期种子按权重0.6:1.0的转移")

    # G3 平稳分布 × 一阶
    st = stationary()
    g3r = {y: 0.5 * _normalize(st)[y] + 0.5 * _normalize(g1r)[y] for y in RED_POOL}
    g3_reds = _pick_reds_random(g3r, _rng_at(rngs, 2))
    g3 = _make_group(3, "平稳分布融合", g3_reds,
                     _pick_blue_for_reds(chrono, g3_reds, 3, rng=_rng_at(rngs, 2)),
                     "马尔可夫平稳分布与一阶转移各50%融合")

    # G4 最近 7 期滑动（5→7：回测整体命中略升）
    start = max(0, n - 7)
    seeds4, w4 = [], []
    for k, d in enumerate(chrono[start:n]):
        wt = 0.2 + 0.8 * k / max(1, len(chrono[start:n]) - 1)
        for x in d.get("red_balls", []):
            if x in RED_POOL:
                seeds4.append(x)
                w4.append(wt)
    g4r = trans_from_seeds(seeds4, w4)
    g4_reds = _pick_reds_random(g4r, _rng_at(rngs, 3))
    g4 = _make_group(4, "滑动多期马尔可夫", g4_reds,
                     _pick_blue_for_reds(chrono, g4_reds, 4, rng=_rng_at(rngs, 3)),
                     "最近7期种子衰减加权(0.2→1.0)的转移概率")

    return [g1, g2, g3, g4], g1r, g1b


# ==================== 模型 2: 贝叶斯推断 ====================

def _shrink(chrono, window, w, pool):
    """收缩估计: score = (w*先验 + n*似然) / (w + n)，先验=全史频率"""
    slots = 6 if len(pool) == 33 else 1  # 红球每期6槽，蓝球每期1槽
    full = _red_counts(chrono) if len(pool) == 33 else _blue_counts(chrono)
    rec = _red_counts(_recent(chrono, window)) if len(pool) == 33 else _blue_counts(_recent(chrono, window))
    ntotal = len(chrono) * slots
    rec_draws = len(_recent(chrono, window))
    nrec = rec_draws * slots
    prior = {x: full[x] / max(1, ntotal) for x in pool}
    recp = {x: rec[x] / max(1, nrec) for x in pool}
    return {x: (w * prior[x] + nrec * recp[x]) / (w + nrec) for x in pool}


def _model_bayes(chrono, history, rngs=None):
    # G1 强先验
    r1 = _shrink(chrono, 30, 12, RED_POOL)
    g1_reds = _pick_reds_random(r1, _rng_at(rngs, 0))
    g1 = _make_group(1, "贝叶斯·强先验", g1_reds,
                     _pick_blue_for_reds(chrono, g1_reds, 1, rng=_rng_at(rngs, 0)),
                     "Beta收缩，先验强度w=12（保守，向全史频率回归）")
    # G2 弱先验
    r2 = _shrink(chrono, 30, 2, RED_POOL)
    g2_reds = _pick_reds_random(r2, _rng_at(rngs, 1))
    g2 = _make_group(2, "贝叶斯·弱先验", g2_reds,
                     _pick_blue_for_reds(chrono, g2_reds, 2, rng=_rng_at(rngs, 1)),
                     "Beta收缩，先验强度w=2（跟随近期）")
    # G3 三窗加权似然（5:3:2→4:3:3：提升30期占比，回测全sw稳定改善 total/all）
    p5 = _normalize(_shrink(chrono, 5, 4, RED_POOL))
    p10 = _normalize(_shrink(chrono, 10, 4, RED_POOL))
    p30 = _normalize(_shrink(chrono, 30, 4, RED_POOL))
    r3 = {x: 0.4 * p5[x] + 0.3 * p10[x] + 0.3 * p30[x] for x in RED_POOL}
    g3_reds = _pick_reds_random(r3, _rng_at(rngs, 2))
    g3 = _make_group(3, "贝叶斯·三窗后验", g3_reds,
                     _pick_blue_for_reds(chrono, g3_reds, 3, rng=_rng_at(rngs, 2)),
                     "5/10/30期似然加权(4:3:3)，先验强度w=4")
    # G4 全历史后验
    r4 = _shrink(chrono, len(chrono), 6, RED_POOL)
    g4_reds = _pick_reds_random(r4, _rng_at(rngs, 3))
    g4 = _make_group(4, "贝叶斯·全史后验", g4_reds,
                     _pick_blue_for_reds(chrono, g4_reds, 4, rng=_rng_at(rngs, 3)),
                     "以全部历史频率为似然的后验估计")

    return [g1, g2, g3, g4], r1, _blue_score(chrono, g1_reds, 1)


# ==================== 模型 3: 正态分布 Z-score ====================

def _zscore(chrono, window, pool):
    """近期出现率 vs 全史出现率的标准化 z-score"""
    N = len(chrono)
    rec_draws = len(_recent(chrono, window))
    full = _red_counts(chrono) if len(pool) == 33 else _blue_counts(chrono)
    rec = _red_counts(_recent(chrono, window)) if len(pool) == 33 else _blue_counts(_recent(chrono, window))
    # 红球每期 6 个槽位，蓝球每期 1 个槽位
    nfull = N * (6 if len(pool) == 33 else 1)
    nrec = rec_draws * (6 if len(pool) == 33 else 1)
    z = {}
    for x in pool:
        p = full[x] / max(1, nfull)
        pr = rec[x] / max(1, nrec)
        sd = math.sqrt(p * (1 - p) / max(1, nrec)) if 0 < p < 1 else 0.5 / max(1, nrec)
        z[x] = (pr - p) / sd if sd > 0 else 0.0
    return z


def _model_normal(chrono, history, rngs=None):
    zr = _zscore(chrono, 30, RED_POOL)

    g1_reds = _pick_reds_random(zr, _rng_at(rngs, 0))
    g1 = _make_group(1, "Z高分热选", g1_reds,
                     _pick_blue_for_reds(chrono, g1_reds, 1, rng=_rng_at(rngs, 0)),
                     "近30期出现率相对全史的标准化偏离最大Top6（统计显著的热号）")
    zlo = {r: -zr[r] for r in RED_POOL}
    g2_reds = _pick_reds_random(zlo, _rng_at(rngs, 1))
    g2 = _make_group(2, "Z低分回补", g2_reds,
                     _pick_blue_for_reds(chrono, g2_reds, 2, rng=_rng_at(rngs, 1)),
                     "均值回归：偏离期望出现率最负的6个号")
    g3_reds = _top_score_subset_random(zr, _rng_at(rngs, 2), pool_size=12, lo=95, hi=115)
    g3 = _make_group(3, "和值约束Z选", g3_reds,
                     _pick_blue_for_reds(chrono, g3_reds, 3, rng=_rng_at(rngs, 2)),
                     "Top12候选内枚举组合，满足和值[95,115]且总z最大（正态和值约束）")
    g4_reds = _zone_balanced_reds_random(zr, _rng_at(rngs, 3))
    g4 = _make_group(4, "三区间Z平衡", g4_reds,
                     _pick_blue_for_reds(chrono, g4_reds, 4, rng=_rng_at(rngs, 3)),
                     "每个区间(1-11/12-22/23-33)取z前2，均衡覆盖")

    return [g1, g2, g3, g4], zr, _blue_score(chrono, g1_reds, 1)


# ==================== 模型 4: 泊松分布 ====================

def _poisson_score(chrono, window):
    draws = _recent(chrono, min(window, len(chrono)))
    lam = _red_counts(draws)
    return {r: 1 - math.exp(-lam[r]) for r in RED_POOL}  # P(至少出现1次) ≈ 1 - e^{-λ}


def _model_poisson(chrono, history, rngs=None):
    wins = [10, 20, 30, 50]
    labels = ["10期", "20期", "30期", "50期"]
    groups = []
    for i, (w, lab) in enumerate(zip(wins, labels), start=1):
        r = _poisson_score(chrono, w)
        reds = _pick_reds(r)
        groups.append(_make_group(i, f"泊松·{lab}", reds, _pick_blue_for_reds(chrono, reds, i),
                                  f"窗口{w}期计数 ~ Poisson(λ)，P(出现)≈1−e^{{−λ}} 取Top6"))
    r30 = _poisson_score(chrono, 30)
    return groups, r30, _blue_score(chrono, _pick_reds(r30), 3)


# ==================== 模型 5: 蒙特卡洛模拟 ====================

def _montecarlo_model(chrono, history, rngs=None):
    full = _red_counts(chrono)
    red_w = [full[r] + 0.5 for r in RED_POOL]
    params = [
        (20260813, (80, 130), (2, 4), True,  "标准约束"),
        (42,       (70, 140), (1, 5), False, "宽松约束"),
        (777,      (80, 130), (2, 4), True,  "热号加强"),
        (1024,     (60, 150), (0, 6), False, "无约束"),
    ]
    groups = []
    canonical = None
    for i, (seed, (lo, hi), (olo, ohi), zone_req, tag) in enumerate(params, start=1):
        rng = random.Random(seed)
        red_count = {r: 0 for r in RED_POOL}
        done, attempts = 0, 0
        while done < 10000 and attempts < 300000:
            attempts += 1
            reds = set()
            guard = 0
            while len(reds) < 6 and guard < 60:
                guard += 1
                reds = set(rng.choices(RED_POOL, weights=red_w, k=6))
            if len(reds) < 6:
                continue
            s = sum(int(r) for r in reds)
            if not (lo <= s <= hi):
                continue
            odds = sum(1 for r in reds if int(r) % 2 == 1)
            if not (olo <= odds <= ohi):
                continue
            if zone_req:
                zc = [0, 0, 0]
                for r in reds:
                    zc[_zones(int(r))] += 1
                if any(c == 0 for c in zc):
                    continue
            for r in reds:
                red_count[r] += 1
            done += 1

        rng = _rng_at(rngs, i - 1)
        reds = _pick_reds_random(red_count, rng)
        b = _blue_score(chrono, reds, i)
        if i == 1:
            canonical = (red_count, b)
        groups.append(_make_group(i, f"蒙特卡洛·{tag}", reds, _pick_blue_random(b, rng),
                                  f"种子{seed}；10,000次加权抽样，和值[{lo},{hi}]、奇偶[{olo},{ohi}]、" +
                                  ("三区间全覆盖" if zone_req else "无区间约束") + "；按选中率取Top6"))

    g1r = {}
    g1b = {}
    if canonical:
        g1r, g1b = canonical
    return groups, g1r, g1b


# ==================== 模型 6: 频率热号 ====================

def _hot_score(chrono, wa, wb, wc, pool):
    n5 = min(5, len(chrono))
    n10 = min(10, len(chrono))
    n30 = min(30, len(chrono))
    if len(pool) == 33:
        f5 = _red_counts(_recent(chrono, 5))
        f10 = _red_counts(_recent(chrono, 10))
        f30 = _red_counts(_recent(chrono, 30))
    else:
        f5 = _blue_counts(_recent(chrono, 5))
        f10 = _blue_counts(_recent(chrono, 10))
        f30 = _blue_counts(_recent(chrono, 30))
    return {x: wa * f5[x] / n5 + wb * f10[x] / n10 + wc * f30[x] / n30 for x in pool}


def _model_freq(chrono, history, rngs=None):
    schemes = [
        (5, 3, 2, "5:3:2"), (3, 2, 1, "3:2:1"), (1, 1, 1, "1:1:1"), (2, 1, 0.5, "2:1:0.5"),
    ]
    groups = []
    canonical = None
    for i, (wa, wb, wc, lab) in enumerate(schemes, start=1):
        r = _hot_score(chrono, wa, wb, wc, RED_POOL)
        rng = _rng_at(rngs, i - 1)
        reds = _zone_balanced_reds_random(r, rng) if i <= 2 else _pick_reds_random(r, rng)
        b = _blue_score(chrono, reds, i)
        if i == 1:
            canonical = (r, b)
        groups.append(_make_group(i, f"热号加权·{lab}", reds, _pick_blue_random(b, rng),
                                  f"5期×{wa} + 10期×{wb} + 30期×{wc} 加权频率"))
    g1r, g1b = canonical if canonical else ({}, {})
    return groups, g1r, g1b


# ==================== 模型 7: 遗漏回补 ====================

def _gap_stats(chrono, extract):
    """当前遗漏 & 平均遗漏。extract(draw) -> [numbers]"""
    idx_of = {}
    n = len(chrono)
    for i, d in enumerate(chrono):
        for x in extract(d):
            idx_of[x] = i
    counts = {x: 0 for x in idx_of}
    for d in chrono:
        for x in extract(d):
            if x in counts:
                counts[x] += 1
    gaps, mean = {}, {}
    for x in idx_of:
        mean[x] = (n - 1) / counts[x] if counts[x] > 0 else n
        gaps[x] = (n - 1) - idx_of[x]
    return gaps, mean


def _model_cold(chrono, history, rngs=None):
    rg, rm = _gap_stats(chrono, lambda d: d.get("red_balls", []))
    n = len(chrono)

    # G1 纯遗漏
    r_g1 = {x: rg.get(x, 0) for x in RED_POOL}
    g1_reds = _pick_reds_random(r_g1, _rng_at(rngs, 0))
    g1 = _make_group(1, "强遗漏回补", g1_reds,
                     _pick_blue_for_reds(chrono, g1_reds, 1, rng=_rng_at(rngs, 0)),
                     "当前遗漏最大Top6（冷号极端）")
    # G2 期望回补（遗漏 − 平均遗漏）
    r2 = {x: rg.get(x, 0) - rm.get(x, n) for x in RED_POOL}
    g2_reds = _pick_reds_random(r2, _rng_at(rngs, 1))
    g2 = _make_group(2, "期望回补", g2_reds,
                     _pick_blue_for_reds(chrono, g2_reds, 2, rng=_rng_at(rngs, 1)),
                     "遗漏 − 平均遗漏 差值最大Top6")
    # G3 冷热折中（0.6:0.4→0.5:0.5：回测两时段稳定提升命中）
    hot_r = _hot_score(chrono, 5, 3, 2, RED_POOL)
    r3n = _normalize(r2)
    hot_rn = _normalize(hot_r)
    r3 = {x: 0.5 * r3n[x] + 0.5 * hot_rn[x] for x in RED_POOL}
    g3_reds = _pick_reds_random(r3, _rng_at(rngs, 2))
    g3 = _make_group(3, "冷热折中", g3_reds,
                     _pick_blue_for_reds(chrono, g3_reds, 3, rng=_rng_at(rngs, 2)),
                     "50%期望回补 + 50%频率热号")
    # G4 和值约束（[90,120]→[95,125]：更贴合均值区间）
    g4_reds = _top_score_subset_random(r2, _rng_at(rngs, 3), pool_size=12, lo=95, hi=125)
    g4 = _make_group(4, "遗漏+和值约束", g4_reds,
                     _pick_blue_for_reds(chrono, g4_reds, 4, rng=_rng_at(rngs, 3)),
                     "期望回补Top12内枚举和值[95,125]")

    return [g1, g2, g3, g4], r2, _blue_score(chrono, g2_reds, 2)


# ==================== 模型 8: 指数平滑 EWMA ====================

def _ewma(chrono, alpha, pool):
    v = {x: 0.0 for x in pool}
    for d in chrono:
        present = set(d.get("red_balls", [])) if len(pool) == 33 else {d.get("blue_ball")}
        for x in pool:
            v[x] = v[x] + alpha * ((1.0 if x in present else 0.0) - v[x])
    return v


def _model_ewma(chrono, history, rngs=None):
    alphas = [(0.1, "慢"), (0.3, "中"), (0.5, "较快"), (0.7, "快")]
    groups = []
    canonical = None
    for i, (a, lab) in enumerate(alphas, start=1):
        r = _ewma(chrono, a, RED_POOL)
        rng = _rng_at(rngs, i - 1)
        reds = _pick_reds_random(r, rng)
        b = _blue_score(chrono, reds, i)
        if i == 1:
            canonical = (r, b)
        groups.append(_make_group(i, f"EWMA·α={a}", reds, _pick_blue_random(b, rng),
                                  f"0/1序列指数平滑α={a}（{lab}）"))
    g1r, g1b = canonical if canonical else ({}, {})
    return groups, g1r, g1b


# ==================== 模型 9: 关联规则 ====================

def _apriori_red_score(chrono, seeds, window=None, metric="conf"):
    draws = _recent(chrono, window) if window else chrono
    cnt = {r: 0 for r in RED_POOL}
    co = {x: {y: 0 for y in RED_POOL} for x in RED_POOL}
    for d in draws:
        s = set(d.get("red_balls", []))
        for x in s:
            if x in RED_POOL:
                cnt[x] += 1
        for x in s:
            for y in s:
                if x != y:
                    co[x][y] += 1
    nd = len(draws)

    def conf(x, y):
        return co[x][y] / cnt[x] if cnt[x] else 0.0

    def lift(x, y):
        e = cnt[y] / nd if nd else 0.0
        c = conf(x, y)
        return c / e if e > 0 else c

    score = {y: 0.0 for y in RED_POOL}
    for y in RED_POOL:
        vals = [lift(x, y) if metric == "lift" else conf(x, y) for x in seeds if y != x]
        score[y] = statistics.mean(vals) if vals else 0.0
    return score


def _apriori_blue(chrono, reds_chosen, window=None):
    draws = _recent(chrono, window) if window else chrono
    chosen = set(reds_chosen)
    sc = {b: 0.0 for b in BLUE_POOL}
    for d in draws:
        if len(chosen & set(d.get("red_balls", []))) >= 2:
            b = d.get("blue_ball")
            if b in sc:
                sc[b] += 1
    return sc


def _model_apriori(chrono, history, rngs=None):
    last = chrono[-1]
    lr = last.get("red_balls", [])
    hot6 = _pick_reds(_hot_score(chrono, 5, 3, 2, RED_POOL))
    variants = [
        ("上期红球种子", lr, None, "conf"),
        ("热号种子", hot6, None, "conf"),
        ("热号种子·提升度", hot6, None, "lift"),
        ("近20期上期种子", lr, 20, "conf"),
    ]
    groups = []
    canonical = None
    for i, (lab, seeds, window, metric) in enumerate(variants, start=1):
        r = _apriori_red_score(chrono, seeds, window, metric)
        b = _apriori_blue(chrono, _pick_reds(r), window)
        if i == 1:
            canonical = (r, b)
        groups.append(_make_group(i, f"关联规则·{lab}", _pick_reds(r), _pick_blue(b),
                                  f"与种子号共现的{f'提升度' if metric == 'lift' else '置信度'}平均Top6" +
                                  (f"；近{window}期" if window else "")))
    g1r, g1b = canonical if canonical else ({}, {})
    return groups, g1r, g1b


# ==================== 模型 10: 集成投票 ====================

def _combine(vecs, mode):
    out = {}
    for x in vecs[0].keys():
        vals = [v[x] for v in vecs]
        if mode == "mean":
            out[x] = statistics.mean(vals)
        elif mode == "median":
            out[x] = statistics.median(vals)
        elif mode == "trim":
            out[x] = statistics.mean(sorted(vals)[1:-1]) if len(vals) > 2 else statistics.mean(vals)
        else:  # freq 融合
            out[x] = 0.7 * statistics.mean(vals) + 0.3 * vecs[-1][x]
    return out


def _model_ensemble(chrono, history, canonical, rngs=None):
    red_vecs = [_normalize(v[0]) for v in canonical.values()]
    f30r = _normalize(_red_counts(_recent(chrono, 30)))

    def combine_red(mode):
        return _combine(red_vecs + ([f30r] if mode == "freq" else []), "freq" if mode == "freq" else mode)

    modes = ["mean", "median", "trim", "freq"]
    labels = ["均值投票", "中位数投票", "去极值均值", "集成+频率融合"]
    descs = [
        "9个统计模型归一化评分取均值，Top6",
        "9个统计模型评分取中位数（抗离群稳健）",
        "去最高/最低后取均值（稳健策略）",
        "70%集成均值 + 30%近30期频率",
    ]
    groups = []
    g1r = g1b = None
    for i, (mode, label, desc) in enumerate(zip(modes, labels, descs), start=1):
        r = combine_red(mode)
        reds = _pick_reds(r)
        b = _blue_score(chrono, reds, i)
        if i == 1:
            g1r, g1b = r, b
        groups.append(_make_group(i, label, reds, _pick_blue(b), desc))
    if g1r is None:
        g1r, g1b = {}, {}
    return groups, g1r, g1b


# ==================== 生成入口 ====================

_STATS_MODELS = [
    ({"id": "markov-chain", "name": "马尔可夫链"}, _model_markov),
    ({"id": "bayesian", "name": "贝叶斯推断"}, _model_bayes),
    ({"id": "normal-distribution", "name": "正态分布(Z-score)"}, _model_normal),
    ({"id": "poisson", "name": "泊松分布"}, _model_poisson),
    ({"id": "monte-carlo", "name": "蒙特卡洛模拟"}, _montecarlo_model),
    ({"id": "frequency-hot", "name": "频率热号"}, _model_freq),
    ({"id": "cold-miss", "name": "遗漏回补"}, _model_cold),
    ({"id": "ewma", "name": "指数平滑(EWMA)"}, _model_ewma),
    ({"id": "apriori", "name": "关联规则"}, _model_apriori),
    ({"id": "ensemble", "name": "集成投票"}, _model_ensemble),
]


def generate_stats_predictions(target_period, prediction_date, history_data):
    """生成 10 个统计模型预测，返回与预测模型同结构的 model dict 列表。"""
    history = [d for d in history_data
               if isinstance(d, dict) and d.get("red_balls") and d.get("blue_ball")]
    if len(history) < 10:
        return []
    chrono = _chrono(history)

    models = []
    canonical = {}
    for meta, fn in _STATS_MODELS[:9]:  # 前 9 个模型
        rngs = (_make_rngs(target_period, meta["id"])
                if meta["id"] in RANDOMIZED_MODEL_IDS else None)
        groups, red_score, blue_score = fn(chrono, history, rngs=rngs)
        if rngs is not None:
            div_rng = random.Random(zlib.crc32(
                f"{target_period}|{meta['id']}|diversify".encode("utf-8")))
            groups = _diversify_groups(groups, red_score, blue_score, div_rng)
        groups = _dedup_groups(groups, red_score, blue_score)
        models.append({
            "prediction_date": prediction_date,
            "target_period": target_period,
            "model_type": "stats",
            "model_id": meta["id"],
            "model_name": meta["name"],
            "predictions": groups,
        })
        canonical[meta["id"]] = (red_score, blue_score)

    # 第 10 个: 集成投票（依赖前 9 模型评分）
    groups, red_score, blue_score = _model_ensemble(chrono, history, canonical)
    groups = _dedup_groups(groups, red_score, blue_score)
    models.append({
        "prediction_date": prediction_date,
        "target_period": target_period,
        "model_type": "stats",
        "model_id": "ensemble",
        "model_name": "集成投票",
        "predictions": groups,
    })

    return models


# ==================== CLI ====================

def main():
    import argparse

    ap = argparse.ArgumentParser(description="生成 10 个双色球统计/概率/ML 模型预测（本地、纯标准库）")
    ap.add_argument("--output", default="", help="写入 JSON 文件路径（可选，仅测试用）")
    ap.add_argument("--target-period", default="", help="目标期号（默认取 next_draw）")
    ap.add_argument("--prediction-date", default="", help="预测日期 YYYY-MM-DD（默认取 last_updated）")
    args = ap.parse_args()

    base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(base, "data", "lottery_history.json"), encoding="utf-8") as f:
        lh = json.load(f)
    history = lh.get("data", [])
    nd = lh.get("next_draw", {})
    target = args.target_period or nd.get("next_period", "")
    pdate = args.prediction_date or lh.get("last_updated", "")[:10]

    models = generate_stats_predictions(target, pdate, history)
    print(f"生成 {len(models)} 个统计模型预测 | 目标期 {target} | 预测日 {pdate}")
    ok_all = True
    for m in models:
        gs = m["predictions"]
        ok = (len(gs) == 4 and all(
            len(g["red_balls"]) == 6 and sorted(g["red_balls"]) == g["red_balls"]
            and g["blue_ball"] and 1 <= int(g["blue_ball"]) <= 16 for g in gs))
        ok_all = ok_all and ok
        groups_txt = " / ".join(f"G{g['group_id']} {' '.join(g['red_balls'])}+{g['blue_ball']}" for g in gs)
        print(f"  [{'✓' if ok else '✗'}] {m['model_name']:<16s} {groups_txt}")

    print("\n" + ("✅ 所有统计模型格式正确" if ok_all else "❌ 存在格式问题"))
    if args.output:
        payload = {"prediction_date": pdate, "target_period": target, "models": models}
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"  已写入: {args.output}")


if __name__ == "__main__":
    main()