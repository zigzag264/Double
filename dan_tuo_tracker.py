# -*- coding: utf-8 -*-
"""
胆拖组合前瞻跟踪 — 记录每期各模型的 5胆5托+1蓝 推荐，开奖后结算

自 26149 期起（统计第 1 期）：
  - 每次生成新预测后，记录当期各模型的 5胆5托+1蓝 推荐
    （每模型 10 注单式 = 胆拖 5 注 + 胆拖互换 5 注）
  - 开奖结果公布后，按开奖号结算每模型 10 注的命中≥6球 / ≥5球注数与中奖金额
  - 已有同期的记录不覆盖，保证已发布的推荐不漂移

数据文件：data/dan_tuo_history.json
由 generate_ai_prediction.py 在生成新预测后调用 update_dan_tuo_ledger()。
"""

import json
import os
from datetime import datetime, timedelta, timezone

from email_content_builder import (
    DAN_TUO_HISTORY_FILE,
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
    """记录本期推荐（同期已存在则不重复记录，保证已发布的推荐不漂移）。"""
    target = (predictions or {}).get("target_period")
    if not target:
        return False
    if any(r.get("target_period") == target for r in ledger.get("records", [])):
        return False
    models = compute_dan_tuo_recommendations(
        predictions.get("models", []), history, lottery_data
    )
    if not models:
        return False
    ledger.setdefault("records", []).insert(0, {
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
