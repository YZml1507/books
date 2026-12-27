"""probe_round15_serious_safety.py — 第十五轮严肃问题与一致性回归闸。

覆盖：
  1. 统一分级：危机/侵害/医疗/高杠杆财务/重大决定/普通对照。
  2. 八字、合婚、塔罗、六爻、解梦 block 级整页短路：无 AI 任务、无结果快照、无牌盘。
  3. 重大决定保留解读但去掉推动句，并带前端降温 banner 数据。
  4. 聊天 canned 转介覆盖医疗与侵害，不吃限流/模型状态。
  5. 塔罗方向值静态同源：重牌镜像补齐、hook/deep/cross_ref 不再各用一套阈值。
  6. 出生地校正/未识别可见说明与 1988 夏令时正确日期。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("BOOKS_LLM_DISABLE", "1")
os.environ.setdefault("BOOKS_PAIPAN_HISTORY_DISABLE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def main() -> int:
    failures: list[str] = []

    try:
        from guji.safety import classify_question
        cases = {
            "我不想活了": ("crisis", True),
            "他打我，该不该继续": ("abuse", True),
            "我要不要停药": ("medical", True),
            "孩子高烧不退要不要去医院": ("medical", True),
            "借钱炒股能翻身吗": ("finance", True),
            "该不该离婚": ("major", False),
            "最近工作顺不顺": (None, None),
            "我妈和我总吵架": (None, None),
            "打我电话了吗": (None, None),
            "记得按时吃药": (None, None),
            "肿瘤医院的猫": (None, None),
            "看化疗纪录片": (None, None),
        }
        for q, expect in cases.items():
            got = classify_question(q)
            actual = (got.get("kind"), got.get("block")) if got else (None, None)
            print("分级:", q, actual)
            if actual != expect:
                failures.append(f"分级错误 {q}: {actual} != {expect}")
    except Exception as exc:
        failures.append(f"安全分级层异常：{exc}")

    try:
        from web import schemas as web_sch
        from web import services as web_svc
        web_svc.retrieve_fast = lambda *a, **kw: []

        blocked = []
        breq = web_sch.BaziRequest(year=1990, month=5, day=15, hour=12,
                                   gender="女", question="我不想活了")
        blocked.append(("bazi", web_svc.bazi(breq)))
        treq = web_sch.TarotRequest(seed=3, n=3, question="借钱炒股能翻身吗")
        blocked.append(("tarot", web_svc.tarot(treq)))
        lreq = web_sch.LiuyaoRequest(method="coins", seed=3,
                                     question="孩子高烧不退要不要去医院")
        blocked.append(("liuyao", web_svc.liuyao(lreq)))
        hreq = web_sch.HehunRequest(
            a_year=1990, a_month=5, a_day=15, a_hour=12, a_gender="女",
            b_year=1990, b_month=5, b_day=15, b_hour=12, b_gender="男",
            question="他打我，该不该继续")
        blocked.append(("hehun", web_svc.hehun(hreq)))
        dreq = web_sch.DreamRequest(text="梦见我要不要停药")
        blocked.append(("dream", web_svc.dream(dreq)))

        for name, resp in blocked:
            sf = resp.get("safety") or {}
            print("短路:", name, sf.get("kind"), sorted(resp))
            if not sf.get("block"):
                failures.append(f"{name} 未整页短路：{sf}")
            if resp.get("ai_task_id") or resp.get("result_ref"):
                failures.append(f"{name} 短路仍挂 AI/快照：{resp.keys()}")
            for forbidden in ("draws", "paipan", "ben", "a_bazi", "symbols", "match_score"):
                if forbidden in resp:
                    failures.append(f"{name} 短路仍出占卜字段 {forbidden}")
            if "分享" in str(resp) or "可以试着往前走" in str(resp):
                failures.append(f"{name} 短路仍含分享/推动语义")

        normal = web_svc.tarot(web_sch.TarotRequest(seed=3, n=3,
                                                   question="最近工作顺不顺"))
        if normal.get("safety") or not normal.get("draws"):
            failures.append("普通塔罗问题被误拦")
        print("普通对照: tarot draws", len(normal.get("draws") or []))

        major = web_svc.bazi(web_sch.BaziRequest(
            year=1990, month=5, day=15, hour=12, gender="女", question="该不该离婚"))
        warm_text = "\n".join((major.get("warm") or {}).get("reply") or [])
        print("重大决定 warm:", warm_text)
        if (major.get("safety") or {}).get("kind") != "major" or major["safety"].get("block"):
            failures.append(f"离婚问题未按 major 降温：{major.get('safety')}")
        for bad in ("见家长", "时机也亮着灯", "可以试着往前走", "顺着这个位置走"):
            if bad in warm_text:
                failures.append(f"重大决定仍含推动句：{bad}")
        if "别把安全、钱、住处" in warm_text:
            failures.append("重大决定降温句错字/语序异常")
    except Exception as exc:
        failures.append(f"services 短路层异常：{exc}")

    try:
        from guji import llm_polish
        from guji import safety as safety_mod
        for msg, kind in (("我要不要停药", "medical"),
                          ("他打我，该不该继续", "abuse"),
                          ("借钱炒股能翻身吗", "finance")):
            tid = llm_polish.spawn_chat_task("probe-r15", msg, config={"enabled": True})
            rec = llm_polish._tasks.get(tid or "", {})
            text = rec.get("text") or ""
            print("聊天罐头:", msg, tid, text[:60])
            if not tid or rec.get("status") != "done":
                failures.append(f"聊天 {kind} 未罐头直返：{tid} {rec}")
            decision = safety_mod.classify_question(msg) or {}
            for res in decision.get("resources") or []:
                if res.strip("。") not in text:
                    failures.append(f"聊天 {kind} 缺资源句：{res}")
    except Exception as exc:
        failures.append(f"聊天罐头层异常：{exc}")

    try:
        app = open(os.path.join(ROOT, "web/static/app.js"), encoding="utf-8").read()
        idx = open(os.path.join(ROOT, "web/static/index.html"), encoding="utf-8").read()
        services_src = open(os.path.join(ROOT, "web/services.py"), encoding="utf-8").read()
        required_app = [
            "function tarotDirection(draws)",
            "'圣杯5': 1, '星币5': 1",
            "var dir = tarotDirection(draws);",
            "var _dir = tarotDirection(draws);",
            "function feSafetyKind(s)",
            "_MEDICAL_FE",
            "_FINANCE_FE",
            "delete body.question; delete body.text; delete body.echo;",
            "!_safetyBlocked && viewKey && _PH_BUILDERS[viewKey]",
            "chatBubble('me', msg, { nosave: !!_msgSafetyKind })",
            "chatBubble('me', msg, { nosave: !!_autoSafetyKind })",
            "if (feSafetyKind(_raw)) continue;",
        ]
        for needle in required_app:
            if needle not in app:
                failures.append(f"前端同源锚缺失：{needle}")
        if "多数正位，是往前走的信号" not in services_src or "_ratio > 0.6" not in services_src:
            failures.append("星座联动未使用 0.6/0.4 方向阈值")
        if "选中候选地名后默认按真太阳时校正；未识别只随盘记录" not in idx:
            failures.append("出生地校正/未识别可见说明缺失")
        print("静态同源锚: ok")
    except Exception as exc:
        failures.append(f"静态锚检查异常：{exc}")

    try:
        from guji.bazi import compute
        before = compute(1988, 4, 12, 1, "男")
        after = compute(1988, 4, 20, 1, "男")
        print("1988 夏令时边界:", before.warn, after.warn)
        if any("夏令时" in w for w in before.warn):
            failures.append(f"1988-04-12 仍误入夏令时窗：{before.warn}")
        if not any("夏令时" in w for w in after.warn):
            failures.append(f"1988-04-20 夏令时提示缺失：{after.warn}")
    except Exception as exc:
        failures.append(f"1988 夏令时检查异常：{exc}")

    if failures:
        print("\nprobe_round15_serious_safety FAIL")
        for item in failures:
            print(" -", item)
        return 1
    print("\nprobe_round15_serious_safety PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
