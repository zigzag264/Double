# -*- coding: utf-8 -*-
"""
胆拖组合前瞻跟踪 — 记录每期各模型的 5胆3托+5蓝 推荐，开奖后结算

自 26149 期起（统计第 1 期）：
  - 每次生成新预测后，记录当期各模型的 5胆3托+5蓝 推荐
    （每模型 15 注单式 = 3 注红球组合（5 胆 + 1 托）× 5 蓝球）
  - 开奖结果公布后，按开奖号结算每模型 15 注的命中≥5球注数、推荐覆盖开奖球数
    （总命中球数，每球计一次）与中奖金额
  - 已有同期的记录不覆盖，保证已发布的推荐不漂移

数据文件：data/dan_tuo_history.json
由 generate_ai_prediction.py 在生成新预测后调用 update_dan_tuo_ledger()。
"""

import json
import os
from datetime import datetime, timedelta, timezone

from email_content_builder import (
    DAN_TUO_BLUE_COUNT,
    DAN_TUO_HISTORY_FILE,
    DAN_TUO_TUO_COUNT,
    compute_dan_tuo_recommendations,
    evaluate_dan_tuo_entry,
)

BEIJING_TZ = timezone(timedelta(hours=8))


def _now_iso():
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_ledger():
    """读取胆拖跟踪账本；文件不存在或损坏时返回空账本。"""
    empty = {"last_updated": "", "records": []}
    if not os.path.exists(DAN_TUO_HISTORY_FILE):
        return empty
    try:
        with open(DAN_TUO_HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return data
    except Exception as e:
        print(f"  ⚠️  读取胆拖跟踪账本失败: {e}")
    return empty


def _save_ledger(ledger):
    with open(DAN_TUO_HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, separators=(",", ":"))


def _is_current_format_record(rec):
    """是否为当前规则（5胆3托+5蓝）的记录。"""
    models = rec.get("models") or []
    if not models:
        return False
    return all(
        isinstance(m.get("tuo"), list) and len(m["tuo"]) == DAN_TUO_TUO_COUNT
        and isinstance(m.get("blues"), list) and len(m["blues"]) == DAN_TUO_BLUE_COUNT
        for m in models
    )


def finalize_pending(ledger, lottery_data):
    """结算账本中尚未结算、但对应期号已开奖的记录。返回是否有变更。"""
    draws = {
        d.get("period"): d
        for d in (lottery_data or {}).get("data", [])
        if d.get("period")
    }
    changed = False
    for rec in ledger.get("records", []):
        draw = draws.get(rec.get("target_period"))
        if not draw:
            continue
        if not _is_current_format_record(rec):
            # 旧规则（5胆5托+1蓝）记录无法按新规则结算，跳过
            continue
        models = rec.get("models", [])
        if rec.get("actual_result") and all(m.get("result") for m in models):
            continue
        rec["actual_result"] = {
            "period": draw.get("period"),
            "date": draw.get("date"),
            "red_balls": draw.get("red_balls"),
            "blue_ball": draw.get("blue_ball"),
        }
        for m in models:
            m["result"] = evaluate_dan_tuo_entry(m, draw)
        changed = True
        print(f"  ✓ 胆拖跟踪已结算第{rec.get('target_period')}期")
    return changed


def add_record(ledger, predictions, history, lottery_data):
    """记录本期推荐（同期已有当前规则记录则不重复记录，保证已发布的推荐不漂移）。"""
    target = (predictions or {}).get("target_period")
    if not target:
        return False
    records = ledger.setdefault("records", [])
    existing = next((r for r in records if r.get("target_period") == target), None)
    if existing is not None:
        if _is_current_format_record(existing):
            return False
        if existing.get("actual_result"):
            # 已开奖的旧规则记录保留，不覆盖
            return False
        # 旧规则尚未开奖的记录：按新规则重新生成
        records.remove(existing)
    models = compute_dan_tuo_recommendations(
        predictions.get("models", []), history, lottery_data
    )
    if not models:
        return False
    records.insert(0, {
        "target_period": target,
        "prediction_date": predictions.get("prediction_date", ""),
        "actual_result": None,
        "models": models,
    })
    print(f"  ✓ 胆拖跟踪已记录第{target}期推荐（{len(models)} 个模型）")
    return True


def update_dan_tuo_ledger(predictions, lottery_data, history=None):
    """结算往期 + 记录本期推荐，有变更时写回账本。返回账本。"""
    ledger = load_ledger()
    changed = finalize_pending(ledger, lottery_data)
    changed = add_record(
        ledger, predictions, history or {"predictions_history": []}, lottery_data
    ) or changed
    if changed:
        ledger["last_updated"] = _now_iso()
        _save_ledger(ledger)
    return ledger
