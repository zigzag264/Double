# -*- coding: utf-8 -*-
"""
邮件内容组装模块 — HTML 统一格式
供 email_daily_digest.py 和 email_push_notify.py 共用。

纯函数，无网络 IO：
  1. load_data()        — 读取 4 个 JSON 数据文件
  2. validate_data()    — 校验数据完整性，返回 (errors, warnings)
  3. build_html_digest() — 渲染 HTML 邮件正文（定时汇总）
"""

import html
import itertools
import os
import json
from datetime import datetime, time as dtime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE     = os.path.join(BASE_DIR, "data", "lottery_history.json")
PREDICTIONS_FILE = os.path.join(BASE_DIR, "data", "ai_predictions.json")
HIT_HISTORY_FILE = os.path.join(BASE_DIR, "data", "predictions_history.json")
DAN_TUO_HISTORY_FILE = os.path.join(BASE_DIR, "data", "dan_tuo_history.json")

# 双色球开奖：每周二/四/日 21:15（北京时间）
BEIJING_TZ = timezone(timedelta(hours=8))
DRAW_TIME = dtime(21, 15)

# 双色球单注中奖规则（红球命中数，蓝球是否命中）→ 单注奖金（元）
# 三~六等奖为固定奖；一/二等奖为浮动奖（历史数据无奖池信息），按上限/常见值估算
PRIZE_RULES = {
    (6, True): 5_000_000,   # 一等奖（浮动，按上限估算）
    (6, False): 100_000,    # 二等奖（浮动，按常见值估算）
    (5, True): 3_000,       # 三等奖
    (5, False): 200,        # 四等奖
    (4, True): 200,         # 四等奖
    (4, False): 10,         # 五等奖
    (3, True): 10,          # 五等奖
    (2, True): 5,           # 六等奖
    (1, True): 5,           # 六等奖
    (0, True): 5,           # 六等奖
}
PRIZE_NOTE = "奖金按双色球规则估算（一/二等奖 500 万/10 万）"


def _prize_for_hit(red_hits, blue_hit):
    """按双色球中奖规则计算单注（一组预测）奖金（元）。"""
    return PRIZE_RULES.get((int(red_hits or 0), bool(blue_hit)), 0)


def _format_prize(amount):
    """累计奖金展示格式，如 ¥1,230。"""
    return f"¥{int(amount):,}"


def _beijing_now():
    return datetime.now(BEIJING_TZ)


def _parse_draw_datetime(date_str):
    """把 'YYYY-MM-DD' 解析为当天 21:15 的北京时间；格式非法返回 None。"""
    try:
        day = datetime.strptime(date_str, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None
    return datetime.combine(day, DRAW_TIME, BEIJING_TZ)


def next_draw_passed(nd, now=None):
    """下期预告的开奖时间已过 → 开奖数据未更新（爬虫滞后）。"""
    draw_dt = _parse_draw_datetime((nd or {}).get("next_date", ""))
    return bool(draw_dt) and (now or _beijing_now()) >= draw_dt


def _load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_data():
    """加载全部 4 个数据源，各自独立异常隔离。"""
    result = {"lottery_history": None, "ai_predictions": None, "hit_history": None,
              "dan_tuo_history": None}
    try:
        result["lottery_history"] = _load(HISTORY_FILE)
        print(f"  ✓ 双色球历史加载成功 ({len(result['lottery_history'].get('data', []))} 期)")
    except Exception as e:
        print(f"  ✗ 双色球历史加载失败: {e}")
    try:
        result["ai_predictions"] = _load(PREDICTIONS_FILE)
        print(f"  ✓ 双色球预测加载成功 ({len(result['ai_predictions'].get('models', []))} 个模型)")
    except Exception as e:
        print(f"  ✗ 双色球预测加载失败: {e}")
    try:
        result["hit_history"] = _load(HIT_HISTORY_FILE)
        recs = result["hit_history"].get("predictions_history", []) if result["hit_history"] else []
        print(f"  ✓ 双色球命中历史加载成功 ({len(recs)} 期记录)")
    except Exception as e:
        print(f"  ✗ 双色球命中历史加载失败: {e}")
    try:
        if os.path.exists(DAN_TUO_HISTORY_FILE):
            result["dan_tuo_history"] = _load(DAN_TUO_HISTORY_FILE)
            recs = result["dan_tuo_history"].get("records", []) if result["dan_tuo_history"] else []
            print(f"  ✓ 双色球胆拖跟踪加载成功 ({len(recs)} 期记录)")
        else:
            print("  ℹ️  暂无胆拖跟踪记录（生成预测后自动创建）")
    except Exception as e:
        print(f"  ✗ 双色球胆拖跟踪加载失败: {e}")
    return result


def validate_data(data):
    """校验数据完整性。返回 (errors, warnings)"""
    errors, warnings = [], []
    lh = data.get("lottery_history")
    if lh is None:
        errors.append("开奖历史文件加载失败")
    elif not lh.get("data"):
        errors.append("开奖历史数据为空")
    pred = data.get("ai_predictions")
    if pred is None:
        warnings.append("预测文件加载失败，预测栏将显示为空")
    elif not pred.get("models"):
        warnings.append("暂无可用预测数据")
    elif len(pred.get("models", [])) < 10:
        # 模型生成异常时可能整条缺失（如 EWMA 曾因重复组被丢弃），显式告警而非静默留空
        names = "、".join(str(m.get("model_name", m.get("model_id", "?"))) for m in pred["models"])
        warnings.append(
            f"预测模型数量不足：仅 {len(pred['models'])} 个（应为 10 个），"
            f"可能有模型生成为空。当前模型：{names}"
        )
    hist = data.get("hit_history")
    if hist is None:
        warnings.append("命中历史文件加载失败，命中栏将显示为空")
    elif not hist.get("predictions_history"):
        warnings.append("暂无命中历史记录")
    return errors, warnings


# ==================== 共用 HTML 构建 ====================

_SECTION = '<h2 style="font-size:16px;color:#1e293b;border-left:4px solid #3b82f6;padding-left:12px;margin:24px 0 12px">{}</h2>'


def _ball(num, color, size=24):
    bg = "#ef4444" if color == "red" else "#3b82f6"
    font = 12 if size >= 24 else 11
    return (
        f'<span style="display:inline-block;width:{size}px;height:{size}px;line-height:{size}px;'
        f'text-align:center;border-radius:50%;background:{bg};color:#fff;font-size:{font}px;'
        f'font-weight:600;margin:0 1px">{num}</span>'
    )


def _build_latest_draw_html(latest, nd, data_stale=False):
    """最新开奖 + 下期预告 HTML"""
    if not latest:
        return '<p style="color:#94a3b8;font-size:13px">(暂无数据)</p>'
    reds = "".join(_ball(b, "red") for b in latest.get("red_balls", []))
    blue = _ball(latest.get("blue_ball", ""), "blue")
    html = f'''
    <table style="width:100%;border-collapse:collapse;background:#f8fafc;border-radius:8px;overflow:hidden">
      <tr><td style="padding:12px 16px">
        <div style="font-size:14px;font-weight:700;color:#1e293b;margin-bottom:8px">
          第{latest.get("period","")}期 · {latest.get("date","")}
        </div>
        <div style="margin-bottom:6px">{reds}</div>
        <div>{blue}</div>
      </td></tr>
    </table>'''
    if nd:
        stale_note = (
            '<div style="font-size:12px;color:#b45309;margin-top:6px">'
            '⚠️ 该开奖时间已过但仍未获取到开奖结果，开奖数据可能尚未更新'
            '</div>'
        ) if data_stale else ""
        html += f'''
    <table style="width:100%;border-collapse:collapse;background:#eff6ff;border-radius:8px;overflow:hidden;margin-top:8px">
      <tr><td style="padding:10px 16px">
        <span style="font-size:13px;color:#64748b">下期预告</span>
        <span style="font-size:15px;font-weight:700;color:#1e293b;margin-left:8px">{nd.get("next_period","")}</span>
        <span style="font-size:13px;color:#475569;margin-left:8px">{nd.get("next_date_display","")} {nd.get("weekday","")} {nd.get("draw_time","21:15")}</span>
        {stale_note}
      </td></tr>
    </table>'''
    return html


# 模型淡彩（与 Web 端一致）：model_id → (背景色, 文字色)。用于邮件内的模型卡片头部。
_TINTS = {
    "markov-chain": ("#eef0ff", "#3730a3"),
    "bayesian": ("#ecfeff", "#155e75"),
    "normal-distribution": ("#eff6ff", "#1e40af"),
    "poisson": ("#f0f9ff", "#0e7490"),
    "monte-carlo": ("#faf5ff", "#6b21a8"),
    "frequency-hot": ("#fff7ed", "#9a3412"),
    "cold-miss": ("#fff1f2", "#9f1239"),
    "ewma": ("#fffbeb", "#92400e"),
    "apriori": ("#f7fee7", "#3f6212"),
    "ensemble": ("#f8fafc", "#334155"),
}


def _tint(model_id):
    return _TINTS.get(model_id, ("#f8fafc", "#334155"))


def _expired_notice_html(target, latest_period, next_period):
    """预测已过期时的提示框（隐藏过期号码，避免重复推送）。"""
    return f'''
        <div style="background:#fef3c7;border:1px solid #fde68a;border-radius:8px;padding:10px 14px;margin-bottom:12px;font-size:13px;color:#92400e">
          ⚠️ 当前预测目标为<b>第{target or "?"}期</b>，该期已开奖或开奖数据尚未更新（最新开奖为第{latest_period}期），预测已过期，过期号码已隐藏。<br>
          下一期未开奖：<b>第{next_period}期</b>，待预测更新后将自动显示。
        </div>'''


def _build_predictions_html(pred, latest_period="", next_period="", top_by_model=None,
                            data_stale=False, hist=None):
    """模型推荐 HTML（含过期检测；每个模型按历史准确率取前 3 种策略，
    模型内策略按历史总中奖金额从高到低排列）。

    整体以单个表格展示全部「模型+策略」预测；模型按其展示策略的总中奖金额
    从高到低排列（并列时看累计红球）。
    """
    if not pred or not pred.get("models"):
        return '<p style="color:#94a3b8;font-size:13px">(暂无预测数据)</p>'

    target = pred.get("target_period", "")
    # 检测预测是否已过期：目标期号 ≤ 最新开奖期号，或下期预告已过开奖时间（数据未更新）
    try:
        target_drawn = bool(target and latest_period) and int(target) <= int(latest_period)
    except (TypeError, ValueError):
        target_drawn = False
    stale = data_stale or target_drawn
    if stale:
        # 过期预测不再展示号码，避免把已开奖期号的推荐再次推送出去
        return _expired_notice_html(target, latest_period, next_period)

    models = pred["models"]
    stats, _ = _collect_strategy_stats(hist, top_by_model)

    # 先按模型聚合展示策略的总中奖金额与累计红球，再按奖金总和降序（并列看累计红球）
    model_rows = []
    for order, m in enumerate(models):
        model_id = m.get("model_id") or m.get("model_name", "")
        predictions = _filter_model_predictions(m, top_by_model, TOP_STRATEGIES_PER_MODEL)
        predictions = _keep_top_red_strategies(predictions, model_id, stats, MODEL_RECOMMEND_PER_MODEL)
        # 模型内策略按历史总中奖金额从高到低排序（并列保持原顺序）
        indexed = list(enumerate(predictions))
        indexed.sort(key=lambda ig: (
            -stats.get(f"{model_id}|{ig[1].get('strategy', '—')}", {}).get("prize", 0),
            ig[0],
        ))
        predictions = [g for _, g in indexed]
        total = 0
        prize_total = 0
        for g in predictions:
            st = stats.get(f"{model_id}|{g.get('strategy', '—')}")
            if st:
                total += st["redTotal"]
                prize_total += st["prize"]
        model_rows.append((prize_total, total, order, m, predictions))
    model_rows.sort(key=lambda x: (-x[0], -x[1], x[2]))

    rows = []
    for _, total, _, m, predictions in model_rows:
        model_id = m.get("model_id") or m.get("model_name", "")
        name = html.escape(str(m.get("model_name", "—")))
        bg, fg = _tint(model_id)
        n = len(predictions)
        total_txt = f'{total}球' if stats else "—"
        for j, g in enumerate(predictions):
            reds = "".join(_ball(b, "red", size=18) for b in g.get("red_balls", []))
            blue = _ball(g.get("blue_ball", ""), "blue", size=18)
            st = stats.get(f"{model_id}|{g.get('strategy', '—')}")
            stat_txt = f'{st["redTotal"]}/{st["blueTotal"]}/{st["best"]}' if st else "—"
            cells = ""
            if j == 0:
                cells += (
                    f'<td rowspan="{n}" style="padding:4px 6px;background:{bg};color:{fg};'
                    f'font-size:11px;font-weight:700;white-space:nowrap;vertical-align:middle">'
                    f'{name} · {total_txt}</td>'
                )
            cells += (
                f'<td style="padding:4px 6px;white-space:nowrap;font-size:11px;color:#475569">'
                f'<span style="font-size:9px;font-weight:700;color:#3b82f6;background:#eff6ff;'
                f'padding:0 4px;border-radius:3px;margin-right:4px">G{j+1}</span>'
                f'{html.escape(str(g.get("strategy", "—")))}</td>'
                f'<td style="padding:4px 6px;white-space:nowrap">{reds}</td>'
                f'<td style="padding:4px 6px;white-space:nowrap">{blue}</td>'
                f'<td style="padding:4px 6px;white-space:nowrap;text-align:center;'
                f'font-size:11px;color:#64748b">{stat_txt}</td>'
                f'<td style="padding:4px 6px;white-space:nowrap;text-align:center;'
                f'font-size:11px;font-weight:600;color:#b45309">{_format_prize(st["prize"]) if st else "—"}</td>'
            )
            rows.append(f'<tr style="background:{bg}">{cells}</tr>')

    table = _render_table(
        ["模型（累计红球）", "策略", "红球预测", "蓝球", "红球/蓝球/最多", "总中奖金额"], rows, first_align="left"
    )
    return f'''
    <div style="font-size:13px;color:#64748b;margin-bottom:12px">
      目标期号: {pred.get("target_period","")} · 预测日期: {pred.get("prediction_date","")} · 模型按奖金总和降序 · 策略按中奖金额降序 · {PRIZE_NOTE}
    </div>
    {table}'''


def _render_table(headers, rows, first_align="center", compact=False):
    """渲染统一风格的邮件数据表格。

    headers: 列标题列表（首个 first_align、其余左对齐）
    rows: 已拼好的 <tr> 字符串列表
    compact: 紧凑模式（更小的表头字号与内边距，用于列较多的表格）
    """
    head_pad = "4px 5px" if compact else "6px 8px"
    head_size = 10 if compact else 11
    head_cells = "".join(
        f'<th style="padding:{head_pad};text-align:{first_align if i == 0 else "left"};'
        f'color:#64748b;font-size:{head_size}px;white-space:nowrap">{h}</th>'
        for i, h in enumerate(headers)
    )
    return f'''
    <table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;font-size:14px">
      <thead><tr style="background:#f1f5f9">{head_cells}</tr></thead>
      <tbody>{"".join(rows)}</tbody>
    </table>'''


def _row(rank, cells):
    """构建单行：0-2 名奖牌 + 交替底色（浅灰/白）"""
    medal = {0: "🥇", 1: "🥈", 2: "🥉"}.get(rank, str(rank + 1))
    bg = "#f8fafc" if rank % 2 == 0 else "#ffffff"
    return (
        f'<tr style="background:{bg}">'
        f'<td style="padding:6px 8px;text-align:center;font-weight:700;font-size:13px">{medal}</td>'
        f'{cells}'
        f'</tr>'
    )


TOP_STRATEGIES_PER_MODEL = 3
# 模型推荐板块每个模型展示前 3 种策略
MODEL_RECOMMEND_PER_MODEL = 3


def _keep_top_red_strategies(predictions, model_id, stats, limit):
    """从候选策略中只保留历史累计红球最多的前 limit 个，保持原有顺序。

    无历史命中数据时各策略累计红球视为 0，按原顺序保留前 limit 个。
    """
    if len(predictions) <= limit:
        return predictions
    ranked = sorted(
        range(len(predictions)),
        key=lambda i: (
            -stats.get(
                f"{model_id}|{predictions[i].get('strategy', '—')}", {}
            ).get("redTotal", 0),
            i,
        ),
    )
    keep = set(ranked[:limit])
    return [g for i, g in enumerate(predictions) if i in keep]


def _top_strategies_by_model(hist, limit=TOP_STRATEGIES_PER_MODEL):
    """每个模型按历史准确率取前 limit 种策略，返回 {model_id: {strategy, ...}}。

    准确率 = 累计命中球数 / (期数 × 7)；并列时依次看累计命中、累计蓝球。
    """
    records = hist.get("predictions_history", []) if hist else []
    agg = {}
    for rec in records:
        period = (rec.get("actual_result") or {}).get("period", "")
        for m in rec.get("models", []):
            model_id = m.get("model_id") or m.get("model_name", "")
            for pred in m.get("predictions", []):
                hr = pred.get("hit_result")
                if not hr:
                    continue
                strategy = pred.get("strategy", "—")
                e = agg.get((model_id, strategy))
                if e is None:
                    e = agg[(model_id, strategy)] = {"total": 0, "blue": 0, "periods": set()}
                e["total"] += hr.get("total_hits", 0)
                e["blue"] += 1 if hr.get("blue_hit") else 0
                if period:
                    e["periods"].add(period)

    grouped = {}
    for (model_id, strategy), e in agg.items():
        games = len(e["periods"]) or 1
        grouped.setdefault(model_id, []).append({
            "strategy": strategy,
            "accuracy": e["total"] / (games * 7),
            "total": e["total"],
            "blue": e["blue"],
        })

    result = {}
    for model_id, items in grouped.items():
        items.sort(key=lambda x: (-x["accuracy"], -x["total"], -x["blue"], x["strategy"]))
        result[model_id] = {x["strategy"] for x in items[:limit]}
    return result


def _filter_model_predictions(model, top_by_model, limit=TOP_STRATEGIES_PER_MODEL):
    """过滤模型当前预测，只保留历史准确率前 limit 的策略。

    若历史可判定策略不足 limit 种，按原有顺序补齐，保证最多展示 limit 组。
    """
    preds = model.get("predictions", [])
    model_id = model.get("model_id") or model.get("model_name", "")
    allowed = (top_by_model or {}).get(model_id)
    if not allowed:
        return preds

    kept = [p for p in preds if p.get("strategy", "—") in allowed]
    if len(kept) < limit:
        seen = {p.get("strategy", "—") for p in kept}
        for p in preds:
            strategy = p.get("strategy", "—")
            if strategy in seen:
                continue
            kept.append(p)
            seen.add(strategy)
            if len(kept) >= limit:
                break

    order = {p.get("strategy", "—"): i for i, p in enumerate(preds)}
    kept.sort(key=lambda p: order.get(p.get("strategy", "—"), len(preds)))
    return kept[:limit]


def _collect_strategy_stats(hist, top_by_model=None):
    """按「模型+策略」聚合全部历史命中。

    返回 (stats_by_key, latest_record)。每个条目的字段：
      model_id / model / strategy / total / redTotal / blueTotal / best /
      current / redHits / blueHit / games / accuracy / prize（累计中奖金额）/
      hit5plus（总命中球数≥5 的期数）/ hit4plus（总命中球数≥4 的期数）
    其中 games 按期号去重，accuracy = 累计命中球数 / (期数 × 7)。
    传入 top_by_model 时只统计各模型历史准确率前 3 的策略。
    """
    records = hist.get("predictions_history", []) if hist else []
    if not records:
        return {}, None

    latest_record = records[0]
    stats = {}
    for rec in records:
        is_latest = rec is latest_record
        period = (rec.get("actual_result") or {}).get("period", "")
        for m in rec.get("models", []):
            model_id = m.get("model_id") or m.get("model_name", "")
            allowed = (top_by_model or {}).get(model_id)
            for pred in m.get("predictions", []):
                hr = pred.get("hit_result")
                if not hr:
                    continue
                strategy = pred.get("strategy", "—")
                if allowed is not None and strategy not in allowed:
                    continue
                key = f"{model_id}|{strategy}"
                e = stats.get(key)
                if e is None:
                    e = stats[key] = {
                        "model_id": model_id,
                        "model": m.get("model_name", "—"),
                        "strategy": strategy,
                        "total": 0, "redTotal": 0, "blueTotal": 0, "best": 0,
                        "current": 0, "redHits": "—", "blueHit": False,
                        "games": 0, "periods": set(), "prize": 0,
                        "hit5plus": 0, "hit4plus": 0,
                    }
                t = hr.get("total_hits", 0)
                e["total"] += t
                e["redTotal"] += hr.get("red_hit_count", 0)
                e["blueTotal"] += 1 if hr.get("blue_hit") else 0
                e["prize"] += _prize_for_hit(
                    hr.get("red_hit_count", 0), hr.get("blue_hit", False)
                )
                if t >= 5:
                    e["hit5plus"] += 1
                if t >= 4:
                    e["hit4plus"] += 1
                if t > e["best"]:
                    e["best"] = t
                if period:
                    e["periods"].add(period)
                if is_latest:
                    e["current"] = t
                    rh = hr.get("red_hits", [])
                    e["redHits"] = " ".join(rh) if rh else "—"
                    e["blueHit"] = bool(hr.get("blue_hit", False))

    for e in stats.values():
        e["games"] = len(e["periods"]) or 1
        e["accuracy"] = e["total"] / (e["games"] * 7) * 100
    return stats, latest_record


def _rank_by_prize(stats, limit):
    """按总中奖金额降序（并列时看累计命中、累计蓝球）。"""
    arr = sorted(
        stats.values(),
        key=lambda x: (-x["prize"], -x["total"], -x["blueTotal"], x["model"], x["strategy"]),
    )
    return arr[:limit]


def _build_ranking_parts(hist, limit=10, top_by_model=None, latest_limit=5):
    """命中排行 HTML — 拆分为 (最新一期表格, 历史累计表格)，便于邮件排序。

    本期命中榜取前 latest_limit 名，历史累计榜取前 limit 名。
    """
    stats, _ = _collect_strategy_stats(hist, top_by_model)
    if not stats:
        return '<p style="color:#94a3b8;font-size:13px;padding:12px">(暂无命中记录)</p>', ''

    # === 最新一期排行：按 蓝球✓ → 本期命中数 排序 ===
    latest_arr = [s for s in stats.values() if s["current"] > 0]
    latest_arr.sort(key=lambda x: (1 if x["blueHit"] else 0, x["current"]), reverse=True)
    latest_top = latest_arr[:latest_limit]

    # === 历史累计排行：按总中奖金额排序 ===
    hist_top = _rank_by_prize(stats, limit)

    # --- 最新一期表格 ---
    rows1 = []
    for i, r in enumerate(latest_top):
        blue_mark = "✓" if r["blueHit"] else "—"
        cells = (
            f'<td style="padding:4px 6px;font-weight:600;color:#1e293b;font-size:12px;white-space:nowrap">{r["model"]}</td>'
            f'<td style="padding:4px 6px;color:#475569;font-size:11px;white-space:nowrap">{r["strategy"]}</td>'
            f'<td style="padding:4px 6px;text-align:center;font-weight:700;color:#ef4444;font-size:13px;white-space:nowrap">{r["current"]}球</td>'
            f'<td style="padding:4px 6px;color:#2563eb;font-size:11px;font-family:monospace;white-space:nowrap">{r["redHits"]}</td>'
            f'<td style="padding:4px 6px;text-align:center;font-weight:700;color:#3b82f6;font-size:13px;white-space:nowrap">{blue_mark}</td>'
        )
        rows1.append(_row(i, cells))
    table1 = _render_table(["#", "模型", "策略", "本期命中", "命中红球", "蓝球"], rows1)

    # --- 历史累计排行表格（按总中奖金额排序，红球/蓝球合并）---
    rows2 = []
    for i, r in enumerate(hist_top):
        cells = (
            f'<td style="padding:4px 6px;font-weight:600;color:#1e293b;font-size:12px;white-space:nowrap">{r["model"]}</td>'
            f'<td style="padding:4px 6px;color:#475569;font-size:11px;white-space:nowrap">{r["strategy"]}</td>'
            f'<td style="padding:4px 6px;text-align:center;color:#475569;font-size:12px;white-space:nowrap">{r["best"]}球</td>'
            f'<td style="padding:4px 6px;text-align:center;font-size:12px;white-space:nowrap"><span style="color:#dc2626;font-weight:600">{r["redTotal"]}</span>/<span style="color:#2563eb;font-weight:600">{r["blueTotal"]}</span></td>'
            f'<td style="padding:4px 6px;text-align:center;color:#475569;font-size:12px;white-space:nowrap">{r["games"]}期</td>'
            f'<td style="padding:4px 6px;text-align:center;color:#b45309;font-weight:600;font-size:12px;white-space:nowrap">{_format_prize(r["prize"])}</td>'
        )
        rows2.append(_row(i, cells))
    table2 = _render_table(
        ["#", "模型", "策略", "历史最多", "红球/蓝球", "期数", "总中奖金额"], rows2
    )
    table2 += f'<div style="font-size:12px;color:#64748b;margin-top:6px">{PRIZE_NOTE}</div>'

    return table1, table2


# 邮件「最佳组合」内的名称精简：模型名 → 短名；策略名 → 去掉模型前缀后的差异部分
_SHORT_MODEL = {
    "马尔可夫链": "马尔可夫",
    "贝叶斯推断": "贝叶斯",
    "正态分布(Z-score)": "正态Z",
    "泊松分布": "泊松",
    "蒙特卡洛模拟": "蒙特卡洛",
    "频率热号": "热号",
    "遗漏回补": "遗漏",
    "指数平滑(EWMA)": "EWMA",
    "关联规则": "关联",
    "集成投票": "集成",
}

_SHORT_STRATEGY = {
    "平稳分布融合": "平稳融合",
    "贝叶斯·三窗后验": "三窗后验",
    "贝叶斯·全史后验": "全史后验",
    "Z高分热选": "高分热选",
    "Z低分回补": "低分回补",
    "和值约束Z选": "和值Z",
    "三区间Z平衡": "区间Z",
    "强遗漏回补": "强回补",
    "期望回补": "期望",
    "集成+频率融合": "频率融合",
    "关联规则·上期红球种子": "上期红球",
    "关联规则·热号种子": "热号种子",
    "关联规则·热号种子·提升度": "热号提升",
    "关联规则·近20期上期种子": "近20上期",
}


def _short_model_name(name):
    name = str(name or "—")
    return _SHORT_MODEL.get(name, name.split("(")[0][:6])


def _short_strategy_name(strategy):
    """策略名精简：优先查表，其次去掉「模型·」前缀与冗余后缀。"""
    strategy = str(strategy or "—")
    if strategy in _SHORT_STRATEGY:
        return _SHORT_STRATEGY[strategy]
    s = strategy.split("·", 1)[1] if "·" in strategy else strategy
    for suffix in ("马尔可夫", "投票", "约束", "回补"):
        if s.endswith(suffix) and len(s) - len(suffix) >= 2:
            return s[: -len(suffix)]
    return s


def _build_best_combinations_html(hist, ai_pred=None, latest_period="", top_by_model=None,
                                  limit=10, min_red_hits=4, data_stale=False):
    """最佳组合 — 两两组合不同的「模型+策略」，按每期去重后的「总球数（红球并集 + 蓝球命中）」
    统计 ≥4 球总次数、总球数=6 次数、总球数=5 次数；同时展示该组合对下期未开奖期号的
    预测号码（红球+蓝球），以及每组「模型+策略」历史累计总球数命中/统计期数。
    按总球数=6 次数从高到低排序；榜单内每个「模型+策略」最多出现两次。"""
    records = hist.get("predictions_history", []) if hist else []
    if not records:
        return '<p style="color:#94a3b8;font-size:13px;padding:12px">(暂无命中记录)</p>'

    # 各「模型+策略」历史累计总球数命中 / 统计期数（用于排序与行内展示）
    entry_stats, _ = _collect_strategy_stats(hist, top_by_model)

    pair_stats = {}
    for rec in records:
        entries = []
        seen = set()
        for m in rec.get("models", []):
            model_id = m.get("model_id") or m.get("model_name", "")
            allowed = (top_by_model or {}).get(model_id)
            model_name = m.get("model_name", "—")
            for pred in m.get("predictions", []):
                strategy = pred.get("strategy", "—")
                if allowed is not None and strategy not in allowed:
                    continue
                hr = pred.get("hit_result")
                if not hr:
                    continue
                key = (model_id, strategy)
                if key in seen:
                    continue
                seen.add(key)
                hits = set(hr.get("red_hits", []))
                blue_hit = bool(hr.get("blue_hit"))
                entries.append((
                    key,
                    _short_model_name(model_name),
                    _short_strategy_name(strategy),
                    hits,
                    blue_hit,
                ))

        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                k1, n1, s1, h1, b1 = entries[i]
                k2, n2, s2, h2, b2 = entries[j]
                pair_key = tuple(sorted([k1, k2]))
                e = pair_stats.get(pair_key)
                if e is None:
                    if k1 <= k2:
                        names = (n1, s1, n2, s2)
                        keys = (k1, k2)
                    else:
                        names = (n2, s2, n1, s1)
                        keys = (k2, k1)
                    model_total = 0
                    for k in keys:
                        st = entry_stats.get(f"{k[0]}|{k[1]}")
                        if st:
                            model_total += st["total"]
                    e = pair_stats[pair_key] = {
                        "names": names, "keys": keys, "modelTotal": model_total,
                        "total4": 0, "total5": 0, "total6": 0, "periods": 0, "max": 0,
                    }
                red_total = len(h1 | h2)  # 组合内红球去重
                total_balls = red_total + (1 if (b1 or b2) else 0)  # 去重总球数（含蓝球）
                e["periods"] += 1
                if total_balls > e["max"]:
                    e["max"] = total_balls
                if total_balls >= min_red_hits:
                    e["total4"] += 1
                if total_balls == 6:
                    e["total6"] += 1
                elif total_balls == 5:
                    e["total5"] += 1

    arr = [e for e in pair_stats.values() if e["total4"] > 0]
    if not arr:
        return f'<p style="color:#94a3b8;font-size:13px;padding:12px">(暂无单期去重总球数 ≥{min_red_hits} 的组合)</p>'

    arr.sort(key=lambda x: (-x["total6"], -x["total5"], -x["total4"], -x["max"], -x["modelTotal"], x["names"]))

    # 去重：每个「模型+策略」最多出现两次，按排序贪心选取组合
    selected, used = [], {}
    for e in arr:
        k1, k2 = e["keys"]
        if used.get(k1, 0) >= 2 or used.get(k2, 0) >= 2:
            continue
        selected.append(e)
        used[k1] = used.get(k1, 0) + 1
        used[k2] = used.get(k2, 0) + 1
        if len(selected) >= limit:
            break
    arr = selected
    stat_periods = max(e["periods"] for e in pair_stats.values())

    # 下期未开奖预测索引：{(model_id, strategy): prediction}
    pred_map = {}
    target_period = str(ai_pred.get("target_period", "")) if ai_pred else ""
    pred_valid = False
    try:
        pred_valid = bool(target_period) and int(target_period) > int(latest_period)
    except (TypeError, ValueError):
        pred_valid = bool(target_period) and target_period != latest_period
    if data_stale:
        pred_valid = False
    if pred_valid:
        for model in ai_pred.get("models", []):
            model_id = model.get("model_id") or model.get("model_name", "")
            for p in model.get("predictions", []):
                pred_map[(model_id, p.get("strategy", ""))] = p

    # 预测号码排版：红球（红字） + 蓝球（蓝字）
    def _numbers_html(red_balls, blue_balls):
        reds = " ".join(html.escape(str(x)) for x in red_balls)
        out = (
            f'<span style="font-family:Consolas,Menlo,monospace;color:#dc2626;'
            f'letter-spacing:.2px">{reds}</span>'
        )
        blues = " ".join(html.escape(str(x)) for x in blue_balls)
        if blues:
            out += (
                f'<span style="color:#cbd5e1;margin:0 2px">+</span>'
                f'<span style="font-family:Consolas,Menlo,monospace;color:#2563eb;'
                f'letter-spacing:.2px">{blues}</span>'
            )
        return out

    # A/B 两行用同一嵌套表格 + 固定列宽排版，保证预测号码上下/跨行对齐（字号不变）
    def _combo_row(label, color, name, strategy, key):
        p = pred_map.get(key)
        if p and p.get("red_balls"):
            blue = p.get("blue_ball")
            reds_html = _numbers_html(p["red_balls"], [blue] if blue else [])
        else:
            msg = "下期无预测" if pred_valid else "预测已过期"
            reds_html = f'<span style="font-size:10px;color:#94a3b8">{msg}</span> '
        st = entry_stats.get(f"{key[0]}|{key[1]}")
        stat_html = (
            f'<span style="color:#64748b">总{st["total"]}/{st["games"]}</span>'
            if st else ""
        )
        return (
            f'<tr>'
            f'<td style="width:14px;vertical-align:middle;color:{color};font-weight:700;white-space:nowrap">{label}</td>'
            f'<td style="width:106px;vertical-align:middle;color:#1e293b;white-space:nowrap">{html.escape(str(name))}·{html.escape(str(strategy))}</td>'
            f'<td colspan="2" style="vertical-align:middle;white-space:nowrap">{reds_html}{stat_html}</td>'
            f'</tr>'
        )

    rows = []
    for i, e in enumerate(arr):
        n1, s1, n2, s2 = e["names"]
        k1, k2 = e["keys"]
        combo = (
            '<table style="width:100%;table-layout:fixed;border-collapse:collapse;'
            'font-size:11px;line-height:1.7">'
            + _combo_row("A", "#2563eb", n1, s1, k1)
            + _combo_row("B", "#3b82f6", n2, s2, k2)
            + '</table>'
        )
        cells = (
            f'<td style="padding:6px 8px">{combo}</td>'
            f'<td style="padding:6px 8px;text-align:center;font-weight:700;color:#b45309;font-size:12px;white-space:nowrap">{e["total6"]} 次</td>'
            f'<td style="padding:6px 8px;text-align:center;font-weight:600;color:#0f766e;font-size:12px;white-space:nowrap">{e["total5"]} 次</td>'
            f'<td style="padding:6px 8px;text-align:center;font-weight:700;color:#dc2626;font-size:12px;white-space:nowrap">{e["total4"]} 次</td>'
        )
        rows.append(_row(i, cells))

    pred_note = "" if pred_valid else " · 下期预测已过期"
    note = (
        f'<div style="font-size:12px;color:#64748b;margin-bottom:6px">'
        f'共 {stat_periods} 期 · 展示前 {len(arr)} 名 · 按总球数=6次数降序 · 总X/Y=累计命中/期数{pred_note}</div>'
    )
    return note + _render_table(
        ["#", "组合（模型+策略）", "总球数=6<br>次数", "总球数=5<br>次数", "总球数≥4<br>次数"], rows
    )


def _build_top_prize_combinations_html(hist, ai_pred=None, latest_period="",
                                        top_by_model=None, limit=5, data_stale=False):
    """最奖组合 — 按每个「模型+策略」的历史总中奖金额降序取前 limit 名，
    展示总中奖金额、5/4/max（≥5球期数/≥4球期数/单期最多命中球数）、
    红/蓝/期数（累计红球/蓝球/统计期数），以及该策略对下期未开奖期号的预测号码。"""
    stats, _ = _collect_strategy_stats(hist, top_by_model)
    if not stats:
        return '<p style="color:#94a3b8;font-size:13px;padding:12px">(暂无命中记录)</p>'

    arr = sorted(
        (s for s in stats.values() if s["prize"] > 0),
        key=lambda x: (-x["prize"], -x["hit5plus"], -x["hit4plus"], -x["total"], x["model"], x["strategy"]),
    )[:limit]
    if not arr:
        return '<p style="color:#94a3b8;font-size:13px;padding:12px">(暂无中奖记录)</p>'

    # 下期未开奖预测索引：{(model_id, strategy): prediction}
    pred_map = {}
    target_period = str(ai_pred.get("target_period", "")) if ai_pred else ""
    pred_valid = False
    try:
        pred_valid = bool(target_period) and int(target_period) > int(latest_period)
    except (TypeError, ValueError):
        pred_valid = bool(target_period) and target_period != latest_period
    if data_stale:
        pred_valid = False
    if pred_valid:
        for model in ai_pred.get("models", []):
            model_id = model.get("model_id") or model.get("model_name", "")
            for p in model.get("predictions", []):
                pred_map[(model_id, p.get("strategy", ""))] = p

    rows = []
    for i, r in enumerate(arr):
        p = pred_map.get((r["model_id"], r["strategy"]))
        if p and p.get("red_balls"):
            reds = " ".join(html.escape(str(x)) for x in p["red_balls"])
            numbers_html = (
                f'<span style="font-family:Consolas,Menlo,monospace;color:#dc2626;'
                f'letter-spacing:.2px">{reds}</span>'
            )
            blue = p.get("blue_ball")
            if blue:
                numbers_html += (
                    f'<span style="color:#cbd5e1;margin:0 2px">+</span>'
                    f'<span style="font-family:Consolas,Menlo,monospace;color:#2563eb;'
                    f'letter-spacing:.2px">{html.escape(str(blue))}</span>'
                )
        else:
            msg = "下期无预测" if pred_valid else "预测已过期"
            numbers_html = f'<span style="font-size:10px;color:#94a3b8">{msg}</span>'

        combo = (
            f'{html.escape(str(_short_model_name(r["model"])))}·'
            f'{html.escape(str(_short_strategy_name(r["strategy"])))}'
        )
        stat_style = "padding:6px 8px;text-align:center;font-size:12px;white-space:nowrap;"
        cells = (
            f'<td style="padding:6px 8px;font-size:11px;font-weight:600;color:#1e293b;white-space:nowrap">{combo}</td>'
            f'<td style="{stat_style}font-weight:700;color:#b45309">{_format_prize(r["prize"])}</td>'
            f'<td style="{stat_style}">'
            f'<span style="color:#dc2626;font-weight:600">{r["hit5plus"]}</span>'
            f'<span style="color:#cbd5e1">/</span>'
            f'<span style="color:#0f766e;font-weight:600">{r["hit4plus"]}</span>'
            f'<span style="color:#cbd5e1">/</span>'
            f'<span style="color:#475569;font-weight:600">{r["best"]}</span></td>'
            f'<td style="{stat_style}">'
            f'<span style="color:#dc2626;font-weight:600">{r["redTotal"]}</span>'
            f'<span style="color:#cbd5e1">/</span>'
            f'<span style="color:#2563eb;font-weight:600">{r["blueTotal"]}</span>'
            f'<span style="color:#cbd5e1">/</span>'
            f'<span style="color:#475569;font-weight:600">{r["games"]}</span></td>'
            f'<td style="padding:6px 8px;white-space:nowrap;font-size:11px">{numbers_html}</td>'
        )
        rows.append(_row(i, cells))

    pred_note = "" if pred_valid else " · 下期预测已过期"
    note = (
        f'<div style="font-size:12px;color:#64748b;margin-bottom:6px">'
        f'前 3 策略 · 命中球数=红+蓝 · '
        f'5/4/max=命中≥5球期数/≥4球期数/单期最多命中球数 · '
        f'红/蓝/期数=累计红球/蓝球/统计期数 · {PRIZE_NOTE}{pred_note}</div>'
    )
    return note + _render_table(
        ["#", "模型·策略", "中奖金额", "5/4/max", "红/蓝/期数", "下期预测"],
        rows,
    )


# ==================== 胆拖组合 ====================

DAN_TUO_DAN_COUNT = 5       # 胆码个数
DAN_TUO_TUO_COUNT = 5       # 托码个数
DAN_TUO_POOL_SIZE = 11      # 候选红球池大小（供回测搜索）
DAN_TUO_RECENT_DRAWS = 10   # 近十期窗口
DAN_TUO_FULL_WEIGHT = 7     # 全量数据权重
DAN_TUO_RECENT_WEIGHT = 3   # 近十期数据权重


def _all_red_numbers():
    return [f"{n:02d}" for n in range(1, 34)]


def _model_pred_frequency(hist, model_id, top_by_model=None):
    """统计该模型历史预测中各红球出现次数（只统计前 3 策略，与邮件其他板块一致）。"""
    counts = {}
    allowed = (top_by_model or {}).get(model_id)
    for rec in (hist or {}).get("predictions_history", []):
        for m in rec.get("models", []):
            if (m.get("model_id") or m.get("model_name", "")) != model_id:
                continue
            for p in m.get("predictions", []):
                if allowed is not None and p.get("strategy", "—") not in allowed:
                    continue
                for b in p.get("red_balls", []):
                    counts[b] = counts.get(b, 0) + 1
    return counts


def _draw_masks(lottery_history):
    """开奖历史 → [(红球位图, 蓝球)]，位图 bit(n-1) 表示球号 n。"""
    draws = []
    for d in (lottery_history or {}).get("data", []):
        mask = 0
        for b in d.get("red_balls", []):
            try:
                n = int(b)
            except (TypeError, ValueError):
                continue
            if 1 <= n <= 33:
                mask |= 1 << (n - 1)
        if mask:
            draws.append((mask, d.get("blue_ball", "")))
    return draws


def _bets_hitting(bankers_hit, kickers_hit, need):
    """某一方向的 5 注单式中，命中 ≥need 球的注数。

    bankers_hit: 5 个胆码命中个数；kickers_hit: 5 个托码命中个数。
    每注 = 5 胆 + 1 托：胆码全中即 5 注都中（5 注同 quota），
    差 1 个胆时，只有托码命中的那几注命中。
    """
    if bankers_hit >= need:
        return 5
    if bankers_hit == need - 1:
        return kickers_hit
    return 0


# 查表：蓝球未中/命中时，(5胆命中数, 5托命中数) → 原位 + 互换 共 10 注命中 ≥5 / ≥4 球的注数
_BET_TABLES = {}
for _b in (0, 1):
    _BET_TABLES[_b] = (
        [[_bets_hitting(d, t, 5 - _b) + _bets_hitting(t, d, 5 - _b) for t in range(7)] for d in range(7)],
        [[_bets_hitting(d, t, 4 - _b) + _bets_hitting(t, d, 4 - _b) for t in range(7)] for d in range(7)],
    )


def _search_best_dan_tuo(pool, blue_candidates, draw_masks, red_votes, blue_votes):
    """在候选池内回测搜索 5胆5托+1蓝 及其「胆拖互换」，力争命中 5 球次数最大。

    胆拖 = 5 胆 + 5 托 + 1 蓝（5 注单式）；胆拖互换 = 托码作胆、胆码作托
    （另 5 注，蓝球相同），合计 10 注。逐期统计这 10 注单式的命中球数
    （红球 + 蓝球）。评分按「全量期均命中数 × 7 + 近十期期均命中数 × 3」
    加权（两者按期数归一化，避免窗口期数不同导致权重失衡），以命中≥5球为主
    目标；并列时依次比较加权 ≥4球、胆/托/蓝的当前策略票数，保证结果确定。
    返回 (dan, tuo, blue, hit5, hit4)。
    """
    best = None
    nums = [int(b) for b in pool]
    n_draws = len(draw_masks)
    recent_n = min(DAN_TUO_RECENT_DRAWS, n_draws)
    t5_miss, t4_miss = _BET_TABLES[0]
    t5_hit, t4_hit = _BET_TABLES[1]
    for dan in itertools.combinations(nums, DAN_TUO_DAN_COUNT):
        dan_mask = 0
        dan_votes = 0
        for n in dan:
            dan_mask |= 1 << (n - 1)
            dan_votes += red_votes.get(f"{n:02d}", 0)
        rest = [n for n in nums if n not in dan]
        for tuo in itertools.combinations(rest, DAN_TUO_TUO_COUNT):
            tuo_mask = 0
            tuo_votes = 0
            for n in tuo:
                tuo_mask |= 1 << (n - 1)
                tuo_votes += red_votes.get(f"{n:02d}", 0)
            base5 = base4 = 0
            delta5, delta4 = {}, {}
            recent_base5 = recent_base4 = 0
            recent_delta5, recent_delta4 = {}, {}
            for idx, (draw_mask, draw_blue) in enumerate(draw_masks):
                d = (draw_mask & dan_mask).bit_count()
                t = (draw_mask & tuo_mask).bit_count()
                if d + t == 0:
                    continue
                m5, h5 = t5_miss[d][t], t5_hit[d][t]
                m4, h4 = t4_miss[d][t], t4_hit[d][t]
                base5 += m5
                base4 += m4
                delta5[draw_blue] = delta5.get(draw_blue, 0) + (h5 - m5)
                delta4[draw_blue] = delta4.get(draw_blue, 0) + (h4 - m4)
                if idx < recent_n:
                    recent_base5 += m5
                    recent_base4 += m4
                    recent_delta5[draw_blue] = recent_delta5.get(draw_blue, 0) + (h5 - m5)
                    recent_delta4[draw_blue] = recent_delta4.get(draw_blue, 0) + (h4 - m4)
            for b in blue_candidates:
                hit5 = base5 + delta5.get(b, 0)
                hit4 = base4 + delta4.get(b, 0)
                recent5 = recent_base5 + recent_delta5.get(b, 0)
                recent4 = recent_base4 + recent_delta4.get(b, 0)
                # 加权评分（整数，等价于 7 × 全量期均 + 3 × 近十期期均）
                weighted5 = DAN_TUO_FULL_WEIGHT * hit5 * recent_n + DAN_TUO_RECENT_WEIGHT * recent5 * n_draws
                weighted4 = DAN_TUO_FULL_WEIGHT * hit4 * recent_n + DAN_TUO_RECENT_WEIGHT * recent4 * n_draws
                score = (weighted5, weighted4, dan_votes, tuo_votes, blue_votes.get(b, 0), -int(b))
                if best is None or score > best[0]:
                    best = (score, dan, tuo, b, hit5, hit4)
    if best is None:
        return None
    _, dan, tuo, b, hit5, hit4 = best
    return (
        [f"{n:02d}" for n in sorted(dan)],
        [f"{n:02d}" for n in sorted(tuo)],
        b, hit5, hit4,
    )


def compute_dan_tuo_recommendations(models, hist, lottery_history, top_by_model=None):
    """为给定模型列表逐个计算 5胆5托+1蓝 推荐（回测选 10 注命中≥5球次数最大）。

    候选红球按该模型前 3 策略的当前预测票数排序，不足 11 个时用该模型
    历史预测红球频率补齐；在候选池内回测全部开奖历史，按「全量期均命中
    ≥5球 × 7 + 近十期期均命中≥5球 × 3」加权（全量:近10期 = 7:3），
    选加权值最大的 5胆5托+1蓝。
    返回 [{model_id, model_name, dan, tuo, blue}, ...]；无开奖历史时返回 []。
    """
    draw_masks = _draw_masks(lottery_history)
    if not draw_masks:
        return []
    if top_by_model is None:
        top_by_model = _top_strategies_by_model(hist)
    all_reds = _all_red_numbers()
    entries = []
    for order, m in enumerate(models or []):
        model_id = m.get("model_id") or m.get("model_name", "")
        predictions = _filter_model_predictions(m, top_by_model, TOP_STRATEGIES_PER_MODEL)
        if not predictions:
            continue

        red_votes, blue_votes = {}, {}
        for p in predictions:
            for b in p.get("red_balls", []):
                red_votes[b] = red_votes.get(b, 0) + 1
            b = p.get("blue_ball")
            if b:
                blue_votes[b] = blue_votes.get(b, 0) + 1

        hist_freq = _model_pred_frequency(hist, model_id, top_by_model)
        pool = sorted(
            all_reds,
            key=lambda b: (-red_votes.get(b, 0), -hist_freq.get(b, 0), int(b)),
        )[:DAN_TUO_POOL_SIZE]
        blue_candidates = sorted(blue_votes, key=lambda b: (-blue_votes[b], int(b))) or ["01"]

        found = _search_best_dan_tuo(pool, blue_candidates, draw_masks, red_votes, blue_votes)
        if not found:
            continue
        dan, tuo, blue, _, _ = found
        entries.append({
            "model_id": model_id,
            "model_name": m.get("model_name", "—"),
            "dan": dan,
            "tuo": tuo,
            "blue": blue,
        })
    return entries


def evaluate_dan_tuo_entry(entry, actual_result):
    """按实际开奖统计一组 5胆5托+1蓝（含互换共 10 注单式）的结果。

    每注命中球数 = 红球命中 + 蓝球命中（0/1）。返回：
      hit6  — 10 注中命中 ≥6 球的注数
      hit5  — 10 注中命中 ≥5 球的注数（≥5 含 ≥6）
      prize — 10 注中奖金额合计（按 PRIZE_RULES 估算）
    """
    dan = list(entry.get("dan") or [])
    tuo = list(entry.get("tuo") or [])
    blue = entry.get("blue", "")
    actual = actual_result or {}
    actual_reds = set(actual.get("red_balls", []))
    blue_hit = bool(blue) and blue == actual.get("blue_ball", "")
    bets = [set(dan) | {x} for x in tuo] + [set(tuo) | {x} for x in dan]
    hit6 = hit5 = prize = 0
    for bet in bets:
        red_hits = len(bet & actual_reds)
        total = red_hits + (1 if blue_hit else 0)
        if total >= 6:
            hit6 += 1
        if total >= 5:
            hit5 += 1
        prize += _prize_for_hit(red_hits, blue_hit)
    return {"hit6": hit6, "hit5": hit5, "prize": prize}


def _build_dan_tuo_html(pred, hist, lottery_history, latest_period="", next_period="",
                        top_by_model=None, data_stale=False, ledger=None):
    """胆拖组合 — 每个模型推荐 1 组「5胆 + 5托 + 1蓝」，并给出胆拖互换（共 10 注）。

    推荐来自胆拖跟踪账本（自 26149 期起每期记录一次；账本缺当前期时按当前
    预测现算回退）。统计列为前瞻跟踪结果：自跟踪起已开奖各期，10 注单式
    累计命中 ≥6球 / ≥5球 的注数与中奖金额；尚无已开奖记录时显示 —。
    """
    if not pred or not pred.get("models"):
        return '<p style="color:#94a3b8;font-size:13px">(暂无预测数据)</p>'

    target = pred.get("target_period", "")
    try:
        target_drawn = bool(target and latest_period) and int(target) <= int(latest_period)
    except (TypeError, ValueError):
        target_drawn = False
    if data_stale or target_drawn:
        return _expired_notice_html(target, latest_period, next_period)

    records = (ledger or {}).get("records", []) if isinstance(ledger, dict) else []

    # 前瞻跟踪累计：只统计已开奖并结算（有 result）的记录
    stats = {}
    completed = 0
    for rec in records:
        if not rec.get("actual_result"):
            continue
        completed += 1
        for m in rec.get("models", []):
            r = m.get("result") or {}
            mid = m.get("model_id") or m.get("model_name", "")
            e = stats.setdefault(mid, {"hit6": 0, "hit5": 0, "prize": 0})
            e["hit6"] += r.get("hit6", 0)
            e["hit5"] += r.get("hit5", 0)
            e["prize"] += r.get("prize", 0)

    # 本期推荐：优先取账本记录（已发布的推荐不再变动），否则按当前预测现算
    current = next((r for r in records if r.get("target_period") == target), None)
    if current and current.get("models"):
        recommendations = current["models"]
    else:
        recommendations = compute_dan_tuo_recommendations(
            pred["models"], hist, lottery_history, top_by_model=top_by_model
        )

    entries = []
    for order, m in enumerate(recommendations):
        if _is_excluded_model(m):
            continue
        model_id = m.get("model_id") or m.get("model_name", "")
        st = stats.get(model_id, {"hit6": 0, "hit5": 0, "prize": 0})
        entries.append({
            "order": order, "model_id": model_id,
            "model": m.get("model_name", "—"),
            "dan": m.get("dan", []), "tuo": m.get("tuo", []), "blue": m.get("blue", ""),
            "hit6": st["hit6"], "hit5": st["hit5"], "prize": st["prize"],
        })

    if not entries:
        return '<p style="color:#94a3b8;font-size:13px">(暂无胆拖推荐数据)</p>'

    entries.sort(key=lambda e: (-e["hit5"], -e["hit6"], -e["prize"], e["order"]))

    # 跟踪期序：本期是自跟踪开始以来的第几期
    periods = []
    for r in records:
        p = r.get("target_period", "")
        if p:
            try:
                periods.append((int(p), p))
            except (TypeError, ValueError):
                continue
    periods = [p for _, p in sorted(periods)]
    start_period = periods[0] if periods else target
    cur_index = periods.index(target) + 1 if target in periods else len(periods) + 1

    rows = []
    for i, e in enumerate(entries):
        bg, fg = _tint(e["model_id"])
        medal = {0: "🥇", 1: "🥈", 2: "🥉"}.get(i, str(i + 1))
        row_bg = "#f8fafc" if i % 2 == 0 else "#ffffff"
        span = 'rowspan="2" '
        model_cell = (
            f'<td {span}style="padding:5px 6px;vertical-align:middle;white-space:nowrap">'
            f'<span style="display:inline-block;background:{bg};color:{fg};font-size:11px;'
            f'font-weight:700;padding:1px 6px;border-radius:4px">{html.escape(str(e["model"]))}</span></td>'
        )
        blue_cell = (
            f'<td {span}style="padding:5px 6px;vertical-align:middle;text-align:center;white-space:nowrap">'
            f'<span style="font-family:Consolas,Menlo,monospace;color:#2563eb;font-weight:700;'
            f'font-size:12px">{html.escape(str(e["blue"]))}</span></td>'
        )
        if completed:
            hit6_html = f'<span style="font-weight:700;color:#dc2626">{e["hit6"]} 次</span>'
            hit5_html = f'<span style="font-weight:600;color:#0f766e">{e["hit5"]} 次</span>'
            prize_html = f'<span style="font-weight:700;color:#b45309">{_format_prize(e["prize"])}</span>'
        else:
            empty = '<span style="color:#94a3b8;font-weight:400">—</span>'
            hit6_html = hit5_html = prize_html = empty
        stat_style = (
            f'{span}style="padding:5px 5px;vertical-align:middle;text-align:center;'
            f'font-size:12px;white-space:nowrap"'
        )
        hit6_cell = f'<td {stat_style}>{hit6_html}</td>'
        hit5_cell = f'<td {stat_style}>{hit5_html}</td>'
        prize_cell = f'<td {stat_style}>{prize_html}</td>'
        dan_html = (
            f'<span style="font-family:Consolas,Menlo,monospace;color:#dc2626;font-weight:700;'
            f'font-size:11px;letter-spacing:.2px">{" ".join(e["dan"])}</span>'
        )
        tuo_html = (
            f'<span style="font-family:Consolas,Menlo,monospace;color:#ef4444;'
            f'font-size:11px;letter-spacing:.2px">{" ".join(e["tuo"])}</span>'
        )
        scheme = 'padding:4px 4px;font-size:11px;white-space:nowrap;'
        rows.append(
            f'<tr style="background:{row_bg}">'
            f'<td {span}style="padding:6px 5px;text-align:center;font-weight:700;font-size:13px;vertical-align:middle">{medal}</td>'
            f'{model_cell}'
            f'<td style="{scheme}color:#475569">胆拖</td>'
            f'<td style="padding:4px 4px;white-space:nowrap">{dan_html}</td>'
            f'<td style="padding:4px 4px;white-space:nowrap">{tuo_html}</td>'
            f'{blue_cell}{hit6_cell}{hit5_cell}{prize_cell}'
            f'</tr>'
        )
        rows.append(
            f'<tr style="background:{row_bg}">'
            f'<td style="{scheme}color:#94a3b8">互换</td>'
            f'<td style="padding:4px 4px;white-space:nowrap">{tuo_html}</td>'
            f'<td style="padding:4px 4px;white-space:nowrap">{dan_html}</td>'
            f'</tr>'
        )

    if completed:
        track_txt = f"自 {start_period} 期起跟踪 · 本期为第 {cur_index} 期 · 已开奖 {completed} 期"
    else:
        track_txt = f"自 {start_period} 期起跟踪 · 本期为第 {cur_index} 期 · 尚未开奖，统计为空"
    note = (
        f'<div style="font-size:12px;color:#64748b;margin-bottom:6px">'
        f'目标期号: {target} · 胆拖 = 5胆+5托+1蓝（5注），互换 = 托作胆·胆作托（5注），'
        f'合计 10 注 · 按注累计命中球数=红+蓝（≥5球含≥6球）· {track_txt} · '
        f'选号权重 全量:近10期 = {DAN_TUO_FULL_WEIGHT}:{DAN_TUO_RECENT_WEIGHT} · {PRIZE_NOTE}</div>'
    )
    return note + _render_table(
        ["#", "模型", "方案", "胆码（5）", "托码（5）", "蓝球",
         "命中≥6球<br>次数", "命中≥5球<br>次数", "中奖金额"],
        rows,
    )


# 推送邮件中不展示的模型
EXCLUDED_MODEL_IDS = {"normal-distribution", "markov-chain"}
EXCLUDED_MODEL_NAMES = {"正态分布(Z-score)", "马尔可夫链"}


def _is_excluded_model(model):
    return (
        (model.get("model_id") or "") in EXCLUDED_MODEL_IDS
        or (model.get("model_name") or "") in EXCLUDED_MODEL_NAMES
    )


def _filter_models_for_email(data):
    """返回剔除排除模型后的 (pred, hist)，不修改原始数据。"""
    pred = data.get("ai_predictions") or {}
    hist = data.get("hit_history") or {}
    if pred.get("models"):
        pred = dict(pred)
        pred["models"] = [m for m in pred["models"] if not _is_excluded_model(m)]
    if hist.get("predictions_history"):
        hist = dict(hist)
        hist["predictions_history"] = [
            {**rec, "models": [m for m in rec.get("models", [])
                               if not _is_excluded_model(m)]}
            for rec in hist["predictions_history"]
        ]
    return pred, hist


def build_html_digest(data, warnings, generated_at, commit_info=None):
    """
    构建 HTML 邮件正文。

    参数:
        data: load_data() 返回的 3 个数据源
        warnings: validate_data() 返回的警告列表
        generated_at: 生成时间字符串
        commit_info: 可选，push 通知的提交信息 dict，含 author / message / files / stat
    """
    lh = data.get("lottery_history") or {}
    pred, hist = _filter_models_for_email(data)
    latest = lh.get("data", [{}])[0] if lh.get("data") else {}
    nd = lh.get("next_draw", {})
    latest_period = latest.get("period", "")
    next_period = nd.get("next_period", "")

    # 开奖数据是否已过期：下期预告的开奖时间已过但仍无最新结果
    # （爬虫滞后时，预测仍是上一期的，不能当作“本期预测”推送）
    data_stale = next_draw_passed(nd, _beijing_now())
    warnings = list(warnings)
    if data_stale:
        warnings.append(
            f"开奖数据未更新：下期预告第{next_period}期（{nd.get('next_date', '')}）"
            f"已过开奖时间，请等待下一次数据更新"
        )
    pred_target = pred.get("target_period", "")
    if not data_stale and pred_target and next_period and pred_target != next_period:
        warnings.append(
            f"当前预测目标为第{pred_target}期，与下期预告第{next_period}期不一致"
        )

    # 邮件类型（决定 subtitle 和 footer）
    is_push = commit_info is not None
    subtitle = "项目更新通知" if is_push else "定时汇总"

    # 警告
    warn_html = ""
    if warnings:
        items = "".join(f'<li style="font-size:12px;color:#d97706;padding:2px 0">⚠️ {w}</li>' for w in warnings)
        warn_html = f'<div style="background:#fef3c7;border:1px solid #fde68a;border-radius:8px;padding:12px 16px;margin-bottom:16px"><ul style="margin:0;padding-left:20px">{items}</ul></div>'

    # 提交信息（仅 push 通知）
    commit_html = ""
    if is_push:
        author = commit_info.get("author", "unknown")
        msg = commit_info.get("message", "")
        files = commit_info.get("files", [])
        files_html = ""
        if files:
            items = "".join(f'<li style="font-size:13px;color:#475569;padding:2px 0">{f}</li>' for f in files)
            files_html = f'<ul style="margin:8px 0 0;padding-left:20px">{items}</ul>'
        commit_html = f'''
        {_SECTION.format("📦 提交信息")}
        <table style="width:100%;border-collapse:collapse;background:#f8fafc;border-radius:8px;overflow:hidden">
          <tr><td style="padding:12px 16px">
            <div style="font-size:13px;color:#475569;margin-bottom:4px"><span style="color:#94a3b8">作者</span> {author}</div>
            <div style="font-size:14px;font-weight:600;color:#1e293b">{msg}</div>
            {files_html}
          </td></tr>
        </table>'''

    # 每个模型按历史准确率只保留前 3 种策略（排行、分组统计、推荐均按此过滤）
    top_by_model = _top_strategies_by_model(hist)

    # 本期命中共 5 名（历史排行 Top 10 已并入最奖组合的统计列，不再单独展示）
    latest_rank_html, _ = _build_ranking_parts(
        hist, limit=10, top_by_model=top_by_model
    )

    # 最佳组合（历史两两组合统计 + 下期预测号码）
    best_combo_html = _build_best_combinations_html(
        hist, pred, latest_period, top_by_model=top_by_model, limit=5,
        data_stale=data_stale,
    )

    # 最奖组合（每个模型+策略的总中奖金额、命中5球/4球次数 + 下期预测号码）
    top_prize_html = _build_top_prize_combinations_html(
        hist, pred, latest_period, top_by_model=top_by_model, limit=5,
        data_stale=data_stale,
    )

    # 胆拖组合（每个模型 5胆5托+1蓝 及其互换共 10 注；统计列为自 26149 期起的前瞻跟踪）
    dan_tuo_html = _build_dan_tuo_html(
        pred, hist, lh, latest_period, next_period,
        top_by_model=top_by_model, data_stale=data_stale,
        ledger=data.get("dan_tuo_history"),
    )

    # Footer
    footer_text = (
        '本邮件由 GitHub Actions 自动推送'
        if is_push else
        '本邮件由自动系统生成 · 彩票预测仅供娱乐参考，不构成投资建议'
    )

    # 邮件板块顺序：
    # 最新一期 → 本期命中 Top 5 → 最奖组合 Top 5
    # → 最佳组合 Top 5 → 模型推荐 → 胆拖组合
    html = f'''
    <div style="max-width:600px;margin:0 auto;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;background:#ffffff;padding:0;color:#1e293b">
      <div style="border-top:4px solid #3b82f6;padding:24px;text-align:center">
        <div style="font-size:24px;margin-bottom:4px">🎯</div>
        <h1 style="color:#1e293b;font-size:18px;font-weight:800;margin:0">双色球 模型预测</h1>
        <p style="color:#64748b;font-size:12px;margin:4px 0 0">{subtitle} · {generated_at}</p>
      </div>
      <div style="padding:8px 24px 20px">
        {warn_html}
        {commit_html}
        {_SECTION.format("🏆 最新一期")}
        {_build_latest_draw_html(latest, nd, data_stale=data_stale)}
        {_SECTION.format("🎯 本期命中 Top 5")}
        {latest_rank_html}
        {_SECTION.format("💰 最奖组合 Top 5")}
        {top_prize_html}
        {_SECTION.format("🏅 最佳组合 Top 5")}
        {best_combo_html}
        {_SECTION.format("🔮 模型推荐")}
        {_build_predictions_html(pred, latest_period, next_period, top_by_model=top_by_model, data_stale=data_stale, hist=hist)}
        {_SECTION.format("🎟️ 胆拖组合（5胆5托+1蓝 · 互换共10注）")}
        {dan_tuo_html}
      </div>
      <div style="background:#f8fafc;padding:16px 24px;text-align:center;border-top:1px solid #e2e8f0;border-radius:0 0 12px 12px">
        <p style="font-size:12px;color:#94a3b8;margin:0">
          {footer_text}<br>
          <a href="https://github.com/zhens/double-color-ball" style="color:#3b82f6;text-decoration:none">double-color-ball</a>
        </p>
      </div>
    </div>'''
    return html