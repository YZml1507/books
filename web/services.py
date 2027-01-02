"""web/services.py — 业务编排层（返回纯 dict，不认识 HTTP）。

分层职责（宪法 III「分层架构不可越界」在 web 层的落地）：
    schemas.py    输入形状与值域校验，不碰业务、不碰 DB
    services.py   **本文件**：编排 src/guji 的业务模块，返回纯 dict
    routers/*.py  只做 HTTP 绑定：解析 → 调 service → 交给统一异常处理
    deps.py       路径常量与资源句柄（Corpus/KnowledgeBase 生命周期）

本层的硬约束：
  * **不 import fastapi**。抛业务异常（schemas.ValidationError /
    ComputeError / NotFoundError），由路由层统一映射成 400/422/404。
    这样每个 service 都能在没有 HTTP 栈的情况下被直接调用与复验。
  * **返回纯 dict / list**，不返回 Hit、Bazi、Corpus 等活对象——序列化
    边界收在本层，前端拿到的字段名即本层写出的字段名。
  * **不复制业务逻辑**：一切计算都在 src/guji 里，本层只负责调用顺序、
    参数换算、字段拼装。与 CLI（scripts/ask.py、scripts/ask_bazi.py）调
    同一批函数，保证两端输出一致。

解读层（R178b，D-226b）：全部解读走 `guji.interpreter` 确定性规则引擎
——零网络、零成本、同输入必同输出。原 `llm_reader` 生成式解读已移除，
响应字段统一为 `interpretation`（dict），不再有 `use_llm` 开关。
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import random
import logging
import re
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

_logger = logging.getLogger("books")

# R2350g（R106-F4）：「今天」的参数缺省回落统一锚 UTC+8——用户全在中国
# 时区，UTC 部署机上裸 date.today()/datetime.now() 在早上 8 点前的请求
# 会被算成昨天（日签/黄历/起卦日干支整体换日）。主链路前端透传
# client_date，这里管的是缺参数直调（外链/爬虫/旧端）。
_CN_TZ = timezone(timedelta(hours=8))


def _now_cn() -> datetime:
    return datetime.now(_CN_TZ)


def _today_cn() -> date:
    return _now_cn().date()

from guji import external as external_feed
# R219b（P0-4）：`from guji import history as history_db` 随历史记录功能删除
# ——web 层不再有任何 history_db 调用点（模块文件本体保留，见文件下方注释）。
from guji import huangli as huangli_mod
from guji import hehun as hehun_mod
from guji import chenggu as chenggu_mod
from guji import interpreter
from guji import liuyao as liuyao_mod
from guji import llm_polish
from guji import lunar
from guji import paipan_history
from guji import safety as safety_mod
from guji import dream as dream_mod
from guji import taohua as taohua_mod
from guji.search import s2t_retry, AMBIG_S2T_CHARS
from guji import tarot as tarot_mod
from guji import voice
from guji import xingzuo as xingzuo_mod
from guji.bazi import compute as bazi_compute
from guji.solar_time import resolve_place as resolve_birth_place
from guji.bazi import day_ganzhi as _bazi_day_ganzhi
from guji.bazi_calc import LIU_HE
from guji.bazi_calc import GAN_ELEM
from guji.bazi_calc import calc as bazi_calc
from guji.bazi_calc import ten_god
# R3245：daily 个人修正层复用命局关系判函数（单源，不重复维护支表）。
from guji.bazi_calc import _rel_pair, _san_he
# R3314（R3311-高2）：犯太岁五档需要 冲/刑/害/破 全表。
from guji.bazi_calc import CHONG, XING, XIANG_HAI, XIANG_PO
from guji.bazi_calc import calc_kline, calc_life, calc_range
from guji.bazi_lookup import retrieve_fast
from guji.compare import compare_address
from guji.research import compare_works as research_compare_works
from guji.research import concept_census, research

from . import deps
from .schemas import (
    YEAR_HI,
    YEAR_LO,
    ComputeError,
    NotFoundError,
    ValidationError,
)

# 地支→方位（太岁位/岁破位用；通行十二支方位）
_ZHI_DIR = {"子": "正北", "丑": "东北", "寅": "东北", "卯": "正东",
            "辰": "东南", "巳": "东南", "午": "正南", "未": "西南",
            "申": "西南", "酉": "正西", "戌": "西北", "亥": "西北"}

# ---------------------------------------------------------------------------
# 序列化边界：活对象 → 纯 dict
# ---------------------------------------------------------------------------


def hit_dict(h) -> dict:
    """Hit -> JSON-safe dict（citation/disclosure 为既有展示串，不做二次加工）。"""
    return {
        "work_id": h.work_id,
        "title": h.title,
        "attribution": h.attribution,
        "edition": h.edition,
        "page_anchor": h.page_anchor,
        "scheme": h.scheme,
        "addr_name": h.addr_name,
        "gua": h.gua,          # = addr1
        "yao": h.yao,          # = addr2
        "layer": h.layer,
        "text": h.text,
        "file": h.file,
        "score": h.score,
        "skipped_chars": h.skipped_chars,
        "suspect": h.suspect,
        "citation": h.citation(),
        "disclosure": h.disclosure(),
    }


# R3347（审-P3）：古籍域各端点空查询文案统一成带「定位」页指引的
# 这句——原来 /api/search 说有指引的话、/api/research 等只说半句。
_Q_EMPTY_HINT = "查询词不能为空，想找某个具体段落请用「定位」页"


def _require_q(q: str | None, *, what: str = _Q_EMPTY_HINT) -> str:
    q = (q or "").strip()
    # R230r（R30-#10）：纯零宽字符（ZWSP 等）strip() 不掉——读路径
    # （fts_phrase）会剥，空判定要先剥再判，不然「%E2%80%8B」走到 200+空表
    # 而不是如实 400。
    q = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\u061c\ufeff]",
               "", q).strip()
    # R3369（审-低-2）：装饰引号统一剥掉——用户带「」『』""'' 搜的
    # 是内容不是标点，留着只会稀释命中。
    q = q.strip("「」『』\"'“”‘’〈〉《》").strip()
    if not q:
        raise ValidationError(what)
    if len(q) > 200:
        raise ValidationError("查询词过长（≤200 字符）")
    return q


def _clamp_limit(v: int, lo: int, hi: int, label: str) -> tuple[int, str | None]:
    """R3369（审-P2-2）：四处静默 clamp 统一——钳了必须如实披露，
    不再「传 200 给回 20 条以为是全量」。"""
    c = min(max(v, lo), hi)
    if v > hi:
        return c, f"{label}最多 {hi}，你要的 {v} 帮你收成 {hi} 了"
    if v < lo:
        return c, f"{label}最少 {lo}，帮你收成 {lo} 了"
    return c, None


def _friendly_calc_err(exc: Exception) -> str:
    """把已知的 Python 日期/历法 ValueError 翻成人话（R229c，R5 审计 P1）。

    此前 `排盘失败：{exc}` 把 'day is out of range for month' 这种原文直接
    上屏——非法日期组合（2 月 31 日）走的是这条路。其它未知异常仍带原文
    便排查，但包住的是英文时用户看到的是乱码感。"""
    s = str(exc)
    if "day is out of range for month" in s or "day is out of range" in s:
        return "这一天不存在，换个日期试试"
    if "month must be in" in s:
        return "月份须在 1-12"
    if "year is out of range" in s or "date value out of range" in s:
        return "这个年份超出可算范围了"
    if "hour" in s.lower() and "range" in s.lower():
        return "时辰不对，换个时间试试"
    # R229n（R6-#12）：未匹配的异常原文不再上屏——用户只见泛化中文，
    # 原文进日志便排查（异常含堆栈外信息时尤其不能吐）。
    _logger.warning("calc error not humanized: %s", s)
    return "这一步没算成，换个日期或输入再试试"


# ---------------------------------------------------------------------------
# 八字域：排盘 / 桃花 / 合婚 / 起名 / 历史
# ---------------------------------------------------------------------------


def resolve_birth(req) -> tuple[int, int, int]:
    """请求里的生日 -> 公历 (year, month, day)。农历输入在此换算。"""
    if req.calendar_type == "lunar":
        try:
            d = lunar.lunar_to_solar(req.lunar_year, req.lunar_month,
                                     req.lunar_day, req.lunar_leap)
        except ValueError:
            raise ValidationError("农历日期没换算成，可能是月日对不上，换个日子试试") from None
        # R228p：农历 2100 年腊月换算到公历会溢出到 2101-01/02——
        # 下游干支/节气走天文算法（不受农历表 2100 界限制），此处按
        # YEAR_HI+1 放行；农历输入年本身仍由 lunar_to_solar 的表界把守。
        if not (YEAR_LO <= d.year <= YEAR_HI + 1):
            raise ValidationError(
                f"换算后公历年份需在 {YEAR_LO}-{YEAR_HI + 1} 之间")
        return d.year, d.month, d.day
    return req.year, req.month, req.day


def _dedup_evidence(evidence: list[dict], limit: int = 12) -> list[dict]:
    """同一单元 FTS 多词命中的去重，保留前 limit 条。"""
    seen, out = set(), []
    for e in evidence:
        k = (e["work_id"], e["page_anchor"], e["text"][:40])
        if k in seen:
            continue
        seen.add(k)
        out.append(e)
        if len(out) >= limit:
            break
    return out


def _honest_hour_render(render: str, hour_known: bool = True) -> str:
    """时辰未知时把占位时柱替换为「时辰未知」，保留其余原排版。"""
    if hour_known is not False:
        return render
    m = re.match(r"^(\S+\s+\S+\s+\S+\s+)\S+时(.*)$", render or "")
    return (m.group(1) + "时辰未知" + m.group(2)) if m else render


def _unknown_hour_term_boundary(year: int, month: int, day: int,
                                gender: str) -> str:
    """时辰未知且出生日恰为十二「节」交节日时，返回可核对的边界提示。"""
    try:
        from guji.bazi import JIE_TO_ZHI, term_time_cst
        target = date(year, month, day)
        hits = []
        for y in (year - 1, year, year + 1):
            for name in JIE_TO_ZHI:
                t = term_time_cst(y, name)
                if t.date() == target:
                    hits.append((t, name))
        if not hits:
            return ""
        t, name = hits[0]
        clock = t.strftime("%H:%M:%S")
        if name == "立春":
            return (f"没填时辰又正逢立春交节日：{clock}（北京时间）交立春，"
                    "年柱、月柱和大运顺逆都可能随时辰翻转，先别当定盘。")
        return (f"没填时辰又正逢交节日：{clock}（北京时间）交{name}，"
                "月柱可能随时辰翻转，先别当定盘。")
    except Exception:
        return ""


def bazi(req) -> dict:
    """八字排盘 + 运算层（按 scope 分支）+ 古籍引文 + 确定性解读。

    scope: day 单日 / range 日期范围（≤31 天）/ life 生平大运。
    完整往返写入独立 history.db（D-039 用户授权，与语料库物理隔离）。
    """
    req.validate_ranges()
    _safety = safety_mod.classify_question(req.question)
    if _safety and _safety.get("block"):
        return safety_mod.blocked_payload(req.question)
    by, bm, bd = resolve_birth(req)
    _bp = None
    _solar_mode = req.solar_time_mode
    if _solar_mode != "none":
        if req.birth_place:
            _bp = req.birth_place.model_dump()
        elif req.location:
            _bp = resolve_birth_place(req.location)
            if not _bp:
                # 未解析自由文本只展示不校正——绝不能静默猜坐标，但也不该
                # 因此挡住整张盘；收据里明说本次未生效。
                _solar_mode = "none"
        else:
            _solar_mode = "none"
    _place_unresolved = bool(req.location and req.solar_time_mode != "none"
                             and not _bp)
    try:
        b = bazi_compute(by, bm, bd, req.hour, req.gender,
                             minute=req.minute,
                             time_known=(req.hour_known is not False),
                             longitude=((_bp or {}).get("lon")),
                             tz_offset_min=((_bp or {}).get("tz_offset_min", 480)),
                             solar_time_mode=_solar_mode,
                             dst_adjust=req.dst_adjust,
                             mainland_cn=((_bp or {}).get("mainland_cn", True)),
                             place_label=((_bp or {}).get("label")))
    except Exception as exc:                     # 节气表范围外等 → 422
        raise ComputeError(f"排盘失败：{_friendly_calc_err(exc)}") from exc
    _st_meta = (b.meta or {}).get("solar_time") or {}
    if _place_unresolved:
        _st_meta = {"mode": "none", "unresolved": True,
                    "place_label": req.location,
                    "note": "这个地名暂时认不出，先按你填的时间直接排。"}
    if _st_meta and _bp and _bp.get("precision"):
        _st_meta["precision"] = _bp.get("precision")
    if _st_meta and _bp and (_bp.get("province") == "新疆"):
        if not any("乌鲁木齐时间" in w for w in b.warn):
            b.warn.append("新疆出生地请确认填的是北京时间；若长辈说的是"
                          "乌鲁木齐时间，要先加 2 小时再填")

    ask_date = req.ask_date or _today_cn().isoformat()
    if req.scope == "range":
        try:
            calc_out = calc_range(b, req.range_start, req.range_end, req.ask_hour,
                                  hour_known=(req.hour_known is not False))
        except ValueError as exc:                # 倒序 / 超 31 天 → 400
            raise ValidationError(str(exc)) from exc
        calc_out["scope"] = "range"
    elif req.scope == "life":
        calc_out = calc_life(b, by, hour_known=(req.hour_known is not False))
        calc_out["scope"] = "life"
    else:
        calc_out = bazi_calc(b, ask_date=ask_date, ask_hour=req.ask_hour,
                             hour_known=(req.hour_known is not False))
        calc_out["scope"] = "day"
    # R3393：流年K线全 scope 附带——只依赖出生年+命盘坐标，与范围无关。
    # day/range 用户也能拿到「人生走势」这块可晒件。
    calc_out["kline"] = calc_kline(b, by)
    # R4671a：称骨民俗件全 scope 附带——公共领域定式表算骨重+歌诀；
    # 时辰未知时给「要时辰才能称」的诚实口径不默认午时（称骨错一个
    # 时辰就错一首诀，错诀不如不称）。
    try:
        if req.hour_known is False:
            calc_out["chenggu"] = {"available": False,
                                   "note": "称骨要出生时辰——补了时辰再称。"}
        else:
            calc_out["chenggu"] = {"available": True,
                                   **chenggu_mod.chenggu_compute(
                                       _st_meta.get("work_year", by),
                                       _st_meta.get("work_month", bm),
                                       _st_meta.get("work_day", bd),
                                       _st_meta.get("work_hour", req.hour))}
    except Exception:
        calc_out["chenggu"] = {"available": False,
                               "note": "这天农历表翻不出，称不了骨。"}
    if req.location:
        calc_out["location"] = req.location

    # R189b（清偿 R131a-01）：question 进检索——主题词追加在坐标词队尾，
    # 用户问什么，证据与之相关。无提问时检索行为与旧版逐字节一致。
    evidence = _dedup_evidence(retrieve_fast(b, per_query=2, per_work=1,
                                             question=req.question))
    # R232a（R40-B1）：day_master 正名——前端此前靠正则从 render 文本里
    # 抠日主（格式一改静默丢事实）。显式给字段消掉这个脆弱点。
    # R3308（审-中3）：sun_sign 也显式透出——前端自己的固定日期表判座
    # 在边界日错座（双鱼↔白羊 3/20 这类），让前端改用后端节气精判值。
    _unknown_boundary = ""
    if req.hour_known is False:
        _unknown_boundary = _unknown_hour_term_boundary(by, bm, bd, req.gender)
        if _unknown_boundary and _unknown_boundary not in b.warn:
            b.warn.append(_unknown_boundary)
    paipan_out = {"render": b.render(),
                  "nayin": (b.nayin if req.hour_known is not False
                            else b.nayin[:3]),
                  "warn": b.warn,
                  "day_master": b.day[0],
                  "sun_sign": xingzuo_mod.sun_sign(
                      _st_meta.get("cst_month", bm), _st_meta.get("cst_day", bd),
                      year=_st_meta.get("cst_year", by),
                      hour=(_st_meta.get("cst_hour", req.hour)
                            if req.hour_known is not False else None)),
                  **({"solar_time": _st_meta} if _st_meta else {})}
    interpretation = interpreter.interpret_bazi(paipan_out, calc_out,
                                               evidence, req.question)
    # R182b（004 M1）：warm 视图 **additive** 附加——不动 interpretation 一个
    # 字节。判据 9 要求专业模式逐字节等于基线，由 web/baseline_voice.py 把关。
    # R230a-7（R13-P2-1）：gender 透传——感情类落点按性别分星。
    # R3232：hour_known 透传——时柱白话行只在用户真填了时辰才说，
    # 默认午时不当时辰讲。
    warm = voice.warm_bazi(paipan_out, calc_out, interpretation,
                           req.question, gender=req.gender,
                           hour_known=(req.hour_known is not False))

    # R230a-7/R12：时辰留空 → warm reply 首部明示三柱诚实口径，
    # 响应带 hour_known 供前端卡面标注。此前静默按午时排。
    if req.hour_known is False:
        if _unknown_boundary:
            _hk_line = ("没填时辰：五行和关系只按年/月/日三柱看；"
                        "但这天正逢交节，年月柱和大运顺逆要补时辰后才能定。")
        else:
            _hk_line = ("没填时辰：五行和关系只按年/月/日三柱看；"
                        "这天年月柱不随时辰变化，大方向可参考。")
        warm["reply"] = [_hk_line] + list(warm.get("reply") or [])

    if _safety and _safety.get("kind") == "major":
        safety_mod.soften_major_warm(warm)

    # R187b（specs/006）：AI 润色层，additive 附加。失败/关闭 → None，
    # 前端整块不渲染；LLM 永远不是承重墙（D-244a）。
    # R191b（B-014，D-251b）：同步 polish 改后台任务——确定性主体立即返回，
    # 响应附 ai_task_id 供前端轮询 /api/ai/{id}；DISABLE/关闭时无此键
    # （响应与旧版逐字节一致，specs/006 判据 11）。
    ai_polish = None
    ai_task_id = llm_polish.spawn_ai_task(
        llm_polish.facts_bazi(paipan_out, warm, req.question,
                              gender=req.gender,
                              hour_known=(req.hour_known is not False)),
        req.question)

    # R219b（P0-4 用户裁决）：不再把排盘写入 history.db——「我的解读」历史
    # 记录功能整体删除（用户原话：不记录，浪费内存，后续会建用户隔离数据库）。
    # 原 input_snapshot + history_db.save_record() 一并移除，/api/bazi 由此
    # 变成纯读端点（selftest/探针的 history 清理判据因此恒等于零新增）。
    # 排盘历史台账（2026-08-28，additive）：组装完整响应后异步落库，
    # 绝不影响主响应；BOOKS_PAIPAN_HISTORY_DISABLE=1 或写库失败均静默。
    out = {
        "paipan": paipan_out,
        "calc": calc_out,
        "evidence": evidence,
        "interpretation": interpretation,
        "warm": warm,
        "ai_polish": ai_polish,
        # R218a-巡2（N-01）：echo 用户提问供前端 questionHook 使用
        # ——前端 buildBaziResult/buildLiuyaoResult/buildTarotResult 内
        # if (j.question) 钩子函数曾因后端不返回该字段而永远不触发。
        "question": req.question,
        # C-003：交叉引用——八字结果页增加星座维度
        # R220b：太阳星座按【出生月日】判定，不再拿日支当本命星座。
        # 必须用 resolve_birth 换算后的公历 bm/bd——农历输入下 req.month/req.day
        # 是农历值，直接拿去查黄道边界会算错座。
        # R230m：cross_ref 的「今天」锚起问日（前端已传 todayIso()）。
        "cross_ref": _cross_ref_bazi(
            b, req.gender, _st_meta.get("cst_month", bm), _st_meta.get("cst_day", bd),
            today_iso=req.ask_date,
            year=_st_meta.get("cst_year", by),
            hour=(_st_meta.get("cst_hour", req.hour)
                  if req.hour_known is not False else None)),
        # R2350g（R106-F3）：回显换算后的公历生日——农历输入时前端拿着
        # 它才能落「我的生日」档案（banner/倒计时全走公历比对）。
        "birth_solar": {"y": by, "m": bm, "d": bd},
        **({"ai_task_id": ai_task_id} if ai_task_id else {}),
        **({"safety": _safety} if _safety else {}),
        **({"hour_known": req.hour_known} if req.hour_known is False else {}),
    }
    paipan_history.save_async({
        "year": req.year, "month": req.month, "day": req.day,
        "hour": req.hour, "gender": req.gender,
        # R230h（R20-F9）：minute/hour_known 进台账——节气分钟级边界与
        # 「时辰未知」标记将来做按原参重测/导出分析时不能丢。
        "minute": req.minute, "hour_known": req.hour_known,
        "calendar_type": req.calendar_type,
        "lunar_year": req.lunar_year, "lunar_month": req.lunar_month,
        "lunar_day": req.lunar_day, "lunar_leap": req.lunar_leap,
        "scope": req.scope, "question": req.question,
        # R4939-B2（实测）：出生地进台账——不落库历史/复看永远丢。
        **({"location": req.location} if req.location else {}),
        **({"birth_place": req.birth_place.model_dump()} if req.birth_place else {}),
        **({"solar_time_mode": req.solar_time_mode} if req.solar_time_mode != "none" else {}),
        **({"dst_adjust": req.dst_adjust} if req.dst_adjust else {}),
    }, out)
    # R3124b（specs/012-P0）：结果快照 ref——前端聊这张卡时带上，
    # 服务端按 ref 提取判词层进权威信道，小满口径=卡面口径。
    out["result_ref"] = _stash_result("bazi", out)
    return out


def taohua(req) -> dict:
    """八字桃花运：咸池/红鸾/天喜 纯坐标计算（固定生日 → 固定输出）。"""
    req.validate_ranges()
    _safety = safety_mod.classify_question(getattr(req, "question", None))
    if _safety and _safety.get("block"):
        return safety_mod.blocked_payload(getattr(req, "question", None))
    by, bm, bd = resolve_birth(req)
    _hk = getattr(req, "hour_known", True) is not False
    try:
        b = bazi_compute(by, bm, bd, req.hour, req.gender,
                             minute=req.minute, time_known=_hk)
        # R3333（审-高4）：时辰不详 → 假午时柱不进命中/强度/落宫。
        if not _hk:
            _tb = _unknown_hour_term_boundary(by, bm, bd, req.gender)
            if _tb and _tb not in b.warn:
                b.warn.append(_tb)
        t = taohua_mod.compute(b, hour_known=_hk)
        dayun = taohua_mod.dayun_hits(b, by)
    except Exception as exc:
        raise ComputeError(f"排盘失败：{_friendly_calc_err(exc)}") from exc
    t_dict = {
        "bazi": {"year": b.year, "month": b.month, "day": b.day,
                 "hour": b.hour, "day_master": b.day_master},
        # R3333（审-中7）：bazi.warn 透传——节气边界/晚子时警示此前
        # 在桃花响应整体丢掉。
        "warn": list(b.warn),
        "hour_known": _hk,
        "year_zhi": t.year_zhi,
        "peach_zhi": t.peach_zhi,
        "hit_pillars": list(t.hit_pillars),
        "hongluan": t.hongluan,
        "hongluan_pillar": list(t.hongluan_pillar),
        "tianxi": t.tianxi,
        "tianxi_pillar": list(t.tianxi_pillar),
        "strength": t.strength,
        "dayun_hits": dayun,
        "birth_year": by,
        "notes": t.notes,
        "render": t.render(),
    }
    # R187b：人话视图 + AI 润色，均 additive（specs/005 US4 / specs/006）
    # R191b（B-014）：AI 段落改后台任务（D-251b），同 bazi。
    warm = voice.warm_taohua(t_dict)
    # R2349s（R84-P1-12）：时辰未知明示——此前前端静默预填 10 点，
    # 用户以为排的是真时辰。
    if getattr(req, "hour_known", True) is False:
        _tb_warn = next((w for w in t_dict.get("warn", [])
                         if "没填时辰又正逢" in w), "")
        warm["reply"] = [("没填时辰：桃花只按年/月/日三柱看；"
                          + ("但这天正逢交节，补上时辰后年月柱和桃花结论才可能翻转。"
                             if _tb_warn else "大方向不变。"))] + list(
                             warm.get("reply") or [])
    if _safety and _safety.get("kind") == "major":
        safety_mod.soften_major_warm(warm)
    ai_polish = None
    ai_task_id = llm_polish.spawn_ai_task(
        llm_polish.facts_taohua(t_dict, warm, gender=req.gender))
    out = {
        **t_dict,
        "warm": warm,
        "ai_polish": ai_polish,
        # R220b：交叉引用铺到桃花——星座桃花信号 × 八字强度叠加
        "cross_ref": _cross_ref_taohua(bm, bd, t.strength,
                                       year=by,
                                       hour=(req.hour if req.hour_known is not False
                                             else None)),
        **({"ai_task_id": ai_task_id} if ai_task_id else {}),
        **({"safety": _safety} if _safety else {}),
    }
    # R230z（R36-P1-1）：桃花也进排盘历史台账（原来只有 bazi 落库）
    paipan_history.save_async({
        "year": req.year, "month": req.month, "day": req.day,
        "hour": req.hour, "gender": req.gender,
    }, out, rtype="taohua")
    # R3124b：判词升格信道用结果 ref
    out["result_ref"] = _stash_result("taohua", out)
    return out


HEHUN_SCORE_MIN = 35
HEHUN_SCORE_MAX = 99


def _hehun_score(h) -> int:
    """合拍指数（R2349l/R73-P1-6）：写死权重的确定性打分。

    基准 55；日支关系是主轴（±18 档），年支减半；纳音/日主五行/桃花/
    天干五合/十神互见逐档加；钳 35–99（不给满分也不给零分——留余地
    本身就是娱乐向口径）。"""
    _rel = {"合": 18, "半合": 10, "冲": -16, "刑": -8, "害": -8, "破": -5}
    sc = 55.0
    sc += _rel.get(h.day_zhi_rel, 0)
    # R3333（审-高3）：害/刑/破此前只进 notes 零权重——次级扣分折进
    # 分数（日支档重于年支档），硬伤清单在 voice 层同口径收录。
    if getattr(h, "day_xing", False): sc += _rel["刑"]
    if getattr(h, "day_harm", False): sc += _rel["害"]
    if getattr(h, "day_break", False): sc += _rel["破"]
    if getattr(h, "year_xing", False): sc += _rel["刑"] * 0.5
    if getattr(h, "year_harm", False): sc += _rel["害"] * 0.5
    if getattr(h, "year_break", False): sc += _rel["破"] * 0.5
    # R2504（B-1）：year_zhi_rel 值域只有 '半合'——年支六冲/六合落在独立
    # bool（clash/combine）上，原读法让「年支减半」权项对两类关系恒为 0，
    # 同屏 notes 说冲、分数却装没看见。
    _yrel = "冲" if h.clash else ("合" if h.combine else h.year_zhi_rel)
    sc += _rel.get(_yrel, 0) * 0.6
    sc += {"相生": 10, "比和": 5, "相克": -9}.get(h.nayin_rel, 0)
    sc += 14 if h.day_wx_sheng else (8 if h.day_wx_same else -11)
    if h.peach_same:
        sc += 7
    if h.gan_he:
        sc += 9
    if getattr(h, "gan_chong", False):
        sc -= 7
    sc += 4 if h.god_a_sees_b else 0
    sc += 4 if h.god_b_sees_a else 0
    # R3333（审-中8）：99 天花板堆积——原先稍有助力就顶满，
    # 满大街 99 分显得像假的。日常顶 92；真满分档留给
    # 无硬伤且正信号叠厚的组合（≥6 个正信号且零负信号）。
    _pos = sum([
        h.day_zhi_rel in ("合", "半合"), bool(h.combine),
        h.nayin_rel == "相生", bool(h.day_wx_sheng),
        bool(h.day_wx_same), bool(h.peach_same), bool(h.gan_he),
        bool(h.god_a_sees_b), bool(h.god_b_sees_a)])
    _neg = any([
        h.day_zhi_rel == "冲", h.clash, h.nayin_rel == "相克",
        (not h.day_wx_sheng and not h.day_wx_same),
        getattr(h, "gan_chong", False),
        getattr(h, "day_xing", False), getattr(h, "day_harm", False),
        getattr(h, "day_break", False), getattr(h, "year_xing", False),
        getattr(h, "year_harm", False), getattr(h, "year_break", False)])
    _cap = 99 if (_pos >= 6 and not _neg) else 92
    return int(max(HEHUN_SCORE_MIN, min(_cap, round(sc))))


def _hehun_plates(req):
    """合婚共享前置（R3425 抽取）：双侧生辰→农历换算→成年/同人闸
    →双盘+hehun 坐标+大运应期。hehun() 与 hehun_daily() 共用，
    闸口径改一处两边同步。
    抛 ValidationError（农历换算失败/未成年/同一人）/ComputeError。
    返回 (ba, bb, h, dayun, a_ymd, b_ymd)——后两项是换算后的公历
    坐标（农历输入下与 req.a_*/b_* 原值不同，判星座须用这组）。"""
    req.validate_ranges()
    # R2349s（R84-P0-1）：未成年边界——1900–2100 只验「是不是日期」，
    # 实测 8 岁盘正常出「并肩作战型情侣」配对文案，敏感失守。
    # R2350g（R106-F5）：年龄精确到日——纯年份差会让 17y11m 放行。
    _now_d = _today_cn()

    def _age(y, m, d):
        return _now_d.year - y - ((_now_d.month, _now_d.day) < (m, d))
    # R3206：双侧农历——换算失败是用户输错日期不是排盘故障，
    # 归 ValidationError（resolve_birth 认 req.calendar_type 命名，
    # hehun 双侧各一组 a_/b_ 前缀，这里手动换算）。
    _ay, _am, _ad = req.a_year, req.a_month, req.a_day
    _by, _bm, _bd = req.b_year, req.b_month, req.b_day
    try:
        if req.a_calendar == "lunar":
            _da = lunar.lunar_to_solar(req.a_lunar_year, req.a_lunar_month,
                                     req.a_lunar_day, req.a_lunar_leap)
            _ay, _am, _ad = _da.year, _da.month, _da.day
        if req.b_calendar == "lunar":
            _db = lunar.lunar_to_solar(req.b_lunar_year, req.b_lunar_month,
                                     req.b_lunar_day, req.b_lunar_leap)
            _by, _bm, _bd = _db.year, _db.month, _db.day
    except ValueError:
        raise ValidationError(
            "农历日期没换算成，可能是月日对不上，换个日子试试") from None
    # R3340（审-P3）：<18 闸挪到农历换算之后——此前用请求原值，
    # 农历生日边界月差会误拦/误放。
    if _age(_ay, _am, _ad) < 18 or _age(_by, _bm, _bd) < 18:
        raise ValidationError(
            "合婚是给成年人测的：有一方还没满 18 岁，把生日改对或长大点再来呀～")
    # R2349s（R84-P1-5）：同一盘填两遍出「并肩作战型情侣」——先提示。
    # R3340（审-P3）：时辰未知侧不带进比较——两侧都留空同填默认午时，
    # 不同人同一天生会被误判「同一个人」。任一侧未知即不比时辰。
    _ah_cmp = req.a_hour if req.a_hour_known is not False else None
    _bh_cmp = req.b_hour if req.b_hour_known is not False else None
    if ((_ay, _am, _ad, _ah_cmp, req.a_gender)
            == (_by, _bm, _bd, _bh_cmp, req.b_gender)):
        raise ValidationError("两边填的是同一个人呀：换上 TA 的生辰再测～")
    try:
        ba = bazi_compute(_ay, _am, _ad, req.a_hour, req.a_gender,
                          time_known=(req.a_hour_known is not False))
        bb = bazi_compute(_by, _bm, _bd, req.b_hour, req.b_gender,
                          time_known=(req.b_hour_known is not False))
        if req.a_hour_known is False:
            _ab = _unknown_hour_term_boundary(_ay, _am, _ad, req.a_gender)
            if _ab and _ab not in ba.warn:
                ba.warn.append(_ab)
        if req.b_hour_known is False:
            _bb = _unknown_hour_term_boundary(_by, _bm, _bd, req.b_gender)
            if _bb and _bb not in bb.warn:
                bb.warn.append(_bb)
        h = hehun_mod.compute(ba, bb)
        dayun = hehun_mod.dayun_relation(ba, _ay, bb, _by)
    except Exception as exc:
        raise ComputeError(f"排盘失败：{_friendly_calc_err(exc)}") from exc
    return ba, bb, h, dayun, (_ay, _am, _ad), (_by, _bm, _bd)


def hehun_daily(req) -> dict:
    """R3425 今日合拍指数：已存 CP 的「今天你们怎么样」日更留存钩。

    纯坐标确定性输出（同日重测同分）：今日日柱 vs 双方日支的合/冲/
    半合/害/刑信号 + 底子分（_hehun_score）混成 45–98 的当日分。
    判词按分档换句，附加日支信号标签（合→适合表态、冲→别翻旧账）。"""
    ba, bb, h, _dayun, _aymd, _bymd = _hehun_plates(req)
    base = _hehun_score(h)
    # R3431-P2（审）：锚浏览器本地日——缺省回退服务器 CST（旧端/
    # 直调兼容），海外用户零点前后不再错位一天。
    _cd = getattr(req, "client_date", None)
    _today = date.fromisoformat(_cd) if _cd else _today_cn()
    _tp, _ = _bazi_day_ganzhi(
        datetime(_today.year, _today.month, _today.day))
    _tz = _tp[1]

    def _sig(dz):
        if hehun_mod.SIX_COMBINE.get(_tz) == dz:
            return 7, "合"
        if hehun_mod.SIX_CLASH.get(_tz) == dz:
            return -9, "冲"
        if hehun_mod.half_combine(_tz, dz):
            return 3, "半合"
        if hehun_mod.is_harm(_tz, dz):
            return -4, "害"
        if hehun_mod.is_xing(_tz, dz):
            return -4, "刑"
        if hehun_mod.is_break(_tz, dz):
            return -3, "破"
        return 0, ""

    _sa, _ta = _sig(ba.day[1])
    _sb, _tb = _sig(bb.day[1])
    # 抖动盐：日期+双方日柱——同一对每天不同、同一天重测不变，
    # ±4 不破确定性也不让分数天天撞整数带。
    _jit = int(hashlib.md5(
        f"{_today.isoformat()}|{ba.day}{bb.day}".encode()
    ).hexdigest()[:4], 16) % 9 - 4
    score = int(max(45, min(98, round(
        0.55 * base + 24 + (_sa + _sb) * 1.5 + _jit))))
    _tag = ""
    # R3433-P1-1（审）：「日支逢冲/逢合」内码术语裸奔上屏——
    # 术语翻成感受，与全站随行翻译口径一致。
    if _ta == "冲" or _tb == "冲":
        _tag = "今天你们容易顶起来，别翻旧账"
    elif _ta == "合" or _tb == "合":
        _tag = "今天你们格外对味，适合把话说开"
    elif _ta == "半合" or _tb == "半合":
        _tag = "今天有点小合意，顺手撒个娇"
    if score >= 85:
        line = "今天你们频道特别对——想腻就腻着，想把话说开也顺。"
    elif score >= 70:
        line = "今天合拍在线，日常小事都顺，适合一起做点啥。"
    elif score >= 55:
        line = "今天平平也挺好，各忙各的、晚上唠两句就够。"
    else:
        # R3433-P2-5（审）：「有点顶」歧义（顶着/顶撞读不出）。
        line = "今天容易小顶牛——少讲道理多给台阶，晚点再说正事。"
    return {"date": _today.isoformat(), "ganzhi": _tp,
            "score": score, "line": line, "tag": _tag, "base": base}


def hehun(req) -> dict:
    """八字合婚：六冲/六合/日主五行/桃花支 + 大运冲合应期，全纯坐标。"""
    req.validate_ranges()
    _safety = safety_mod.classify_question(req.question)
    if _safety and _safety.get("block"):
        return safety_mod.blocked_payload(req.question)
    ba, bb, h, dayun, (_ay, _am, _ad), (_by, _bm, _bd) = _hehun_plates(req)
    h_dict = {
        # R2350b（R98-P2-13）：补 render——pro 模式「A 四柱」pill 读
        # a_bazi.render，此前键缺席恒 undefined（死 pill）；甲乙卡也
        # 用它做四柱悬停。
        "a_bazi": {"year": ba.year, "day": ba.day, "day_master": ba.day_master,
                   "render": _honest_hour_render(ba.render(), req.a_hour_known)},
        "b_bazi": {"year": bb.year, "day": bb.day, "day_master": bb.day_master,
                   "render": _honest_hour_render(bb.render(), req.b_hour_known)},
        # R3340（审-P2）：A/B 两盘的节气边界/夏令时/0点跨日警示
        # 此前在合婚响应整体丢掉——静默拿可能错的盘出判词。
        "warn": [f"A 盘：{w}" for w in (ba.warn or [])] +
                [f"B 盘：{w}" for w in (bb.warn or [])],
        # R233u（R53-P1-1）：one_liner 盐键接线——此前 day_zhi_* 恒 None，
        # 同桶所有 CP 抽到同一句判词。
        "day_zhi_a": h.day_zhi_a, "day_zhi_b": h.day_zhi_b,
        "day_zhi_rel": h.day_zhi_rel,
        # R3333（审-高3）：害/刑/破旗进 h_dict——voice 硬伤与分数同口径。
        "year_harm": h.year_harm, "year_xing": h.year_xing,
        "year_break": h.year_break,
        "day_harm": h.day_harm, "day_xing": h.day_xing,
        "day_break": h.day_break,
        "nayin_a": h.nayin_a, "nayin_b": h.nayin_b, "nayin_rel": h.nayin_rel,
        "year_zhi_rel": h.year_zhi_rel,
        "year_zhi_a": h.year_zhi_a, "year_zhi_b": h.year_zhi_b,
        "clash": h.clash, "combine": h.combine,
        "day_wx_a": h.day_wx_a, "day_wx_b": h.day_wx_b,
        "day_wx_sheng": h.day_wx_sheng,
        "day_wx_same": h.day_wx_same,   # R230a-7（R13-P0-2）：同五行比和
        "peach_a": h.peach_a, "peach_b": h.peach_b, "peach_same": h.peach_same,
        # R204b（D-257b）：天干五合 + 日主十神互见（yinyuan skill 融入）
        "gan_he": h.gan_he, "gan_chong": h.gan_chong,
        "god_a_sees_b": h.god_a_sees_b, "god_b_sees_a": h.god_b_sees_a,
        "dayun_hits": dayun,
        "notes": h.notes,
        "render": h.render(),
        # R2349l（R73-P1-6）：合拍指数——定性坐标转确定性分数。
        # 基准 55，日支/年支冲合按权重加减，相生/比和/相克逐级，
        # 桃花同支、日干五合、十神互见小幅加分；钳 35–99。
        "match_score": _hehun_score(h),
        # R3152：问句进卡——warm 层对着用户问的那句给定向行。
        "question": req.question,
    }
    # R173：合拍指数视觉层与判词共用同一分档事实源。此前前端按
    # <60/60-84/85+ 另起阈值，和 warm 判词的 <45/硬伤/80+ 口径打架；
    # 35-99 是打分器的真实输出域，图形必须按这个域画，不能装成 0 起步。
    _mha = voice.hehun_match_assessment(h_dict)
    h_dict["match_band"] = _mha["key"]
    h_dict["match_band_label"] = _mha["label"]
    h_dict["match_scale"] = {"min": HEHUN_SCORE_MIN, "max": HEHUN_SCORE_MAX}
    h_dict["match_reasons"] = {
        "plus": _mha["plus"][:3],
        "minus": _mha["minus"][:3],
    }
    # R187b：人话视图 + AI 润色，均 additive（specs/005 US4 / specs/006）
    # R191b（B-014）：AI 段落改后台任务（D-251b），同 bazi。
    # R3313（审-P1-5）：邀请态下提交/读盘的是乙侧（受邀者）——
    # 「我/TA」的指称整体换向，服务端判词不再贴反身份。
    _rb = bool(getattr(req, "reader_is_b", False))
    _alab, _blab = ("TA", "我") if _rb else ("我", "TA")
    warm = voice.warm_hehun(h_dict, viewer=("b" if _rb else "a"))
    # R2349s（R84-P1-12）：时辰不详侧明示——此前前端静默预填 10 点，
    # 「TA 的时辰」常被默认值冒充。
    _unk = [(_alab if req.a_hour_known is False else None),
            (_blab if req.b_hour_known is False else None)]
    _unk = [s for s in _unk if s]
    # R3206：农历换算明示——生日按农历换算成公历排的盘。
    _lun = [(_alab if req.a_calendar == "lunar" else None),
            (_blab if req.b_calendar == "lunar" else None)]
    _lun = [s for s in _lun if s]
    if _lun:
        warm["reply"] = [f"{'和'.join(_lun)}的生日按农历换算的。"
                         "换成公历排的盘，结果不受影响。"] + list(
                             warm.get("reply") or [])
    if _unk:
        warm["reply"] = [f"{'和'.join(_unk)}的时辰没填。"
                         "主线按年/月/日三柱看，不拿占位午时当依据。"
                         ] + list(warm.get("reply") or [])
    if _safety and _safety.get("kind") == "major":
        safety_mod.soften_major_warm(warm)
    ai_polish = None
    ai_task_id = llm_polish.spawn_ai_task(
        llm_polish.facts_hehun(h_dict, warm,
                               gender_a=req.a_gender, gender_b=req.b_gender))
    out = {
        **h_dict,
        "warm": warm,
        "ai_polish": ai_polish,
        # R230z（R36-P1-2）：昵称不进响应（selftest 钉死响应键集）——
        # 前端本地注入；存进台账的 result 副本带昵称供复看。
        # C-003：交叉引用——合婚结果页增加星座配对维度
        # R220b：按双方出生月日取真实太阳星座（原来用日支，配对结论是假的）
        # R3340（审-P1）：判座用换算后的公历坐标——农历输入下
        # req.a_*/b_* 是农历值，直接判座错座且配对判词整体翻转。
        "cross_ref": _cross_ref_hehun(ba, bb,
                                     (_ay, _am, _ad,
                                      (req.a_hour if req.a_hour_known is not False
                                       else None)),
                                     (_by, _bm, _bd,
                                      (req.b_hour if req.b_hour_known is not False
                                       else None))),
        **({"ai_task_id": ai_task_id} if ai_task_id else {}),
        **({"safety": _safety} if _safety else {}),
    }
    # R230z（R36-P1-1）：合婚进台账；name 用昵称对（缺省 我 × TA）
    _an, _bn = req.a_name or "我", req.b_name or "TA"
    paipan_history.save_async({
        "a_year": req.a_year, "a_month": req.a_month, "a_day": req.a_day,
        "a_hour": req.a_hour, "a_gender": req.a_gender,
        "b_year": req.b_year, "b_month": req.b_month, "b_day": req.b_day,
        "b_hour": req.b_hour, "b_gender": req.b_gender,
        "a_name": req.a_name, "b_name": req.b_name,
    }, {**out, "a_name": req.a_name, "b_name": req.b_name},
       rtype="hehun", name=f"{_an} × {_bn}")
    # R3124b：判词升格信道用结果 ref
    out["result_ref"] = _stash_result("hehun", out)
    return out


def qiming(req) -> dict:
    """五行起名：八字 → 五行缺行 → 古籍典故取名 + 候选字（R217a 重构）。"""
    req.validate_ranges()
    # R229x（R7 审计 #3）：打包漏带 classical_names.json 时典故库静默
    # 为空、起名返回 0 候选——显式报错让用户知道缺资源，而非空结果。
    # 注意放 try 外：except Exception 会把 ComputeError 包成「起名计算失败」。
    from guji import classical_names
    if not classical_names._CLASSICAL_DB:
        raise ComputeError("起名的典故库没装进来，"
                           "重新下载完整版本试试")
    # R3206：农历生日——与 bazi 同走 resolve_birth 换算。
    _qy, _qm, _qd = resolve_birth(req)
    try:
        out = classical_names.generate_classical_names(
            surname=req.surname, year=_qy, month=_qm,
            day=_qd, hour=req.hour, gender=req.gender,
            top_n=min(max(req.top_n, 1), 100),
            seed=req.seed, style=getattr(req, "style", "all"),
            avoid_chars=getattr(req, "avoid_chars", "") or "",
            hour_known=(getattr(req, "hour_known", True) is not False))
    except Exception as exc:
        raise ValidationError(f"起名计算失败：{_friendly_calc_err(exc)}") from exc
    ai_polish = None
    # R233j（R46-P1）：copy_bank.qiming_one_liners 死池接线——按
    # 姓氏+日柱确定性抽一条暖句当卡面 hook（同输入同输出）。
    _ql = _COPY_BANK.get("qiming_one_liners") or []
    if _ql:
        out["one_liner"] = _pick(_ql, req.surname,
                                 (out.get("bazi") or {}).get("render", ""), "qm")
    # R233w（R53-P3-3）：起名补 warm 层——其余功能都有 warm.reply 多行，
    # 起名 LLM 挂了只剩裸名单。
    out["warm"] = voice.warm_qiming(out, req.surname, req.gender)
    # R2349s（R84-P1-12）：时辰留空明示——不再静默按预填 12 点排。
    if getattr(req, "hour_known", True) is False:
        _qb = _unknown_hour_term_boundary(_qy, _qm, _qd, req.gender)
        if _qb:
            if _qb not in out.setdefault("warn", []):
                out["warn"].append(_qb)
            out["warm"]["reply"] = ["没填时辰：五行分布只按年/月/日三柱看；"
                                    "但这天正逢交节，年月柱要补时辰后才能定。"] + list(
                                        out["warm"].get("reply") or [])
        else:
            out["warm"]["reply"] = ["没填时辰：五行分布只按年/月/日三柱看，"
                                    "名字照挑。"] + list(
                                        out["warm"].get("reply") or [])
    if req.calendar_type == "lunar":   # R3206：农历换算明示
        out["warm"]["reply"] = ["填的是农历生日：已换算成公历排的盘。"] + list(
            out["warm"].get("reply") or [])
    ai_task_id = llm_polish.spawn_ai_task(
        llm_polish.facts_qiming(out, req.gender, warm=out["warm"]))
    out["ai_polish"] = ai_polish
    # R220b：交叉引用铺到起名——太阳星座气质给挑名字一个参考角度
    # R3340（审-P1）：判座用换算后公历坐标+年+时辰走节气精判——
    # 此前拿 req.month/day 原值（农历输入下是农历月日）且函数只
    # 吃 (m,d) 走民用粗表，与同响应 bazi 精判口径一页两分叉。
    out["cross_ref"] = _cross_ref_qiming(
        _qm, _qd, year=_qy,
        hour=(req.hour if getattr(req, "hour_known", True) is not False else None))
    if ai_task_id:
        out["ai_task_id"] = ai_task_id
    # R230z（R36-P1-1）：起名进台账（原来只有 bazi 落库）
    paipan_history.save_async({
        "surname": req.surname, "year": req.year, "month": req.month,
        "day": req.day, "hour": req.hour, "gender": req.gender,
        "seed": req.seed, "style": req.style,
    }, out, rtype="qiming", name=f"起名 · {req.surname}×")
    # R3124b：判词升格信道用结果 ref
    out["result_ref"] = _stash_result("qiming", out)
    return out


def xingzuo(date_str: str | None = None, *, focus_sign: str = "") -> dict:
    """十二宫日运（004 M2 T2.3）：当日日支查宫 + 12 宫一句话 + 语料锚点。

    纯坐标 + 写死文案 + 真实引文锚点（fixture 逐字命中，判据 10/11）。
    focus_sign 只接星座名作展示/AI 个性化焦点，不接收生日本体。
    """
    if date_str is not None:
        try:
            _parsed = date.fromisoformat(date_str)
        except ValueError:
            raise ValidationError(
                "日期没看懂，照着 2026-01-01 这样填试试") from None
        # R2506（审-F3）：与 _parse_iso_date 同口径——Py3.11+
        # fromisoformat 放宽的非规范形（20260101 等）拒掉。
        if _parsed.isoformat() != date_str:
            raise ValidationError(
                "日期没看懂，照着 2026-01-01 这样填试试")
        # R228b：星历表有覆盖区间——极值年份（如 9999）会一路炸进
        # bazi_compute 报 ValueError → 未映射 500。边界即拒为 400。
        if not (YEAR_LO <= _parsed.year <= YEAR_HI):
            raise ValidationError(
                f"年份要在 {YEAR_LO}–{YEAR_HI} 之间")
    d = date.fromisoformat(date_str) if date_str else _today_cn()
    b = bazi_compute(d.year, d.month, d.day, 12, "男")
    out = xingzuo_mod.daily_horoscope(b.day)
    out["date"] = d.isoformat()
    # R217：客户端只上送星座名作焦点（不发生日）；非法值静默忽略，
    # 不影响十二宫日运本体的可用性。
    _focus = str(focus_sign or "").strip().removesuffix("座")
    if _focus in xingzuo_mod.SIGNS:
        out["focus_sign"] = _focus
    # R3150b：值宫卡接入 result_ref 快照——照「今天 XX 座当班」聊时
    # 小满手里有同一张卡的坐标+文案，不是泛泛的星运腔。
    out["result_ref"] = _stash_result("xingzuo", out)
    # R3193：星座日运接 AI 解读块——此前是唯一无 polish 的卡面。
    # GET 端点爬虫/预览器可达——独立小桶不占全局「ai」额度（照
    # xzmatch 同型先例 R3157）。
    _xz_tid = llm_polish.spawn_ai_task(
        llm_polish.facts_xingzuo(out), "今天星座日运",
        rate_key="ai_social", rate_limit=15)
    if _xz_tid:
        out["ai_task_id"] = _xz_tid
    return out


# R219b（P0-4 用户裁决）：history_list / history_detail / history_delete 三个
# 服务函数随「我的解读」历史记录功能整体删除。用户原话：不记录，浪费内存，
# 后续会建用户隔离数据库。guji.history 模块本体保留（未删文件）——闸门脚本
# 与探针仍 import 它做清理判据，删模块会连带打断审查轨领土的判据本体。


# ---------------------------------------------------------------------------
# 读书域：检索 / 定位 / 比对 / 研究 / 书目 / 线程 / 读书视图
# ---------------------------------------------------------------------------


def search(q: str, *, layer: str | None = None, work: str | None = None,
           genre: str | None = None, scheme: str | None = None,
           limit: int = 10) -> dict:
    q = _require_q(q, what="查询词不能为空，想找某个具体段落请用「定位」页")
    # R230s（R30-#9）：limit<=0 此前静默钳成 1——如实 400。
    if limit < 1:
        raise ValidationError("条数至少填 1，最多能取 50 条")
    limit = min(limit, 50)
    with deps.corpus() as c:
        # R230a-33（R14-P3-6）：scheme 与 addr 同纪律——未知值 400 而非静默零命中。
        if scheme is not None and scheme not in deps.SCHEME_LABELS:
            raise ValidationError(
                f"这种编址方式不支持，可选：{' / '.join(deps.SCHEME_NAMES.values())}")
        # 'none' 哨兵原样下传，由 Corpus._search_where 翻成 IS NULL。
        # R230r（R30-#11）：过滤参数拼错/不存在时如实 400——work=NOSUCH
        # 此前静默 200 零命中，看起来像「语料里没有这个词」。
        if work and not c.db.execute(
                "SELECT 1 FROM work WHERE id=?", (work,)).fetchone():
            raise ValidationError(f"这本书库里暂时没有（{work}），先去书目页翻翻")
        if layer and not c.db.execute(
                "SELECT 1 FROM unit WHERE layer=? LIMIT 1",
                (layer,)).fetchone():
            raise ValidationError(f"这个分类库里没有（{layer}），换一个试试")
        # R2502：genre 此前是唯一不进存在性校验的过滤——拼错类别静默
        # 零命中，像「语料里没有这个词」。与 work/layer 同口径如实 400。
        if genre and not c.db.execute(
                "SELECT 1 FROM work WHERE genre=? LIMIT 1",
                (genre,)).fetchone():
            raise ValidationError(f"这个类别库里没有（{genre}），先去书目页翻翻")
        kw = dict(layer=layer, work_id=work, genre=genre, scheme=scheme)
        hits = c.search(q, limit=limit, **kw)
        hint = None
        q2 = s2t_retry(q)
        extra: list = []
        shown_extra = 0
        if q2 != q:
            # R2400（R125-P1-2）：此前只在「零命中」时才按繁体重试——
            # 简体有部分命中时繁体形静默缺席（「无为」10 条 vs
            # 「無為」165 条），属误导性输出。现在两形并查、按
            # (work_id,text) 去重合并。
            hits2 = c.search(q2, limit=limit, **kw)
            if not hits:
                if hits2:
                    hits = hits2
                    # R2523（审-SV-1）：全量出自 q2——展示数计入
                    # shown_extra 而非 shown_q，否则 total = len+count2
                    # 把同批命中数两遍（实测 100 条命中报 110）。
                    shown_extra = len(hits2)
                    hint = f"已按繁体重试「{q2}」"
            elif hits2:
                seen = {(h.work_id, h.text) for h in hits}
                extra = [h for h in hits2
                         if (h.work_id, h.text) not in seen]
                if extra:
                    # R126-P1-7：简体装满上限时 extra 全被 [:limit] 切掉、
                    # hint 却谎称「已附」——简体侧让出名额给繁体，放不下的
                    # 如实写进 hint。
                    shown_extra = min(len(extra), max(3, limit // 3))
                    hits = (hits[:limit - shown_extra]
                            + extra[:shown_extra])
                    hint = f"已附繁体「{q2}」命中 {shown_extra} 条"
                    if len(extra) > shown_extra:
                        hint += (f"（另有 {len(extra) - shown_extra} 条"
                                 f"因上限没展示，想全看请直接搜「{q2}」）")
        # R3305（审-P1-1/P2-4）：两个披露缺口——
        # ① q 含一对多歧义字（刻意不收映射表）时简体侧可能漏命中，
        #    有命中也如实提醒「换繁体再查一次会更全」；
        # ② 零命中此前裸回，没有「语料范围+下一步出路」的引导
        #    （concept 已这么做，search 口径对齐）。
        _amb = [ch for ch in q if ch in AMBIG_S2T_CHARS]
        if hint is None and _amb:
            hint = (f"「{_amb[0]}」这类字简繁写法不止一种，本库以繁体为主"
                    f"——想查全可换繁体写法再搜一次")
        # total = 展示数 + 各形未展示的余量（两形的并集无法精确计数——
        # 窗口外的交集不可知，按各形总数直加，配合 hint 的分形口径）。
        shown_q = len(hits) - shown_extra
        total = len(hits) \
            + max(0, c.search_count(q, **kw) - shown_q) \
            + (max(0, c.search_count(q2, **kw) - shown_extra)
               if q2 != q else 0)
        if total == 0 and hint is None:
            hint = ("这库主要是周易、术数一类古籍——换个写法（或繁体）、"
                    "缩短词组再试试，也可以去「定位」按章回翻")
        return {"query": q, "count": len(hits), "total": total,
                "truncated": total > len(hits), "hint": hint,
                "hits": [hit_dict(h) for h in hits]}


def addr(scheme: str = "zhouyi", *, gua: int | None = None,
         yao: str | None = None, layer: str | None = None,
         addr_name: str | None = None, addr1: int | None = None,
         addr2: str | None = None, limit: int = 20,
         work: str | None = None) -> dict:
    """地址定位。scheme 显式声明，杜绝 Psalms-99 == 卦99 类跨体系碰撞（D-005）。"""
    if scheme not in deps.SCHEME_LABELS:
        raise ValidationError(
            f"这种编址方式不支持，可选：{' / '.join(deps.SCHEME_NAMES.values())}")
    if limit < 1:
        raise ValidationError("条数至少填 1，最多能取 100 条")
    limit = min(limit, 100)
    # R230s（R30-#14）：与所选 scheme 不相干的参数如实披露，不静默吞。
    if scheme == "zhouyi":
        _ignored = [n for n, v in (("addr_name", addr_name),
                                   ("addr1", addr1), ("addr2", addr2),
                                   ("work", work))
                    if v is not None]
    else:
        _ignored = [n for n, v in (("gua", gua), ("yao", yao))
                    if v is not None]
    hint = (f"你传的 {'/'.join(_ignored)} 这项在{deps.SCHEME_NAMES.get(scheme, scheme)}用不上，帮你忽略了"
            if _ignored else None)
    with deps.corpus() as c:
        # R2517（审-P2-3）：与 search 同纪律——过滤参数拼错/不存在如实
        # 400，此前静默零命中像「库里没有这条地址」。只查输入侧参数的
        # 全局存在性（typo 检测）；合法组合为空仍回 200 空集。
        # R3241：addr2/addr_name 单列无覆盖索引，原 LIMIT 1 是整索引扫
        # 5.6ms——has_value 用按库指纹缓存的 distinct 集等价判定。
        # R3305（审-P2-1）：typo 门此前用全局 DISTINCT——bcv 的节号
        # 会让 zhouyi 的爻校验误放行（跨 scheme 污染）。按 scheme 分桶。
        # work 参数存在性（typo 门同纪律——拼错书名静默零命中像「没这本书」）。
        if work is not None and not c.db.execute(
                "SELECT 1 FROM work WHERE id=? LIMIT 1",
                (work,)).fetchone():
            raise ValidationError(f"这本书库里没有（{work}），先去书目页翻翻")
        for _col, _v, _lbl in (
                ("layer", layer, "这个分类"),
                ("addr_name", addr_name, "这个地址名"),
                ("addr2", addr2 if scheme != "zhouyi" else yao,
                 "这个爻/小节")):
            if _v is not None and not c.has_value(
                    _col, _v,
                    scheme=None if _col == "layer" else
                    (scheme if scheme != "none" else "none")):
                # R3369（审-P1-2）：bcv 卷名是英文原名——填「创世记」
                # 报「库里没有」不指路等于把答案藏一半，点名用英文。
                if _col == "addr_name" and scheme == "bcv":
                    raise ValidationError(
                        f"这卷库里没有（{_v}）——卷名要用英文原名，"
                        "比如 Genesis、Exodus")
                raise ValidationError(
                    f"{_lbl}库里没有（{_v}），换一个试试")
        if scheme == "zhouyi":
            if gua is None:
                raise ValidationError("用周易定位得给个卦号（1–64）")
            # R230a-33（R14-P3-6）：gua=99 此前 200 空集——与 compare 同判 400。
            if not (1 <= gua <= 64):
                raise ValidationError("卦号填 1 到 64")
            hits = c.at_address(gua, yao, layer=layer, limit=limit)
            # R230r（R30-#6）：披露总量——默认 limit=20 只回前 20 条时，
            # 此前用户以为该卦只有 20 条材料。
            _w = "addr1=? AND scheme='zhouyi'"
            _p: list = [gua]
            if yao:
                _w += " AND addr2=?"; _p.append(yao)
            if layer:
                _w += " AND layer=?"; _p.append(layer)
            total = c.db.execute(f"SELECT count(*) n FROM unit u WHERE {_w}",
                                 _p).fetchone()["n"]
        else:
            # R230s（R30-#13）：yilin 候数与 zhouyi 同纪律 1–64 越界 400；
            # bcv/booksec/play/euclid 的 addr1 上界随卷/书目而异，无法
            # 全局校验——超界仍回空集（不算差异，算没那个地址）。
            if scheme == "yilin" and addr1 is not None \
                    and not (1 <= addr1 <= 64):
                raise ValidationError("易林候序填 1 到 64（六十四候）")
            # R3305（审-P1-2）：bcv 的 addr1 是书内章号，缺 addr_name
            # 会把几十卷同号章揉成一页；booksec 各书卷号互撞（addr_name
            # 恒 NULL，区分靠 work_id）——如实拒绝，与 bookstudy.chapter
            # 同口径。
            if scheme == "bcv" and addr1 is not None \
                    and addr_name is None:
                raise ValidationError(
                    "章号是按每卷算的，得再给卷名（比如 Genesis）——"
                    "不然几十卷的同号章会揉到一页")
            if scheme == "booksec" and addr1 is not None \
                    and work is None:
                raise ValidationError(
                    "卷号是按每本书算的，得再给书名（work 参数，"
                    "比如 herodotus）——不然几本书的同号卷会揉到一页")
            hits = c.at_scheme(None if scheme == "none" else scheme,
                               addr_name=addr_name, addr1=addr1,
                               addr2=addr2, layer=layer, limit=limit,
                               work_id=work)
            _sn = None if scheme == "none" else scheme
            _w = "scheme IS NULL" if _sn is None else "scheme = ?"
            _p = [] if _sn is None else [_sn]
            for col, val in (("addr_name", addr_name), ("addr1", addr1),
                             ("addr2", addr2), ("layer", layer),
                             ("work_id", work)):
                if val is not None:
                    _w += f" AND {col} = ?"; _p.append(val)
            total = c.db.execute(f"SELECT count(*) n FROM unit u WHERE {_w}",
                                 _p).fetchone()["n"]
            # R3369（审-低-5）：bcv/booksec 的章/卷号上界随卷而异——
            # 0 命中时把「这卷只到 N 章」说出来，不再像没那条地址。
            if not hits and addr1 is not None and scheme in (
                    "bcv", "booksec", "play", "euclid"):
                _bw = "scheme=? AND addr1 IS NOT NULL"
                _bp: list = [scheme]
                if addr_name is not None:
                    _bw += " AND addr_name=?"; _bp.append(addr_name)
                if work is not None:
                    _bw += " AND work_id=?"; _bp.append(work)
                _mx = c.db.execute(
                    f"SELECT max(addr1) m FROM unit WHERE {_bw}",
                    _bp).fetchone()["m"]
                if _mx is not None and addr1 > _mx:
                    _note = (f"这一卷只到 {_mx}，你要的第 {addr1} 章"
                             "超界了")
                    hint = (hint + "；" + _note) if hint else _note
        return {"scheme": scheme, "count": len(hits), "total": total,
                "truncated": total > len(hits), "hint": hint,
                "hits": [hit_dict(h) for h in hits]}


def compare(gua: int, yao: str = "九三", layer: str = "經",
            allow_damaged: bool = False) -> dict:
    """跨版本同址比对 + 差异摘要（复用 compare.compare_address）。"""
    if not (1 <= gua <= 64):
        raise ValidationError("卦号填 1 到 64")
    with deps.corpus() as c:
        # R3305（审-P3）：compare 的 yao 此前无 typo 门——「二九」「abc」
        # 200 no_witness（合法但无比对材料）而不是 400 报错，与 /api/addr
        # 口径不一。同闸复用。
        if yao and not c.has_value("addr2", yao, scheme="zhouyi"):
            raise ValidationError(
                "爻名库里没有（{}）——写法是 初九/九二/上九 这类".format(yao))
        # R3369（审-P2-1）：compare 漏 layer typo 门——层名写错回
        # 200 no_witness，把「层名拼错」谎报成「这个地址没材料」。
        if layer and not c.has_value("layer", layer):
            raise ValidationError(
                f"这个分类库里没有（{layer}），换一个试试")
        cmp = compare_address(c, gua, yao, layer=layer,
                              allow_damaged=allow_damaged)
        return {
            "addr": cmp.addr,
            "reference": cmp.reference,
            "agree": cmp.agree,
            # R230r（R30-#7）：无见证时 agree=not evidential() 恒 False，
            # 前端渲染「存在差异」+「无差异发现」自相矛盾——单开字段披露
            # 「没找到可比对的材料」这个第三态。
            "no_witness": not cmp.witnesses,
            "counts": cmp.counts(),
            "witnesses": cmp.witnesses,
            "citations": cmp.citations,
            "commentary": cmp.commentary,
            # R230a-29（R14-P0-1）：受损见证披露不放行
            "flagged": cmp.flagged,
            "findings": [{
                "kind": f.kind, "at": f.at, "base": f.base,
                "others": f.others, "note": f.note, "base_id": f.base_id,
                "line": f.line(),
            } for f in cmp.findings],
        }


def deep_research(q: str, *, max_addresses: int = 3,
                  allow_damaged: bool = False) -> dict:
    """深度研究：检索→读地址→扩展的多轮循环，返回证据集 + 步骤链 + 差异摘要。"""
    q = _require_q(q)
    if not (1 <= max_addresses <= 6):
        raise ValidationError("一次最多读 6 条地址（最少 1 条），换个数再试")
    with deps.corpus() as c:
        r = research(c, q, max_addresses=max_addresses,
                     allow_damaged=allow_damaged)
        return {
            "question": r.question, "refused": r.refused, "reason": r.reason,
            "steps": r.step_dict(),
            "evidence": [hit_dict(h) for h in r.evidence],
            "flagged": [hit_dict(h) for h in r.flagged],
            "comparisons": r.comparisons,
        }


def ask(req) -> dict:
    """研究问答：deep_research 的证据集 + 确定性综合（不新增论断）。

    检索拒绝时不做综合（G7 不让解读层替语料编造）；引文由服务端从证据
    对象渲染，解读独立成 `interpretation` 字段。
    """
    q = _require_q(req.q)
    with deps.corpus() as c:
        r = research(c, q, max_addresses=req.max_addresses,
                     allow_damaged=req.allow_damaged)
        ev = [hit_dict(h) for h in r.evidence[:12]]
        resp = {
            "question": r.question, "refused": r.refused, "reason": r.reason,
            "steps": r.step_dict(),
            "evidence": ev,
            "evidence_citations": [h.citation() for h in r.evidence[:12]],
            "comparisons": r.comparisons,
            "interpretation": None,
        }
        if r.refused or not ev:
            return resp
        resp["interpretation"] = interpreter.interpret_research(
            q, ev, r.comparisons)
        return resp


def concept(q: str, per_work: int = 3) -> dict:
    """跨书概念研究：作品级普查 + 同址多见证地图。"""
    q = _require_q(q)
    with deps.corpus() as c:
        # R2400（R125-P1-2）：与 /api/search 同纪律——简体概念繁体形
        # 并查（「无为」普查 4 部 →「無為」21 部，此前后者静默缺席）。
        _pw, _note = _clamp_limit(per_work, 1, 10, "每书证据")
        r = concept_census(c, q, per_work=_pw, concept2=s2t_retry(q))
        if _note:
            r["limit_note"] = _note
        return r


def compare_works(work_a: str, work_b: str, q: str, per_work: int = 3) -> dict:
    """两书对照：两书 top 证据并排 + 层分布对照 + 同址命中地址。"""
    work_a, work_b = (work_a or "").strip(), (work_b or "").strip()
    if not work_a or not work_b:
        raise ValidationError("两本书的书号都得填上")
    # R230a-34（R14-P3-7）：同书对照无意义——全部行恒等，纯烧 IO。
    if work_a == work_b:
        raise ValidationError("对照需要两本不同的书")
    q = _require_q(q)
    with deps.corpus() as c:
        _pw, _note = _clamp_limit(per_work, 1, 10, "每书证据")
        r = research_compare_works(
            c, work_a, work_b, q,
            per_work=_pw,
            concept2=s2t_retry(q))
        if _note:
            r["limit_note"] = _note
        return r


def works() -> dict:
    """语料书目（Corpus.coverage + manifest 的 source 标记）。"""
    with deps.corpus() as c:
        rows = [dict(r) for r in c.coverage()]
    src = {}
    try:
        with open(deps.CORPUS_MANIFEST, encoding="utf-8") as f:
            man = json.load(f)
        # R230r（R30-#4）：manifest 没有 source 键——真实来源字段是
        # gutenberg_id / source_url；此前 47 部书全部标成 kanripo/内置，
        # Gutenberg 的 Bible/Euclid/Herodotus 也被误标。
        def _src_of(w):
            if w.get("source"):
                return w["source"]
            if w.get("gutenberg_id") or "gutenberg.org" in str(
                    w.get("source_url") or ""):
                return "gutenberg"
            return w.get("source_url") or None
        src = {w.get("id"): _src_of(w) for w in man.get("works", [])
               if w.get("id")}
    except (OSError, ValueError):
        src = {}
    for r in rows:
        r["source"] = src.get(r["id"]) or "kanripo/内置"
    return {"works": rows, "total": len(rows)}


_STALE_TTL = 60.0          # R2517（审-P3-11）：stats 每请求全树 os.walk
_stale_cache: dict = {"at": 0.0, "v": None}


def _corpus_index_stale() -> bool | None:
    """R230t（R31-P1-1）：corpus.db 比 data/raw 旧 = 索引过期。

    build_meta 记的是构建时刻；raw 文本之后被改动（修订/增量入库）不会
    回写 meta，唯一能信的对比是文件 mtime。raw 目录缺失/读取失败时
    返回 None（「不知道」，不谎报）。

    R2517（审-P3-11）：全目录树 os.walk 每请求一次太贵——60s 记忆窗，
    过期重扫；staleness 本身是天级概念，分钟级新鲜度足够。
    """
    _now = time.monotonic()
    if _now - _stale_cache["at"] < _STALE_TTL:
        return _stale_cache["v"]
    try:
        db_mtime = os.path.getmtime(deps.CORPUS_DB)
        newest = 0.0
        for base in (deps.RAW_DIR, deps.RAW_DIR + "_ext"):
            if not os.path.isdir(base):
                continue
            for dirpath, _dirs, files in os.walk(base):
                for fn in files:
                    if fn.endswith(".txt"):
                        newest = max(newest, os.path.getmtime(
                            os.path.join(dirpath, fn)))
        _stale_cache["v"] = (newest > db_mtime) if newest else None
    except OSError:
        _stale_cache["v"] = None
    _stale_cache["at"] = _now
    return _stale_cache["v"]


# R3239：stats 的语料派生三件套（c.stats 三次全扫 + layers GROUP BY +
# build_meta ≈ 18ms/请求）只在语料重建时变——按 (mtime_ns,size) 键控，
# 与 _stale_cache/_COVERAGE_CACHE 同模式；index_stale 另有 60s 窗。
_STATS_CACHE: dict = {"key": None, "v": None}


def stats() -> dict:
    try:
        _st = os.stat(deps.CORPUS_DB)
        _key = (_st.st_mtime_ns, _st.st_size)
    except OSError:
        _key = None
    if _key is not None and _STATS_CACHE["key"] == _key:
        base = _STATS_CACHE["v"]
    else:
        with deps.corpus() as c:
            base = {
                "stats": c.stats(),
                "layers": [dict(r) for r in c.db.execute(
                    "SELECT layer, count(*) n FROM unit GROUP BY layer "
                    "ORDER BY n DESC")],
                "meta": [dict(r) for r in c.db.execute(
                    "SELECT key, value FROM build_meta")],
            }
        if _key is not None:
            _STATS_CACHE["key"] = _key
            _STATS_CACHE["v"] = base
    return {**base,
            "schemes": deps.SCHEME_LABELS,
            "index_stale": _corpus_index_stale()}


def threads(status: str = "open", limit: int = 50) -> dict:
    """研究线程列表（G9：可恢复的研究线索）。

    R230r（R30-#8）：resume() LIMIT 50 曾静默截断——超 50 条 open 线程后
    更老的永久消失。披露 total/limit/truncated，并支持 PATCH 改状态
    （open/parked/closed，收起的线程不再占列表位）。
    R2500（R143-P1-3）：limit 参数（≤500）——备份导出/wipe 需要够到
    全部线程而非前 50。"""
    # R2349z（R96-P1-1）：status 过滤——收起的/聊完的不再从列表永久消失。
    if status not in ("open", "parked", "closed", "all"):
        raise ValidationError("线程列表只能按「进行中/先收起/已结束」筛")
    # R2502：limit=0 此前被 `or 50` 静默改 50——与 search/addr 的
    # limit<1→400 口径不一致。None 才走默认，显式 0/负如实拒。
    limit = 50 if limit is None else int(limit)
    if not 1 <= limit <= 500:
        raise ValidationError("条数要在 1-500 之间")
    with deps.knowledge() as kb:
        # R2502：resume() 内置 LIMIT 50 让 [:limit] 恒 False——limit>50
        # 时行数被截却报 truncated:false，备份导出静默丢线程。下推给 SQL。
        rows = kb.resume(status, limit)
        if status == "all":
            total = kb.db.execute(
                "SELECT count(*) n FROM thread").fetchone()["n"]
        else:
            total = kb.db.execute(
                "SELECT count(*) n FROM thread WHERE status=?",
                (status,)).fetchone()["n"]
        return {"threads": [dict(r) for r in rows], "stats": kb.stats(),
                "total": total, "limit": limit, "truncated": total > limit}


def threads_clear_all() -> dict:
    """R2500（R143-P1-3/P2-4）：「忘掉我的数据」全量清线程+手记——
    前端逐条 DELETE 只够到前 50 条，且 claims 原文留库；这里一次清
    全表（threads/turns/derived/evidence/fts）。"""
    with deps.knowledge() as kb:
        return {"deleted": kb.delete_all_threads()}


def thread_set_status(tid: int, status: str) -> dict:
    """改线程状态（R230r / R30-#8：schema 早有 open/parked/closed CHECK，
    但没有任何写入路径能到 closed/parked）。"""
    if status not in ("open", "parked", "closed"):
        raise ValidationError("这条线程只能改成「进行中」「先收起」或「已结束」")
    with deps.knowledge() as kb:
        row = kb.db.execute(
            "SELECT id FROM thread WHERE id=?", (tid,)).fetchone()
        if row is None:
            raise NotFoundError("这条线程没找到，可能还没聊过")
        kb.db.execute("UPDATE thread SET status=? WHERE id=?",
                      (status, tid))
        kb.db.commit()
        return {"id": tid, "status": status}


def thread_detail(tid: int) -> dict:
    """单条线程：transcript + derived claims + 证据回查。"""
    with deps.knowledge() as kb:
        turns = [dict(r) for r in kb.thread_transcript(tid)]
        if not turns:
            # R2500（R143-P2-6/G1）：0 轮线程是存在的（import_threads
            # 可产出空 turns 线程）——之前 404 让导出端整线丢弃、备份
            # 循环每轮悄悄掉一批。线程存在但 0 轮 → 空 transcript +
            # 照常带 claims；只有线程真不存在才 404。
            row = kb.db.execute(
                "SELECT 1 FROM thread WHERE id=?", (tid,)).fetchone()
            if not row:
                raise NotFoundError("这条线程没找到，可能还没聊过")
        claims = []
        _claim_ids: list[int] = []
        # R2523（审-SV-2）：原逐 claim kb.get()——每条 2 次往返
        # （derived+evidence 各一查），N 条 = 1+2N。改为两条批量查、
        # Python 侧按 derived_id 归组（与 verify() 同款 IN 模式）。
        _drows = kb.db.execute(
            "SELECT * FROM derived WHERE thread_id=? ORDER BY id",
            (tid,)).fetchall()
        _ev_by_did: dict[int, list] = {}
        if _drows:
            _evph = ",".join("?" * len(_drows))
            for _x in kb.db.execute(
                    f"SELECT * FROM evidence WHERE derived_id IN ({_evph})"
                    " ORDER BY id",
                    tuple(r["id"] for r in _drows)):
                _ev_by_did.setdefault(_x["derived_id"], []).append(_x)
        for r in _drows:
            _claim_ids.append(r["id"])
            claims.append({
                "id": r["id"], "kind": r["kind"], "claim": r["claim"],
                "method": r["method"], "confidence": r["confidence"],
                "created_at": r["created_at"],
                "evidence": [{
                    "role": e["role"], "work_id": e["work_id"],
                    "file": e["file"], "page_anchor": e["page_anchor"],
                    "scheme": e["scheme"], "addr1": e["addr1"],
                    "addr2": e["addr2"], "quote": e["quote"],
                } for e in _ev_by_did.get(r["id"], [])],
            })
        return {"turns": turns, "claims": claims,
                # R8 P2-4：verify 从全表 evidence 收敛到本线程 claims
                "verify": kb.verify(deps.RAW_DIR, derived_ids=_claim_ids)}


def claims(orphaned: bool | None = None, limit: int = 50) -> dict:
    """R3347（审-P2）：研究手记（derived claims）列表端点——删线程时
    claims 解绑保留（thread_id→NULL）此前无任何列表入口，手记写了就
    沉库看不见。orphaned=true 只列孤儿（删过线程的遗留），false 只列
    在册线程的，省略全列。返回 claims + n_total 截断披露。"""
    if limit < 1 or limit > 200:
        raise ValidationError("条数填 1 到 200")
    with deps.knowledge() as kb:
        where, params = "", []
        if orphaned is True:
            where, params = " WHERE d.thread_id IS NULL", []
        elif orphaned is False:
            where, params = " WHERE d.thread_id IS NOT NULL", []
        n_total = kb.db.execute(
            f"SELECT count(*) c FROM derived d{where}", params
        ).fetchone()["c"]
        rows = kb.db.execute(
            "SELECT d.id, d.kind, d.claim, d.method, d.confidence, "
            "d.thread_id, d.created_at, "
            "(SELECT count(*) FROM evidence e WHERE e.derived_id=d.id) ev "
            f"FROM derived d{where} ORDER BY d.id DESC LIMIT ?",
            params + [limit]).fetchall()
        return {
            "claims": [{
                "id": r["id"], "kind": r["kind"], "claim": r["claim"],
                "method": r["method"], "confidence": r["confidence"],
                "thread_id": r["thread_id"],
                "orphaned": r["thread_id"] is None,
                "created_at": r["created_at"],
                "n_evidence": r["ev"],
            } for r in rows],
            "n_total": n_total, "has_more": n_total > len(rows),
        }


def _drop_thread(kb, tid: int) -> None:
    """尽力删除新建空壳线程（R19-P2-2）：ENOSPC 等故障下补偿删除本身
    也可能失败——吞掉，让原始异常继续走 errors.py 的 503 人话。"""
    try:
        kb.db.execute("DELETE FROM turn WHERE thread_id=?", (tid,))
        kb.db.execute("DELETE FROM thread WHERE id=?", (tid,))
        kb.db.commit()
    except Exception:
        pass


def thread_delete(tid: int) -> dict:
    """删除一条研究线程（R230q / R28-P1-1b：此前没有任何删除入口，
    连按 Enter 刷出的空壳线程永久堆在列表里）。

    turns 随删；已产生的 derived claims 解绑保留（thread_id→NULL）——
    claims 是不可再生的研究笔记，线程消失不该连坐；contentless
    derived_fts 也因此不用碰删除路径。"""
    with deps.knowledge() as kb:
        row = kb.db.execute(
            "SELECT id FROM thread WHERE id=?", (tid,)).fetchone()
        if row is None:
            raise NotFoundError("这条线程没找到，可能已经删了")
        kb.db.execute("DELETE FROM turn WHERE thread_id=?", (tid,))
        kb.db.execute(
            "UPDATE derived SET thread_id=NULL WHERE thread_id=?", (tid,))
        kb.db.execute("DELETE FROM thread WHERE id=?", (tid,))
        kb.db.commit()
        return {"deleted": tid}


def thread_record(req) -> dict:
    """写入一条 derived claim（G8 纪律：断言型 kind 必须带证据）。

    R228s（线程创建语义修复）：thread_id 缺席时自动开新线程并把 claim
    绑上去——此前不落 thread_id 的 claim 是孤儿行，GET /api/threads 只列
    thread 表，前端「新建线程」按钮创建了永远不出现在列表里的幽灵 claim。
    """
    from guji.knowledge import ASSERTING, Evidence

    # R229n（R6-#2）：先校验后开线程——此前 open_thread/add_turn 各自
    # commit 落库后 record() 才校验 kind 抛 400，留下永不回收的孤儿
    # thread+turn（selftest kind=bogus 用例实测留行）。
    # R2349z（R96-P0-1）：'note' 用户手记——非断言，G8 放行无证据。
    if req.kind not in ASSERTING + ("refusal", "note"):
        raise ValidationError("这条记录没存上：内容不在支持的范围里")
    if req.kind in ASSERTING and not req.evidence:
        raise ValidationError("这条记录没存上：断言型记录得带至少一条证据")
    # R230a-31（R14-P2-3）：role 非法会拖到 record() 撞 CHECK 才 400，此时
    # open_thread/add_turn 已 commit——孤儿线程先在校验层拦死。
    for e in req.evidence:
        if e.role not in ("supports", "contradicts", "context"):
            raise ValidationError(
                "证据只能标成「支持」「反驳」或「背景」")

    with deps.knowledge() as kb:
        tid = req.thread_id
        created_tid = None   # R230g（R19-P2-2）：本次调用新开的线程，
        # R3369（审-P1-3）：备份回灌的孤儿手记——orphan=true 时如实
        # 落 thread_id=NULL，不为它硬开空线程。
        if tid is None and not req.orphan:      # 后续步骤失败时要连带删掉（ENOSPC 实测留空壳）
            topic = (req.topic or req.claim[:50] or "新线程").strip()[:100]
            try:
                tid = created_tid = kb.open_thread(topic)
                kb.add_turn(tid, "user", "开题：" + topic)
            except Exception:
                # R230i（R21-P1-7）：add_turn 失败时 open_thread 已
                # commit——同样补偿删除，不留孤儿 thread 行。
                if created_tid is not None:
                    _drop_thread(kb, created_tid)
                raise
        elif tid is not None:
            # R230r（R30-#17）：绑到不存在的线程此前拖到 record() 撞 FK
            # →「类型或内容不合规」误导文案。存在性检查后如实 404。
            # R3369（审-P1-3）：orphan 通道 tid=None 不进存在性检查。
            if not kb.db.execute("SELECT 1 FROM thread WHERE id=?",
                                 (tid,)).fetchone():
                raise NotFoundError("这条线程没找到，可能还没聊过")
        ev = [Evidence(work_id=e.work_id, file=e.file,
                       raw_start=e.raw_start if e.raw_start is not None else -1,
                       raw_end=e.raw_end if e.raw_end is not None else -1,
                       quote=e.quote, page_anchor=e.page_anchor,
                       scheme=e.scheme, addr1=e.addr1, addr2=e.addr2,
                       role=e.role)
              for e in req.evidence]
        # R3369（审-P1-3）：孤儿回灌去重——同一 claim+method 已落则
        # 幂等返回既有 id，重灌不翻倍。
        if tid is None and req.orphan:
            _dup = kb.db.execute(
                "SELECT id FROM derived WHERE claim=? AND method=? "
                "AND thread_id IS NULL LIMIT 1",
                (req.claim, req.method)).fetchone()
            if _dup:
                return {"recorded": _dup["id"], "duplicated": True}
        try:
            did = kb.record(req.kind, req.claim, req.method, ev,
                            confidence=req.confidence, thread_id=tid)
        except (ValueError, sqlite3.IntegrityError) as exc:
            # 非法 kind 触发 DB CHECK 约束的 IntegrityError；与其余端点
            # 「非法参数 → 400」纪律一致（R159b/D-205b）。
            # R228j：不把 sqlite 原文（"CHECK constraint failed: ..."）吐给用户，
            # 内部约束名属实现细节——翻成中文人话。
            if created_tid is not None:
                _drop_thread(kb, created_tid)
            raise ValidationError("这条没存上：格式不对，检查一下再试") from exc
        except Exception:
            # R230g（R19-P2-2）：盘满/OperationalError 等底层失败同样
            # 把本调用新开的空壳线程清掉，再把异常交给 errors.py 翻 503。
            if created_tid is not None:
                _drop_thread(kb, created_tid)
            raise
        row = kb.db.execute("SELECT thread_id FROM derived WHERE id = ?",
                            (did,)).fetchone()
        return {"derived_id": did,
                "thread_id": row["thread_id"] if row else None,
                "kind": req.kind, "claim": req.claim[:120],
                "n_evidence": len(ev)}


def book_structure(work_id: str, sample_chars: int = 60) -> dict:
    from guji.bookstudy import structure

    work_id = (work_id or "").strip()
    if not work_id:
        raise ValidationError("书号不能为空")
    with deps.corpus() as c:
        _sc, _note = _clamp_limit(sample_chars, 20, 200, "抽样字数")
        r = structure(c, work_id, sample_chars=_sc)
        if _note:
            r["limit_note"] = _note
        return r


def book_summary(work_id: str) -> dict:
    from guji.bookstudy import book_summary as summary

    work_id = (work_id or "").strip()
    if not work_id:
        raise ValidationError("书号不能为空")
    with deps.corpus() as c:
        return summary(c, work_id)


def book_chapter(work_id: str, scheme: str, *, addr_name: str | None = None,
                 addr1: int | None = None, file: str | None = None,
                 limit: int = 60) -> dict:
    from guji.bookstudy import chapter

    work_id, scheme = (work_id or "").strip(), (scheme or "").strip()
    if not work_id:
        raise ValidationError("书号不能为空")
    if not scheme:
        raise ValidationError("编址类型不能为空")
    with deps.corpus() as c:
        _lm, _note = _clamp_limit(limit, 1, 200, "一次读条数")
        r = chapter(c, work_id, scheme, addr_name=addr_name, addr1=addr1,
                    file=file, limit=_lm)
        if _note:
            r["limit_note"] = _note
        return r


# ---------------------------------------------------------------------------
# 占卜域：六爻 / 黄历 / 塔罗
# ---------------------------------------------------------------------------


def liuyao(req) -> dict:
    """六爻起卦（本地计算）+ 卦辞/爻辞引用（zhouyi 语料）+ 确定性解读。"""
    req.validate_ranges()
    _safety = safety_mod.classify_question(req.question)
    if _safety and _safety.get("block"):
        return safety_mod.blocked_payload(req.question)
    if req.method == "coins":
        rng = random.Random(req.seed) if req.seed is not None else random.Random()
        ben = liuyao_mod.cast_coins(rng)
    else:
        try:
            lm = lunar.solar_to_lunar(req.year, req.month, req.day)
        except ValueError:
            # R229z续23（R11-#22）：底层异常原文不透给前端
            raise ValidationError("这个日期没换成农历，可能超出历法表范围") from None
        hour_zhi = (req.hour + 1) // 2 % 12 + 1      # 0-23 → 子=1..亥=12
        ben = liuyao_mod.cast_time(lm["year"], lm["month"], lm["day"], hour_zhi)

    bian = liuyao_mod.changing_hexagram(ben)
    # R233u（R53-P0-4）：断卦坐标接线——纳甲/六亲/世应/六神此前只被
    # probe 调用，API 用户拿不到。六神按起卦日天干起（time 法用所给日，
    # coins 法用用户那边今天）。
    _pp = None
    try:
        if req.method != "coins" and req.year and req.month and req.day:
            _dd = datetime(req.year, req.month, req.day)
        else:
            _cd = getattr(req, "client_date", None)
            try:
                _dd = datetime.strptime(_cd, "%Y-%m-%d") if _cd else _now_cn()
            except (ValueError, TypeError):
                _dd = _now_cn()
        _pp = liuyao_mod.paipan(ben, _bazi_day_ganzhi(_dd)[0][0])
        # R3168：月建/日辰坐标——传统断卦的旺衰锚此前没算进盘。
        # 月建取节气月支（八字月柱第二字），日辰取当日干支支。
        if _pp is not None:
            try:
                _dgz = _bazi_day_ganzhi(_dd)[0]
                _mpz = bazi_compute(_dd.year, _dd.month,
                                    _dd.day, 12).month
                if _mpz and len(_mpz) > 1 and _mpz != "??":
                    _pp["yuejian"] = _mpz[1]
                if _dgz and len(_dgz) > 1:
                    _pp["richen"] = _dgz[1]
                    # R3170：旬空——日干支定旬，旬外两支落空亡
                    # （甲子旬戌亥空…）。用神/世爻落空是「事未坐实」
                    # 的经典信号，此前盘上完全没有。
                    from guji.bazi import GAN as _XG, ZHI as _XZ
                    _gs, _zb2 = _XG.find(_dgz[0]), _XZ.find(_dgz[1])
                    if _gs >= 0 and _zb2 >= 0:
                        _xs = (_zb2 - _gs) % 12
                        _pp["xunkong"] = [_XZ[(_xs + 10) % 12],
                                          _XZ[(_xs + 11) % 12]]
                # R3172：卦级六合/六冲——八纯+无妄+大壮为六冲卦（主散主快），
                # 否泰困节旅贲复豫为六合卦（主缠主聚）。感情题最重的格局
                # 属性，此前盘上没算。
                _LH = {11, 12, 16, 22, 24, 47, 56, 60}
                _LC = {1, 2, 25, 29, 30, 34, 51, 52, 57, 58}
                for _gk in ("ben_gua", "bian_gua"):
                    _g2 = _pp.get(_gk) or {}
                    _gn2 = _g2.get("gua_number")
                    _g2["liuhe_chong"] = ("六合" if _gn2 in _LH else
                                          "六冲" if _gn2 in _LC else "")
                # R3173：伏神——六亲缺位时查本宫纯卦同位爻（藏在本卦
                # 爻下的星）。200 卦实测妻财缺位 23.5%、官鬼 12%——
                # 感情题用神四分之一概率不上卦，缺伏神就只能搪塞。
                _have_lq = {l.get("liuqin")
                            for l in (_pp["ben_gua"].get("lines") or [])}
                _miss_lq = {"父母", "兄弟", "子孙", "妻财", "官鬼"} \
                    - _have_lq - {""}
                if _miss_lq:
                    _GONG_PURE = {"乾": 1, "坤": 2, "震": 51, "巽": 57,
                                  "坎": 29, "离": 30, "艮": 52, "兑": 58}
                    _gn0 = _GONG_PURE.get(
                        (_pp["ben_gua"].get("gong") or ""))
                    if _gn0:
                        _tb = liuyao_mod.TRIGRAM_BITS[
                            _pp["ben_gua"]["gong"]]
                        _h0 = liuyao_mod.Hexagram(
                            lines=[liuyao_mod.Yao(
                                yang=bool((_tb | (_tb << 3)) >> (p - 1) & 1),
                                moving=False, position=p)
                                for p in range(1, 7)],
                            gua_number=_gn0,
                            gua_name=liuyao_mod.GUA_NAMES_64[_gn0 - 1],
                            moving_lines=[])
                        _fp = liuyao_mod.paipan(_h0, _dgz[0] if _dgz else "")
                        _pp["fushen"] = [
                            {"liuqin": fl.get("liuqin"),
                             "position": fl.get("position"),
                             "stem": fl.get("stem"),
                             "branch": fl.get("branch"),
                             "wuxing": fl.get("wuxing")}
                            for fl in (_fp.get("ben_gua", {})
                                       .get("lines") or [])
                            if fl.get("liuqin") in _miss_lq]
            except Exception:
                pass
    except Exception:
        _pp = None
    # R230g（R19-P2-1）：引文是锦上添花，卦象本身不依赖语料——corpus
    # 缺失/损坏时降级为空引文继续 200（与 tarot/huangli 纯算端点同口径），
    # 不让一卦被语料库连坐打 503。
    try:
        with deps.corpus() as c:
            ben_jing = [hit_dict(h) for h in
                        c.at_address(ben.gua_number, layer="經", limit=10)]
            # R233u（R53-P0-4 连带）：动爻 1-2 个时定点取动爻辞——此前
            # 单动爻卦也整卦灌 10 条經文，用户得自己在原文堆里找。
            _ml = ben.moving_lines or []
            if 1 <= len(_ml) <= 2:
                _POS_NAME = {1: "初", 2: "二", 3: "三", 4: "四",
                             5: "五", 6: "上"}
                _yj: list = []
                for _p in _ml:
                    _yao = ben.lines[_p - 1]
                    _nm = f"{_POS_NAME[_p]}{'九' if _yao.yang else '六'}"
                    _yj += [hit_dict(h) for h in c.at_address(
                        ben.gua_number, yao=_nm, layer="經", limit=6)]
                if _yj:
                    ben_jing = _yj
            bian_jing = [hit_dict(h) for h in
                         c.at_address(bian.gua_number, layer="經", limit=10)]
    except Exception:
        ben_jing, bian_jing = [], []

    ben_out = liuyao_mod.render_hexagram(ben, "本卦")
    bian_out = liuyao_mod.render_hexagram(bian, "变卦")
    interpretation = interpreter.interpret_liuyao(
        ben_out, bian_out, ben.moving_lines, ben_jing + bian_jing, req.question)
    # R2350b（R98-P0-1 附带）：回显起卦时间——卡面此前不回显，
    # 表单默认值 bug 期间用户无从察觉卦是按哪天起的。
    if req.method == "time":
        _cast_at = f"{req.year}年{req.month}月{req.day}日 {req.hour}时"
    else:
        _cd0 = getattr(req, "client_date", None)
        try:
            _cd1 = datetime.strptime(_cd0, "%Y-%m-%d")
            _cast_at = f"{_cd1.year}年{_cd1.month}月{_cd1.day}日（铜钱摇）"
        except (ValueError, TypeError):
            _cast_at = "刚才（铜钱摇）"
    out = {
        "ben": ben_out,
        "bian": bian_out,
        "ben_jing": ben_jing,
        "bian_jing": bian_jing,
        "cast_at": _cast_at,
        # R2350f（R102-P1-1）：回显 seed——铜钱卦 seed 可复现同卦，分享链
        # 带 s= 让接收方翻到「TA 摇到的那卦」。时间起卦的 seed 不参与
        # 构造（卦面随日时走），回显无害。
        "seed": req.seed,
        "method": req.method,
        "interpretation": interpretation,
        # 判据 8：六爻原本对提问只回「不代为断事」。warm 分支给出基于**已起出
        # 的卦象**的描述性回应（不预测结果），专业分支原文不动。
        "warm": voice.warm_liuyao(ben_out, bian_out, ben.moving_lines,
                                  interpretation, req.question,
                                  paipan=_pp),
        # R218a-巡2（N-01）：echo question 让前端 liuyaoQuestionHook 真生效
        "question": req.question,
        # R2349q（R81-P2-14）：paipan（纳甲/六亲/世应/六神）算完只喂了
        # warm，API 拿不到——入响应让前端画出坐标层。
        "paipan": _pp,
        # R221b：交叉引用收口 7/7——六爻不收生日，只引"今天"的值宫
        "cross_ref": _cross_ref_liuyao(ben.moving_lines,
                                        today_iso=getattr(req, "client_date", None)),
        # R3154：与其他四面同契约——ai_polish 恒在（同步段永 None，
        # 解读走 ai_task_id 轮询），ai_task_id 仅 LLM 开启时追加。
        "ai_polish": None,
    }
    if _safety and _safety.get("kind") == "major":
        safety_mod.soften_major_warm(out.get("warm"))
    # R2349s（R83-P0-1）：时间起卦同一天同时辰卦族高度集中（梅花公式
    # 构造使然，60 天实测只出 8/64 卦）——如实披露并指铜钱路。
    if req.method == "time":
        _wr = out["warm"].get("reply")
        if isinstance(_wr, list):
            _wr.append("小提示：时间起卦的卦面跟着日时走，同一个时辰里"
                       "摇多少次都是同一卦：想要每次不同的卦面，"
                       "试试铜钱摇卦。")
    # R230z（R36-P1-1）：六爻进台账；摘要用问题或本卦名
    # R2350g（R104-P1-3）：record=false 的分享重放不进接收方台账。
    if getattr(req, "record", True):
        paipan_history.save_async(
            {"method": req.method, "seed": req.seed, "year": req.year,
             "month": req.month, "day": req.day, "hour": req.hour,
             "question": req.question},
            out, rtype="liuyao",
            name=("六爻 · " + (req.question or ben_out.get("gua_name") or "起卦")))
    # R3154：六爻接 AI 解读块——卦象坐标+判词行进 facts，与 bazi 同机制
    # R3157：record=False 是分享重放（爬虫/链接预览可达）——小桶限速
    ai_task_id = llm_polish.spawn_ai_task(
        llm_polish.facts_liuyao(out, out.get("warm"), req.question),
        req.question,
        rate_key=("ai" if getattr(req, "record", True) else "ai_replay"),
        rate_limit=(60 if getattr(req, "record", True) else 15))
    if ai_task_id:
        out["ai_task_id"] = ai_task_id
    if _safety:
        out["safety"] = _safety
    # R3124b：判词升格信道用结果 ref
    out["result_ref"] = _stash_result("liuyao", out)
    return out


def huangli(date_str: str | None = None, affair: str | None = None,
            days: int = 1,
            # R2349k（R72-B3）：cross_ref 的「今天/那天」锚客户端本地日
            # （UTC 服务器日与中国用户差 8 小时）。
            today: str | None = None) -> dict:
    """黄历择日（本地纯计算）。

    - date=YYYY-MM-DD：单日宜忌坐标（建除/二十八宿/彭祖百忌）
    - affair=婚嫁&days=30：在 [date, date+days) 内找宜该事项的日子
    """
    # R228p：手写 split('-') 校准器退役——与 xingzuo/daily 同走
    # _parse_iso_date（fromisoformat 对月日越界天然 400，三段校验不再需要）。
    # R2349k（R72-B5）：?date= 空串此前静默当「没传」查今天——与
    # daily/xingzuo 的空串→400 口径对齐。
    if date_str == "":
        raise ValidationError("日期格式没看懂，照着 2026-01-01 这样填试试")
    # R2355（R111-P2-8）：today= 垃圾值此前在 cross_ref 内吞错回退服务器
    # 日——契约上悄悄吞错。与 date= 同口径：非法即 400。
    if today:
        try:
            _td = date.fromisoformat(today)
        except ValueError:
            raise ValidationError(
                "today 参数格式没看懂，照着 2026-01-01 这样填试试") from None
        # R2506（审-F3）：与 _parse_iso_date 同口径——非规范形拒掉，
        # 年份也钳到节气表适用界（此前 today=9999-12-31 静默 200）。
        if _td.isoformat() != today or not (YEAR_LO <= _td.year <= YEAR_HI):
            raise ValidationError(
                "today 参数格式没看懂，照着 2026-01-01 这样填试试")
    dt = (datetime(_d.year, _d.month, _d.day)
          if (_d := _parse_iso_date(date_str) if date_str else None)
          else _now_cn())

    if affair:
        # R228b：days 不设上限时 find_good_days 逐日扫描线性放大
        # （实测 365 天≈21s）——服务层兜底钳位，与路由 Query(le=92) 同值。
        days = max(1, min(int(days), 92))
        end = dt + timedelta(days=days - 1)
        # R2349n（R77-P1-1）：繁体 affair 归一——簽約/結婚直达 API 零命中。
        affair = _t2s(affair)
        # R228x：口语词归一——「理发/养猫」不在宜忌词表里，精确匹配恒空；
        # 与聊天/问一嘴同走 _CHAT_SCENE_TERMS 拿规范词集合，逐词找日
        # 后按日期并集（一事项多规范词：搬家→移徙+入宅+修造）。
        terms = _CHAT_SCENE_TERMS.get(affair)
        if terms is None:
            # R2400（R141-P2-3）：精确键未中时与聊天同走「子串最长命中」——
            # affair=签订合同/签合同此前 terms=[原词] 恒空。
            # R3323-P3-6：子串命中限「键贴尾/后跟日子缀」——家长会→家长
            # （谒贵+嫁娶）、约会所→约会这类前缀误配此前静默上榜。
            # 「搬家吉日」「领证好日子」这类日子缀仍放行。
            # R4471：大小写不敏感——「哪天去 KTV」affair 带大写
            # 字母时小写场景键此前静默漏配（ktv/SPA/livehouse）。
            _af_lc = affair.lower()
            _sub = [k for k in _CHAT_SCENE_TERMS
                    if k.lower() in _af_lc and (
                        _af_lc.endswith(k.lower())
                        or _af_lc[_af_lc.index(k.lower()) + len(k):] in (
                            "黄道吉日", "吉日", "日子", "好日子",
                            "的日子"))]
            terms = _CHAT_SCENE_TERMS[max(_sub, key=len)] if _sub else [affair]
        # R229z续8（R8 P1-1）：原实现对 terms 逐词跑 find_good_days（5 词×92
        # 天=460 次 day_query）——find_good_days 现直接收词列表，单日循环
        # 一次判定全部词（92 天恒 92 次）。
        good = [{"date": _q["date"], "yi": _q["yi"], "ji": _q["ji"],
                 # R2349l（R73-P1-5）：硬凶 flag（月破/四离/四绝/杨公忌）
                 # 透出——吉日榜排序把无凶日排在前面，前端给带凶日 ⚠ 标。
                 "flags": _q.get("day_flags", [])}
                # R8 P2-6：前端只读 date/yi/ji/flags——pengzu/shensha/lunar/
                # chongsha 不随列表回吐（92天×12.9KB→~2KB）。
                for _q in huangli_mod.find_good_days(dt, end, terms)]
        # R3317-B：月内稀有度补扫要用映射前的词表（与主扫同口径）。
        _terms_scan = list(terms)
        # R2349n（R77-P2-3）：回显归一后的 terms——affair=婚嫁实际按
        # 嫁娶查，回显原词会让 API 消费者拿 terms 对 yi 误判。
        terms = [huangli_mod.AFFAIR_ALIASES.get(t, t) for t in terms]
        # 排序：硬凶少的在前，同级按日期——「本月领证吉日榜」该有的榜感。
        # 闰月杨公忌是异说软提示，不参与硬凶计数，避免变相禁入榜尾。
        good.sort(key=lambda g: (
            len([f for f in g["flags"]
                 if not str(f).endswith("（闰月异说）")]), g["date"]))
        # R2400（R141-P3-1）：days 回显实扫窗口（2100 域边钳位后不再是
        # 请求值）+截断标记；（R141-P3-2）整窗在过去时加 past 标记——
        # 裸 API 消费者此前拿无标记的过去吉日。
        _end_eff = min(end, datetime(2100, 12, 31, tzinfo=end.tzinfo))
        _scanned = max(0, (_end_eff - dt).days + 1)
        _unrec = (terms == [affair] and affair not in _HUANGLI_VOCAB
                  and affair not in huangli_mod.AFFAIR_ALIASES)
        out = {"affair": affair, "terms": terms,
               "start": f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}",
               "days": _scanned, "good_days": good, "count": len(good)}
        if _scanned < days:
            out["truncated"] = True
        if _end_eff.date() < _now_cn().date():
            out["past"] = True
        # R3323-P2-4：unrecognized 只在真零命中时置位——「土」这类
        # 子串命中词 count>0 还带 unrecognized 是自相矛盾的旗。
        if _unrec and not good:
            out["unrecognized"] = True
        # R3323-P0-1：ji-only 词（破土/诉讼/求名/乘船/登山/开仓/出官/
        # 行丧/田猎——黄历只讲避不讲宜）恒空榜是死路，反向出避让榜。
        if not good and all(t in _HUANGLI_JI_VOCAB for t in terms):
            out["ji_only"] = True
            _bd = huangli_mod.find_bad_days(dt, _end_eff, terms)
            out["bad_days"] = [{"date": _q["date"], "ji": _q["ji"]}
                               for _q in _bd[:14]]
            out["bad_count"] = len(_bd)
            # R3330（审-中2）：避让榜之外补「相对清净日」副榜——
            # 只忌不宜的词，忌日之外等于隐性放行池，凶日也被隐性
            # 推成「可以的日子」。显式核过的干净日一起透出。
            _cd = huangli_mod.find_calm_days(dt, _end_eff, terms)
            out["calm_days"] = [{"date": _q["date"]} for _q in _cd[:14]]
            out["calm_count"] = len(_cd)
            if len(_bd) > 14 or len(_cd) > 14:
                out["list_truncated"] = True
        # R3323-P2-1：簇否决过而族口径冲突的「小有顾忌」日透出——
        # 榜说宜签约而卡判宜忌都有的分裂（92 天 48 日）得有标记者。
        if good:
            _fam_t: set[str] = set()
            for _t in terms:
                _fam_t |= set(huangli_mod.term_family(_t))
            for g in good:
                _sw = sorted({w for w in g["ji"]
                              if any(t in w or w in t for t in _fam_t)})
                if _sw:
                    g["soft_conflict"] = _sw
        # R3317-B：吉日稀有度——「本月第 N 个吉日（共 M 个）」的晒图句。
        # 需要月内完整排名，故按命中日所在月各跑一次月窗；只在小窗
        # （≤45 天，≤2 个月）补这笔账，大窗不动（成本封顶 ~60 次
        # day_query，与主扫同量级内）。扫失败月份静默不标。
        if good and _scanned <= 45:
            _mrank, _mtotal = {}, {}
            for _ym in {g["date"][:7] for g in good}:
                try:
                    _y0, _m0 = int(_ym[:4]), int(_ym[5:7])
                    _ms = datetime(_y0, _m0, 1,
                                   tzinfo=dt.tzinfo)
                    _me = (datetime(
                        _y0 + (1 if _m0 == 12 else 0),
                        1 if _m0 == 12 else _m0 + 1, 1,
                        tzinfo=dt.tzinfo) - timedelta(days=1))
                    _mg = huangli_mod.find_good_days(_ms, _me, _terms_scan)
                    _mrank[_ym] = {q["date"]: i + 1
                                   for i, q in enumerate(_mg)}
                    _mtotal[_ym] = len(_mg)
                except Exception:
                    pass
            for g in good:
                _tbl = _mrank.get(g["date"][:7]) or {}
                if g["date"] in _tbl:
                    g["month_rank"] = _tbl[g["date"]]
                    g["month_total"] = _mtotal[g["date"][:7]]
        return out

    q = huangli_mod.day_query(dt)
    # R229z续21c（R9-P1-3）：黄历卡干支年走春节口径、排盘年柱走立春口径，
    # 春节↔立春窗口期两值并存——只在真正错位的日子给提示键（窗口全落在
    # 公历 1-3 月，其余日子不算这笔账）。
    _ynote = {}
    _lunar_gz = (q.get("lunar") or {}).get("ganzhi_year_cn", "")
    if _lunar_gz and dt.month <= 3:
        try:
            from guji.bazi import term_time_cst as _term_cst
            _lc = _term_cst(dt.year, "立春")
            _b0 = bazi_compute(dt.year, dt.month, dt.day, 0, "男", minute=0)
            _b23 = bazi_compute(dt.year, dt.month, dt.day, 23, "男", minute=59)
            _ln_year = _lunar_gz.replace("年", "")
            if dt.date() == _lc.date() and _b0.year != _b23.year:
                _ynote["year_note"] = (
                    f"两种看法都成立：民俗黄历按正月初一换年（{_lunar_gz}）；"
                    f"排盘按立春换年，今天{_lc:%H:%M}（北京时间）前为"
                    f"{_b0.year}年、后为{_b23.year}年")
            else:
                _bz_year = _b23.year or ""
                if _bz_year and _ln_year and _bz_year != _ln_year:
                    _ynote["year_note"] = (
                        f"两种看法都成立：民俗黄历按正月初一换年（{_lunar_gz}），"
                        f"排盘按立春换年（{_bz_year}年）")
        except Exception:
            pass
    _out = {"date": q["date"], "yi": q["yi"], "ji": q["ji"],
            "jianchu": q.get("jianchu"), "xiu": q.get("xiu"),
            "pengzu": q.get("pengzu"), "shensha": q.get("shensha"),
            **({"conflict": q["conflict"]} if q.get("conflict") else {}),
            # R2349n（R77-P0-1）：跨字同义对冲透出（前端合入※标）
            **({"conflict_family": q["conflict_family"]}
               if q.get("conflict_family") else {}),
            **_ynote,
            **({"cross_ref": _cross_ref_huangli(date_str, today)}),  # C-003：黄历交叉引用
            **({"lunar": q["lunar"]} if q.get("lunar") else {}),
            **({"chongsha": q["chongsha"]} if q.get("chongsha") else {}),
            **({"day_flags": q["day_flags"]} if q.get("day_flags") else {}),
            **({"hard_note": q["hard_note"]} if q.get("hard_note") else {}),
            # R2350a（R94-P1-4/P2-10）：值神+时辰吉凶+日干支透出。
            "zhishen": q.get("zhishen"), "zhishen_ji": q.get("zhishen_ji"),
            "hours": q.get("hours"), "ganzhi_day_cn": q.get("ganzhi_day_cn"),
            # R233w（R52-P3-9）：交节日透明化——「今日交节 XX，交在 HH:MM」
            **({"term_today": q["term_today"]}
               if q.get("term_today") else {}),
            # R2349k（R72-A2）：节日行——前端拿到显示「今天是中秋节」。
            "festival": _festival_for(
                dt.date(),
                (q.get("term_today") or {}).get("name", ""))}
    # R3189：黄历卡接 AI 解读块——宜忌/值神/冲煞坐标进 facts，
    # polish 串成「今天天气预报」式人话；与各面同契约 ai_task_id。
    _out["ai_polish"] = None
    _hl_tid = llm_polish.spawn_ai_task(
        llm_polish.facts_huangli(_out),
        "看看这天的黄历",
        rate_key="ai", rate_limit=60)
    if _hl_tid:
        _out["ai_task_id"] = _hl_tid
    return _out


# ---------------------------------------------------------------------------
# 小满聊天的黄历上下文（R227b，用户反馈「不能照本宣科」）
#
# 用户在「聊聊这件事」里问「今天适合出行吗」时，原先的 facts 只有前端透传的
# 宜/忌原始列表——事项不在榜上时 LLM 只能照本宣科一句「黄历没提」。
# 这里在后端把判定**先算出来**再交给小满：命中宜→宜、命中忌→忌、都没列→
# 中性（不是不支持），并附「近 45 天宜该事的日子」——想要黄历背书有处可去。
# ---------------------------------------------------------------------------

# 口语事项 → 黄历规范词（与前端 app.js HL_SCENE_ALIAS 同源口径，各存一份：
# 前端管「问一嘴」即时判定，这里管小满聊天的事实供给）。
# R233r（R49-P2-2）：已成事实的口语标记（分手了/辞职了/怀孕了…）与
# 决策意图词表——高敏场景先判「这是倾诉还是问日子」。
_ALREADY_HAPPENED_PAT = re.compile(
    r"(分手|辞职|离职|离婚|退婚|毁约|怀孕|分居|复合|领证|再婚|生娃|"
    r"生子|手术|开刀|搬家|开业|装修|买车|买房|流产|堕胎|解约|被拒|"
    r"被裁|出轨|劈腿|订婚)了|已(经)?(分手|辞职|离职|离婚|怀孕|订婚)|"
    r"刚(分手|辞职|离职|离婚|怀孕|被裁|做完手术)")
_DECIDE_INTENT_PAT = re.compile(
    r"该不该|要不要|适不适合|适合吗|合适吗|行吗|行不行|好不好|好吗|"
    r"可以吗|能不能|哪天|何日|哪日|几日|几号|什么时候|何时|怎么办|"
    r"咋办|咋办呢|选日子|挑日子|择日|吉日|吉利|黄道|宜不宜|后悔吗|"
    r"还有机会|有救吗|值得吗")
# R2400（R123-P2-7）：情绪倾诉词表——无事项场景时命中即零事实供给
# （求安慰的上下文里不该塞当日宜忌，会把共情话头带歪）。
_MOOD_VENT_PAT = re.compile(
    r"心情|网抑云|emo|好丧|丧丧|难过|难受|想哭|郁闷|心烦|烦死|好烦|"
    r"心累|压力大|压力好大|低落|委屈|崩溃|破防|不开心|不高兴|emo了")

_CHAT_SCENE_TERMS: dict[str, list[str]] = {
    # R3084（巡#501）：面试/求职补谒贵腿——答辩早已是[入学,谒贵]
    # 双腿（应试+面见），面试/求职同属面对评审的场景，缺腿会让
    # 「宜谒贵」的见官日漏判成中性。上班/入职是单纯赴任保持单腿。
    "面试": ["上任", "谒贵"], "求职": ["上任", "谒贵"],
    "上班": ["上任"], "入职": ["上任"],
    # R3084（巡#501）：相亲/表白/约会补议亲/见面腿——与见家长
    # [谒贵,嫁娶]同构：相亲是议亲本义（纳采/订盟），表白是定盟约
    # 向，约会带见人腿。缺腿时「宜纳采+忌嫁娶」日判中性丢真实判定。
    "约会": ["嫁娶", "谒贵"], "表白": ["嫁娶", "订盟"],
    "相亲": ["嫁娶", "纳采", "订盟"], "结婚": ["嫁娶"],
    "领证": ["嫁娶"],
    # R229q：与前端 HL_SCENE_ALIAS 逐键同构（probe_date_parity 钉扎）。
    # 「平整」入搬家系（整理归置），「远行」作词条映射到出行。
    # R2349n（R77-P2-6）：「移徒」是异体字死词（词表统一为移徙）。
    "搬家": ["移徙", "入宅", "修造", "平整"],
    "挪窝": ["移徙"], "远行": ["出行"],
    # R2349s（R85-P1-1）：神煞层独贡献词「归家」此前两条路径都不在——
    # 聊天问「今天适合归家吗」退化成当日宜忌总表。补映射进出行系。
    "归家": ["出行", "远行"],
    "装修": ["修造", "动土"], "动工": ["动土", "破土"],
    "开业": ["开市", "纳财"], "开张": ["开市"],
    "签约": ["立券", "纳财"], "合同": ["立券"],
    "出行": ["出行", "远行"], "旅行": ["出行", "远行"],
    "旅游": ["出行", "远行"], "出差": ["出行", "远行"], "出游": ["出行", "远行"],
    "收款": ["纳财"], "理财": ["纳财"], "看病": ["求医", "治病", "求医疗病"],
    "种花": ["栽种"], "种菜": ["栽种"], "许愿": ["祈福", "求嗣"],
    "拜拜": ["祭祀"], "祭灶": ["祭祀"], "祭祖": ["祭祀"],
    "考试": ["入学"], "上学": ["入学"], "开学": ["入学"],
    "和解": ["解除"], "打官司": ["诉讼"], "诉讼": ["诉讼"],
    # R228r：词表外口语补齐（审查轨 chat-flow）——词汇里没有对应规范词的，
    # 映射到自身，落进「没为它背书」的中性卡而不是裸跳 [] 让 LLM 空答。
    "理发": ["冠笄"], "剪发": ["冠笄"], "剪头": ["冠笄"], "剃头": ["冠笄"],
    "美发": ["冠笄"], "烫头": ["冠笄"],
    "手术": ["求医", "治病", "求医疗病"],
    "开刀": ["求医", "治病", "求医疗病"],
    # R2349n（R77-P0-3）：医疗口径统一——「体检/洗牙/医美」此前只映
    # 求医一个词，比「看病」少一半候选日且全克破日；与看病同集。
    "体检": ["求医", "治病", "求医疗病"], "洗牙": ["求医", "治病", "求医疗病"],
    "拔牙": ["求医", "治病", "求医疗病"], "复诊": ["求医", "治病", "求医疗病"],
    "复查": ["求医", "治病", "求医疗病"],
    "医美": ["求医", "治病", "求医疗病"], "整容": ["求医", "治病", "求医疗病"],
    # R4606b：就医/医美长尾（哪天缝针/输液/换药/看中医/吃药/停药/微创/
    # 玻尿酸/激光/瘦脸针/做头发）——求医与医美同族口径。
    "中医": ["求医", "治病", "求医疗病"],
    "吃药": ["求医", "治病", "求医疗病"], "停药": ["求医", "治病", "求医疗病"],
    "缝针": ["求医", "治病", "求医疗病"], "输液": ["求医", "治病", "求医疗病"],
    "换药": ["求医", "治病", "求医疗病"], "微创": ["求医", "治病", "求医疗病"],
    "玻尿酸": ["求医", "治病", "求医疗病"], "激光": ["求医", "治病", "求医疗病"],
    "做头发": ["冠笄", "沐浴"],
    # R3370-P2-7：就医场景词与前端别名表同构（probe_date_parity 双端同键）。
    "医院": ["求医", "治病", "求医疗病"], "住院": ["求医", "治病", "求医疗病"],
    "诊所": ["求医", "治病", "求医疗病"], "门诊": ["求医", "治病", "求医疗病"],
    "急诊": ["求医", "治病", "求医疗病"], "出院": ["求医", "治病", "求医疗病"],
    "借钱": ["纳财"], "讨债": ["纳财"], "还钱": ["纳财"], "还贷": ["纳财"],
    "辞职": ["解除"], "离职": ["解除"],
    # R3083（巡#500）：跳槽/换工作是双腿行为——离开（解除）+赴任
    # （上任）。只映解除会把「宜解除+忌上任」的日子判成中性/宜，
    # 黄历说忌赴任却告诉用户跳槽照常——与买房（纳财+入宅）双腿
    # 同构补上任腿。辞职/离职是纯离开，解除单腿正确不动。
    "跳槽": ["解除", "上任"], "换工作": ["解除", "上任"],
    "解除合同": ["解除"], "毁约": ["解除"], "退婚": ["解除"], "分手": ["解除"],
    # 「说拜拜/拜拜了」口语是散伙不是祭祀（词表「拜拜」仍归祭祀——
    # 长键先中，「说拜拜」优先落这里）
    "说拜拜": ["解除"], "拜拜了": ["解除"], "再见": ["解除"],
    "出国": ["出行", "远行"], "出门": ["出行", "远行"],
    # R2574：买手机/签证实测落「不认得」——购物系与 1460 行
    # 「购物本质是出门」同口径归出行；签证是出门前置。
    "买手机": ["出行"], "签证": ["出行", "远行"],
    "宠物": ["进人口"], "养猫": ["进人口"], "养狗": ["进人口"],
    "钓鱼": ["捕捉"], "捕捞": ["捕捉"],
    # R229w：逛街/出去玩/购物本质是出门——映射到出行给真判定（比
    # 永远中性卡有用）；聚餐系映射到出行+谒贵（出门见人）。
    # 健身/唱歌无对应规范词，保留自映射走中性口径。
    "聚餐": ["出行", "谒贵"], "请客": ["出行", "谒贵"],
    "聚会": ["出行", "谒贵"], "饭局": ["出行", "谒贵"],
    "购物": ["出行"], "买东西": ["出行"], "逛街": ["出行"],
    "出去玩": ["出行", "远行"],
    # R2349q（R82-P2-6）：真实语料缺口——「买房」只在已成事实标记里，
    # 词表缺席走零事实泛句；买房=置产安家向（纳财+入宅）。
    # 蹦极归出行；打游戏/熬夜自映射走中性口径。
    "买房": ["纳财", "入宅"], "买房子": ["纳财", "入宅"], "置业": ["纳财", "入宅"],
    "蹦极": ["出行"],
    "打游戏": ["打游戏"], "玩游戏": ["打游戏"], "熬夜": ["熬夜"],
    "健身": ["健身"], "运动": ["健身"], "唱歌": ["唱歌"], "唱k": ["唱歌"],
    # R230h（R20-F1）：「备孕/求子」→求嗣——此前前端靠 YI_MAP 描述串
    # 撞出「宜」、后端中性，同问相反；进词表后两侧同源判定。
    "备孕": ["求嗣"], "求子": ["求嗣"], "要孩子": ["求嗣"],
    "生子": ["求嗣"], "怀孕": ["求嗣"],
    # R2349（R64-P1-5）：真实语料补词——小红书客群高频说法此前全落
    # 中性卡（120 条语料实测 80 条 P1 大头）。与前端 HL_SCENE_ALIAS
    # 逐键同构（probe_date_parity 钉扎）。
    # 考试/学业：考试祈福向——入学+祈福；答辩/复试面向评审→谒贵。
    "考研": ["入学", "祈福"], "期末考": ["入学", "祈福"],
    "期末": ["入学", "祈福"], "教资": ["入学", "祈福"],
    "科目二": ["入学", "祈福"], "科目三": ["入学", "祈福"],
    "考公": ["入学", "祈福"], "考证": ["入学", "祈福"],
    "考级": ["入学", "祈福"], "上岸": ["入学", "祈福"],
    "答辩": ["入学", "谒贵"], "复试": ["入学", "谒贵"],
    "报班": ["入学", "纳财"], "复习": ["入学"], "学习": ["入学"],
    "交论文": ["入学", "谒贵"], "论文": ["入学", "谒贵"],
    # 第二波补词：约饭/面基/奔现是见人→谒贵+出行；偶遇/自推/运气
    # 是心愿向→祈福；脱单/暧昧/crush 恋爱好感→嫁娶。
    "吃饭": ["出行", "谒贵"], "组局": ["出行", "谒贵"],
    "面基": ["出行", "谒贵"], "奔现": ["出行", "嫁娶", "谒贵"],
    "偶遇": ["谒贵"], "自推": ["祈福"], "运气": ["祈福"],
    "脱单": ["嫁娶"], "暧昧": ["嫁娶"], "crush": ["嫁娶"],
    "异地恋": ["嫁娶"], "出门玩": ["出行", "远行"],
    # R4551m：毕业旅行补键。
    "毕业旅行": ["出行", "远行"],
    # R4556d：聚会裸词补键。
    "同学聚会": ["谒贵"], "同学会": ["谒贵"], "姐妹聚会": ["谒贵"],
    "第一面": ["谒贵"], "网友见面": ["谒贵"],
    # 抽卡/手气系：玄学仪式感→祈福，花钱→纳财。
    "抽卡": ["纳财", "祈福"], "抽盲盒": ["纳财", "祈福"],
    "盲盒": ["纳财", "祈福"], "彩票": ["纳财"], "谷子": ["纳财"],
    "买谷子": ["纳财"], "手气": ["祈福"], "开池": ["纳财"],
    "出金": ["纳财"],
    # 美发/医美：头发→冠笄（及笄礼本义）；动针动刀→求医（医疗口径
    # 免责声明由 _MED_SCENE_TERMS 自动叠）。
    "烫发": ["冠笄"], "染发": ["冠笄"], "染头": ["冠笄"],
    "剪刘海": ["冠笄"], "刘海": ["冠笄"], "美甲": ["冠笄"],
    "纹眉": ["冠笄"], "美容": ["冠笄"],
    "do脸": ["求医", "治病", "求医疗病"],
    "水光针": ["求医", "治病", "求医疗病"],
    "双眼皮": ["求医", "治病", "求医疗病"],
    "微整": ["求医", "治病", "求医疗病"],
    # 婚恋/家庭：见长辈→谒贵+嫁娶；喜事→嫁娶；产检动身体→求医。
    "见家长": ["谒贵", "嫁娶"], "见父母": ["谒贵", "嫁娶"],
    # R2349d：「见男朋友家长」里「见家长」不连续——补「家长」兜底。
    "家长": ["谒贵", "嫁娶"],
    "订婚": ["嫁娶"], "提亲": ["嫁娶"], "彩礼": ["纳财"],
    # R4561d：婚俗细物补键——礼俗归嫁娶，钱礼归纳财。
    "伴娘": ["嫁娶"], "伴郎": ["嫁娶"], "当伴娘": ["嫁娶"],
    "当伴郎": ["嫁娶"], "婚纱": ["嫁娶"], "嫁妆": ["嫁娶"],
    "三金": ["嫁娶"], "五金": ["嫁娶"], "钻戒": ["嫁娶"],
    "订婚戒指": ["嫁娶"], "喜糖": ["嫁娶"],
    "喜帖": ["嫁娶"], "请柬": ["嫁娶"], "花童": ["嫁娶"],
    "接亲": ["嫁娶"], "堵门": ["嫁娶"], "敬茶": ["嫁娶"],
    "改口费": ["嫁娶", "纳财"],
    "闹洞房": ["嫁娶"], "送亲": ["嫁娶"], "上头": ["嫁娶"],
    "安床": ["嫁娶"], "喜被": ["嫁娶"], "压床": ["嫁娶"],
    "添箱": ["嫁娶"], "二婚": ["嫁娶"],
    "闪婚": ["嫁娶"], "奉子成婚": ["嫁娶"], "裸婚": ["嫁娶"],
    "旅行结婚": ["嫁娶"], "集体婚礼": ["嫁娶"],
    #（回礼/红包/份子钱/随礼此前已有键位不重复收。）
    "礼金": ["纳财"], "压岁钱": ["纳财"],
    "产检": ["求医", "治病", "求医疗病"], "求婚": ["嫁娶"],
    # R4571g：婚检归求医族。
    "婚检": ["求医", "治病", "求医疗病"],
    "婚前检查": ["求医", "治病", "求医疗病"],
    "离婚": ["解除"],
    # 追星/演出：到场→出行+谒贵；抢票开票是花钱事→纳财。
    "抢票": ["纳财"], "开票": ["纳财"], "演唱会": ["出行", "谒贵"],
    "签售会": ["出行", "谒贵"], "见爱豆": ["出行", "谒贵"],
    "音乐节": ["出行"], "应援": ["出行"],
    # 宠物：领进门→进人口；动身体→求医。
    "接猫": ["进人口"], "领养": ["进人口"], "接新猫": ["进人口"],
    "接小猫": ["进人口"],
    "绝育": ["求医", "治病", "求医疗病"],
    "打疫苗": ["求医", "治病", "求医疗病"],
    "疫苗": ["求医", "治病", "求医疗病"],
    # 租房/搬家：看房→出行+入宅；续租→立券。
    "看房": ["出行", "入宅"], "搬新窝": ["移徙", "入宅"],
    "续租": ["立券", "移徙"], "租房": ["立券", "入宅"],
    # 求职：见工→谒贵/上任；被裁→解除；花钱方向→纳财。
    "找工作": ["上任", "谒贵"], "被裁": ["解除"], "裁员": ["解除"],
    "海投": ["上任"], "简历": ["上任"], "终面": ["上任", "谒贵"],
    "报到": ["上任"], "谈加薪": ["谒贵", "纳财"], "加薪": ["纳财", "谒贵"],
    # 复合/摊牌：破镜重圆→嫁娶；掰扯清楚→解除。
    "复合": ["嫁娶"], "和好": ["嫁娶"], "把话说开": ["解除"],
    "摊牌": ["解除"], "删好友": ["解除"],
    # 生意/副业：→开市+纳财。
    "开店": ["开市", "纳财"], "副业": ["开市", "纳财"],
    "上新": ["开市"], "摆摊": ["开市", "纳财"], "生意": ["开市", "纳财"],
    "网店": ["开市", "纳财"],
    # 出行变体：回家/团圆/出发/一日游/看电影。
    "回家": ["出行"], "团圆": ["出行", "谒贵"], "出发": ["出行"],
    "一日游": ["出行"], "自驾游": ["出行"], "看电影": ["出行"],
    # R4806b：通勤起居裸词——去学校/回宿舍/去公司同归出行。
    "去学校": ["出行"], "去上学": ["出行"], "回宿舍": ["出行"],
    "回寝室": ["出行"], "去公司": ["出行"], "去单位": ["出行"],
    "到单位": ["出行"], "下班": ["出行"],
    # R2349n（R77-P1-1）：API 层精确键裸奔的高频词——复诊/开工/乔迁/
    # 买车/会友/沐浴/纹身/直播 等此前直达 ?affair= 零命中。
    "开工": ["动土", "开市", "修造"], "开工大吉": ["动土", "开市"],
    "乔迁": ["移徙", "入宅"], "搬新家": ["移徙", "入宅"],
    "买车": ["纳财", "立券"], "提车": ["纳财", "立券"],
    "会友": ["谒贵", "出行"], "会亲友": ["谒贵", "出行"],
    "沐浴": ["沐浴"], "洗澡": ["沐浴"],
    # R4221：洗头/大扫除长尾口语——洗头归沐浴（同净身簇），
    # 大扫除/打扫卫生/收拾屋子归解除+沐浴（扫舍宇不在词表，解除
    # 是最近的「清扫解秽」规范词）。
    "洗头": ["沐浴"], "洗头发": ["沐浴"],
    "大扫除": ["解除", "沐浴"], "打扫卫生": ["解除"],
    "收拾屋子": ["解除"], "搞卫生": ["解除"], "扫房子": ["解除"],
    # R4611a：家务族长尾——洗晒/擦拖/收纳换季/倒垃圾归解除（扫舍
    # 不在词表）；洗被床单衣物类自带「洗去秽气」加沐浴腿。晒被子/
    # 晾衣服从天气门挪回——「哪天晒被子」问的是吉日不是预报。
    "晾被子": ["解除", "沐浴"], "晾被": ["解除", "沐浴"],
    "晾衣服": ["解除", "沐浴"], "晾衣": ["解除", "沐浴"],
    "晒被子": ["解除", "沐浴"], "晒被": ["解除", "沐浴"],
    "晒衣服": ["解除", "沐浴"], "晒床单": ["解除", "沐浴"],
    "晒枕套": ["解除", "沐浴"], "晒枕头": ["解除", "沐浴"],
    "晒被单": ["解除", "沐浴"], "晒毛毯": ["解除", "沐浴"],
    "晒书": ["解除", "沐浴"],
    "洗床单": ["解除", "沐浴"], "洗被罩": ["解除", "沐浴"],
    "洗被单": ["解除", "沐浴"], "洗枕套": ["解除", "沐浴"],
    "洗被子": ["解除", "沐浴"], "洗被": ["解除", "沐浴"],
    "洗厚被子": ["解除", "沐浴"], "洗毛毯": ["解除", "沐浴"],
    "洗窗帘": ["解除", "沐浴"], "洗鞋": ["解除", "沐浴"],
    "刷鞋": ["解除", "沐浴"], "洗衣服": ["解除", "沐浴"],
    "换床单": ["解除"], "换被罩": ["解除"],
    "拖地": ["解除"], "擦窗户": ["解除"], "擦玻璃": ["解除"],
    "擦灰": ["解除"], "吸尘": ["解除"], "除螨": ["解除"],
    "除霉": ["解除"], "倒垃圾": ["解除"], "扔垃圾": ["解除"],
    "做卫生": ["解除"], "打扫房间": ["解除"], "收拾房间": ["解除"],
    "整理房间": ["解除"], "整理衣柜": ["解除"], "收拾衣柜": ["解除"],
    # R4806c：厨卫起居词同归解除——哪天扫地/洗碗宜忌问法。
    "扫地": ["解除"], "扫灰": ["解除"], "擦桌子": ["解除"],
    "擦地": ["解除"], "抹桌子": ["解除"], "洗碗": ["解除"],
    "刷碗": ["解除"], "洗锅": ["解除"], "刷锅": ["解除"],
    "洗灶台": ["解除"], "收拾碗筷": ["解除"],
    "收衣柜": ["解除"], "收纳": ["解除"], "归置": ["解除"],
    "整理衣物": ["解除"], "收纳衣服": ["解除"], "收衣物": ["解除"],
    "收被子": ["解除"], "收衣服": ["解除"], "收被单": ["解除"],
    "换季": ["解除"], "翻被子": ["解除"], "通风": ["解除"],
    "修鞋": ["解除"], "开窗": ["解除"],
    # 礼俗红白事长尾：扫墓/烧纸/烧香/还愿/开光→祭祀祈福簇；
    # 下聘同彩礼（嫁娶+纳财）；过门/迎亲/贴春联→嫁娶/祈福。
    "扫墓": ["祭祀"], "烧纸": ["祭祀"], "烧香": ["祭祀"],
    "还愿": ["祭祀", "祈福"], "开光": ["祈福"], "贴春联": ["祈福"],
    "下聘": ["嫁娶", "纳财"], "过门": ["嫁娶"], "迎亲": ["嫁娶"],
    # 日常娱乐长尾：跑步/游泳→健身簇（有意中性）；火锅→出行+谒贵
    #（同聚餐口径，scene→scene 套娃会被活词闸拒）；KTV→唱歌。
    "跑步": ["健身"], "晨跑": ["健身"], "夜跑": ["健身"],
    "游泳": ["健身"], "吃火锅": ["出行", "谒贵"], "火锅": ["出行", "谒贵"],
    "ktv": ["唱歌"], "去唱歌": ["唱歌"],
    "纹身": ["求医", "冠笄"],
    "割双眼皮": ["求医", "治病", "求医疗病"],
    # 直播系与前端已立的 开市+纳财 口径同构（主播开播=开张做生意）。
    "直播首秀": ["开市", "纳财"], "开播": ["开市", "纳财"],
    "上学报道": ["入学"], "报道": ["上任", "入学"],
    "成婚": ["嫁娶"], "出嫁": ["嫁娶"], "迎娶": ["嫁娶"],
    # 杂项：要微信/发消息→嫁娶/谒贵；上香拜庙→祭祀；囤货→纳财。
    "要微信": ["嫁娶"], "发消息": ["谒贵"], "见面": ["谒贵"],
    "上香": ["祭祀"], "拜庙": ["祭祀"], "囤货": ["纳财"],
    # R2349f 第三波（R64 语料长尾）：考试细分→求名/入学；内容创业→开市+纳财；
    # 医美轻项目→求医/冠笄；娱乐社交→出行+谒贵；断联→解除。
    # 科目二/三、考公、教资、洗牙、体检、烫头已在上面词表（入学/祈福/求医/冠笄）。
    "雅思": ["求名", "入学"], "托福": ["求名", "入学"],
    "四六级": ["求名", "入学"], "驾考": ["求名"],
    "考编": ["求名", "上任"], "专升本": ["求名", "入学"],
    "直播": ["开市", "纳财"], "带货": ["纳财", "开市"],
    "自媒体": ["开市", "纳财"], "做号": ["开市"], "起号": ["开市"],
    "打耳洞": ["求医", "治病", "求医疗病"],
    "种睫毛": ["冠笄"], "漂发": ["冠笄"],
    "剧本杀": ["出行", "谒贵"], "密室": ["出行"], "桌游": ["出行", "谒贵"],
    "露营": ["出行"], "爬山": ["出行", "登山"], "徒步": ["出行", "登山"],
    "野餐": ["出行"], "断联": ["解除", "祈福"], "冷战": ["解除"],
    # R4408：恋爱簇长尾新键——「谈恋爱/谈对象/领结婚证」
    # 归嫁娶+谒贵（约会/相亲/表白/脱单/见家长/订婚/求婚/领证
    # 上游已在表，别重复定义错盖）。前端 HL_SCENE_ALIAS 同构。
    "谈恋爱": ["嫁娶", "谒贵"], "谈对象": ["嫁娶", "谒贵"],
    "领结婚证": ["嫁娶"],
    # R4412：生活簇长尾新键——烧烤/撸串同火锅聚餐口径；
    # 出远门补远行腿；麻将/牌局归谒贵；告白同表白订盟腿。
    "烧烤": ["出行", "谒贵"], "撸串": ["出行", "谒贵"],
    "BBQ": ["出行", "谒贵"], "出远门": ["出行", "远行"],
    "打麻将": ["谒贵"], "打牌": ["谒贵"], "搓麻将": ["谒贵"],
    "告白": ["嫁娶", "订盟"],
    # R4436：礼仪/生活/财簇长尾新键——看牙归医病；剪指甲归
    # 沐浴净身；洗车归解除洁除；拜访长辈归谒贵；收快递归
    # 纳财进物；购物/换机归纳财；考驾照补求名；开户/存钱/
    # 保险/基金/股票/讨薪归纳财簇。
    "看牙": ["求医", "治病", "求医疗病"],
    "剪指甲": ["沐浴"], "洗车": ["解除"],
    "拜访长辈": ["谒贵"], "看长辈": ["谒贵"],
    "收快递": ["纳财"], "换手机": ["纳财"],
    # R4437a：买手机上游 R2574 已挂出行腿，同键不重复定义。
    "买电脑": ["纳财"],
    "考驾照": ["求名"], "开户": ["纳财", "立券"],
    "存钱": ["纳财"], "讨薪": ["纳财"],
    "买保险": ["纳财"], "赎基金": ["纳财"],
    "买股票": ["纳财"], "买基金": ["纳财"],
    # R4437：坟事补键——立碑/修坟/起坟归安葬+破土
    # （通行白事词，词表外同挂两条腿由判定链给避让榜）。
    "立碑": ["安葬", "破土"], "修坟": ["安葬", "破土"],
    "起坟": ["安葬", "破土"],
    # R4446：白事/礼佛补键——出殡/下葬归安葬+破土；戴孝归安葬；
    # 放生归祈福+解除；拜佛/进香同烧香拜拜祭祀腿。
    "出殡": ["安葬", "破土"], "下葬": ["安葬", "破土"],
    "戴孝": ["安葬"], "放生": ["祈福", "解除"],
    "拜佛": ["祭祀", "祈福"], "进香": ["祭祀", "祈福"],
    # R4456i：庙宇/求签补键——庙里/寺庙同拜庙祭祀祈福腿；
    # 求签族归祈福；安门归修造（安门不在宜忌规范词表）。
    "去庙里": ["祭祀", "祈福"], "庙里": ["祭祀", "祈福"],
    "去寺庙": ["祭祀", "祈福"], "寺庙": ["祭祀", "祈福"],
    "求签": ["祈福"], "抽签": ["祈福"], "问卜": ["祈福"],
    "求签问卜": ["祈福"], "安门": ["修造"],
    # R4461：考学/职事补键——高考中考会考国考挂科补考重修驾照
    # 归求名（与考驾照同腿）；升职转正实习归求名+上任；婚期归嫁娶。
    "高考": ["求名", "入学"], "中考": ["求名", "入学"],
    "会考": ["求名"], "国考": ["求名", "上任"],
    "挂科": ["求名"], "补考": ["求名"], "重修": ["求名"],
    "驾照": ["求名"], "升职": ["求名", "上任"],
    "转正": ["求名", "上任"], "实习": ["求名", "上任"],
    "婚期": ["嫁娶"],
    # R4466a：住家/装修/置办簇——入宅安床纳财双腿
    "养花": ["栽种"], "新房入住": ["入宅"], "入伙": ["入宅"],
    "开火": ["入宅"], "换床垫": ["安床"],
    "买床": ["安床", "纳财"], "买家具": ["入宅", "纳财"], "换床": ["安床"], "换床铺": ["安床"],
    "换床板": ["安床", "纳财"], "铺床板": ["安床"],
    "定制家具": ["入宅", "纳财"], "敲墙": ["修造", "动土"],
    "刷漆": ["修造"], "铺地板": ["修造"], "装水电": ["修造"],
    "防水": ["修造"], "除甲醛": ["解除"],
    "买家电": ["纳财"], "买冰箱": ["纳财"], "买洗衣机": ["纳财"],
    # R4621a：数码家电购置+车务+缴费长尾——购置归纳财（同买家电），
    # 安装拉线归修造，车务检验归谒贵、换件保养归修造，缴费办卡归纳财。
    "买笔记本": ["纳财"], "装机": ["纳财"], "配电脑": ["纳财"],
    "买平板": ["纳财"], "买耳机": ["纳财"], "买相机": ["纳财"],
    "买switch": ["纳财"], "买游戏机": ["纳财"], "买ps5": ["纳财"],
    "买xbox": ["纳财"], "买热水器": ["纳财"], "买油烟机": ["纳财"],
    "买灶": ["纳财"], "买洗碗机": ["纳财"], "买扫地机器人": ["纳财"],
    "买空气净化器": ["纳财"], "买加湿器": ["纳财"], "买除湿机": ["纳财"],
    "买风扇": ["纳财"], "买取暖器": ["纳财"], "买电热毯": ["纳财"],
    "买豆浆机": ["纳财"], "买咖啡机": ["纳财"], "买面包机": ["纳财"],
    "买吹风机": ["纳财"], "买卷发棒": ["纳财"], "买直发夹": ["纳财"],
    "买电动牙刷": ["纳财"], "买智能手表": ["纳财"], "买手环": ["纳财"],
    "买vr": ["纳财"], "买投影仪": ["纳财"], "买音响": ["纳财"],
    "买音箱": ["纳财"], "买麦克风": ["纳财"], "买键盘": ["纳财"],
    "买鼠标": ["纳财"], "买显示器": ["纳财"], "买打印机": ["纳财"],
    "买路由器": ["纳财"], "买硬盘": ["纳财"], "买u盘": ["纳财"],
    "买sd卡": ["纳财"], "买内存条": ["纳财"], "买显卡": ["纳财"],
    "买cpu": ["纳财"], "买主板": ["纳财"], "买机箱": ["纳财"],
    "买电源": ["纳财"], "买散热器": ["纳财"], "买摄像头": ["纳财"],
    "买监控": ["纳财"], "买智能门锁": ["纳财"], "买门铃": ["纳财"],
    "买灯": ["纳财"], "买台灯": ["纳财"], "买吊灯": ["纳财"],
    "买落地灯": ["纳财"], "买插座": ["纳财"], "买插排": ["纳财"],
    "买数据线": ["纳财"], "买壳": ["纳财"], "买膜": ["纳财"],
    "买保护套": ["纳财"], "买支架": ["纳财"], "买自拍杆": ["纳财"],
    "买三脚架": ["纳财"], "买云台": ["纳财"], "买稳定器": ["纳财"],
    "买望远镜": ["纳财"], "买显微镜": ["纳财"], "买卫星锅": ["纳财"],
    "装机顶盒": ["修造"], "安宽带": ["修造"], "装宽带": ["修造"],
    "拉网线": ["修造"], "装网线": ["修造"], "办宽带": ["纳财"],
    "办套餐": ["纳财"], "换套餐": ["纳财"], "换号": ["纳财"],
    "注销卡": ["纳财"], "携号转网": ["纳财"], "买流量": ["纳财"],
    "交暖气费": ["纳财"], "交取暖费": ["纳财"], "交停车费": ["纳财"],
    "交罚款": ["纳财"], "交违章": ["纳财"], "审车": ["谒贵"],
    "打蜡": ["修造"], "换机油": ["修造"], "换轮胎": ["修造"],
    "换电瓶": ["修造"], "换刹车片": ["修造"], "换刹车油": ["修造"],
    "增驾": ["求名"], "换证": ["谒贵"],
    # R4626a：服饰鞋包购置→纳财；婚服→嫁娶+纳财；佩戴开光净化→祈福；
    # 美甲修容编发→冠笄；医美微整→求医族；洗护spa→沐浴。
    "买新衣服": ["纳财"], "买衣服": ["纳财"], "买裙子": ["纳财"],
    "买裤子": ["纳财"], "买外套": ["纳财"], "买羽绒服": ["纳财"],
    "买大衣": ["纳财"], "买西装": ["纳财"], "买礼服": ["纳财"],
    "买旗袍": ["纳财"], "买汉服": ["纳财"], "买cos服": ["纳财"],
    "买jk": ["纳财"], "买lo裙": ["纳财"], "买鞋": ["纳财"],
    "买高跟鞋": ["纳财"], "买靴子": ["纳财"], "买凉鞋": ["纳财"],
    "买拖鞋": ["纳财"], "买包包": ["纳财"], "买手提包": ["纳财"],
    "买背包": ["纳财"], "买钱包": ["纳财"], "买首饰": ["纳财"],
    "买项链": ["纳财"], "买手链": ["纳财"], "买手镯": ["纳财"],
    "买戒指": ["纳财"], "买耳环": ["纳财"], "买耳钉": ["纳财"],
    "买手表": ["纳财"], "买墨镜": ["纳财"], "买眼镜": ["纳财"],
    "买帽子": ["纳财"], "买围巾": ["纳财"], "买丝巾": ["纳财"],
    "买手套": ["纳财"], "买袜子": ["纳财"], "买内衣": ["纳财"],
    "买睡衣": ["纳财"], "买家居服": ["纳财"], "买泳衣": ["纳财"],
    "买正装": ["纳财"], "买工服": ["纳财"], "买校服": ["纳财"],
    "买主持服": ["纳财"], "买唐装": ["纳财"], "买中山装": ["纳财"],
    "买童装": ["纳财"], "买亲子装": ["纳财"], "买情侣装": ["纳财"],
    "买闺蜜装": ["纳财"], "买姐妹装": ["纳财"], "买队服": ["纳财"],
    "买球衣": ["纳财"], "买球服": ["纳财"], "买球鞋": ["纳财"],
    "买帆布鞋": ["纳财"], "买皮鞋": ["纳财"], "买豆豆鞋": ["纳财"],
    "买马丁靴": ["纳财"], "买老爹鞋": ["纳财"], "买增高鞋": ["纳财"],
    "买内增高": ["纳财"], "买绣花鞋": ["纳财"],
    "买敬酒服": ["嫁娶", "纳财"], "买秀禾": ["嫁娶", "纳财"],
    "买龙凤褂": ["嫁娶", "纳财"],
    "戴项链": ["祈福"], "戴手链": ["祈福"], "戴戒指": ["祈福"],
    "戴耳环": ["祈福"], "戴手表": ["祈福"], "戴朱砂": ["祈福"],
    "戴佛牌": ["祈福"], "戴本命佛": ["祈福"], "加持": ["祈福"],
    "净化": ["祈福"], "消磁": ["祈福"],
    "盘珠子": ["纳财"], "盘串": ["纳财"], "盘核桃": ["纳财"],
    "盘菩提": ["纳财"], "盘手串": ["纳财"], "买手串": ["纳财"],
    "买佛珠": ["纳财"], "买念珠": ["纳财"], "买文玩": ["纳财"],
    "买核桃": ["纳财"], "买菩提": ["纳财"], "买橄榄核": ["纳财"],
    "买琥珀": ["纳财"], "买蜜蜡": ["纳财"], "买绿松石": ["纳财"],
    "买南红": ["纳财"], "买和田玉": ["纳财"], "买翡翠": ["纳财"],
    "买珍珠": ["纳财"], "买玛瑙": ["纳财"], "买朱砂": ["纳财"],
    "买黄金": ["纳财"], "买金饰": ["纳财"], "买金项链": ["纳财"],
    "买金镯子": ["纳财"], "买金戒指": ["纳财"], "买铂金": ["纳财"],
    "买银饰": ["纳财"], "买银镯子": ["纳财"], "买玉镯": ["纳财"],
    "买玉佩": ["纳财"], "买玉佛": ["纳财"], "买吊坠": ["纳财"],
    "买项坠": ["纳财"], "买耳坠": ["纳财"], "买发簪": ["纳财"],
    "买发夹": ["纳财"], "买头饰": ["纳财"], "买胸针": ["纳财"],
    "买袖扣": ["纳财"], "买领带夹": ["纳财"], "买皮带": ["纳财"],
    "买腰带": ["纳财"], "买鞋带": ["纳财"],
    "做指甲": ["冠笄"], "涂指甲": ["冠笄"], "染指甲": ["冠笄"],
    "画指甲": ["冠笄"], "贴片": ["冠笄"], "做延长甲": ["冠笄"],
    "烫睫毛": ["冠笄"], "染睫毛": ["冠笄"], "画眉": ["冠笄"],
    "修眉": ["冠笄"], "刮眉": ["冠笄"], "拔眉": ["冠笄"],
    "漂眉": ["冠笄"], "洗眉": ["冠笄"], "种发": ["冠笄"],
    "育发": ["冠笄"], "漂头": ["冠笄"], "挑染": ["冠笄"],
    "做造型": ["冠笄"], "盘头": ["冠笄"], "编发": ["冠笄"],
    "扎头发": ["冠笄"], "接发": ["冠笄"], "戴假发": ["冠笄"],
    "买假发": ["纳财"], "换发型": ["冠笄"], "弄头发": ["冠笄"],
    "点痣": ["求医", "治病", "求医疗病"], "祛痣": ["求医", "治病", "求医疗病"],
    "点斑": ["求医", "治病", "求医疗病"], "祛斑": ["求医", "治病", "求医疗病"],
    "微针": ["求医", "治病", "求医疗病"], "热玛吉": ["求医", "治病", "求医疗病"],
    "超声刀": ["求医", "治病", "求医疗病"], "肉毒": ["求医", "治病", "求医疗病"],
    "填充": ["求医", "治病", "求医疗病"], "垫下巴": ["求医", "治病", "求医疗病"],
    "隆鼻": ["求医", "治病", "求医疗病"], "开眼角": ["求医", "治病", "求医疗病"],
    "埋线": ["求医", "治病", "求医疗病"], "拉皮": ["求医", "治病", "求医疗病"],
    "溶脂": ["求医", "治病", "求医疗病"], "吸脂": ["求医", "治病", "求医疗病"],
    "抽脂": ["求医", "治病", "求医疗病"], "丰胸": ["求医", "治病", "求医疗病"],
    "隆胸": ["求医", "治病", "求医疗病"],
    "做护理": ["沐浴"], "做头皮": ["沐浴"], "做头疗": ["沐浴"],
    "做水疗": ["沐浴"], "做脸": ["沐浴"], "洗脸": ["沐浴"],
    "做面部": ["沐浴"], "做小气泡": ["沐浴"], "做去角质": ["沐浴"],
    "做面膜": ["沐浴"], "敷脸": ["沐浴"], "蒸脸": ["沐浴"],
    "拨筋": ["沐浴"], "采耳": ["沐浴"], "洗脚": ["沐浴"],
    "做足疗": ["沐浴"], "做脚": ["沐浴"], "修脚": ["沐浴"],
    "泡汤": ["沐浴"], "净身": ["沐浴"],
    "做清洁": ["解除", "沐浴"],
    # R4631a：育婴/宠物/烹饪/农事四簇。
    "断母乳": ["解除", "求嗣"], "开荤": ["求嗣"],
    "剃胎毛": ["冠笄"], "剪胎发": ["冠笄"], "留胎毛": ["冠笄"],
    "做胎毛笔": ["冠笄"], "做手足印": ["冠笄"],
    "拍百天照": ["求名", "谒贵"], "办百日": ["求嗣", "谒贵"],
    "过生日": ["求名", "谒贵"],
    "办准生证": ["谒贵"], "办出生证": ["谒贵"], "领出生证": ["谒贵"],
    "做nt": ["求医", "治病", "求医疗病"], "做四维": ["求医", "治病", "求医疗病"],
    "做排畸": ["求医", "治病", "求医疗病"], "接种": ["求医", "治病", "求医疗病"],
    "打预防针": ["求医", "治病", "求医疗病"], "打狂犬": ["求医", "治病", "求医疗病"],
    "儿保": ["求医", "治病", "求医疗病"], "做儿保": ["求医", "治病", "求医疗病"],
    "报名幼儿园": ["入学"], "报辅导班": ["入学"],
    "试听": ["入学"], "试课": ["入学"],
    "起名字": ["求名"], "取名": ["求名"],
    "买猫": ["进人口", "纳财"], "买狗": ["进人口", "纳财"],
    "买仓鼠": ["进人口", "纳财"], "买鸟": ["进人口", "纳财"],
    "买鹦鹉": ["进人口", "纳财"], "买兔子": ["进人口", "纳财"],
    "买龙猫": ["进人口", "纳财"], "买鱼": ["进人口", "纳财"],
    "买猫爬架": ["纳财"], "买狗窝": ["纳财"], "买猫窝": ["纳财"],
    "买鱼缸": ["纳财"], "训狗": ["捕捉"], "训猫": ["捕捉"],
    "打芯片": ["谒贵"],
    "做饭": ["纳财"], "做菜": ["纳财"], "下厨": ["纳财"],
    "烘焙": ["纳财"], "烤蛋糕": ["纳财"], "做蛋糕": ["纳财"],
    "做面包": ["纳财"], "做饼干": ["纳财"], "做月饼": ["纳财"],
    "做汤圆": ["纳财"], "包饺子": ["纳财"], "包粽子": ["纳财"],
    "包包子": ["纳财"], "蒸馒头": ["纳财"], "发面": ["纳财"],
    "腌菜": ["纳财"], "腌肉": ["纳财"], "腌蛋": ["纳财"],
    "腌咸蛋": ["纳财"], "做泡菜": ["纳财"], "做酸菜": ["纳财"],
    "做咸菜": ["纳财"], "做酱": ["纳财"], "做豆瓣酱": ["纳财"],
    "做辣酱": ["纳财"], "酿米酒": ["纳财"], "酿酒": ["纳财"],
    "泡酒": ["纳财"], "泡药酒": ["纳财"], "卤肉": ["纳财"],
    "炖汤": ["纳财"], "煲汤": ["纳财"], "熬汤": ["纳财"],
    "熬粥": ["纳财"], "煮茶": ["纳财"], "煮奶茶": ["纳财"],
    "泡茶": ["纳财"], "做咖啡": ["纳财"], "烤肉": ["纳财"],
    "摆酒": ["谒贵", "出行"], "赶集": ["纳财", "出行"],
    "早市": ["出行", "纳财"], "夜市": ["出行", "纳财"],
    "出摊": ["开市", "纳财"], "腌腊肉": ["纳财"], "灌香肠": ["纳财"],
    "晒腊肉": ["纳财"], "晒鱼干": ["纳财"], "晒萝卜干": ["纳财"],
    "晒豆角": ["纳财"], "晒陈皮": ["纳财"], "晒菜干": ["纳财"],
    "晒果干": ["纳财"], "晾腊肠": ["纳财"], "熏腊肉": ["纳财"],
    "做腊肉": ["纳财"], "做腊肠": ["纳财"],
    "收蜂蜜": ["捕捉"], "割蜂蜜": ["捕捉"], "采蜜": ["捕捉"],
    "摘果": ["栽种"], "摘苹果": ["栽种"], "摘橘子": ["栽种"],
    "摘葡萄": ["栽种"], "摘樱桃": ["栽种"], "摘桃": ["栽种"],
    "摘梨": ["栽种"], "摘柿子": ["栽种"], "摘枣": ["栽种"],
    "摘核桃": ["栽种"], "摘栗子": ["栽种"], "摘茶叶": ["栽种"],
    "采茶": ["栽种"], "摘菜": ["栽种"], "摘豆角": ["栽种"],
    "摘黄瓜": ["栽种"], "摘西瓜": ["栽种"],
    "收麦子": ["栽种"], "收稻子": ["栽种"], "收玉米": ["栽种"],
    "收花生": ["栽种"], "收红薯": ["栽种"], "收土豆": ["栽种"],
    "收白菜": ["栽种"], "收萝卜": ["栽种"], "收菜": ["栽种"],
    "收庄稼": ["栽种"], "翻地": ["动土"], "犁地": ["动土"],
    "播种": ["栽种"], "插秧": ["栽种"], "栽秧": ["栽种"],
    "栽苗": ["栽种"], "定植": ["栽种"], "剪枝": ["栽种"],
    "打药": ["栽种"], "除虫": ["栽种"], "搭棚": ["栽种"],
    "搭架子": ["栽种"], "绑蔓": ["栽种"], "授粉": ["栽种"],
    "疏果": ["栽种"], "套袋": ["栽种"],
    "晒谷": ["栽种"], "晒粮": ["栽种"], "晒麦子": ["栽种"],
    "晒稻子": ["栽种"], "晒玉米": ["栽种"],
    "卖粮": ["纳财"], "卖菜": ["纳财"], "赶集卖菜": ["纳财", "开市"],
    # R4636a：婚俗礼仪/祭祀法事/丧葬/经营账务/行政手续五簇。
    "纳彩": ["嫁娶", "纳采"], "过大礼": ["嫁娶", "纳财"],
    "议婚": ["嫁娶", "纳采", "订盟"], "说媒": ["嫁娶", "纳采"],
    "定亲": ["嫁娶", "订盟"], "办婚礼": ["嫁娶", "谒贵"],
    "办酒": ["嫁娶", "谒贵"], "办喜酒": ["嫁娶", "谒贵"],
    "上梁": ["修造", "动土"], "封顶": ["修造", "动土"],
    "订盟": ["嫁娶", "纳采"],  # R4641a：订盟是死词→嫁娶+纳采
    "买对戒": ["嫁娶", "纳财"], "试妆": ["冠笄"],
    "裁喜服": ["嫁娶", "冠笄"], "做喜服": ["嫁娶", "冠笄"],
    "绣喜字": ["嫁娶"], "布置婚房": ["嫁娶", "安床"],
    "铺喜床": ["嫁娶", "安床"], "安喜床": ["嫁娶", "安床"],
    "贴喜字": ["嫁娶"], "挂灯笼": ["嫁娶"], "贴窗花": ["嫁娶"],
    "扎花车": ["嫁娶"],
    "供饭": ["祭祀"], "摆供": ["祭祀"], "供果": ["祭祀"],
    "供灯": ["祭祀"], "点长明灯": ["祭祀"],
    "放河灯": ["祭祀", "祈福"], "放莲花灯": ["祭祀", "祈福"],
    "诵经": ["祈福"], "念经": ["祈福"], "抄经": ["祈福"],
    "礼佛": ["祭祀", "祈福"], "拜灶神": ["祭祀"], "敬香": ["祭祀"],
    "磕长头": ["祭祀", "祈福"],
    "放鱼": ["祈福", "解除"], "放鸟": ["祈福", "解除"],
    "施食": ["祭祀", "祈福"], "斋僧": ["祭祀", "祈福"],
    "布施": ["祭祀", "祈福"], "结缘": ["祭祀", "祈福"],
    "皈依": ["祈福"], "受戒": ["祈福"], "请佛像": ["祈福"],
    "安神位": ["祭祀"], "安香炉": ["祭祀"], "设香案": ["祭祀"],
    "做百日": ["祭祀"], "内墓": ["安葬", "破土"],
    "海葬": ["安葬"], "树葬": ["安葬"],
    "试营业": ["开市"], "剪彩": ["开市"], "挂牌": ["开市"],
    "挂招牌": ["开市"], "换招牌": ["开市"], "装门头": ["开市"],
    "进设备": ["开市", "纳财"], "进货": ["纳财", "开市"],
    "备料": ["纳财"], "备货": ["纳财"],
    "签铺面": ["立券", "纳财"], "租铺面": ["纳财", "立券"],
    "看铺面": ["开市", "纳财"], "盘店": ["开市", "纳财"],
    "转店": ["立券", "纳财"], "兑店": ["立券", "纳财"],
    "关店": ["解除"], "歇业": ["解除"], "停业": ["解除"],
    "复工": ["开市"], "复产": ["开市"],
    "上架": ["开市", "纳财"], "发新品": ["开市", "纳财"],
    "首播": ["开市", "纳财"], "发货": ["纳财"], "补货": ["纳财"],
    "盘点": ["纳财"], "盘库": ["纳财"], "对账": ["纳财"],
    "结账": ["纳财"], "做账": ["纳财"], "记账": ["纳财"],
    "清账": ["纳财"], "催款": ["纳财"], "回款": ["纳财"],
    "放账": ["纳财"], "赊账": ["纳财"], "汇款": ["纳财"],
    "换汇": ["纳财"], "购汇": ["纳财"], "买债券": ["纳财"],
    "定存": ["纳财"], "存定期": ["纳财"],
    "抵押": ["立券", "纳财"], "质押": ["立券", "纳财"],
    "担保": ["立券", "纳财"], "销户": ["解除"], "销卡": ["解除"],
    "激活卡": ["立券", "纳财"], "涨额度": ["纳财"],
    "认证": ["谒贵"], "天猫": ["开市", "立券"], "入驻": ["开市", "立券"],
    "办资质": ["谒贵"], "审证": ["谒贵"], "续证": ["谒贵"],
    "注销": ["解除"], "办注销": ["解除"],
    "登记": ["谒贵"], "办登记": ["谒贵"], "交材料": ["谒贵"],
    "递材料": ["谒贵"], "递申请": ["谒贵"], "提交申请": ["谒贵"],
    "走流程": ["谒贵"], "续约": ["立券"], "解聘": ["解除"],
    "办退休": ["解除"], "退休": ["解除"],
    "领退休金": ["纳财", "谒贵"], "办养老金": ["纳财", "谒贵"],
    "领失业金": ["纳财", "谒贵"],
    # R4651a：宗教修行/棋牌户外/学校/园艺四簇。
    "去道观": ["祭祀", "祈福"], "进庙": ["祭祀", "祈福"],
    "进观": ["祭祀", "祈福"], "拜道": ["祭祀", "祈福"],
    "拜三清": ["祭祀", "祈福"], "拜龙王": ["祭祀", "祈福"],
    "求平安": ["祭祀", "祈福"], "求姻缘": ["祭祀", "祈福"],
    "求学业": ["祭祀", "祈福"], "求事业": ["祭祀", "祈福"],
    "求健康": ["祭祀", "祈福"],
    "下愿": ["祈福"], "发愿": ["祈福"], "起愿": ["祈福"],
    "愿成": ["祭祀", "祈福"], "求雨": ["祭祀", "祈福"],
    "打醮": ["祭祀"], "建醮": ["祭祀"],
    "做功德": ["祭祀", "祈福"], "随喜": ["祭祀", "祈福"],
    "添香油": ["祭祀", "祈福"], "捐功德": ["祭祀", "祈福"],
    "磕头": ["祭祀"], "领符": ["祈福"], "戴符": ["祈福"],
    "找先生": ["谒贵"], "找师傅": ["谒贵"], "收徒": ["进人口"],
    "传法": ["谒贵"],
    "打坐": ["祈福"], "禅修": ["祈福"], "闭关": ["祈福"],
    "静修": ["祈福"], "修行": ["祈福"],
    "过午不食": ["沐浴"], "持午": ["沐浴"],
    "念佛": ["祈福"], "念咒": ["祈福"], "持咒": ["祈福"],
    "拜忏": ["祭祀", "解除"], "礼忏": ["祭祀", "解除"],
    "做法会": ["祭祀"],
    "麻将": ["谒贵"], "斗地主": ["谒贵"], "炸金花": ["谒贵"],
    "围棋": ["谒贵"], "下棋": ["谒贵"], "象棋": ["谒贵"],
    "五子棋": ["谒贵"], "跳棋": ["谒贵"],
    "飞镖": ["出行"], "蹦床": ["出行"],
    "漂流": ["出行", "乘船"], "划船": ["出行", "乘船"],
    "皮划艇": ["出行", "乘船"], "帆船": ["出行", "乘船"],
    "龙舟": ["出行", "乘船"],
    "登高": ["出行", "登山"], "野营": ["出行"], "篝火": ["出行"],
    "夜钓": ["捕捉"], "打靶": ["田猎", "出行"], "射击": ["田猎", "出行"],
    "骑骆驼": ["出行"], "滑翔": ["出行"], "摩天轮": ["出行"],
    "漂流瓶": ["出行"],
    "领书": ["入学"], "发书": ["入学"], "领校服": ["入学"],
    "选班干部": ["求名", "谒贵"], "升旗": ["谒贵"],
    "国旗下": ["谒贵"], "早读": ["入学"], "放学": ["解除"],
    "借书": ["入学"], "还书": ["入学"], "占座": ["入学"],
    "泡馆": ["入学"], "外审": ["求名"], "拨穗": ["冠笄", "求名"],
    "校友会": ["谒贵"], "校庆": ["谒贵"], "院运会": ["出行", "谒贵"],
    "拔河": ["出行", "谒贵"], "合唱": ["求名", "谒贵"],
    "文艺汇演": ["求名", "谒贵"], "社团招新": ["入学", "谒贵"],
    "百团大战": ["入学", "谒贵"], "退社团": ["解除"],
    "首映": ["出行"], "追星": ["出行"], "花展": ["出行"],
    "游园": ["出行"], "灯会": ["出行"], "庙会": ["出行", "祭祀"],
    "赶大集": ["纳财", "出行"], "郊游": ["出行"], "踏青": ["出行"],
    "赏枫": ["出行"], "看枫叶": ["出行"], "看银杏": ["出行"],
    "看樱花": ["出行"], "看桃花": ["出行"], "看梅花": ["出行"],
    "赏菊": ["出行"], "看荷花": ["出行"], "赏花": ["出行"],
    "摘花": ["栽种"], "采花": ["栽种"],
    "换盆": ["栽种"], "修根": ["栽种"], "叶插": ["栽种"],
    "扦插": ["栽种"], "翻土": ["栽种"], "松土": ["栽种"],
    "喷药": ["栽种"], "摘心": ["栽种"], "打顶": ["栽种"],
    "收种子": ["栽种"], "晒种": ["栽种"],
    "吃素": ["沐浴", "解除"],

    # R4656a：房产交易/装修工序/车务养护/办公杂务/放榜学籍六簇。
    "量房": ["修造"], "收房": ["入宅"], "验房": ["入宅"],
    "交房": ["入宅"], "拿钥匙": ["入宅"], "领钥匙": ["入宅"],
    "网签": ["立券", "纳财"], "办产证": ["立券", "谒贵"],
    "办房产证": ["立券", "谒贵"], "领房产证": ["立券", "谒贵"],
    "解押": ["解除"], "赎楼": ["纳财", "立券"],
    "放款": ["纳财"], "批贷": ["纳财"],
    "交首付": ["纳财", "立券"], "付首付": ["纳财", "立券"],
    "退首付": ["解除"], "谈价": ["纳财"], "还价": ["纳财"],
    "加名": ["立券", "谒贵"], "去名": ["立券", "谒贵"],
    "赠与": ["立券"], "继承房产": ["立券", "谒贵"],
    "析产": ["立券", "谒贵"], "挂盘": ["立券", "纳财"],
    "卖房": ["立券", "纳财"], "签卖房": ["立券", "纳财"],
    "委托中介": ["谒贵", "立券"], "找中介": ["谒贵", "立券"],
    "换中介": ["谒贵", "立券"], "拍房": ["诉讼", "纳财"],
    "法拍": ["诉讼", "纳财"], "开荒保洁": ["解除"],
    "装窗帘": ["修造"], "安窗帘": ["修造"], "装灯": ["修造"],
    "装灯具": ["修造"], "装热水器": ["修造"], "装油烟机": ["修造"],
    "装马桶": ["修造"], "装浴室柜": ["修造"], "装花洒": ["修造"],
    "装净水器": ["修造"], "装新风": ["修造"], "装地暖": ["修造"],
    "装暖气": ["修造"], "贴瓷砖": ["修造"], "刷墙": ["修造"],
    "刮腻子": ["修造"], "喷漆": ["修造"], "做美缝": ["修造"],
    "打柜子": ["修造"], "装柜子": ["修造"], "装门": ["修造"],
    "装窗": ["修造"], "封阳台": ["修造"], "包阳台": ["修造"],
    "搭阳光房": ["修造"], "改水电": ["修造"], "走水电": ["修造"],
    "开槽": ["修造"], "拉电": ["修造"], "装开关": ["修造"],
    "装插座": ["修造"], "安开关": ["修造"], "换门锁": ["修造"],
    "装锁": ["修造"], "进家具": ["入宅"], "进家电": ["入宅"],
    "装床": ["安床"], "装衣柜": ["修造"], "装沙发": ["修造"],
    "安灶": ["修造"], "安灶台": ["修造"], "开灶": ["入宅"],
    "温锅": ["入宅"], "暖房": ["入宅"],
    "加气": ["出行"], "镀膜": ["修造"], "镀晶": ["修造"],
    "贴车膜": ["修造"], "贴隐形车衣": ["修造"],
    "装行车记录仪": ["修造"], "装脚垫": ["修造"],
    "买脚垫": ["纳财"], "装坐垫": ["修造"], "换座套": ["修造"],
    "缝把套": ["修造"], "停车": ["出行"], "办停车卡": ["立券"],
    "包车": ["出行", "立券"], "租共享车": ["出行", "立券"],
    "精洗": ["修造"], "洗内饰": ["修造"], "消毒": ["修造"],
    "除味": ["修造"], "窗膜": ["修造"],
    "装etc": ["立券"], "办etc": ["立券"], "激活etc": ["立券"],
    "打照片": ["纳财"], "打印": ["谒贵"], "复印": ["谒贵"],
    "扫描": ["谒贵"], "传真": ["谒贵"], "拍一寸照": ["求名"],
    "拍免冠照": ["求名"], "照相": ["求名"], "真照片": ["求名"],
    "刻章": ["立券"], "刻公章": ["立券"], "做标书": ["求名"],
    "装订": ["纳财"], "胶装": ["纳财"], "塑封": ["纳财"],
    "覆膜": ["纳财"], "洗照片": ["纳财"], "做相册": ["纳财"],
    "写春联": ["祈福"], "写福字": ["祈福"], "写信": ["出行"],
    "寄信": ["出行"], "寄明信片": ["出行"], "寄包裹": ["出行", "纳财"],
    "发快递": ["出行", "纳财"], "寄大件": ["出行", "纳财"],
    "寄被子": ["出行", "纳财"], "寄书": ["出行", "纳财"],
    "寄存": ["纳财"], "存包": ["纳财"], "租柜": ["纳财"],
    "租仓": ["纳财"], "入库": ["纳财"], "出库": ["纳财"],
    "走人情": ["谒贵"], "抢购": ["纳财"], "好评": ["谒贵"],
    "返现": ["纳财"], "兑换": ["纳财"], "囤券": ["纳财"],
    "充油卡": ["纳财"], "充会员": ["纳财"], "续会员": ["纳财"],
    "充游戏": ["纳财"], "买游戏": ["纳财"], "买皮肤": ["纳财"],
    "氪金": ["纳财"], "打新": ["纳财", "求名"], "抢新": ["纳财"],
    "抢号": ["纳财"], "摇号": ["纳财"], "中签": ["纳财"],
    "查分": ["求名"], "查成绩": ["求名"], "出分": ["求名"],
    "出成绩": ["求名"], "查排名": ["求名"], "报志愿": ["求名"],
    "查录取": ["求名"], "领通知书": ["求名"], "收通知书": ["求名"],
    "注册": ["入学"],
    "买空调": ["纳财"], "买电视": ["纳财"], "买沙发": ["纳财"],
    "买窗帘": ["纳财"], "网购": ["纳财"], "下单": ["纳财"],
    "二手卖掉": ["纳财"], "闲鱼卖": ["纳财"], "卖闲置": ["纳财"],
    "寄快递": ["纳财"], "收件": ["纳财"], "取件": ["纳财"],
    "物流": ["纳财"],
    # R4466b：清理/退换簇
    "换季整理": ["解除"], "断舍离": ["解除"], "扔东西": ["解除"],
    "捐衣服": ["解除"], "旧物处理": ["解除"],
    "退款": ["解除"], "退货": ["解除"], "换货": ["解除"],
    "维权": ["诉讼"], "投诉": ["诉讼"],
    # R4466c：票务/出行/证件簇
    "机票": ["出行"], "订机票": ["出行"], "火车票": ["出行"],
    "抢火车票": ["出行"], "候补": ["出行"], "高铁": ["出行"],
    "动车": ["出行"], "坐高铁": ["出行"], "坐飞机": ["出行"],
    "航班": ["出行"], "值机": ["出行"], "登机": ["出行"],
    "延误": ["出行"], "改签": ["出行"], "退票": ["出行"],
    "长途车": ["出行"], "大巴": ["出行"],
    "轮船": ["乘船", "出行"], "坐船": ["乘船", "出行"],
    "邮轮": ["乘船", "出行"], "行李": ["出行"],
    "打包行李": ["出行"], "行李托运": ["出行"],
    "托运": ["出行"],
    "护照": ["出行"], "办护照": ["出行"], "通行证": ["出行"],
    "出入境": ["出行"], "海关": ["出行"], "免税店": ["纳财"],
    # R4466d：户外/观景簇
    "野炊": ["出行"], "温泉": ["沐浴"], "滑雪": ["出行"],
    "滑冰": ["出行"], "潜水": ["出行"], "冲浪": ["出行"],
    "海边": ["出行"], "沙滩": ["出行"],
    "看日出": ["出行"], "看日落": ["出行"],
    # R4471：娱乐/场馆/假事补键——游乐展馆演出归出行，桌游夜场归
    # 谒贵（与打麻将牌局同簇）；美容身体归沐浴；请假族归谒贵。
    "扑克": ["谒贵"], "剧本": ["谒贵"], "狼人杀": ["谒贵"],
    "蹦迪": ["谒贵"], "夜店": ["谒贵"], "酒吧": ["谒贵"],
    "去酒吧": ["谒贵"], "livehouse": ["谒贵"],
    "看演唱会": ["谒贵"],
    "电影": ["出行"], "游乐场": ["出行"], "游乐园": ["出行"],
    "过山车": ["出行"], "水上乐园": ["出行"], "溜冰": ["出行"],
    "游乐场玩": ["出行"], "公园": ["出行"], "动物园": ["出行"],
    "植物园": ["出行"], "博物馆": ["出行"], "美术馆": ["出行"],
    "看展": ["出行"], "展览": ["出行"], "画展": ["出行"],
    "艺术展": ["出行"], "漫展": ["出行"], "车展": ["出行"],
    "书店": ["出行"], "图书馆": ["出行"], "自习": ["入学"],
    "自习室": ["入学"], "图书馆自习": ["入学"],
    "咖啡馆": ["出行"], "咖啡厅": ["出行"], "下午茶": ["谒贵"],
    "奶茶店": ["出行"], "网红店": ["出行"], "探店": ["出行"],
    "打卡": ["出行"], "拍照": ["出行"], "写真": ["出行"],
    "拍写真": ["出行"], "婚纱照": ["嫁娶"], "拍婚纱": ["嫁娶"],
    "头纱": ["嫁娶"], "拍证件照": ["出行"], "证件照": ["出行"],
    "纹绣": ["沐浴"], "瘦脸针": ["沐浴"], "光子嫩肤": ["沐浴"],
    "皮肤管理": ["沐浴"], "按摩": ["沐浴"],
    "足疗": ["沐浴"], "推拿": ["沐浴"], "spa": ["沐浴"],
    "汗蒸": ["沐浴"], "汗蒸馆": ["沐浴"], "桑拿": ["沐浴"],
    "瑜伽": ["出行"], "普拉提": ["出行"], "撸铁": ["出行"],
    "举铁": ["出行"], "马拉松": ["出行"], "半马": ["出行"],
    "羽毛球": ["出行"], "乒乓球": ["出行"], "网球": ["出行"],
    "篮球": ["出行"], "足球": ["出行"], "踢足球": ["出行"],
    "打篮球": ["出行"], "排球": ["出行"], "羽毛球馆": ["出行"],
    "球馆": ["出行"], "台球": ["出行"], "保龄球": ["出行"],
    "射箭": ["出行"], "攀岩": ["出行"], "滑板": ["出行"],
    "轮滑": ["出行"], "飞盘": ["出行"], "骑车": ["出行"],
    "骑行": ["出行"], "自行车": ["出行"], "摩托": ["出行"],
    "机车": ["出行"], "飙车": ["出行"], "赛车": ["出行"],
    "卡丁车": ["出行"], "漂移": ["出行"], "马术": ["出行"],
    "骑马": ["出行"], "射箭馆": ["出行"], "真人cs": ["出行"],
    "打猎": ["田猎", "捕捉"], "鬼屋": ["出行"], "跳楼机": ["出行"],
    "跳伞": ["出行"], "滑翔伞": ["出行"], "热气球": ["出行"],
    "直升机": ["出行"], "无人机": ["出行"], "放风筝": ["出行"],
    "风筝": ["出行"], "野钓": ["捕捉"], "海钓": ["捕捉"],
    "钓虾": ["捕捉"], "赶海": ["捕捉", "出行"],
    "摘草莓": ["出行"], "采摘": ["出行"], "果园": ["出行"],
    "农家乐": ["出行"], "农家乐去": ["出行"], "民宿": ["出行"],
    "住民宿": ["出行"], "客栈": ["出行"], "酒店": ["出行"],
    "订酒店": ["出行"], "度假村": ["出行"], "别墅": ["出行"],
    "房车": ["出行"], "自驾": ["出行"], "短途游": ["出行"],
    "周边游": ["出行"], "两日游": ["出行"], "长假": ["出行"],
    "黄金周": ["出行"], "休假": ["出行"],
    "请假": ["谒贵"], "年假": ["谒贵"], "婚假": ["谒贵"],
    # R4616a：校园宿舍+职场行政长尾——搬宿舍归移徙入宅（同搬家），
    # 换床归安床，学籍事归求名/入学/解除，行政手续归谒贵/立券纳财，
    # 班次归上任（同上班）。
    "换宿舍": ["移徙", "入宅"], "搬宿舍": ["移徙", "入宅"],
    "搬校区": ["移徙", "入宅"], "搬实验室": ["移徙", "入宅"],
    "换床位": ["安床"], "铺床": ["安床"],
    "查寝": ["谒贵"], "晚归": ["出行"],
    "找辅导员": ["谒贵"], "找老师": ["谒贵"], "找班委": ["谒贵"],
    "进社团": ["谒贵"], "竞选": ["求名", "谒贵"],
    "选班委": ["求名", "谒贵"],
    "转专业": ["入学"], "抢课": ["入学"], "选课": ["入学"],
    "交作业": ["求名"], "进实验室": ["入学"],
    "拍毕业照": ["求名"], "拿毕业证": ["求名"],
    "领毕业证": ["求名"], "拿学位证": ["求名"],
    "注销学籍": ["解除"], "退学": ["解除"], "休学": ["解除"],
    "复学": ["入学"], "竞聘": ["求名", "谒贵"],
    "二面": ["上任", "谒贵"], "背调": ["谒贵"],
    "签offer": ["立券", "纳财"], "offer": ["上任", "谒贵"],
    "带饭": ["出行"], "汇报": ["谒贵", "求名"],
    "做ppt": ["谒贵", "求名"], "讲ppt": ["谒贵", "求名"],
    "报账": ["纳财"], "盖公章": ["纳财"],
    "按手印": ["谒贵"], "按指纹": ["谒贵"], "录指纹": ["谒贵"],
    "人脸": ["谒贵"], "换休": ["谒贵"], "育儿假": ["谒贵"],
    "带薪假": ["谒贵"], "法定假": ["谒贵"], "三倍工资": ["纳财"],
    "值班": ["上任"], "排班": ["上任"], "倒班": ["上任"],
    # 班次用上-前缀——「早班/夜班/晚班」裸词会误中「早班车/夜班车」。
    "上夜班": ["上任"], "上早班": ["上任"], "上中班": ["上任"],
    "上晚班": ["上任"], "轮班": ["上任"], "换班": ["上任"],
    "调班": ["上任"],
    "产假": ["谒贵"], "陪产假": ["谒贵"], "病假": ["谒贵"],
    "事假": ["谒贵"], "丧假": ["谒贵"], "探亲假": ["谒贵"],
    "加班": ["上任"],
    # R4476a：婚恋亲事簇——见亲家拜堂酒归嫁娶，奔现相亲归出行+
    # 嫁娶，官宣同居确定关系归嫁娶，牵线做媒归嫁娶。
    "见公婆": ["嫁娶", "谒贵"], "见丈母娘": ["嫁娶", "谒贵"],
    "婚宴": ["嫁娶"], "办婚宴": ["嫁娶"], "求爱": ["嫁娶"],
    "追男生": ["嫁娶"], "追人": ["嫁娶"],
    "官宣": ["嫁娶"], "确定关系": ["嫁娶"], "公开关系": ["嫁娶"],
    "同居": ["嫁娶", "移徙"], "婚前同居": ["嫁娶", "移徙"],
    "牵线": ["嫁娶"], "做媒": ["嫁娶"], "当红娘": ["嫁娶"],
    "介绍对象": ["嫁娶"], "介绍朋友": ["嫁娶"],
    # R4476b：人情往来簇——随份子归嫁娶（喝喜酒口），送礼回礼
    # 道歉冰释归谒贵。
    "随份子": ["嫁娶"], "份子钱": ["嫁娶"], "随礼": ["嫁娶"],
    "见朋友": ["谒贵"], "见闺蜜": ["谒贵"], "闺蜜聚会": ["谒贵"],
    "团建": ["谒贵"], "公司团建": ["谒贵"], "年会": ["上任", "谒贵"],
    "年会表演": ["上任"], "应酬": ["谒贵"], "陪客户": ["谒贵"],
    "应酬局": ["谒贵"], "酒局": ["谒贵"], "酒场": ["谒贵"],
    "人情往来": ["谒贵"], "红包": ["谒贵"], "包红包": ["谒贵"],
    "送礼": ["谒贵"], "送礼物": ["谒贵"], "回礼": ["谒贵"],
    "还礼": ["谒贵"], "谢师宴": ["谒贵"], "谢师": ["谒贵"],
    "拜师": ["谒贵"], "拜师学艺": ["谒贵"],
    "认干亲": ["谒贵"], "认亲": ["谒贵"], "结拜": ["谒贵"],
    "义结金兰": ["谒贵"], "拜把子": ["谒贵"],
    "道歉": ["谒贵"], "赔礼": ["谒贵"], "赔不是": ["谒贵"],
    "认错": ["谒贵"], "求原谅": ["谒贵"], "冰释前嫌": ["谒贵"],
    "交友": ["谒贵"], "社交": ["谒贵"],
    "喝茶": ["谒贵"], "品茗": ["谒贵"], "品茶": ["谒贵"],
    "茶馆": ["谒贵"], "茶话会": ["谒贵"], "沙龙": ["谒贵"],
    "读书会": ["谒贵"],
    # R4476c：学术商务簇——讲座论坛峰会归入学+谒贵，培训进修归
    # 入学+求名，谈判签约归立券/谒贵，公司注册归开市+立券。
    "讲座": ["入学", "谒贵"], "论坛": ["入学", "谒贵"],
    "峰会": ["入学", "谒贵"], "研讨会": ["入学", "谒贵"],
    "学术会议": ["入学", "谒贵"], "学术报告": ["入学", "谒贵"],
    "演讲": ["入学", "谒贵"], "讲课": ["入学", "谒贵"],
    "授课": ["入学", "谒贵"], "开讲": ["入学", "谒贵"],
    "开课": ["入学", "谒贵"], "培训": ["入学", "求名"],
    "培训班": ["入学", "求名"], "进修": ["入学", "求名"],
    "研修班": ["入学", "求名"], "游学": ["出行", "入学"],
    "访学": ["入学", "谒贵"], "交流": ["谒贵", "入学"],
    "学术交流": ["入学", "谒贵"],
    "外派": ["上任"], "驻外": ["上任"],
    "考察": ["上任", "出行"], "调研": ["上任", "出行"],
    "走访": ["上任", "出行"], "拜访客户": ["谒贵"],
    "拜访供应商": ["谒贵"], "洽谈": ["谒贵"], "谈判": ["谒贵"],
    "商务谈判": ["谒贵"], "合作协议": ["立券"],
    "竞标": ["立券"], "投标": ["立券"], "开标": ["立券"],
    "中标": ["立券"], "招标": ["立券"], "招投标": ["立券"],
    "项目立项": ["上任"], "立项": ["上任"],
    "审批": ["谒贵", "上任"], "报批": ["谒贵", "上任"],
    "报备": ["谒贵", "上任"], "备案": ["谒贵", "上任"],
    "注册公司": ["开市", "立券"], "工商注册": ["开市", "立券"],
    "营业执照": ["开市", "立券"], "办执照": ["开市", "立券"],
    # R4476d：钱袋公差簇——贷款按揭保险报销报税归纳财，公积金
    # 社保办证归谒贵，谈薪归谒贵+上任。
    "对公账户": ["纳财"], "开对公户": ["纳财"],
    "贷款": ["纳财"], "申请贷款": ["纳财"], "房贷": ["纳财"],
    "车贷": ["纳财"], "消费贷": ["纳财"], "抵押贷款": ["纳财"],
    "按揭": ["纳财"], "办按揭": ["纳财"], "公积金": ["纳财"],
    "公积金贷款": ["纳财"], "保险": ["纳财"],
    "商业保险": ["纳财"], "重疾险": ["纳财"], "车险": ["纳财"],
    "续保": ["纳财"], "理赔": ["纳财"], "报销": ["纳财"],
    "发票": ["纳财"], "开发票": ["纳财"], "报销单": ["纳财"],
    "报税": ["纳财", "谒贵"], "个税": ["纳财"], "退税": ["纳财"],
    "汇算清缴": ["纳财"], "社保": ["谒贵"], "社保缴纳": ["谒贵"],
    "医保": ["谒贵"], "医保报销": ["谒贵"],
    "涨薪": ["谒贵", "上任"], "谈薪": ["谒贵", "上任"],
    "谈工资": ["谒贵", "上任"], "涨工资": ["谒贵", "上任"],
    "降薪": ["解除", "上任"], "辞退": ["解除"],
    "裸辞": ["解除", "上任"], "骑驴找马": ["解除", "上任"],
    "换岗": ["上任"], "调岗": ["上任"], "轮岗": ["上任"],
    "晋升": ["求名", "上任"], "评职称": ["求名"],
    "职称": ["求名"], "评级": ["求名"], "评优": ["求名"],
    "评先进": ["求名"], "绩效考核": ["上任", "求名"],
    "kpi": ["上任"], "okr": ["上任"], "述职": ["谒贵", "上任"],
    "试用期过": ["上任"], "接offer": ["上任"],
    "拒offer": ["上任"], "新员工": ["上任"], "工牌": ["上任"],
    "办公位": ["上任"], "工位": ["上任"],
    "交接": ["解除", "上任"], "档案": ["谒贵"], "调档": ["谒贵"],
    "三方协议": ["立券"], "就业协议": ["立券"], "签三方": ["立券"],
    "户口": ["谒贵", "移徙"], "落户": ["谒贵", "移徙"],
    "迁户口": ["谒贵", "移徙"], "居住证": ["谒贵"],
    "暂住证": ["谒贵"], "身份证": ["谒贵"], "办身份证": ["谒贵"],
    "换身份证": ["谒贵"], "面签": ["出行", "谒贵"],
    "递签": ["出行", "谒贵"], "出签": ["出行"], "拒签": ["出行"],
    "入境": ["出行"], "出境": ["出行"], "回国": ["出行"],
    "隔离": ["解除"], "核酸检测": ["求医", "治病"],
    # R4476e：医疗齿孕簇——就诊挂号归求医族，齿科全科归求医族，
    # 头疼脑热归求医族，孕产全链归求嗣（产检带求医腿）。
    "看医生": ["求医", "治病", "求医疗病"],
    "就医": ["求医", "治病", "求医疗病"],
    "就诊": ["求医", "治病", "求医疗病"],
    "挂号": ["求医", "治病", "求医疗病"],
    "预约挂号": ["求医", "治病", "求医疗病"],
    "专家号": ["求医", "治病", "求医疗病"],
    "拔智齿": ["求医", "治病", "求医疗病"],
    "补牙": ["求医", "治病", "求医疗病"],
    "矫正牙齿": ["求医", "治病", "求医疗病"],
    "整牙": ["求医", "治病", "求医疗病"],
    "正畸": ["求医", "治病", "求医疗病"],
    "种牙": ["求医", "治病", "求医疗病"],
    "镶牙": ["求医", "治病", "求医疗病"],
    "烤瓷牙": ["求医", "治病", "求医疗病"],
    "根管治疗": ["求医", "治病", "求医疗病"],
    "牙疼": ["求医", "治病"], "头疼": ["求医", "治病"],
    "肚子疼": ["求医", "治病"], "胃疼": ["求医", "治病"],
    "腰疼": ["求医", "治病"], "颈椎疼": ["求医", "治病"],
    "感冒": ["求医", "治病"], "发烧": ["求医", "治病"],
    "咳嗽": ["求医", "治病"], "过敏": ["求医", "治病"],
    "湿疹": ["求医", "治病"], "痘痘": ["求医", "治病"],
    "祛痘": ["求医", "治病"], "黑眼圈": ["求医", "治病"],
    "脱发": ["求医", "治病"], "植发": ["求医", "治病"],
    "生发": ["求医", "治病"], "失眠就诊": ["求医", "治病"],
    "心理咨询": ["求医", "治病"], "看心理医生": ["求医", "治病"],
    "抑郁就诊": ["求医", "治病"], "产后抑郁": ["求医疗病", "求嗣"],
    "月子": ["求嗣"], "坐月子": ["求嗣"], "产后恢复": ["求嗣"],
    "排卵期": ["求嗣"], "排卵日": ["求嗣"], "验孕": ["求嗣"],
    "验孕棒": ["求嗣"], "怀上": ["求嗣"], "早孕": ["求嗣"],
    "建卡": ["求嗣", "谒贵"], "建档": ["求嗣", "谒贵"],
    "四维彩超": ["求医疗病", "求嗣"], "b超": ["求医疗病", "求嗣"],
    "唐筛": ["求医疗病", "求嗣"], "无创dna": ["求医疗病", "求嗣"],
    "羊水穿刺": ["求医疗病", "求嗣"], "糖耐": ["求医疗病", "求嗣"],
    "胎心": ["求嗣"], "胎动": ["求嗣"], "顺产": ["求嗣"],
    "剖腹产": ["求嗣"], "待产": ["求嗣"], "临产": ["求嗣"],
    "预产期": ["求嗣"], "宝宝": ["求嗣"], "婴儿": ["求嗣"],
    "新生儿": ["求嗣"], "百日宴": ["求嗣", "冠笄"],
    # R4586e：满月酒/百岁宴同簇——庆娃宴归求嗣+谒贵双腿。
    "满月酒": ["求嗣", "谒贵"], "百岁宴": ["求嗣", "谒贵"],
    "周岁": ["冠笄", "求嗣"], "抓周": ["冠笄", "求嗣"],
    "改名": ["求名"], "改名换姓": ["求名"],
    "上户口": ["谒贵", "移徙"], "入户": ["谒贵", "移徙"],
    "入园": ["入学"], "上幼儿园": ["入学"], "幼升小": ["入学"],
    "小升初": ["入学"], "志愿填报": ["求名", "入学"],
    "填志愿": ["求名", "入学"], "选专业": ["求名", "入学"],
    "选学校": ["求名", "入学"], "择校": ["求名", "入学"],
    "学区房": ["纳财", "入学"], "买学区房": ["纳财", "入学"],
    # R4481a：看诊/调理簇——门诊名目全归求医族（医疗免责行
    # 由 _MED_SCENE_TERMS 自动叠），症状词同族。
    "配眼镜": ["求医", "治病", "求医疗病"],
    "验光": ["求医", "治病", "求医疗病"],
    "换眼镜": ["求医", "治病", "求医疗病"],
    "三伏贴": ["求医", "治病", "求医疗病"],
    "三九贴": ["求医", "治病", "求医疗病"],
    "把脉": ["求医", "治病", "求医疗病"],
    "针灸": ["求医", "治病", "求医疗病"],
    "拔罐": ["求医", "治病", "求医疗病"],
    "刮痧": ["求医", "治病", "求医疗病"],
    "艾灸": ["求医", "治病", "求医疗病"],
    "中药": ["求医", "治病", "求医疗病"],
    "喝中药": ["求医", "治病", "求医疗病"],
    "抓中药": ["求医", "治病", "求医疗病"],
    "煎药": ["求医", "治病", "求医疗病"],
    "药方": ["求医", "治病", "求医疗病"],
    "偏方": ["求医", "治病", "求医疗病"],
    "秘方": ["求医", "治病", "求医疗病"],
    "老中医": ["求医", "治病", "求医疗病"],
    "痛经": ["求医", "治病"], "月经不调": ["求医", "治病"],
    "经期": ["求医", "治病"], "大姨妈": ["求医", "治病"],
    "例假": ["求医", "治病"], "便秘": ["求医", "治病"],
    "拉肚子": ["求医", "治病"], "腹泻": ["求医", "治病"],
    "肠胃炎": ["求医", "治病"], "胃病": ["求医", "治病"],
    "痔疮": ["求医", "治病"], "荨麻疹": ["求医", "治病"],
    "皮炎": ["求医", "治病"], "脚气": ["求医", "治病"],
    "灰指甲": ["求医", "治病"], "皮肤病": ["求医", "治病"],
    "关节炎": ["求医", "治病"], "风湿": ["求医", "治病"],
    "痛风": ["求医", "治病"], "高血压": ["求医", "治病"],
    "低血压": ["求医", "治病"], "糖尿病": ["求医", "治病"],
    "脂肪肝": ["求医", "治病"], "甲状腺": ["求医", "治病"],
    "结节": ["求医", "治病"], "贫血": ["求医", "治病"],
    "缺钙": ["求医", "治病"], "骨质疏松": ["求医", "治病"],
    "腰椎间盘突出": ["求医", "治病"], "肩周炎": ["求医", "治病"],
    "腱鞘炎": ["求医", "治病"], "颈椎": ["求医", "治病"],
    "腰椎": ["求医", "治病"], "腰间盘": ["求医", "治病"],
    "鼠标手": ["求医", "治病"],
    # R4481b：戒断/减重簇——戒烟戒酒辟谷断食归解除。
    "戒烟": ["解除"], "戒酒": ["解除"], "戒烟戒酒": ["解除"],
    "减肥": ["解除"], "减脂": ["解除"], "减重": ["解除"],
    "瘦身": ["解除"], "轻断食": ["解除"], "节食": ["解除"],
    "断食": ["解除"], "辟谷": ["解除"], "生酮": ["解除"],
    # R4481c：采买簇——菜市超市囤货锅碗归纳财。
    "买菜": ["纳财"], "菜市场": ["纳财"], "超市": ["纳财"],
    "逛超市": ["纳财"], "便利店": ["纳财"], "囤菜": ["纳财"],
    "囤粮": ["纳财"], "囤物资": ["纳财"], "调料": ["纳财"],
    "买调料": ["纳财"], "柴米油盐": ["纳财"], "餐具": ["纳财"],
    "买餐具": ["纳财"], "锅具": ["纳财"], "买锅": ["纳财"],
    "不粘锅": ["纳财"], "空气炸锅": ["纳财"], "烤箱": ["纳财"],
    "微波炉": ["纳财"], "电饭煲": ["纳财"], "破壁机": ["纳财"],
    "榨汁机": ["纳财"], "养生壶": ["纳财"], "电热水壶": ["纳财"],
    "保温杯": ["纳财"], "点外卖": ["纳财"], "叫外卖": ["纳财"],
    "泡脚": ["沐浴"], "足浴": ["沐浴"], "药浴": ["沐浴"],
    # R4481d：美睫绣眉归冠笄（与纹眉同腿）；脱毛族归沐浴。
    "植眉": ["冠笄"], "绣眉": ["冠笄"], "半永久": ["冠笄"],
    "美睫": ["冠笄"], "接睫毛": ["冠笄"], "睫毛精": ["冠笄"],
    "脱毛": ["沐浴"], "脱毛膏": ["沐浴"], "蜜蜡脱毛": ["沐浴"],
    "激光脱毛": ["沐浴"], "冰点脱毛": ["沐浴"], "永久脱毛": ["沐浴"],
    "刮毛": ["沐浴"], "剃毛": ["沐浴"], "私处脱毛": ["沐浴"],
    "比基尼脱毛": ["沐浴"],
    # R4486a：宠物簇——领进家门归进人口；粮砂归纳财；驱虫归解除；
    # 美容修爪归沐浴；就医归求医；收养领养同进人口。
    "养仓鼠": ["进人口"], "养乌龟": ["进人口"], "养兔子": ["进人口"],
    "接狗": ["进人口"], "带狗": ["进人口"], "收养": ["进人口"],
    "流浪猫": ["进人口"], "流浪狗": ["进人口"],
    "遛狗": ["出行"], "遛猫": ["出行"],
    "修爪": ["沐浴"], "猫砂": ["纳财"], "猫粮": ["纳财"],
    "狗粮": ["纳财"], "驱虫": ["解除"], "寄养": ["谒贵"],
    # R4486b：宴席簇——寿宴回门答谢升学庆功家宴归谒贵；回门宴带嫁娶。
    "寿宴": ["谒贵"], "过寿": ["谒贵"], "做寿": ["谒贵"],
    "祝寿": ["谒贵"], "寿礼": ["谒贵"], "寿礼赠送": ["谒贵"],
    "回门": ["嫁娶", "谒贵"], "回门宴": ["嫁娶", "谒贵"],
    "答谢宴": ["谒贵"], "升学宴": ["谒贵"], "庆功宴": ["谒贵"],
    "家宴": ["谒贵"], "办酒席": ["谒贵"], "喝喜酒": ["谒贵"],
    "喜宴": ["谒贵"],
    # R4541k：亲走簇——回娘家/探亲/走亲戚都归谒贵（拜访辈）。
    "回娘家": ["谒贵"], "探亲": ["谒贵"], "走亲戚": ["谒贵"],
    "串亲戚": ["谒贵"], "看亲戚": ["谒贵"], "走亲戚串门": ["谒贵"],
    # R4486c：车辆簇——证照归立券/求名；保养维修归修造；租购
    # 归纳财；日常出行归出行。
    "上牌": ["立券", "纳财"], "验车": ["谒贵"], "年检": ["谒贵"],
    "年审": ["谒贵"], "科目一": ["求名"], "科目四": ["求名"],
    "练车": ["入学", "求名"], "学车": ["入学", "求名"],
    "陪练": ["入学", "求名"], "贴膜": ["修造"], "车贴膜": ["修造"],
    "保养": ["修造"], "汽车保养": ["修造"], "修车": ["修造"],
    "修车铺": ["修造"], "换胎": ["修造"], "补胎": ["修造"],
    "拖车": ["修造"], "加油": ["纳财"], "充电": ["纳财"],
    "充电桩": ["纳财"], "过户": ["立券"], "过户车": ["立券"],
    "卖车": ["纳财"], "二手车": ["纳财"], "租车": ["纳财", "出行"],
    "共享汽车": ["出行"], "代驾": ["出行"], "拼车": ["出行"],
    "顺风车": ["出行"], "网约车": ["出行"], "打车": ["出行"],
    "坐出租": ["出行"], "公交": ["出行"], "地铁": ["出行"],
    "通勤": ["出行"], "开车": ["出行"], "电车": ["纳财"],
    "电动车": ["纳财"], "电瓶车": ["纳财"], "买电动车": ["纳财"],
    # R4486d：缴费办卡簇——水电话费物业归纳财；办卡归立券+纳财。
    "充电费": ["纳财"], "交电费": ["纳财"], "交水费": ["纳财"],
    "交燃气费": ["纳财"], "交房租": ["纳财"], "交房租去": ["纳财"],
    "缴物业费": ["纳财"], "物业费": ["纳财"], "网费": ["纳财"],
    "话费": ["纳财"], "充话费": ["纳财"], "充值": ["纳财"],
    "会员充值": ["纳财"], "办卡": ["立券", "纳财"],
    "健身房办卡": ["立券", "纳财"],
    # R4486e：沐浴簇补漏——剃须修面泡澡搓澡洗浴正骨。
    "剃须": ["冠笄"], "修面": ["冠笄"], "泡澡": ["沐浴"],
    "搓澡": ["沐浴"], "洗浴": ["沐浴"], "正骨": ["求医", "治病"],
    # R4491a：农作园艺簇——栽种族；买花花卉市场归纳财。
    "菜地": ["栽种"], "菜园": ["栽种"], "施肥": ["栽种"],
    "收割": ["栽种"], "除草": ["栽种"], "移栽": ["栽种"],
    "嫁接": ["栽种"], "浇水": ["栽种"], "园艺": ["栽种"],
    "园丁": ["栽种"], "修剪": ["栽种"], "盆景": ["栽种"],
    "多肉": ["栽种"], "绿植": ["栽种"], "盆栽": ["栽种"],
    "买花": ["纳财"], "花卉市场": ["纳财"], "插花": ["栽种"],
    # R4491b：手艺书画簇——修造=造作；书画归入学；摄影归出行。
    "裁缝": ["修造"], "缝补": ["修造"], "织毛衣": ["修造"],
    "织围巾": ["修造"], "做手工": ["修造"], "手工diy": ["修造"],
    "泥塑": ["修造"], "陶艺": ["修造"], "皮具": ["修造"],
    "编织": ["修造"], "刺绣": ["修造"], "十字绣": ["修造"],
    "钩针": ["修造"], "剪纸": ["修造"], "刺绣课": ["入学"],
    "书法": ["入学"], "练字": ["入学"], "国画": ["入学"],
    "素描": ["入学"], "油画": ["入学"], "水彩": ["入学"],
    "摄影": ["出行"], "人像摄影": ["出行"],
    # R4491c：金融司法簇——转账提现发薪归纳财；签约公证立券；
    # 仲裁出庭归诉讼；公司变更注销按立券/解除分。
    "转账": ["纳财"], "提现": ["纳财"], "发工资": ["纳财"],
    "发工资去": ["纳财"], "发薪": ["纳财"], "包工程": ["修造", "立券"],
    "签字": ["立券"], "盖章": ["立券"], "公证": ["立券"],
    "公证处": ["立券"], "仲裁": ["诉讼"], "上诉": ["诉讼"],
    "起诉": ["诉讼"], "法院": ["诉讼"], "出庭": ["诉讼"],
    "开庭": ["诉讼"], "调解": ["诉讼"], "复婚": ["嫁娶"],
    "再婚": ["嫁娶"], "分居": ["移徙"], "更名": ["求名"],
    "公司更名": ["求名"], "公司注销": ["解除"], "注销公司": ["解除"],
    "公司变更": ["立券"], "法人变更": ["立券"], "股权": ["立券", "纳财"],
    "股权转让": ["立券", "纳财"], "股份": ["立券", "纳财"],
    "散伙": ["解除"], "拆伙": ["解除"], "退伙": ["解除"],
    "合资": ["立券"], "合作": ["立券"],
    # R4491d：招财饰物簇——摆件挂件归纳财；符箓平安归祈福；
    # 驱邪化煞斩桃花归解除。
    "招财猫": ["纳财"], "貔貅": ["纳财"], "聚财": ["纳财"],
    "摆件": ["纳财"], "吉祥物": ["纳财"], "招财": ["纳财"],
    "聚宝盆": ["纳财"], "摇钱树": ["纳财"], "金蟾": ["纳财"],
    "平安符": ["祈福"], "护身符": ["祈福"], "求符": ["祈福"],
    "画符": ["祈福"], "符纸": ["祈福"], "符水": ["祈福"],
    "平安扣": ["祈福"], "红绳": ["祈福"],
    "驱邪": ["解除"], "辟邪": ["解除"], "驱鬼": ["解除"],
    "净宅": ["解除"], "洒净": ["解除"], "化煞": ["解除"],
    "斩桃花": ["解除"], "化小人": ["解除"], "防小人": ["解除"],
    # R4491e：庙宇祭祀簇——进庙归出行+祭祀；祭拜归祭祀+祈福；
    # 法事道场归祭祀。
    "关帝庙": ["出行", "祭祀"], "城隍庙": ["出行", "祭祀"],
    "土地庙": ["出行", "祭祀"], "妈祖庙": ["出行", "祭祀"],
    "龙王庙": ["出行", "祭祀"], "月老庙": ["出行", "祭祀"],
    "送子观音": ["求嗣", "祈福"], "拜菩萨": ["祭祀", "祈福"],
    "拜关公": ["祭祀", "祈福"], "拜月老": ["祭祀", "祈福"],
    "拜土地": ["祭祀", "祈福"], "拜山神": ["祭祀", "祈福"],
    "拜祖先": ["祭祀"], "拜祭": ["祭祀"], "上坟": ["祭祀"],
    "祭扫": ["祭祀"], "祭日": ["祭祀"], "忌日": ["祭祀"],
    "头七": ["祭祀"], "三七": ["祭祀"], "五七": ["祭祀"],
    "七七": ["祭祀"], "百日祭": ["祭祀"], "周年祭": ["祭祀"],
    "周年忌": ["祭祀"], "下元节": ["祭祀"], "寒衣节": ["祭祀"],
    "盂兰盆": ["祭祀"], "地藏": ["祈福", "祭祀"],
    "菩萨": ["祈福", "祭祀"],
    "放焰口": ["祭祀"], "超度": ["祭祀"], "法事": ["祭祀"],
    "做法事": ["祭祀"], "请法师": ["祭祀"], "道场": ["祭祀"],
    "水陆法会": ["祭祀"],
    # R4491f：丧葬族——殡葬归安葬（+破土/祭祀按需）；祠堂族谱归
    # 祭祀+修造。
    "离世": ["安葬"], "入殓": ["安葬"], "火化": ["安葬"],
    "土葬": ["安葬"], "骨灰": ["安葬"], "骨灰盒": ["安葬"],
    "墓地": ["安葬", "破土"], "坟地": ["安葬", "破土"],
    "选墓地": ["安葬", "破土"], "修墓": ["安葬", "破土"],
    "迁坟": ["安葬", "破土"], "碑位": ["安葬", "祭祀"],
    "牌位": ["安葬", "祭祀"], "灵位": ["安葬", "祭祀"],
    "祠堂": ["祭祀", "修造"], "修祠堂": ["祭祀", "修造"],
    "家谱": ["祭祀"], "族谱": ["祭祀"], "编族谱": ["祭祀"],
    "修家谱": ["祭祀"],
    # R4491g：签文族——解签看签各庙签归祈福。
    "签文": ["祈福"], "解签": ["祈福"], "看签": ["祈福"],
    "吕祖签": ["祈福"], "关帝签": ["祈福"], "妈祖签": ["祈福"],
    "黄大仙": ["祈福"],
    # R4496a：教培亲子簇——补课早教归入学；模考归求名；亲子游遛娃
    # 归出行。（带娃/看孩子/接送是日常照护非择日事，留白。）
    "补课": ["入学"], "补习": ["入学"], "家教": ["入学"],
    "兴趣班": ["入学"], "早教": ["入学"], "模考": ["求名"],
    "月考": ["求名"], "周考": ["求名"],
    "亲子活动": ["出行"], "亲子游": ["出行"], "遛娃": ["出行"],
    # R4496b：银行金融簇——存取贷纳财；信用卡借条立券+纳财；
    # 要账归纳财；银行行务带谒贵。
    "银行": ["纳财", "谒贵"], "去银行": ["纳财", "谒贵"],
    "取钱": ["纳财"], "取款": ["纳财"], "存款": ["纳财"],
    "定期存款": ["纳财"], "大额存单": ["纳财"], "基金": ["纳财"],
    "定投": ["纳财"], "股市": ["纳财"],
    "信用卡": ["立券", "纳财"], "办信用卡": ["立券", "纳财"],
    "申请信用卡": ["立券", "纳财"], "提额": ["纳财", "谒贵"],
    "刷卡": ["纳财"], "套现": ["纳财"], "还信用卡": ["纳财"],
    "花呗": ["纳财"], "借呗": ["纳财"], "白条": ["纳财"],
    "网贷": ["立券", "纳财"], "借条": ["立券"], "欠条": ["立券"],
    "要债": ["纳财"], "要账": ["纳财"], "收账": ["纳财"],
    "押金": ["纳财"], "定金": ["纳财"], "尾款": ["纳财"],
    "订金": ["纳财"], "补尾款": ["纳财"], "交定金": ["纳财"],
    "付尾款": ["纳财"],
    # R4496c：家政簇——请人进门归进人口（经典用法：进人口含雇工）。
    "保洁": ["进人口"], "请保洁": ["进人口"], "请保姆": ["进人口"],
    "请月嫂": ["进人口"], "月嫂": ["进人口"], "育儿嫂": ["进人口"],
    "钟点工": ["进人口"], "家政": ["进人口"], "找保姆": ["进人口"],
    # R4496d：家修数码簇——锁匙水路电路家电修造；刷机重装同腿；
    # 回收旧卖归解除+纳财。（解锁/越狱/root 歧义留白。）
    "开锁": ["修造"], "修锁": ["修造"], "配钥匙": ["修造"],
    "换锁": ["修造"], "疏通": ["修造"], "通下水道": ["修造"],
    "管道维修": ["修造"], "修水管": ["修造"], "补漏": ["修造"],
    "漏水": ["修造"], "换纱窗": ["修造"], "纱窗": ["修造"],
    "换灯泡": ["修造"], "修灯": ["修造"], "电路维修": ["修造"],
    "电工": ["修造"], "请电工": ["修造"], "装空调": ["修造"],
    "修空调": ["修造"], "洗空调": ["修造"], "修冰箱": ["修造"],
    "修洗衣机": ["修造"], "修热水器": ["修造"], "修电视": ["修造"],
    "修手机": ["修造"], "修电脑": ["修造"], "刷机": ["修造"],
    "系统重装": ["修造"], "重装系统": ["修造"], "换屏": ["修造"],
    "换电池": ["修造"], "新手机": ["纳财"], "二手手机": ["纳财"],
    "回收": ["解除", "纳财"], "以旧换新": ["解除", "纳财"],
    "回收旧手机": ["解除", "纳财"], "卖二手": ["解除", "纳财"],
    # R4496e：内容创作簇——拍剪写归修造；发布登台归谒贵；网课归
    # 入学；断更归解除。
    "拍视频": ["修造"], "剪辑": ["修造"], "剪视频": ["修造"],
    "拍短视频": ["修造"], "短视频": ["修造"], "录音": ["修造"],
    "录歌": ["修造"], "写稿": ["修造"], "写小说": ["修造"],
    "码字": ["修造"],
    "发视频": ["谒贵"], "发抖音": ["谒贵"], "发小红书": ["谒贵"],
    "vlog": ["谒贵"], "拍vlog": ["谒贵"], "发歌": ["谒贵"],
    "发新歌": ["谒贵"], "投稿": ["谒贵"], "发文": ["谒贵"],
    "发文章": ["谒贵"], "更新": ["谒贵"], "更文": ["谒贵"],
    "断更": ["解除"],
    "网课": ["入学"], "上网课": ["入学"], "线上课": ["入学"],
    "试听课": ["入学"],
    # R4496f：电商快递簇——大促囤购归纳财；退换维权解除/诉讼；
    # 收发快递归纳财。
    "团购": ["纳财"], "拼团": ["纳财"], "拼单": ["纳财"],
    "砍价": ["纳财"], "秒杀": ["纳财"], "抢券": ["纳财"],
    "领券": ["纳财"], "优惠券": ["纳财"], "大促": ["纳财"],
    "聚划算": ["纳财"], "淘宝": ["纳财"], "逛淘宝": ["纳财"],
    "京东": ["纳财"], "拼多多": ["纳财"], "买年货": ["纳财"],
    "年货": ["纳财"], "囤年货": ["纳财"], "扫货": ["纳财"],
    "血拼": ["纳财"], "剁手": ["纳财"], "加购": ["纳财"],
    "付定金": ["纳财"], "尾款人": ["纳财"],
    "收货": ["纳财"], "拆快递": ["纳财"], "寄件": ["纳财"],
    "发件": ["纳财"], "顺丰": ["纳财"], "驿站": ["纳财"],
    "菜鸟": ["纳财"], "快递柜": ["纳财"], "取快递": ["纳财"],
    "拿快递": ["纳财"], "送快递": ["纳财"], "快递上门": ["纳财"],
    "退换": ["解除"], "七天无理由": ["解除"], "退运费": ["解除"],
    "差价": ["纳财"], "补差价": ["纳财"], "申诉": ["诉讼"],
    "消协": ["诉讼"], "12315": ["诉讼"],
    # R4496g：歌舞艺能簇——排练演出登台归谒贵；观演归出行；乐器
    # 归入学；考级艺考体测归求名；军训归上任。
    "跳舞": ["谒贵"], "广场舞": ["谒贵"], "街舞": ["谒贵"],
    "拉丁": ["谒贵"], "芭蕾": ["谒贵"], "民族舞": ["谒贵"],
    "舞蹈": ["谒贵"], "舞蹈课": ["入学"], "排练": ["谒贵"],
    "彩排": ["谒贵"], "演出": ["谒贵"], "登台": ["谒贵"],
    "上台": ["谒贵"], "商演": ["谒贵"], "走穴": ["谒贵"],
    "剧场": ["出行"], "话剧": ["出行"], "舞台剧": ["出行"],
    "音乐剧": ["出行"], "歌剧": ["出行"], "交响": ["出行"],
    "音乐会": ["出行"], "合唱团": ["谒贵"], "卡拉ok": ["谒贵"],
    "k歌": ["谒贵"], "练歌": ["谒贵"],
    "乐队": ["谒贵"], "组乐队": ["谒贵"],
    "吉他": ["入学"], "钢琴": ["入学"], "学钢琴": ["入学"],
    "练琴": ["入学"], "乐器": ["入学"], "古筝": ["入学"],
    "琵琶": ["入学"], "二胡": ["入学"], "小提琴": ["入学"],
    "架子鼓": ["入学"], "电子琴": ["入学"],
    "艺考": ["求名"], "艺考生": ["求名"], "体育单招": ["求名"],
    "体考": ["求名"], "体测": ["求名"], "军训": ["上任"],
    # R4506j：平安饰物/冠笄礼簇——锁扣鞋帽归祈福；及笄弱冠成人礼
    # 归冠笄（年龄称谓词典 emit 另给白话定义，两条不冲突）。
    "平安果": ["祈福"], "平安锁": ["祈福"], "平安结": ["祈福"],
    "长命锁": ["祈福"], "本命锁": ["祈福"], "百家锁": ["祈福"],
    "虎头鞋": ["祈福"], "虎头帽": ["祈福"], "肚兜": ["祈福"],
    "及笄": ["冠笄"], "弱冠": ["冠笄"], "成人礼": ["冠笄"],
}
# R4491h：看相/堪舆簇有另一路——诚实答/真入口 emit，不进场景表。

# R4501a：天气/物候/日出日落门词表——诚实答 emit 与宜忌通道「中性
# 照常」抑制共用同一张表，别抄两份。
_CHAT_WEATHER_TERMS = {
    "下雨", "下雪", "带伞", "降温", "几度", "最高温", "最低温",
    "台风", "暴雨", "打雷", "雷雨", "雾霾", "紫外线", "晒不晒",
    "回南天", "梅雨", "入梅", "出梅",
    "桑拿天", "闷热", "凉快", "干冷", "湿冷", "阴冷", "天气热",
    "天气转凉", "天气预报", "日出", "日落", "天亮", "天黑",
    "白昼", "蝉鸣", "知了叫", "桂花开", "樱花开",
    "荷花开", "桃花开", "银杏黄", "枫叶红", "结冰",
    # R4716a：天气同义问法补键——「天气怎么样/温度多少/空气质量」
    # 此前静默。
    "天气怎么", "天气如何", "温度", "气温", "空气质量",
    "PM2.5", "pm2.5", "湿度", "天晴", "阴天", "晴天",
    "多云", "刮风", "风大", "涂防晒", "防晒",
    # R4736a：花飞虫候同门——「花粉/柳絮/沙尘暴/蚊子」
    # 实况没数据，老话门照走。
    "花粉", "柳絮", "沙尘暴", "蚊子", "虫多",
    # R4821f：天象族同门——闪电/冰雹/雾凇/彩虹/极光。
    "闪电", "冰雹", "大雾", "霜冻", "雾凇", "彩虹",
    "极光", "冰雹天", "大雾天",
    # R4736b：外地/外国时区全挪 R4736 时差真值门——此前同发
    # 天气线是不算数，现给固定时区表。
}

# 黄历宜忌规范词全集——直接命中这些词也按事项处理。词表由建除/宿值
# 通行规则表汇成；day_query 的 yi/ji 自 R233v 起还并入 shensha_yiji
# 神煞层（370 天窗口里仅此层独贡献「归家/远行」两词——显式补上）。
_HUANGLI_VOCAB: frozenset = frozenset(
    [w for d in (*huangli_mod.ZHIRI_YIJI.values(), *huangli_mod.XIUXIU_YIJI.values())
     for w in (*d["yi"], *d["ji"])] + ["归家", "远行"])
# R228m：frozenset 迭代序跨进程不稳定（PYTHONHASHSEED）——候选词表固定为
# 「长词优先、同长字典序」的 tuple，同一消息在不同进程必选同一事项词。
_HUANGLI_VOCAB_ORD: tuple = tuple(
    sorted(_HUANGLI_VOCAB, key=lambda t: (-len(t), t)))
# R3323-P0-1：忌侧词全集（建除/宿值/神煞三层的 ji 词并集）——
# 破土/诉讼/求名/乘船/登山/开仓/出官/行丧/田猎 这类「只有忌没有宜」
# 的词靠它识别：affair 全词落进这张表时反向出避让榜而不是恒空。
_HUANGLI_JI_VOCAB: frozenset = frozenset(
    [w for d in (*huangli_mod.ZHIRI_YIJI.values(),
                 *huangli_mod.XIUXIU_YIJI.values()) for w in d["ji"]] +
    [w for t in (huangli_mod._TIANSHA_YIJI, huangli_mod._TIAND_YIJI,
                 huangli_mod._YUEDE_YIJI, huangli_mod._JIESHA_YIJI,
                 huangli_mod._ZAISHA_YIJI, huangli_mod._YUESHA_YIJI,
                 huangli_mod._YUEYAN_YIJI) for w in t[1]])


_WEEKDAY = "一二三四五六日天"


def _wd_idx(ch: str) -> int:
    """曜日字 → weekday 索引（一=0..日=6；「天」在串尾 index=7，同周日）。"""
    i = _WEEKDAY.find(ch)
    return 6 if i > 6 else i


def _cn_num(s: str) -> int:
    """中文小数字→int：一/两/十/十一/二十/二十五（≤99）。解析不出 → 0。"""
    s = (s or "").strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    if s == "十":
        return 10
    if "十" in s:
        a, _, b = s.partition("十")
        return (_CN_DIGIT.get(a, 0) or 1) * 10 + _CN_DIGIT.get(b, 0)
    return _CN_DIGIT.get(s, 0)


def _add_months(dt: datetime, n: int) -> datetime:
    """按月份平移（日数钳到目标月月末）——「三个月后」用。"""
    import calendar as _cal
    y = dt.year + (dt.month - 1 + n) // 12
    m = (dt.month - 1 + n) % 12 + 1
    d = min(dt.day, _cal.monthrange(y, m)[1])
    return dt.replace(year=y, month=m, day=d)

# R229d：繁中问句归一——「明天適合簽約嗎」此前 _CHAT_SCENE_TERMS 全简体
# 打不中（事实行缺席 → LLM 自由发挥）。只映射问句域常见字，与前端
# app.js _T2S 同表；未映射字原样通过（宁缺毋滥不错转）。
# R3265（R3247-P1-1）：手维护单字表必然漏——audit 实测 29 条繁体
# 梦境输入 MISS 15 条。改为 OpenCC TSCharacters 无歧义映射（4057 条里
# 剔多候选行——「乾→干/乾」这类一简对多繁的歧义项不收，保住「乾卦」；
# 再剔基本块外罕见字）并上手维护条目，共 2801 对，「繁简」紧邻成对空格
# 分隔。前端 app.js _T2S 与本表同源同串（parity 钉扎），改时两侧同步。
_T2S_PAIRS = "丟丢 並并 亂乱 亙亘 亞亚 佇伫 佈布 佔占 併并 來来 侖仑 侶侣 侷局 俁俣 係系 俔伣 俠侠 俥伡 俬私 倀伥 倆俩 倈俫 倉仓 個个 們们 倖幸 倫伦 偉伟 側侧 偵侦 偽伪 傑杰 傖伧 傘伞 備备 傢家 傭佣 傯偬 傳传 傴伛 債债 傷伤 傾倾 僂偻 僅仅 僉佥 僑侨 僕仆 僞伪 僥侥 僨偾 僱雇 價价 儀仪 儁俊 儂侬 億亿 儈侩 儉俭 儎傤 儐傧 儔俦 儕侪 償偿 優优 儲储 儷俪 儺傩 儻傥 儼俨 兇凶 兌兑 兒儿 兗兖 內内 兩两 冊册 冑胄 冪幂 凈净 凍冻 凜凛 凱凯 別别 刪删 剄刭 則则 剎刹 剗刬 剛刚 剝剥 剮剐 剴剀 創创 剷铲 劇剧 劉刘 劊刽 劌刿 劍剑 劑剂 勁劲 動动 務务 勛勋 勝胜 勞劳 勢势 勩勚 勱劢 勳勋 勵励 勸劝 勻匀 匭匦 匯汇 匱匮 區区 協协 卹恤 卻却 卽即 厙厍 厠厕 厤历 厭厌 厲厉 厴厣 參参 叄叁 叢丛 吒咤 吳吴 吶呐 呂吕 咼呙 員员 唄呗 唸念 問问 啓启 啞哑 啟启 啢唡 喚唤 喪丧 喫吃 喬乔 單单 喲哟 嗆呛 嗇啬 嗊唝 嗎吗 嗚呜 嗩唢 嗶哔 嘆叹 嘍喽 嘓啯 嘔呕 嘖啧 嘗尝 嘜唛 嘩哗 嘮唠 嘯啸 嘰叽 嘵哓 嘸呒 嘽啴 噓嘘 噝咝 噠哒 噥哝 噦哕 噯嗳 噲哙 噴喷 噸吨 嚀咛 嚇吓 嚌哜 嚐尝 嚕噜 嚙啮 嚥咽 嚦呖 嚨咙 嚮向 嚲亸 嚳喾 嚴严 嚶嘤 囀啭 囁嗫 囂嚣 囅冁 囈呓 囉啰 囌苏 囑嘱 囪囱 圇囵 國国 圍围 園园 圓圆 圖图 團团 垻坝 埡垭 埰采 執执 堅坚 堊垩 堖垴 堝埚 堯尧 報报 場场 塊块 塋茔 塏垲 塒埘 塗涂 塚冢 塢坞 塤埙 塵尘 塹堑 墊垫 墜坠 墮堕 墰坛 墳坟 墶垯 墻墙 墾垦 壇坛 壋垱 壎埙 壓压 壘垒 壙圹 壚垆 壜坛 壞坏 壟垄 壠垅 壢坜 壩坝 壪塆 壯壮 壺壶 壼壸 壽寿 夠够 夢梦 夾夹 奐奂 奧奥 奩奁 奪夺 奬奖 奮奋 奼姹 妝妆 姍姗 姦奸 娛娱 婁娄 婦妇 婭娅 媧娲 媯妫 媼媪 媽妈 嫋袅 嫗妪 嫵妩 嫺娴 嫻娴 嫿婳 嬀妫 嬃媭 嬈娆 嬋婵 嬌娇 嬙嫱 嬡嫒 嬤嬷 嬪嫔 嬰婴 嬸婶 孃娘 孌娈 孫孙 學学 孿孪 宮宫 寀采 寢寝 實实 寧宁 審审 寫写 寬宽 寵宠 寶宝 將将 專专 尋寻 對对 導导 尷尴 屆届 屍尸 屓屃 屜屉 屢屡 層层 屨屦 屬属 岡冈 峯峰 峴岘 島岛 峽峡 崍崃 崑昆 崗岗 崢峥 崬岽 嵐岚 嵗岁 嶁嵝 嶄崭 嶇岖 嶔嵚 嶗崂 嶠峤 嶢峣 嶧峄 嶨峃 嶮崄 嶸嵘 嶺岭 嶼屿 嶽岳 巋岿 巒峦 巔巅 巖岩 巰巯 巹卺 帥帅 師师 帳帐 帶带 幀帧 幃帏 幗帼 幘帻 幟帜 幣币 幫帮 幬帱 幹干 幾几 庫库 廁厕 廂厢 廄厩 廈厦 廎庼 廕荫 廚厨 廝厮 廟庙 廠厂 廡庑 廢废 廣广 廩廪 廳厅 弒弑 弔吊 弳弪 張张 強强 彆别 彈弹 彌弥 彎弯 彔录 彙汇 彠彟 彥彦 彫雕 彲彨 彿佛 後后 徑径 從从 徠徕 復复 徹彻 恆恒 恥耻 悅悦 悞悮 悵怅 悶闷 悽凄 惡恶 惱恼 惲恽 惻恻 愛爱 愜惬 愨悫 愴怆 愷恺 愾忾 慄栗 態态 慍愠 慘惨 慚惭 慟恸 慣惯 慤悫 慪怄 慫怂 慮虑 慳悭 慶庆 慼戚 慾欲 憂忧 憊惫 憐怜 憑凭 憒愦 憖慭 憚惮 憤愤 憫悯 憮怃 憲宪 憶忆 懇恳 應应 懌怿 懍懔 懞蒙 懟怼 懣懑 懨恹 懲惩 懶懒 懷怀 懸悬 懺忏 懼惧 懾慑 戀恋 戇戆 戔戋 戧戗 戩戬 戱戯 戲戏 戶户 拋抛 挩捝 挱挲 挾挟 捨舍 捫扪 捱挨 捲卷 掃扫 掄抡 掗挜 掙挣 掛挂 採采 揀拣 揚扬 換换 揮挥 揯搄 損损 搖摇 搗捣 搵揾 搶抢 摑掴 摜掼 摟搂 摯挚 摳抠 摶抟 摺折 摻掺 撈捞 撏挦 撐撑 撓挠 撟挢 撣掸 撥拨 撫抚 撲扑 撳揿 撻挞 撾挝 撿捡 擁拥 擄掳 擇择 擊击 擋挡 擔担 據据 擠挤 擬拟 擯摈 擰拧 擱搁 擲掷 擴扩 擷撷 擺摆 擻擞 擼撸 擾扰 攄摅 攆撵 攏拢 攔拦 攖撄 攙搀 攛撺 攜携 攝摄 攢攒 攣挛 攤摊 攪搅 攬揽 敎教 敓敚 敗败 敘叙 敵敌 數数 斂敛 斃毙 斆敩 斕斓 斬斩 斷断 旂旗 旣既 昇升 時时 晉晋 晝昼 暈晕 暉晖 暘旸 暢畅 暫暂 曄晔 曆历 曇昙 曉晓 曏向 曖暧 曠旷 曨昽 曬晒 書书 會会 朧胧 朮术 東东 枴拐 柵栅 柺拐 査查 桿杆 梔栀 梘枧 條条 梟枭 梲棁 棄弃 棊棋 棖枨 棗枣 棟栋 棧栈 棲栖 棶梾 椏桠 楊杨 楓枫 楨桢 業业 極极 榘矩 榦干 榪杩 榮荣 榲榅 榿桤 構构 槍枪 槓杠 槤梿 槧椠 槨椁 槮椮 槳桨 槶椢 槼椝 樁桩 樂乐 樅枞 樑梁 樓楼 標标 樞枢 樣样 樧榝 樳桪 樸朴 樹树 樺桦 樿椫 橈桡 橋桥 機机 橢椭 橫横 檁檩 檉柽 檔档 檜桧 檟槚 檢检 檣樯 檮梼 檯台 檳槟 檸柠 檻槛 櫃柜 櫓橹 櫚榈 櫛栉 櫝椟 櫞橼 櫟栎 櫥橱 櫧槠 櫨栌 櫪枥 櫫橥 櫬榇 櫱蘖 櫳栊 櫸榉 櫻樱 欄栏 欅榉 權权 欏椤 欒栾 欖榄 欞棂 欽钦 歎叹 歐欧 歟欤 歡欢 歲岁 歷历 歸归 歿殁 殘残 殞殒 殤殇 殫殚 殭僵 殮殓 殯殡 殲歼 殺杀 殻壳 殼壳 毀毁 毆殴 毿毵 氂牦 氈毡 氌氇 氣气 氫氢 氬氩 氳氲 氾泛 汎泛 汙污 決决 沒没 沖冲 況况 泝溯 洩泄 洶汹 浹浃 涇泾 涗涚 涼凉 淒凄 淚泪 淥渌 淨净 淩凌 淪沦 淵渊 淶涞 淺浅 渙涣 減减 渢沨 渦涡 測测 渾浑 湊凑 湞浈 湧涌 湯汤 溈沩 準准 溝沟 溫温 溮浉 溳涢 溼湿 滄沧 滅灭 滌涤 滎荥 滙汇 滬沪 滯滞 滲渗 滷卤 滸浒 滻浐 滾滚 滿满 漁渔 漊溇 漚沤 漢汉 漣涟 漬渍 漲涨 漵溆 漸渐 漿浆 潁颍 潑泼 潔洁 潙沩 潛潜 潤润 潯浔 潰溃 潷滗 潿涠 澀涩 澆浇 澇涝 澐沄 澗涧 澠渑 澤泽 澦滪 澩泶 澮浍 澱淀 濁浊 濃浓 濕湿 濘泞 濚溁 濛蒙 濜浕 濟济 濤涛 濫滥 濰潍 濱滨 濺溅 濼泺 濾滤 瀂澛 瀅滢 瀆渎 瀉泻 瀏浏 瀕濒 瀘泸 瀝沥 瀟潇 瀠潆 瀦潴 瀧泷 瀨濑 瀲潋 瀾澜 灃沣 灄滠 灑洒 灕漓 灘滩 灝灏 灣湾 灤滦 灧滟 灩滟 災灾 為为 烏乌 烴烃 無无 煉炼 煒炜 煙烟 煢茕 煥焕 煩烦 煬炀 熅煴 熒荧 熗炝 熱热 熲颎 熾炽 燁烨 燈灯 燉炖 燒烧 燙烫 燜焖 營营 燦灿 燬毁 燭烛 燴烩 燻熏 燼烬 燾焘 爍烁 爐炉 爛烂 爭争 爲为 爺爷 爾尔 牀床 牆墙 牘牍 牽牵 犖荦 犛牦 犢犊 犧牺 狀状 狹狭 狽狈 猙狰 猶犹 猻狲 獁犸 獃呆 獄狱 獅狮 獎奖 獨独 獪狯 獫猃 獮狝 獰狞 獲获 獵猎 獷犷 獸兽 獺獭 獻献 獼猕 玀猡 現现 琱雕 琺珐 琿珲 瑋玮 瑒玚 瑣琐 瑤瑶 瑩莹 瑪玛 瑲玱 璉琏 璡琎 璣玑 璦瑷 璫珰 環环 璵玙 璸瑸 璽玺 璿璇 瓊琼 瓏珑 瓔璎 瓚瓒 甌瓯 甕瓮 產产 産产 甦苏 甯宁 畝亩 畢毕 異异 畵画 當当 疇畴 疊叠 痙痉 痠酸 痾疴 瘂痖 瘋疯 瘍疡 瘓痪 瘞瘗 瘡疮 瘧疟 瘮瘆 瘲疭 瘺瘘 瘻瘘 療疗 癆痨 癇痫 癉瘅 癒愈 癘疠 癟瘪 癡痴 癢痒 癤疖 癥症 癧疬 癩癞 癬癣 癭瘿 癮瘾 癰痈 癱瘫 癲癫 發发 皁皂 皚皑 皰疱 皸皲 皺皱 盃杯 盜盗 盞盏 盡尽 監监 盤盘 盧卢 盪荡 眞真 眥眦 眾众 睏困 睜睁 睞睐 瞘眍 瞞瞒 瞶瞆 瞼睑 矇蒙 矓眬 矚瞩 矯矫 硃朱 硜硁 硤硖 硨砗 硯砚 碕埼 碩硕 碭砀 碸砜 確确 碼码 磑硙 磚砖 磠硵 磣碜 磧碛 磯矶 磽硗 礄硚 礆硷 礎础 礙碍 礦矿 礪砺 礫砾 礬矾 礱砻 祕秘 祿禄 禍祸 禎祯 禕祎 禡祃 禦御 禪禅 禮礼 禰祢 禱祷 禿秃 秈籼 稅税 稈秆 稜棱 稟禀 種种 稱称 穀谷 穌稣 積积 穎颖 穠秾 穡穑 穢秽 穩稳 穫获 穭穞 窩窝 窪洼 窮穷 窯窑 窵窎 窶窭 窺窥 竄窜 竅窍 竇窦 竈灶 竊窃 竪竖 競竞 筆笔 筍笋 筧笕 箇个 箋笺 箏筝 節节 範范 築筑 篋箧 篔筼 篠筿 篤笃 篩筛 篳筚 簀箦 簍篓 簑蓑 簞箪 簡简 簣篑 簫箫 簹筜 簽签 簾帘 籃篮 籌筹 籙箓 籛篯 籜箨 籟籁 籠笼 籤签 籩笾 籪簖 籬篱 籮箩 籲吁 粵粤 糉粽 糝糁 糞粪 糧粮 糰团 糲粝 糴籴 糶粜 糹纟 糾纠 紀纪 紂纣 約约 紅红 紆纡 紇纥 紈纨 紉纫 紋纹 納纳 紐纽 紓纾 純纯 紕纰 紖纼 紗纱 紘纮 紙纸 級级 紛纷 紜纭 紝纴 紡纺 紮扎 細细 紱绂 紲绁 紳绅 紵纻 紹绍 紺绀 紼绋 紿绐 絀绌 終终 絃弦 組组 絆绊 絎绗 結结 絕绝 絛绦 絝绔 絞绞 絡络 絢绚 給给 絨绒 絰绖 統统 絲丝 絳绛 絶绝 絹绢 綁绑 綃绡 綆绠 綈绨 綉绣 綌绤 綏绥 綑捆 經经 綜综 綞缍 綠绿 綢绸 綣绻 綫线 綬绶 維维 綯绹 綰绾 綱纲 網网 綳绷 綴缀 綸纶 綹绺 綺绮 綻绽 綽绰 綾绫 綿绵 緄绲 緇缁 緊紧 緋绯 緑绿 緒绪 緓绬 緔绱 緗缃 緘缄 緙缂 線线 緝缉 緞缎 締缔 緡缗 緣缘 緦缌 編编 緩缓 緬缅 緯纬 緱缑 緲缈 練练 緶缏 緹缇 緻致 緼缊 縈萦 縉缙 縊缢 縋缒 縐绉 縑缣 縕缊 縗缞 縛缚 縝缜 縞缟 縟缛 縣县 縧绦 縫缝 縭缡 縮缩 縱纵 縲缧 縴纤 縵缦 縶絷 縷缕 縹缥 總总 績绩 繃绷 繅缫 繆缪 繒缯 織织 繕缮 繚缭 繞绕 繡绣 繢缋 繩绳 繪绘 繫系 繭茧 繮缰 繯缳 繰缲 繳缴 繹绎 繼继 繽缤 繾缱 纇颣 纈缬 纊纩 續续 纍累 纏缠 纓缨 纔才 纖纤 纘缵 纜缆 缽钵 罈坛 罌罂 罎坛 罰罚 罵骂 罷罢 羅罗 羆罴 羈羁 羋芈 羣群 羥羟 羨羡 義义 羶膻 習习 翫玩 翬翚 翹翘 翽翙 耬耧 耮耢 聖圣 聞闻 聯联 聰聪 聲声 聳耸 聵聩 聶聂 職职 聹聍 聽听 聾聋 肅肃 脅胁 脈脉 脛胫 脣唇 脩修 脫脱 脹胀 腎肾 腖胨 腡脶 腦脑 腫肿 腳脚 腸肠 膃腽 膕腘 膚肤 膠胶 膩腻 膽胆 膾脍 膿脓 臉脸 臍脐 臏膑 臘腊 臚胪 臟脏 臠脔 臢臜 臥卧 臨临 臺台 與与 興兴 舉举 舊旧 舘馆 艙舱 艤舣 艦舰 艫舻 艱艰 艷艳 芻刍 苧苎 茲兹 荊荆 莊庄 莖茎 莢荚 莧苋 華华 菴庵 菸烟 萇苌 萊莱 萬万 萴荝 萵莴 葉叶 葒荭 著着 葤荮 葦苇 葯药 葷荤 蒐搜 蒓莼 蒔莳 蒕蒀 蒞莅 蒼苍 蓀荪 蓆席 蓋盖 蓮莲 蓯苁 蓴莼 蓽荜 蔔卜 蔘参 蔞蒌 蔣蒋 蔥葱 蔦茑 蔭荫 蕁荨 蕆蒇 蕎荞 蕒荬 蕓芸 蕕莸 蕘荛 蕢蒉 蕩荡 蕪芜 蕭萧 蕷蓣 薀蕰 薈荟 薊蓟 薌芗 薑姜 薔蔷 薘荙 薟莶 薦荐 薩萨 薴苧 薺荠 藍蓝 藎荩 藝艺 藥药 藪薮 藴蕴 藶苈 藹蔼 藺蔺 蘀萚 蘄蕲 蘆芦 蘇苏 蘊蕴 蘚藓 蘞蔹 蘢茏 蘭兰 蘺蓠 蘿萝 虆蔂 處处 虛虚 虜虏 號号 虧亏 虯虬 蛺蛱 蛻蜕 蜆蚬 蝕蚀 蝟猬 蝦虾 蝨虱 蝸蜗 螄蛳 螞蚂 螢萤 螻蝼 螿螀 蟄蛰 蟈蝈 蟎螨 蟣虮 蟬蝉 蟯蛲 蟲虫 蟶蛏 蟻蚁 蠁蚃 蠅蝇 蠆虿 蠍蝎 蠐蛴 蠑蝾 蠔蚝 蠟蜡 蠣蛎 蠨蟏 蠱蛊 蠶蚕 蠻蛮 衆众 衊蔑 術术 衕同 衚胡 衛卫 衝冲 袞衮 裊袅 裏里 補补 裝装 裡里 製制 複复 褌裈 褘袆 褲裤 褳裢 褸褛 褻亵 襇裥 襉裥 襏袯 襖袄 襝裣 襠裆 襤褴 襪袜 襯衬 襲袭 襴襕 覈核 見见 覎觃 規规 覓觅 視视 覘觇 覡觋 覥觍 覦觎 親亲 覬觊 覯觏 覲觐 覷觑 覺觉 覽览 覿觌 觀观 觴觞 觶觯 觸触 訁讠 訂订 訃讣 計计 訊讯 訌讧 討讨 訐讦 訒讱 訓训 訕讪 訖讫 記记 訛讹 訝讶 訟讼 訣诀 訥讷 訩讻 訪访 設设 許许 訴诉 訶诃 診诊 註注 証证 詁诂 詆诋 詎讵 詐诈 詒诒 詔诏 評评 詖诐 詗诇 詘诎 詛诅 詞词 詠咏 詡诩 詢询 詣诣 試试 詩诗 詫诧 詬诟 詭诡 詮诠 詰诘 話话 該该 詳详 詵诜 詼诙 詿诖 誄诔 誅诛 誆诓 誇夸 誌志 認认 誑诳 誒诶 誕诞 誘诱 誚诮 語语 誠诚 誡诫 誣诬 誤误 誥诰 誦诵 誨诲 說说 説说 誰谁 課课 誶谇 誹诽 誼谊 誾訚 調调 諂谄 諄谆 談谈 諉诿 請请 諍诤 諏诹 諑诼 諒谅 論论 諗谂 諛谀 諜谍 諝谞 諞谝 諡谥 諢诨 諤谔 諦谛 諧谐 諭谕 諱讳 諳谙 諶谌 諷讽 諸诸 諺谚 諼谖 諾诺 謀谋 謁谒 謂谓 謄誊 謅诌 謊谎 謎谜 謐谧 謔谑 謖谡 謗谤 謙谦 謚谥 講讲 謝谢 謠谣 謡谣 謨谟 謫谪 謬谬 謭谫 謳讴 謹谨 謾谩 譁哗 證证 譎谲 譏讥 譖谮 識识 譙谯 譚谭 譜谱 譟噪 譫谵 譭毁 譯译 議议 譴谴 護护 譸诪 譽誉 讀读 讅谉 變变 讋詟 讎雠 讒谗 讓让 讕谰 讖谶 讚赞 讜谠 讞谳 豈岂 豎竖 豐丰 豔艳 豬猪 豶豮 貓猫 貝贝 貞贞 貟贠 負负 財财 貢贡 貧贫 貨货 販贩 貪贪 貫贯 責责 貯贮 貰贳 貲赀 貳贰 貴贵 貶贬 買买 貸贷 貺贶 費费 貼贴 貽贻 貿贸 賀贺 賁贲 賂赂 賃赁 賄贿 賅赅 資资 賈贾 賊贼 賑赈 賒赊 賓宾 賕赇 賙赒 賚赉 賜赐 賞赏 賠赔 賡赓 賢贤 賣卖 賤贱 賦赋 賧赕 質质 賫赍 賬账 賭赌 賴赖 賵赗 賺赚 賻赙 購购 賽赛 賾赜 贄贽 贅赘 贇赟 贈赠 贊赞 贋赝 贍赡 贏赢 贐赆 贓赃 贔赑 贖赎 贗赝 贛赣 贜赃 赬赪 趕赶 趙赵 趨趋 趲趱 跡迹 踐践 踰逾 踴踊 蹌跄 蹕跸 蹟迹 蹠跖 蹣蹒 蹤踪 蹺跷 躂跶 躉趸 躊踌 躋跻 躍跃 躑踯 躒跞 躓踬 躕蹰 躚跹 躡蹑 躥蹿 躦躜 躪躏 軀躯 車车 軋轧 軌轨 軍军 軑轪 軒轩 軔轫 軛轭 軟软 軤轷 軫轸 軲轱 軸轴 軹轵 軺轺 軻轲 軼轶 軾轼 較较 輅辂 輇辁 輈辀 載载 輊轾 輒辄 輓挽 輔辅 輕轻 輛辆 輜辎 輝辉 輞辋 輟辍 輥辊 輦辇 輩辈 輪轮 輬辌 輯辑 輳辏 輸输 輻辐 輼辒 輾辗 輿舆 轀辒 轂毂 轄辖 轅辕 轆辘 轉转 轍辙 轎轿 轔辚 轟轰 轡辔 轢轹 轤轳 辦办 辭辞 辮辫 辯辩 農农 迴回 逕迳 這这 連连 週周 進进 遊游 運运 過过 達达 違违 遙遥 遜逊 遞递 遠远 遡溯 適适 遲迟 遷迁 選选 遺遗 遼辽 邁迈 還还 邇迩 邊边 邏逻 邐逦 郟郏 郵邮 鄆郓 鄉乡 鄒邹 鄔邬 鄖郧 鄧邓 鄭郑 鄰邻 鄲郸 鄴邺 鄶郐 鄺邝 酇酂 酈郦 醃腌 醖酝 醜丑 醞酝 醟蒏 醣糖 醫医 醬酱 醱酦 釀酿 釁衅 釃酾 釅酽 釋释 釐厘 釒钅 釓钆 釔钇 釕钌 釗钊 釘钉 釙钋 針针 釣钓 釤钐 釦扣 釧钏 釩钒 釵钗 釷钍 釹钕 釺钎 鈀钯 鈁钫 鈃钘 鈄钭 鈅钥 鈈钚 鈉钠 鈍钝 鈎钩 鈐钤 鈑钣 鈒钑 鈔钞 鈕钮 鈞钧 鈡钟 鈣钙 鈥钬 鈦钛 鈧钪 鈮铌 鈰铈 鈳钶 鈴铃 鈷钴 鈸钹 鈹铍 鈺钰 鈽钸 鈾铀 鈿钿 鉀钾 鉆钻 鉈铊 鉉铉 鉋铇 鉍铋 鉑铂 鉕钷 鉗钳 鉚铆 鉛铅 鉞钺 鉢钵 鉤钩 鉦钲 鉬钼 鉭钽 鉳锫 鉶铏 鉸铰 鉺铒 鉻铬 鉿铪 銀银 銃铳 銅铜 銍铚 銑铣 銓铨 銖铢 銘铭 銚铫 銛铦 銜衔 銠铑 銣铷 銥铱 銦铟 銨铵 銩铥 銪铕 銫铯 銬铐 銱铞 銳锐 銷销 銹锈 銻锑 銼锉 鋁铝 鋃锒 鋅锌 鋇钡 鋌铤 鋏铗 鋒锋 鋙铻 鋝锊 鋟锓 鋣铘 鋤锄 鋥锃 鋦锔 鋨锇 鋩铓 鋪铺 鋭锐 鋮铖 鋯锆 鋰锂 鋱铽 鋶锍 鋸锯 鋼钢 錁锞 錄录 錆锖 錇锫 錈锩 錏铔 錐锥 錒锕 錕锟 錘锤 錙锱 錚铮 錛锛 錟锬 錠锭 錡锜 錢钱 錦锦 錨锚 錩锠 錫锡 錮锢 錯错 録录 錳锰 錶表 錸铼 錼镎 鍀锝 鍁锨 鍃锪 鍅钫 鍆钔 鍇锴 鍈锳 鍋锅 鍍镀 鍔锷 鍘铡 鍚钖 鍛锻 鍠锽 鍤锸 鍥锲 鍩锘 鍬锹 鍰锾 鍵键 鍶锶 鍺锗 鍼针 鎂镁 鎄锿 鎇镅 鎊镑 鎌镰 鎔镕 鎖锁 鎘镉 鎚锤 鎛镈 鎡镃 鎢钨 鎣蓥 鎦镏 鎧铠 鎩铩 鎪锼 鎬镐 鎭镇 鎮镇 鎰镒 鎲镋 鎳镍 鎵镓 鎶鿔 鎸镌 鎿镎 鏃镞 鏈链 鏌镆 鏍镙 鏐镠 鏑镝 鏗铿 鏘锵 鏜镗 鏝镘 鏞镛 鏟铲 鏡镜 鏢镖 鏤镂 鏨錾 鏰镚 鏵铧 鏷镤 鏹镪 鏽锈 鐃铙 鐋铴 鐐镣 鐒铹 鐓镦 鐔镡 鐘钟 鐙镫 鐝镢 鐠镨 鐦锎 鐧锏 鐨镄 鐫镌 鐮镰 鐲镯 鐳镭 鐵铁 鐶镮 鐸铎 鐺铛 鐿镱 鑄铸 鑊镬 鑌镔 鑑鉴 鑒鉴 鑔镲 鑕锧 鑞镴 鑠铄 鑣镳 鑥镥 鑭镧 鑰钥 鑱镵 鑲镶 鑷镊 鑹镩 鑼锣 鑽钻 鑾銮 鑿凿 钂镋 長长 門门 閂闩 閃闪 閆闫 閈闬 閉闭 開开 閌闶 閎闳 閏闰 閑闲 間间 閔闵 閘闸 閡阂 閣阁 閤合 閥阀 閨闺 閩闽 閫阃 閬阆 閭闾 閱阅 閲阅 閶阊 閹阉 閻阎 閼阏 閽阍 閾阈 閿阌 闃阒 闆板 闇暗 闈闱 闊阔 闋阕 闌阑 闍阇 闐阗 闒阘 闓闿 闔阖 闕阙 闖闯 關关 闞阚 闠阓 闡阐 闢辟 闤阛 闥闼 陘陉 陝陕 陞升 陣阵 陰阴 陳陈 陸陆 陽阳 隉陧 隊队 階阶 隕陨 際际 隨随 險险 隯陦 隱隐 隴陇 隸隶 隻只 雋隽 雖虽 雙双 雛雏 雜杂 雞鸡 離离 難难 雲云 電电 霑沾 霢霡 霧雾 霽霁 靂雳 靄霭 靆叇 靈灵 靉叆 靚靓 靜静 靝靔 靨靥 鞏巩 鞝绱 鞦秋 鞽鞒 韁缰 韃鞑 韆千 韉鞯 韋韦 韌韧 韍韨 韓韩 韙韪 韜韬 韞韫 韻韵 響响 頁页 頂顶 頃顷 項项 順顺 頇顸 須须 頊顼 頌颂 頎颀 頏颃 預预 頑顽 頒颁 頓顿 頗颇 領领 頜颌 頡颉 頤颐 頦颏 頭头 頮颒 頰颊 頲颋 頴颕 頷颔 頸颈 頹颓 頻频 頽颓 顆颗 題题 額额 顎颚 顏颜 顒颙 顓颛 顔颜 顙颡 顛颠 類类 顢颟 顥颢 顧顾 顫颤 顬颥 顯显 顰颦 顱颅 顳颞 顴颧 風风 颭飐 颮飑 颯飒 颱台 颳刮 颶飓 颸飔 颺飏 颻飖 颼飕 飀飗 飄飘 飆飙 飈飚 飛飞 飠饣 飢饥 飣饤 飥饦 飩饨 飪饪 飫饫 飭饬 飯饭 飱飧 飲饮 飴饴 飼饲 飽饱 飾饰 飿饳 餃饺 餄饸 餅饼 餈糍 餉饷 養养 餌饵 餎饹 餏饻 餑饽 餒馁 餓饿 餕馂 餖饾 餘余 餚肴 餛馄 餜馃 餞饯 餡馅 館馆 餳饧 餶馉 餷馇 餺馎 餼饩 餾馏 餿馊 饁馌 饃馍 饅馒 饈馐 饉馑 饊馓 饋馈 饌馔 饑饥 饒饶 饗飨 饜餍 饞馋 饢馕 馬马 馭驭 馮冯 馱驮 馳驰 馴驯 馹驲 駁驳 駐驻 駑驽 駒驹 駔驵 駕驾 駘骀 駙驸 駛驶 駝驼 駟驷 駡骂 駢骈 駭骇 駰骃 駱骆 駸骎 駿骏 騁骋 騂骍 騅骓 騌骔 騍骒 騎骑 騏骐 騖骛 騙骗 騤骙 騫骞 騭骘 騮骝 騰腾 騶驺 騷骚 騸骟 騾骡 驀蓦 驁骜 驂骖 驃骠 驅驱 驊骅 驌骕 驍骁 驏骣 驕骄 驗验 驚惊 驛驿 驟骤 驢驴 驤骧 驥骥 驦骦 驪骊 驫骉 骯肮 髏髅 髒脏 體体 髕髌 髖髋 髮发 鬆松 鬍胡 鬚须 鬢鬓 鬥斗 鬧闹 鬨哄 鬩阋 鬮阄 鬱郁 鬹鬶 魎魉 魘魇 魚鱼 魛鱽 魢鱾 魨鲀 魯鲁 魴鲂 魷鱿 魺鲄 鮁鲅 鮃鲆 鮊鲌 鮋鲉 鮍鲏 鮎鲇 鮐鲐 鮑鲍 鮒鲋 鮓鲊 鮚鲒 鮜鲘 鮝鲞 鮞鲕 鮦鲖 鮪鲔 鮫鲛 鮭鲑 鮮鲜 鮳鲓 鮶鲪 鮺鲝 鯀鲧 鯁鲠 鯇鲩 鯉鲤 鯊鲨 鯒鲬 鯔鲻 鯕鲯 鯖鲭 鯗鲞 鯛鲷 鯝鲴 鯡鲱 鯢鲵 鯤鲲 鯧鲳 鯨鲸 鯪鲮 鯫鲰 鯰鲶 鯴鲺 鯷鳀 鯽鲫 鯿鳊 鰁鳈 鰂鲗 鰃鳂 鰈鲽 鰉鳇 鰍鳅 鰏鲾 鰐鳄 鰒鳆 鰓鳃 鰛鳁 鰜鳒 鰟鳑 鰠鳋 鰣鲥 鰥鳏 鰨鳎 鰩鳐 鰭鳍 鰮鳁 鰱鲢 鰲鳌 鰳鳓 鰵鳘 鰷鲦 鰹鲣 鰺鲹 鰻鳗 鰼鳛 鰾鳔 鱂鳉 鱅鳙 鱈鳕 鱉鳖 鱒鳟 鱔鳝 鱖鳜 鱗鳞 鱘鲟 鱝鲼 鱟鲎 鱠鲙 鱣鳣 鱤鳡 鱧鳢 鱨鲿 鱭鲚 鱯鳠 鱷鳄 鱸鲈 鱺鲡 鳥鸟 鳧凫 鳩鸠 鳬凫 鳲鸤 鳳凤 鳴鸣 鳶鸢 鴆鸩 鴇鸨 鴉鸦 鴒鸰 鴕鸵 鴛鸳 鴝鸲 鴞鸮 鴟鸱 鴣鸪 鴦鸯 鴨鸭 鴯鸸 鴰鸹 鴴鸻 鴻鸿 鴿鸽 鵂鸺 鵃鸼 鵐鹀 鵑鹃 鵒鹆 鵓鹁 鵜鹈 鵝鹅 鵠鹄 鵡鹉 鵪鹌 鵬鹏 鵮鹐 鵯鹎 鵲鹊 鵷鹓 鵾鹍 鶇鸫 鶉鹑 鶊鹒 鶓鹋 鶖鹙 鶘鹕 鶚鹗 鶡鹖 鶥鹛 鶩鹜 鶬鸧 鶯莺 鶲鹟 鶴鹤 鶹鹠 鶺鹡 鶻鹘 鶼鹣 鶿鹚 鷀鹚 鷁鹢 鷂鹞 鷄鸡 鷊鹝 鷓鹧 鷖鹥 鷗鸥 鷙鸷 鷚鹨 鷥鸶 鷦鹪 鷫鹔 鷯鹩 鷲鹫 鷳鹇 鷴鹇 鷸鹬 鷹鹰 鷺鹭 鷽鸴 鸇鹯 鸌鹱 鸏鹲 鸕鸬 鸘鹴 鸚鹦 鸛鹳 鸝鹂 鸞鸾 鹵卤 鹹咸 鹺鹾 鹼碱 鹽盐 麗丽 麥麦 麩麸 麫面 麯曲 麼么 黃黄 黌黉 點点 黨党 黲黪 黴霉 黶黡 黷黩 黽黾 黿鼋 鼂鼌 鼉鼍 鼕冬 鼴鼹 齊齐 齋斋 齎赍 齏齑 齒齿 齔龀 齕龁 齗龂 齙龅 齜龇 齟龃 齠龆 齡龄 齣出 齦龈 齪龊 齬龉 齲龋 齶腭 齷龌 龍龙 龎厐 龐庞 龔龚 龕龛 龜龟 鿓鿒"
_T2S = {p[0]: p[1] for p in _T2S_PAIRS.split()}


def _t2s(s: str) -> str:
    return "".join(_T2S.get(ch, ch) for ch in s)


# ── R229z：绝对日期 / 节日 / 农历表达 ────────────────────────────
# 「10月1日」「9-25」「25号」「下个月5号」「国庆」「中秋」「农历八月十五」
# 此前全部静默按今天判（R228r 同类伤：说错日期比不答更伤）。
# 统一口径——就近取：当年未过取当年；已过且有过去语标（那天/过了…）落当年
# （复盘口径能消化过去），无语标顺到下一个同档（明年/下个月）。

# 公历节日（固定月日）；「十一/五一/六一/五四」这类数字节需防「十一月」
# 误命中——匹配后紧跟计量字（月/日/号/天/个/年）时跳过。
_HOLIDAY_SOLAR = {
    "元旦": (1, 1), "新年": (1, 1), "情人节": (2, 14), "妇女节": (3, 8),
    "植树节": (3, 12), "愚人节": (4, 1), "劳动节": (5, 1), "五一": (5, 1),
    "青年节": (5, 4), "儿童节": (6, 1), "建党节": (7, 1), "建军节": (8, 1),
    "教师节": (9, 10), "国庆节": (10, 1), "国庆": (10, 1), "十一": (10, 1),
    "万圣节": (11, 1), "平安夜": (12, 24), "圣诞节": (12, 25),
    "圣诞": (12, 25), "跨年": (12, 31),
    # R230a-3：双十一/中元节/小年补洞——「双十一」带「十一」前缀需防
    # 「双十一月」式误命中，下方 same-digit 计量字防呆规则已覆盖
    # （节后紧跟 月/日/号/天/个/年 跳过）。
    "双十一": (11, 11), "光棍节": (11, 11),
    # R233v（R52-P2-5）：口语高频节别名补洞
    "三八节": (3, 8), "女生节": (3, 7), "520": (5, 20), "521": (5, 21),
    "网络情人节": (5, 20), "白色情人节": (3, 14), "圣诞夜": (12, 24),
    # R3314（R3311-中2）：口碱高频节别名继续补——女神节=3.8（显示仍
    # 妇女节）、万圣夜=10.31、双十二/618=购物节。
    "女神节": (3, 8), "女王节": (3, 8), "万圣夜": (10, 31),
    "双十二": (12, 12), "双12": (12, 12), "618": (6, 18),
    "618购物节": (6, 18),
}
# 农历节日（月, 日）；除夕单列（正月初一前一天）。
_HOLIDAY_LUNAR = {
    "大年初一": (1, 1), "春节": (1, 1), "元宵节": (1, 15), "元宵": (1, 15),
    "端午节": (5, 5), "端午": (5, 5), "七夕": (7, 7), "中秋节": (8, 15),
    "中秋": (8, 15), "重阳节": (9, 9), "重阳": (9, 9), "腊八节": (12, 8),
    "腊八": (12, 8), "中元节": (7, 15), "中元": (7, 15),
    # R2359（R115-P2-4）：「农历/阴历/旧历新年」≡春节（正月初一），
    # 不带前缀的「新年」仍走公历元旦——前缀反转语义要接住。
    "农历新年": (1, 1), "阴历新年": (1, 1), "旧历新年": (1, 1),
    # 小年按北方通行腊月廿三；南方廿四口径暂不强拆，spoken 仍回用户原词。
    "小年": (12, 23),
    # R233v（R52-P2-5）：民俗高频农历节补洞
    "龙抬头": (2, 2), "二月二": (2, 2), "上巳节": (3, 3), "三月三": (3, 3),
    "花朝节": (2, 15), "寒衣节": (10, 1), "十月朝": (10, 1),
    "下元节": (10, 15), "七夕节": (7, 7),
    # R3314（R3311-中2）：民俗别名——破五/人日/填仓（正月初五/初七/廿五）。
    "破五": (1, 5), "人日": (1, 7), "人胜节": (1, 7),
    "填仓": (1, 25), "填仓节": (1, 25),
}
# R3230：零/兩补进唯一一份表——同名重定义会静默覆盖（本会话已踩：
# 在 _wd_idx 旁定义过一份带零/兩的被这里的覆盖）。_lunar_md 的
# m_map 展开它当月份别名——「兩月/零月」非月份写法，值域 1-12 恒滤掉。
_CN_DIGIT = {"零": 0, "一": 1, "二": 2, "两": 2, "兩": 2, "三": 3,
             "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

# R3366（审-P1）：「下个月十五号」这类中文数字公历日此前全哑——
# 数字组只接 \d，前后端一起静默按今天判。日号=阿拉伯或
# 十/十五/二十/三十一（单中文数字日不接——「一号楼」邻接歧义大）。
_CN_DAY_RE = r"(\d{1,2}|[一二三]?十[一二三四五六七八九]?)"


def _cn_day_int(s: str):
    """日号文本（阿拉伯或中文复合数字）→ int；解不动返回 None。"""
    if s.isdigit():
        return int(s)
    m = re.fullmatch(r"([一二三])?十([一二三四五六七八九])?", s)
    if m:
        tens = _CN_DIGIT.get(m.group(1), 1) if m.group(1) else 1
        return tens * 10 + (_CN_DIGIT.get(m.group(2), 0)
                            if m.group(2) else 0)
    return _CN_DIGIT.get(s)


def _lunar_md(mtxt: str, dtxt: str):
    """农历月日串（中文或数字）→ (month, day)；解不动返回 None。"""
    m_map = {"正": 1, "冬": 11, "腊": 12, "十一": 11, "十二": 12,
             # R3366（审-P1）：漏「十」——「农历十月十五」此前被判
             # "日子不存在"。
             "十": 10,
             **_CN_DIGIT}
    m = int(mtxt) if mtxt.isdigit() else m_map.get(mtxt)
    if m is None or not (1 <= m <= 12):
        return None
    if dtxt.isdigit():
        d = int(dtxt)
    elif dtxt.startswith("初"):                    # 初一..初十
        d = _CN_DIGIT.get(dtxt[1:], 0) if len(dtxt) == 2 else 0
        if dtxt[1:] == "十":
            d = 10
    elif dtxt.startswith("廿"):                    # 廿一..廿九
        # R233w（R52-P3-10）：裸「廿」「廿十」此前静默落成 20——
        # 「廿」是前缀不是数字，尾部必须是中文数字。
        if len(dtxt) != 2 or dtxt[1:] not in _CN_DIGIT:
            return None
        d = 20 + _CN_DIGIT[dtxt[1:]]
    elif dtxt == "二十":
        d = 20
    elif dtxt == "三十":
        d = 30
    elif dtxt.startswith("二十"):
        # R3323-P1-2：「腊月二十三/正月二十九」——「二十N/三十N」是
        # 农历日常写法，此前只有廿N 能解，同一天换个写法就「黄历里没有」。
        if len(dtxt) != 3 or dtxt[2:] not in _CN_DIGIT:
            return None
        d = 20 + _CN_DIGIT[dtxt[2:]]
    elif dtxt.startswith("三十"):
        if len(dtxt) != 3 or dtxt[2:] not in _CN_DIGIT:
            return None
        d = 30 + _CN_DIGIT[dtxt[2:]]
    elif dtxt.startswith("十"):                    # 十一..十九
        d = 10 + _CN_DIGIT.get(dtxt[1:], 0) if len(dtxt) > 1 else 10
    else:
        return None
    return (m, d) if 1 <= d <= 30 else None


def _nearest_day(cands: list, now: datetime, past: bool):
    """候选公历日里按口径挑一个：过去语标 → ≤今天的最近者；否则 →
    ≥今天的最近者；都没有 → 离今天最近。"""
    today = now.date()
    fut = sorted(d for d in cands if d >= today)
    pst = sorted((d for d in cands if d <= today), reverse=True)
    if past and pst:
        return pst[0]
    if not past and fut:
        return fut[0]
    pool = pst if past else fut
    if pool:
        return pool[0]
    return min(cands, key=lambda d: abs((d - today).days)) if cands else None


# R4166：节日 tip 服务端镜像——web/static/app.js _FEST_TIP 逐字
# 同序。子串匹配先扫表头序，同名节共享同一句；卡面与聊天同源。
_FEST_TIP = [
    ("春节", "新年第一天：给牵挂的人送去一句问候"),
    ("大年初一", "新年第一天：给牵挂的人送去一句问候"),
    ("除夕", "今晚守岁别熬太晚，把这一年的心事轻轻放下"),
    ("中秋", "月亮最圆的一晚：给挂念的人送句问候"),
    ("七夕", "表达心意不必隆重，真诚就好"),
    ("情人节", "爱与被爱都值得庆祝，先对自己好一点"),
    ("女神节", "今天是你的节日：好好照顾自己"),
    ("妇女节", "今天是你的节日：好好照顾自己"),
    ("女生节", "今天是你的节日：好好照顾自己"),
    ("跨年", "今年最后一晚：零点前给这一年收个尾"),
    ("元旦", "新年第一天：写下一个小而具体的愿望"),
    ("元宵", "花灯如昼：今晚适合和家人朋友聚一聚"),
    ("端午", "吃个粽子讨个平安，湿热天多照顾自己"),
    ("母亲节", "如果方便，给妈妈送句问候"),
    ("父亲节", "如果方便，给爸爸送句问候"),
    ("教师节", "想起哪位老师，就送去一句感谢"),
    ("国庆", "难得的假期：出去走走或好好休息，都算数"),
    ("圣诞", "给在乎的人准备一份小小心意"),
    ("平安夜", "今晚吃颗苹果讨个平安，夜里注意保暖"),
    ("万圣", "南瓜灯的日子：可以尽兴玩耍，也要早点休息"),
    ("感恩", "把「谢谢」说出口：给想感谢的人发条消息"),
    ("双十一", "购物节也可以很克制：先列预算，再决定要不要下单"),
    ("双十二", "年底最后一次大促：只买真正需要的东西"),
    ("521", "表白日：喜欢可以真诚表达，也尊重对方的回应"),
    ("儿童", "给自己一点童趣，放松一天"),
    ("愚人", "玩笑要有分寸，别拿别人的在意取乐"),
    ("植树", "种点什么吧——阳台一盆也算"),
    ("劳动", "劳动者的节日：今天好好休息"),
    ("青年", "青春正好：去做一件想了很久的事"),
    ("破五", "初五接财神：求财方位去首页日签卡看，迎一迎"),
    ("人日", "人人生日：今天对自己好一点，也算过生日"),
    ("填仓", "填满谷仓的日子：收拾下钱包和冰箱，讨个有余"),
    ("数九", "数九寒天：把自己裹暖和了再出门"),
    ("寒食", "不动火的日子：吃些清淡冷食，让肠胃轻一天"),
    ("入伏", "入伏了：接下来的热是正经的，清淡饮食早点睡"),
    ("腊八", "喝碗热粥暖暖身子，年味从今天开始了"),
    ("小年", "扫尘祭灶：把家里收拾出一块干净的角落"),
    ("重阳", "登高望远的好日子，方便的话也给长辈送句问候"),
    ("龙抬头", "抬头的日子：剪个头发换个心情"),
    ("花朝", "百花生辰：给自己带一枝花回家"),
    ("上巳", "春日水边：出去走走，沾沾春气"),
    ("寒衣", "天冷了：添衣，也记挂记挂故人"),
    ("下元", "水官解厄日：心里的结今天松一松"),
    ("中元", "追思的日子：心里记挂着的人，今天点一盏灯"),
]


_DAY_QUOTES = [
    ("宠辱不惊，闲看庭前花开花落", "菜根谭", "得失这事儿，先别急着往心里去"),
    ("风来疏竹，风过而竹不留声", "菜根谭", "事过了就让它过，别翻来覆去反刍"),
    ("天行健，君子以自强不息", "周易", "日子再平，也别忘了给自己上劲"),
    ("知足者富", "老子", "觉得够了的人，其实已经赢了"),
    ("上善若水", "老子", "软一点，路反而宽"),
    ("祸兮福所倚，福兮祸所伏", "老子", "好坏是串门的，别急着下定论"),
    ("知人者智，自知者明", "老子", "看懂别人是聪明，看懂自己是明白"),
    ("胜人者有力，自胜者强", "老子", "赢过昨天的自己，今天就算数"),
    ("千里之行，始于足下", "老子", "先迈今天这一步"),
    ("大巧若拙", "老子", "看着笨的办法，往往最耐用"),
    ("己所不欲，勿施于人", "论语", "自己不爱听的，也别递给别人"),
    ("知者不惑，仁者不忧，勇者不惧", "论语", "心里有数的人，不慌"),
    ("岁寒，然后知松柏之后凋也", "论语", "难的时候，才知道谁靠得住"),
    ("三人行，必有我师焉", "论语", "身边的人，都能教你点什么"),
    ("吾日三省吾身", "论语", "睡前跟自己核对一下，不亏"),
    ("往者不可谏，来者犹可追", "论语", "过去的追不回，后头的还赶得上"),
    ("欲速则不达", "论语", "急火煮不熟饭，慢点不丢人"),
    ("小不忍则乱大谋", "论语", "忍一下，别把整盘掀了"),
    ("君子坦荡荡", "论语", "心里没疙瘩，走到哪都敞亮"),
    ("人无远虑，必有近忧", "论语", "往前看一眼，今天就少慌一点"),
    ("工欲善其事，必先利其器", "论语", "先把家伙什收拾好，活就顺了"),
    ("知之为知之，不知为不知，是知也", "论语", "承认不知道，才是真知道"),
    ("哀而不伤", "论语", "可以难过，别让难过当家"),
    ("不积跬步，无以至千里", "荀子", "每天挪一点，年底吓一跳"),
    ("锲而不舍，金石可镂", "荀子", "一直磨，硬东西也让路"),
    ("闲中不放过，忙处有受用", "菜根谭", "闲时攒下的，忙时都用得上"),
    ("天地有万古，此身不再得", "菜根谭", "这辈子就一次，对自己好点"),
    ("白日欺人，难逃清夜之愧赧", "菜根谭", "夜里对得起自己，才算赢"),
    ("伏久者飞必高", "菜根谭", "憋得久的，飞得高"),
    ("昨日之非不可留，今日之是不可执", "菜根谭", "昨天的错翻篇，今天的对也别攥太死"),
    ("咬得菜根，则百事可做", "菜根谭", "能把淡日子过好的，什么事都接得住"),
    ("处世让一步为高，退步即进步的张本", "菜根谭", "让一步不吃亏，是在攒后劲"),
    ("交友须带三分侠气，做人要存一点素心", "菜根谭", "交朋友仗义点，对自己素净点"),
    ("路径窄处，留一步与人行", "菜根谭", "窄路上让半步，大家都好过"),
    ("人有恩于我不可忘，而怨则不可不忘", "菜根谭", "恩记着，怨算了"),
    ("事有急之不白者，宽之或自明", "菜根谭", "说不清的事，放一放自己就明了"),
    ("心地上无风涛，随在皆青山绿水", "菜根谭", "心里不起浪，走到哪都是风景"),
    ("疾风怒雨，禽鸟戚戚；霁日光风，草木欣欣", "菜根谭", "坏天气熬过去，草都在笑"),
    ("醲肥辛甘非真味，真味只是淡", "菜根谭", "大鱼大肉不是真味，真味是淡"),
    ("君子之心事，天青日白", "菜根谭", "心里的事能摊在天底下，睡得香"),
    ("福莫福于少事，祸莫祸于多心", "菜根谭", "最大的福是事少，最大的祸是想多"),
    ("枝头秋叶，将落犹然恋树", "菜根谭", "秋叶将落还恋树——该走的最难说再见"),
    ("花繁柳密处拨得开，才是手段", "菜根谭", "热闹里能抽身，才算本事"),
    ("迷则乐境成苦海，悟则苦海为乐境", "菜根谭", "想不开糖也苦，想开了苦也甜"),
    ("夜深人静独坐观心", "菜根谭", "夜里跟自己坐坐，才知道想要什么"),
    ("知足之人，虽卧地上，犹为安乐", "围炉夜话", "知足的人，躺平都香"),
    ("与朋友交游，须将他好处留心学来", "围炉夜话", "跟朋友处，学他的好"),
    ("敬他人，即是敬自己", "围炉夜话", "敬人就是敬自己"),
    ("有才必韬藏，如浑金璞玉", "围炉夜话", "真有货的人，不急着亮"),
    ("淡中交耐久，静里寿延长", "围炉夜话", "淡淡的交情最耐走"),
    ("心静则明，水止乃能照物", "围炉夜话", "心一静，事就看清了"),
    ("家纵贫寒，也须留读书种子", "围炉夜话", "再紧巴，也给脑子留口粮"),
    ("花不可以无蝶，山不可以无泉", "小窗幽记", "花要配蝶，日子要配点甜"),
    ("千载奇逢，无如好书良友", "小窗幽记", "千年难遇的，是好书和好朋友"),
    ("留七分正经以度生，留三分痴呆以防死", "小窗幽记", "七分认真过日子，三分糊涂护自己"),
    ("先淡后浓，先疏后亲，交友道也", "小窗幽记", "交情慢慢热，最稳"),
    ("路遥知马力，日久见人心", "增广贤文", "日子长了，真心假意都现形"),
    ("良言一句三冬暖，恶语伤人六月寒", "增广贤文", "好话一句，顶一冬暖气"),
    ("责人之心责己，恕己之心恕人", "增广贤文", "拿量别人的尺量自己，拿谅自己的心谅别人"),
    ("有意栽花花不发，无心插柳柳成荫", "增广贤文", "使劲的不成，随手的成了——缘分别拧"),
]

def _day_quote_for(d) -> tuple[str, str, str]:
    """每日古话——与前端 _dayPick(_DAY_QUOTES,'dq') 同池同哈希：
    h=h*31+charCodeAt（UTF-16，BMP 内与 ord 相同），再取模。"""
    h = 0
    for _ch in f"dq|{d.isoformat()}":
        h = (h * 31 + ord(_ch)) & 0xFFFFFFFF
    return _DAY_QUOTES[h % len(_DAY_QUOTES)]

def _fest_tip(fest_name: str) -> str:
    _n = fest_name or ""
    for _k2, _t2 in _FEST_TIP:
        if _k2 in _n:
            return _t2
    return ""


# 第 N 个周日类节日：(月, weekday[周一=0], 第几个)
_HOLIDAY_NTH = {
    "母亲节": (5, 6, 2), "父亲节": (6, 6, 3), "感恩节": (11, 3, 4),
    # R3314：黑五=11 月第 4 个周五（感恩节次日通行口径）。
    "黑色星期五": (11, 4, 4),
}
# 查询词 → 显示名别名：匹配集里放别名，解析时换显示名查表。
_HOLIDAY_QUERY_ALIAS = {"黑五": "黑色星期五"}
# 节气也可当日期词（「冬至吃饺子」「立春后开工」）——term_time 走
# 天文算法。排除：小满（小满是本应用吉祥物名，「小满觉得我…」是在
# 叫它不是问节气）、大雪/小雪/大寒/小寒（天气语境歧义太大）。
_SOLAR_TERMS = {
    "立春", "雨水", "惊蛰", "春分", "谷雨", "立夏", "芒种", "夏至",
    # R2349k（R72-A1）：立秋曾是节气表里唯一缺词——「秋天第一杯奶茶」
    # 爆点日解不了，静默判当前日。
    "立秋", "处暑", "白露", "秋分", "寒露", "霜降", "立冬", "冬至",
    "大暑", "小暑",
}
# R3323-P0-2：语义双关节气——小满（吉祥物名）/大雪/小雪/大寒/小寒
# （天气语境歧义）不进 _SOLAR_TERMS 免误解；但带「那天/节气」语境时
# 该按节气解：「大寒那天开业吗」此前连 resolve 都不被调，静默拿
# 显示日替人判宜忌。
_SOLAR_TERMS_AMBI = {"大寒", "小寒", "大雪", "小雪", "小满"}


# R2349k（R72-A2）：反向查「这天是什么节」——黄历卡/今日卡的节日行。
# 词源与 _abs_or_holiday 同表（公历固定/农历固定/月第N个周几），另补
# 除夕（腊月最后一日）与节气（huangli() 用已算好的 term_today 叠上）。
_FEST_SOLAR = {
    (1, 1): "元旦", (2, 14): "情人节", (3, 7): "女生节",
    # R3314（R3311-低）：高频叫法并列——受众管 3.8 叫「女神节」
    # 的远多于「妇女节」。
    (3, 8): "妇女节·女神节", (3, 12): "植树节", (3, 14): "白色情人节",
    (4, 1): "愚人节", (5, 1): "劳动节", (5, 4): "青年节",
    (5, 20): "网络情人节", (5, 21): "521", (6, 1): "儿童节",
    (7, 1): "建党节", (8, 1): "建军节", (9, 10): "教师节",
    (10, 1): "国庆节", (11, 1): "万圣节", (11, 11): "双十一",
    (12, 24): "平安夜", (12, 25): "圣诞节", (12, 31): "跨年夜",
    # R3314（R3311-中2）：新收别名同日显示补洞。
    (6, 18): "618 购物节", (10, 31): "万圣夜", (12, 12): "双十二",
    # R4556a：傣族泼水节——公历定节。
    (4, 13): "泼水节",
}
_FEST_LUNAR = {
    (1, 1): "春节", (1, 15): "元宵节", (2, 2): "龙抬头",
    (2, 15): "花朝节", (3, 3): "上巳节", (5, 5): "端午节",
    # R4556b：七夕别号「乞巧节」并列。
    (7, 7): "七夕·乞巧节", (7, 15): "中元节", (8, 15): "中秋节",
    (9, 9): "重阳节", (10, 1): "寒衣节", (10, 15): "下元节",
    (12, 8): "腊八节", (12, 23): "小年",
    # R3314（R3311-中2）：民俗小节日也报到。
    (1, 5): "破五", (1, 7): "人日", (1, 25): "填仓节",
    # R4556c：民俗节日续补——佛诞/观音诞/妈祖诞/火把
    #（天穿节撤掉：「天穿」削节误中「今天穿什么」高频问）。
    (4, 8): "佛诞·浴佛节", (2, 19): "观音诞", (3, 23): "妈祖诞",
    (6, 24): "火把节",
}


# R4106：命名日下一发生日反查——「X什么时候」与「X那天穿什么」
# 共用一条解析。返回 (date, 名称)，没认出来的名字给 (None, "")。
# 顺序：节气全表 → 跨年/新年口语词 → 公历节 → 除夕 → 农历节。
def _sanfu(year: int):
    """三伏日对：(初伏首日, 末伏末日=出伏)；算法同 _festival_for 庚日计。"""
    try:
        from guji import bazi as bazi_mod
        xz = (bazi_mod.term_time(year, "夏至") + timedelta(hours=8)).date()
        lq = (bazi_mod.term_time(year, "立秋") + timedelta(hours=8)).date()
        ru = mo = None
        cnt = 0
        for _k in range(0, 60):
            _dd = xz + timedelta(days=_k)
            if bazi_mod.day_ganzhi(
                    datetime(_dd.year, _dd.month, _dd.day))[0][0] == "庚":
                cnt += 1
                if cnt == 3:
                    ru = _dd
                    break
        for _k in range(0, 20):
            _dd = lq + timedelta(days=_k)
            if bazi_mod.day_ganzhi(
                    datetime(_dd.year, _dd.month, _dd.day))[0][0] == "庚":
                mo = _dd + timedelta(days=9)
                break
        return ru, mo
    except Exception:
        return None, None


def _bday_next(today: date, mo: int, d: int) -> date | None:
    """生日的下一发生日；2/29 非闰年按 3/1 过（与档案倒数同口径）。"""
    for _yy in (today.year, today.year + 1):
        try:
            _c = date(_yy, mo, d)
        except ValueError:
            _c = date(_yy, 3, 1)
        if _c >= today:
            return _c
    return None


def _next_named_day(msg: str, today: date, allow_ambi: bool = False,
                    personal: dict | None = None):
    from guji.bazi import TERM_LONGITUDE, term_time, term_time_cst
    # R4131：个人纪念日先判——「我生日/TA 生日那天…」比节气名
    # 优先（生日数据来自客户端档案事实表）。
    if personal:
        for _pn, _pd in personal.items():
            if _pn in msg:
                return _pd, _pn
    # 「小满」是本应用吉祥物名、「大雪/小雪/大寒/小寒」常是天气
    # 语境——隐式调用（命名日迁移）不许它们挪日子；显式反查
    # （allow_ambi）放行后三个，但「小满」哪怕显式问也只在
    # 句里带「节气」时才按节气解，否则是在叫小满本人。
    _ambi = {"大雪", "小雪", "大寒", "小寒"}
    tname = next(
        (t for t in TERM_LONGITUDE
         if t in msg and t != "小满"
         and (allow_ambi or t not in _ambi)), "")
    if not tname and "小满" in msg and "节气" in msg:
        tname = "小满"
    if tname:
        for yy in (today.year, today.year + 1):
            cand = (term_time(yy, tname) + timedelta(hours=8)).date()
            if cand >= today:
                return cand, tname
        return None, ""
    # R4541：「入冬/入春」口语≡四立（立冬/立春…）——TERM 表只存
    # 正名，季节口语别名这里先解。
    _SEAS_IN = {"入冬": "立冬", "进冬": "立冬", "入冬了": "立冬",
                "入夏": "立夏", "进夏": "立夏",
                "入春": "立春", "进春": "立春",
                "入秋": "立秋", "进秋": "立秋"}
    _si = next((v for k, v in _SEAS_IN.items() if k in msg), "")
    if _si:
        for yy in (today.year, today.year + 1):
            cand = (term_time(yy, _si) + timedelta(hours=8)).date()
            if cand >= today:
                return cand, _si
        return None, ""
    if "跨年" in msg:
        cand = date(today.year, 12, 31)
        if cand < today:
            cand = date(today.year + 1, 12, 31)
        return cand, "跨年夜"
    if "新年" in msg:
        cand = date(today.year, 1, 1)
        if cand < today:
            cand = date(today.year + 1, 1, 1)
        return cand, "新年（元旦）"
    # R4251：「年底/年末/岁尾」+「2026还有几天」年尾倒数——
    # 非节名但用户当日子问，解到该年 12/31。
    if any(k in msg for k in ("年底", "年末", "岁尾")):
        _ey9 = today.year + (
            1 if (today.month, today.day) > (12, 20) else 0)
        return date(_ey9, 12, 31), "年底"
    _ym9 = re.search(r"(20\d\d).*?(还有|剩|到|倒数)", msg)
    if _ym9 and 2024 <= int(_ym9.group(1)) <= 2100:
        _yy9 = int(_ym9.group(1))
        _c9 = date(_yy9, 12, 31)
        if _c9 >= today:
            return _c9, f"{_yy9}年"
    for (mm2, dd2), fv in _FEST_SOLAR.items():
        # R4541c：同农历节路——削「节」裸名只认 ≥3 字名。
        # R4766a：削出的裸词若是人称呼唤高频词（女生/情人/儿童…），
        # 组合词会误中——「追女生」撞女生节。这类只认全名。
        _STEM_AMBI = ("情人", "女生", "妇女", "女神", "青年",
                      "儿童", "教师", "圣诞", "愚人", "劳动")
        if any((p2 in msg or (len(p2) >= 3 and p2.endswith("节")
                              and p2[:-1] in msg
                              and not p2[:-1].endswith(_STEM_AMBI)))
               for p2 in fv.split("·")):
            cand = date(today.year, mm2, dd2)
            if cand < today:
                cand = date(today.year + 1, mm2, dd2)
            return cand, fv
    # 月第 N 周节（感恩/母亲/父亲/黑五）——_festival_for 同表，
    # 「黑五」别名按显示名判。
    for _hn, (_hm3, _wd3, _nth3) in _HOLIDAY_NTH.items():
        if _hn in msg or any(
                _al2 in msg and _disp2 == _hn
                for _al2, _disp2 in _HOLIDAY_QUERY_ALIAS.items()):
            cand = _nth_weekday(today.year, _hm3, _wd3, _nth3)
            if cand < today:
                cand = _nth_weekday(today.year + 1, _hm3, _wd3, _nth3)
            return cand, _hn
    # R4266：复活节——Computus 算经（春分后第一个满月后的周日），
    # 比静态表永远准一年：2026-04-05 / 2027-03-28。
    if "复活节" in msg:
        def _easter(_ey: int) -> date:
            _a = _ey % 19
            _b, _c = divmod(_ey, 100)
            _d0, _e = divmod(_b, 4)
            _f = (_b + 8) // 25
            _g = (_b - _f + 1) // 3
            _h = (19 * _a + _b - _d0 - _g + 15) % 30
            _i, _k = divmod(_c, 4)
            _l = (32 + 2 * _e + 2 * _i - _h - _k) % 7
            _mm2 = (_a + 11 * _h + 22 * _l) // 451
            _mo2 = (_h + _l - 7 * _mm2 + 114) // 31
            _dd2 = (_h + _l - 7 * _mm2 + 114) % 31 + 1
            return date(_ey, _mo2, _dd2)
        _ce9 = _easter(today.year)
        if _ce9 < today:
            _ce9 = _easter(today.year + 1)
        return _ce9, "复活节"
    # 寒食节——清明前一天（冬至后105日古制）。
    if "寒食" in msg:
        for _cy9 in (today.year, today.year + 1):
            _qd9 = term_time_cst(_cy9, "清明").date()
            _hs9 = _qd9 - timedelta(days=1)
            if _hs9 >= today:
                return _hs9, "寒食节"
    # 「大年三十/正月十五」俗语日——除夕=次年正月初一前一天，
    # 正月十五=元宵节（lunar 表真转，不走近似日）。
    if "大年三十" in msg or "年三十" in msg:
        for _yy9 in (today.year, today.year + 1):
            _cd9 = lunar.lunar_to_solar(_yy9, 1, 1) - timedelta(days=1)
            if _cd9 >= today:
                return _cd9, "除夕"
    if any(k in msg for k in ("正月十五", "上元", "灯节")):
        for _yy9 in (today.year, today.year + 1):
            _cd9 = lunar.lunar_to_solar(_yy9, 1, 15)
            if _cd9 >= today:
                return _cd9, "元宵节"
    if "618" in msg:
        _c9 = date(today.year, 6, 18)
        if _c9 < today:
            _c9 = date(today.year + 1, 6, 18)
        return _c9, "618"
    # 口语别名→正式节日名——「光棍节/520/双11」嘴上这么说。
    _FEST_ALIAS = {"光棍节": "双十一", "双11": "双十一",
                   "520": "网络情人节",
                   # R4242：「五一/十一长假」口语——「十一」裸词歧义大
                   #（11月/双十一常撞），只认长假说法。
                   "五一": "劳动节", "十一长假": "国庆节",
                   "十一假期": "国庆节", "十一黄金周": "国庆节",
                   # R4911b：「距十一/十一出游」口语同归国庆；
                   #「双12」数字写法归双十二。
                   "十一放假": "国庆节", "十一出游": "国庆节",
                   "距十一": "国庆节", "离十一": "国庆节",
                   "双12": "双十二", "双12节": "双十二"}
    for _al9, _disp9 in _FEST_ALIAS.items():
        if _al9 in msg and _disp9 not in msg:
            for (_am, _ad), _fv9 in _FEST_SOLAR.items():
                if _fv9 == _disp9:
                    cand = date(today.year, _am, _ad)
                    if cand < today:
                        cand = date(today.year + 1, _am, _ad)
                    return cand, _disp9
    # 三伏/数九——_festival_for 认得的时令节点，反查也该有。
    if any(k in msg for k in ("入伏", "三伏", "头伏", "初伏", "出伏",
                              "中伏", "末伏")):
        _ru2, _mo2 = _sanfu(today.year)
        if "中伏" in msg:
            # R4531：中伏=入伏+10 天（庚日推算表同源）。
            _zf2 = _ru2 + timedelta(days=10) if _ru2 is not None else None
            if _zf2 is not None and _zf2 >= today:
                return _zf2, "中伏"
            _ru4, _mo4 = _sanfu(today.year + 1)
            if _ru4 is not None:
                return _ru4 + timedelta(days=10), "中伏"
        elif "末伏" in msg:
            # R4531：末伏首日=出伏（末伏末日）前 9 天。
            _mf2 = _mo2 - timedelta(days=9) if _mo2 is not None else None
            if _mf2 is not None and _mf2 >= today:
                return _mf2, "末伏"
            _ru5, _mo5 = _sanfu(today.year + 1)
            if _mo5 is not None:
                return _mo5 - timedelta(days=9), "末伏"
        elif "出伏" in msg:
            if _mo2 is not None and _mo2 >= today:
                return _mo2, "出伏"
            _ru3, _mo3 = _sanfu(today.year + 1)
            if _mo3 is not None:
                return _mo3, "出伏"
        elif _ru2 is not None:
            # 正在三伏内→给今年入伏日；过了→给明年的。
            if _mo2 is not None and _ru2 <= today <= _mo2:
                return _ru2, "入伏"
            if _ru2 >= today:
                return _ru2, "入伏"
            _ru3, _m3 = _sanfu(today.year + 1)
            if _ru3 is not None:
                return _ru3, "入伏"
    if "数九" in msg:
        from guji.bazi import term_time as _tt9
        _end9 = any(k in msg for k in ("结束", "完", "出九"))
        for _yy9 in (today.year - 1, today.year, today.year + 1):
            _dz9 = (_tt9(_yy9, "冬至") + timedelta(hours=8)).date()
            _d99 = _dz9 + timedelta(days=80)
            if _dz9 <= today <= _d99:
                return (_d99, "出九") if _end9 else (_dz9, "数九")
        for _yy9 in (today.year, today.year + 1):
            _dz9 = (_tt9(_yy9, "冬至") + timedelta(hours=8)).date()
            _d99 = _dz9 + timedelta(days=80)
            if _dz9 > today:
                return (_d99, "出九") if _end9 else (_dz9, "数九")
    if "除夕" in msg:
        from guji import lunar as _lx
        for yy in (today.year, today.year + 1):
            cand = _lx.lunar_to_solar(
                yy - 1, 12, _lx.month_days(yy - 1, 12))
            if cand >= today:
                return cand, "除夕"
        return None, ""
    from guji import lunar as _ly
    # R4531：「过年/过大年」口语≡春节（正月初一）——_FEST_LUNAR 只存
    # 正名，口语别名这里先解。
    if "过年" in msg or "过大年" in msg:
        for yy in (today.year, today.year + 1):
            cand = _ly.lunar_to_solar(yy, 1, 1)
            if cand >= today:
                return cand, "春节"
    # R4541b：「鬼节/七月半」≡中元节（七月十五）。
    if "鬼节" in msg or "七月半" in msg:
        for yy in (today.year, today.year + 1):
            cand = _ly.lunar_to_solar(yy, 7, 15)
            if cand >= today:
                return cand, "中元节"
    for (lm2, ld2), fv in _FEST_LUNAR.items():
        # R4541c：削「节」放裸名匹配只认 ≥3 字名——「春节」削成
        # 「春」会把「春捂秋冻/春天吃什么」全错配到春节。
        # R4766c：物件词裸名同收黑名单——「火把」会误中「举个火把」。
        _STEM_AMBI_L = ("火把",)
        if any((p2 in msg or (len(p2) >= 3 and p2.endswith("节")
                              and p2[:-1] in msg
                              and not p2[:-1].endswith(_STEM_AMBI_L)))
               for p2 in fv.split("·")):
            for yy in (today.year, today.year + 1):
                cand = _ly.lunar_to_solar(yy, lm2, ld2)
                if cand >= today:
                    return cand, fv
            return None, ""
    return None, ""


# R2349l（R73-P1-7）：星座速配——四象分组兼容表，确定性零 LLM。
_SIGN_ELEM: dict[str, str] = {
    "白羊": "火", "狮子": "火", "射手": "火",
    "金牛": "土", "处女": "土", "摩羯": "土",
    "双子": "风", "天秤": "风", "水瓶": "风",
    "巨蟹": "水", "天蝎": "水", "双鱼": "水",
}
# 相合象组：火借风势、土水相养
_SIGN_GOOD: frozenset[frozenset[str]] = frozenset(
    {frozenset({"火", "风"}), frozenset({"土", "水"})})
# 相冲象组：水火急、风土拧
_SIGN_HARD: frozenset[frozenset[str]] = frozenset(
    {frozenset({"火", "水"}), frozenset({"风", "土"})})


def xzmatch(sa: str, sb: str, rel: str = "") -> dict:
    """两星座速配：同象 88 / 相合象组 82 / 相冲 61 / 其余 74，附白话一句。

    四象兼容是通行口径（娱乐向，不涉命理断言）。未知星座名 → {}。
    rel=闺蜜/同事 追加语境尾巴（R73-P2-11）。
    """
    # 归一入参：裸名是表键（狮子/双鱼），用户手写/API 直调最自然的
    # 形态是「狮子座」——此前带「座」一律 400「没认出星座名」。
    # 输出文案用归一后的名字（「都是{sa}座」不吃「狮子座座」）。
    sa = (sa or "").strip()
    sb = (sb or "").strip()
    sa = sa[:-1] if sa.endswith("座") else sa
    sb = sb[:-1] if sb.endswith("座") else sb
    ea, eb = _SIGN_ELEM.get(sa), _SIGN_ELEM.get(sb)
    if not (ea and eb):
        return {}
    pair = frozenset({ea, eb})
    if sa == sb:
        score, label, line = 88, "同款", (
            f"都是{sa}座，脾气同一个模子刻的，合拍时特别合拍，"
            "闹别扭时谁也劝不动谁。")
    elif ea == eb:
        score, label, line = 88, "同象", \
            (f"{ea}象自家人，{sa}和{sb}频率天然接近，相处不费劲。")
    elif pair in _SIGN_GOOD:
        _w = {"火风": "风一吹火就旺，一个出主意一个敢行动，越处越有劲。",
              "土水": "水润土养：一个给安全感一个给柔软，慢热但长久。"}
        score, label, line = 82, "互补", \
            f"{sa}×{sb}：{_w.get(''.join(sorted([ea, eb])), '互补型组合。')}"
    elif pair in _SIGN_HARD:
        # R3101（specs/010）：相冲象组报具体吵点+相处处方——
        # 「多花心思听懂」仍是虚词。
        # 键序注意：''.join(sorted()) 按码位排——土<水<火<风。
        _h = {"水火": "一个急着往前冲、一个先要情绪被接住，最容易吵在"
                     "「你根本不懂我」；处方：急的那个先回应感受，"
                     "慢的那个直接说要什么，别让猜。",
              "土风": "一个想新鲜想变化、一个要稳定要落地，吵的点在"
                     "「靠谱不靠谱」；处方：大事听土象的定盘，"
                     "小事随风象的兴头。"}
        score, label, line = 61, "磨合", \
            f"{sa}和{sb}节奏差得有点大，{_h.get(''.join(sorted([ea, eb])), '要多花点心思听懂对方。')}"
    else:
        # R3101：随缘档（火土/风水）同样落到具体差档。
        _n = {"土火": "火急土稳，节奏差档，分工好了是互补："
                    "冲锋的归火象，收尾的归土象。",
              "水风": "风飘水深：一个想得远一个感受深，"
                    "聊得来要靠翻译：说感受别只说想法。"}
        score, label, line = 74, "随缘", \
            f"{sa}和{sb}，{_n.get(''.join(sorted([ea, eb])), '说不上天生一对，但各有趣味，处着看。')}"
    # R2349l.8（R73-P2-11）：关系维度——闺蜜/同事换一条语境尾巴，
    # 默认（恋人/空）不加，避免硬塞感情腔。
    _rel_tail = {
        "闺蜜": "闺蜜局里这种组合，一个闹一个笑刚刚好。",
        "同事": "共事的话分工比合拍更要紧，各管一段反而顺。",
    }
    if rel in _rel_tail:
        line = line + _rel_tail[rel]
    # R3130：合盘从一行升到判词级——补「相处场景+具体处方」两行，
    # 与合婚/桃花的「剧本+处方」结构同口径（lines 面，FE 逐行渲）。
    _pk = ''.join(sorted([ea, eb]))
    _scene = {
        "火风": "日常画风：一个灵光一闪说「要不现在就去」，另一个已经在"
                "查路线：合拍的时候是加速度，吵起来是一个嫌对方飘、"
                "一个嫌对方冲。",
        "土水": "日常画风：一个默默把事安排好，一个敏感接住所有情绪"
                "，甜的时候像回家，拧的时候是土象嫌水象想太多、"
                "水象嫌土象不开口。",
        "水火": "日常画风：水象情绪低落时要被接住，火象第一反应是"
                "「走，出去转转」，一个要抱抱一个给方案，"
                "两边都觉得自己尽力了对方不领情。",
        "土风": "日常画风：风象兴奋说新点子，土象第一句是「靠谱吗」"
                "，风象觉得被泼冷水，土象觉得对方不着调，"
                "其实一个管刹车一个管油门。",
        "土火": "日常画风：火象要马上动起来，土象要先看稳不稳"
                "，火象嫌土象拖，土象嫌火象莽，节奏岔半拍。",
        "水风": "日常画风：水象说「我难受」，风象开始分析原因"
                "，水象要的是陪不是解，风象给的是解不是陪，"
                "频道差一格。",
    }
    _fix = {
        "火风": "处方：风象出点子前先问一句「你现在接得住吗」，"
                "火象冲锋前给风象留两天消化期，加速度别变成独角戏。",
        "土水": "处方：土象每周主动说一次「我在想什么」别等水象猜，"
                "水象情绪上头时直接说「我要听安慰还是要建议」"
                "别让对面蒙着答题。",
        "水火": "处方：火象先学一招「先陪十分钟再出主意」，"
                "水象直接说「我现在只要抱抱」，猜是最费关系的。",
        "土风": "处方：约定「大事听土象的定盘，小事随风象的兴头」"
                "，谁也别全局接管，各管一段最省电。",
        "土火": "处方：火象给土象一个期限「这周想完就动」，"
                "土象给火象一个进度「想好了第一时间说」"
                "一个防拖死，一个防憋炸。",
        "水风": "处方：风象听到感受先复述一遍再分析，"
                "水象想要分析时明说「帮我想想」"
                "频道对上了什么都好谈。",
    }
    _same_scene = ("日常画风：你们太像了，优点是对方一个眼神就懂，"
                   "缺点是毛病也同款复制，吵架像对着镜子吵。")
    _same_fix = ("处方：同款组合最怕「你也这样凭什么说我」"
                 "谁先看到自己的毛病谁先说破，同款关系里先认账的那个赢。")
    _elem_scene = (f"日常画风：同是{ea}象，频道天然一致，舒服的时候"
                   "是真舒服，要留神的是舒服到不成长，一起原地打转。")
    _elem_fix = ("处方：同象组合要刻意引进点「不一样」"
                 "轮流做那个提反对意见的人，别让同温层越捂越厚。")
    lines = [line]
    if sa == sb:
        lines += [_same_scene, _same_fix]
    elif ea == eb:
        lines += [_elem_scene, _elem_fix]
    else:
        if _scene.get(_pk):
            lines.append(_scene[_pk])
        if _fix.get(_pk):
            lines.append(_fix[_pk])
    lines.append("星座合盘看的是相处节奏的底色，具体的人远比星座大，"
                 "这里给的是地图，路是你们走的。")
    out = {"a": sa, "b": sb, "elem_a": ea, "elem_b": eb,
           "score": score, "label": label, "line": line,
           "lines": lines,
           # R3155：ai_polish 恒在（同步段永 None），ai_task_id 条件追加
           "ai_polish": None}
    # R3155：合盘接 AI 解读块——闺蜜互测是分享场景，要口语段
    # R3157：GET 端点爬虫/预览器可达——独立小桶不占全局「ai」额度
    ai_task_id = llm_polish.spawn_ai_task(
        llm_polish.facts_xzmatch(out), rate_key="ai_social",
        rate_limit=15)
    if ai_task_id:
        out["ai_task_id"] = ai_task_id
    # R3150：合盘此前没进 result_ref 快照——照卡聊「我们配吗」时
    # 小满手里没有权威判词，82 分合拍能被说成「不太行」。
    out["result_ref"] = _stash_result("xzm", out)
    return out


def _festival_for(d: date, term_name: str = "") -> list[str]:
    """公历日 d → 当日节日名列表；无节返回 []。term_name 传当日交节名。"""
    out: list[str] = []
    nm = _FEST_SOLAR.get((d.month, d.day))
    if nm:
        out.append(nm)
    for name, (hm, wd, n) in _HOLIDAY_NTH.items():
        try:
            if _nth_weekday(d.year, hm, wd, n) == d:
                out.append(name)
        except Exception:
            pass
    try:
        from guji import lunar as lunar_mod
        l = lunar_mod.solar_to_lunar(d.year, d.month, d.day)
        if not l.get("is_leap"):
            lnm = _FEST_LUNAR.get((l["month"], l["day"]))
            if lnm:
                out.append(lnm)
            # 除夕 = 腊月最后一日（二十九或三十，随年走）
            if (l["month"] == 12
                    and l["day"] == lunar_mod.month_days(l["year"], 12)):
                out.append("除夕")
    except Exception:
        pass
    # R3314（R3311-中4）：节气从节日行去重——交节日 j.term 横幅与
    # term_today 行已各自报到，festival 行再塞「立秋（节气）」是同
    # 一屏三条重复。节日行只留真节日；节气显示走 term 通道。
    # R3314（R3311-中3）：时令节点——寒食（清明前一日）、入伏
    # （夏至后第三庚日）、数九（冬至起每九天一九，一九~九九首日）。
    try:
        from guji import bazi as bazi_mod
        _qm = (bazi_mod.term_time(d.year, "清明")
               + timedelta(hours=8)).date()
        if d == _qm - timedelta(days=1):
            out.append("寒食节")
        _xz = (bazi_mod.term_time(d.year, "夏至")
               + timedelta(hours=8)).date()
        _cnt = 0
        for _k in range(0, 40):
            _dd = _xz + timedelta(days=_k)
            if bazi_mod.day_ganzhi(
                    datetime(_dd.year, _dd.month, _dd.day))[0][0] == "庚":
                _cnt += 1
                if _cnt == 3:
                    if _dd == d:
                        out.append("入伏")
                    break
        # R3366（审-P2）：三九~九九落在次年 1-3 月——它们的冬至
        # 在上一年。当年冬至的周期没命中时回溯上一年冬至。
        for _dy in (d.year, d.year - 1):
            _dz = (bazi_mod.term_time(_dy, "冬至")
                   + timedelta(hours=8)).date()
            if not (_dz <= d <= _dz + timedelta(days=80)):
                continue
            for _k in range(0, 9):
                if d == _dz + timedelta(days=9 * _k):
                    out.append("数九·" + "一二三四五六七八九"[_k] + "九")
                    break
            break
    except Exception:
        pass
    return out


# R2349l（R73-P2-9）：水逆历表（公开天文历，station 到 station 日粒度，
# UTC；多源交叉核验 2024–2028）。表外年份静默无状态——不是「永不逆行」。
_MERCURY_RETRO: tuple[tuple[str, str], ...] = (
    ("2024-04-01", "2024-04-25"), ("2024-08-05", "2024-08-28"),
    ("2024-11-25", "2024-12-15"),
    ("2025-03-15", "2025-04-07"), ("2025-07-18", "2025-08-11"),
    ("2025-11-09", "2025-11-29"),
    ("2026-02-26", "2026-03-20"), ("2026-06-29", "2026-07-23"),
    ("2026-10-24", "2026-11-13"),
    ("2027-02-09", "2027-03-03"), ("2027-06-10", "2027-07-04"),
    ("2027-10-07", "2027-10-28"),
    ("2028-01-24", "2028-02-14"), ("2028-05-21", "2028-06-14"),
    ("2028-09-19", "2028-10-11"),
)


# R3502：金星/火星逆行历表（公开天文历 station 到 station 日粒度，
# UTC；Swiss Ephemeris 计算源多源交叉核验 2025–2029）。金逆周期
# 约 18 个月一次、火逆约 26 个月一次——表外年份静默无状态。
_VENUS_RETRO: tuple[tuple[str, str], ...] = (
    ("2025-03-01", "2025-04-12"),
    ("2026-10-03", "2026-11-14"),
    ("2028-05-10", "2028-06-22"),
)
_MARS_RETRO: tuple[tuple[str, str], ...] = (
    ("2024-12-06", "2025-02-23"),
    ("2027-01-10", "2027-04-01"),
    ("2029-02-14", "2029-05-05"),
)


# R2349l（R73-P2-10）：节气民俗一句池——交节日的首页仪式感。
_TERM_FOLK: dict[str, str] = {
    "立春": "打春吃春饼，新一年的开头宜立个小愿望",
    "雨水": "春雨贵如油：喝点热汤，养养脾气",
    "惊蛰": "雷声起万物醒，适合把拖延的事翻出来动一动",
    "春分": "昼夜平分：今天立个蛋讨个好彩头",
    "清明": "踏青扫墓日，也适合把心里的事清一清",
    "谷雨": "雨生百谷：春天最后一站，收住别贪凉",
    "立夏": "立夏称人吃蛋，夏天来了，换个轻快作息",
    "小满": "小满未满刚刚好：凡事留点余地就是圆满",
    "芒种": "忙着收也忙着种，手上的事先收个尾",
    "夏至": "一年最长的白天：吃个面，事情慢慢做",
    "小暑": "小暑不算热，心先静下来就不燥",
    "大暑": "一年最热的时候：冰的别贪，午觉要睡",
    "立秋": "贴秋膘的日子：给身体补点好的",
    "处暑": "暑气到此为止：换季的衣服可以翻出来了",
    "白露": "露从今夜白：早晚添件衣",
    "秋分": "昼夜又平分，收一半放一半，都挺好",
    "寒露": "脚别露了，从今天开始保暖优先",
    "霜降": "霜降吃柿子，甜的软的，养一养脾胃",
    "立冬": "立冬进补日：吃点热的，冬天正式开场",
    "小雪": "初雪将至：家里囤点暖的",
    "大雪": "大雪腌肉季：适合囤东西也适合囤计划",
    "冬至": "冬至大如年：吃饺子/汤圆，早点回家",
    "小寒": "小寒胜大寒，最冷的日子更要把被子和心都捂热",
    "大寒": "大寒到顶点，春就不远了，收尾迎新",
}


def _term_banner(d: date) -> dict:
    """当日交节 → {name, time, tip}；非交节日返回 {}。"""
    try:
        from guji.bazi import TERM_LONGITUDE, term_time_cst
        for name in TERM_LONGITUDE:
            t = term_time_cst(d.year, name)
            if t.date() == d:
                return {"name": name, "time": t.strftime("%H:%M"),
                        "tz": "北京时间",
                        "tip": _TERM_FOLK.get(name, "")}
    except Exception:
        pass
    return {}


def _liunian(d: date) -> tuple[str, int]:
    """R2349l（R73-P1-14）：流年干支+流年公历年——立春口径（子平法通行），
    立春前算上一岁。R2504（B-2）：回吐调整后的公历年——原来调用方
    拿日历年号配流年干支，立春前 ~35 天句首年号与干支自相矛盾。
    R3314（R3311-中1）：立春当日的差一天——旧比较用「该日零点 <
    交节时刻」，立春当天全天被判回上一年（bazi.compute 以当日午时
    为锚已是新年柱）。日粒度 API 以「交节落在本日内」为换年界，
    与 bazi.compute 同日口径对齐。"""
    y = d.year
    try:
        from guji.bazi import term_time_cst
        from datetime import timedelta as _td
        _lc = term_time_cst(y, "立春")
        if datetime(d.year, d.month, d.day) + _td(days=1) <= _lc:
            y -= 1
    except Exception:
        pass
    from guji.bazi import GAN, ZHI
    return GAN[(y - 4) % 10] + ZHI[(y - 4) % 12], y


def _moon_for(d: date) -> dict:
    """R2349l（R73-P1-8）+ R3451：农历日 → 月相仪式行。

    不发明天文月相，只认农历日——黄历产品的「新月许愿/满月复盘」
    本来按农历节律走。R3451 起全月八相常驻（业界月相应用验证过
    月相日行是留存主钩），初一十五窗口仍挂许愿/复盘 action。
    """
    try:
        from guji import lunar as lunar_mod
        l = lunar_mod.solar_to_lunar(d.year, d.month, d.day)
        if l.get("is_leap"):
            return {}
        ld = l.get("day") or 0
        # R3314（R3311-低）：月相句日盐轮换（同一农历日每年同句会
        # 复读），并挂许愿瓶落点——action 让前端渲「丢进许愿瓶」。
        _rot = d.toordinal()
        if ld == 1:
            return {"phase": "新月", "label": "新月许愿",
                    "glyph": "🌑", "action": "wish",
                    "line": (
                        "今天新月：适合把愿望写下来，老话说「月初起念，月末收成」。",
                        "新月初一：写下来就算数——愿望落到字上比放心里转圈实在。",
                    )[_rot % 2]}
        if ld == 2:
            return {"phase": "新月", "label": "新月次日",
                    "glyph": "🌑", "action": "wish",
                    "line": (
                        "新月刚过，许愿的劲儿还在，想写愿望现在还来得及。",
                        "新月次日：昨天没写下的愿望今天补上，月初的念儿还没散。",
                    )[_rot % 2]}
        if ld == 15:
            return {"phase": "满月", "label": "满月复盘",
                    "glyph": "🌕", "action": "wish_review",
                    "line": (
                        "今天满月：适合回头看看这半个月，上次许的愿望有进展吗？",
                        "月圆十五：愿望不急着都兑现，翻出来看看哪条还在路上。",
                    )[_rot % 2]}
        if ld == 16:
            return {"phase": "满月", "label": "满月次日",
                    "glyph": "🌕", "action": "wish_review",
                    "line": (
                        "满月刚落，收尾盘点的好日子，没收完的尾巴今天清一清。",
                        "满月次日：半个月的努力盘一盘，该收的收、该续的续。",
                    )[_rot % 2]}
        # R3451：八相日行——每一天都有一句月相话（无 action 时行
        # 只读不点）。相位划分按农历日段 [lo,hi]，不求天文精度。
        _tab = [
            (3, 7, "娥眉月", "🌒",
             ("月牙冒尖儿了：想做的事起个头，今天只开个小口。",
              "娥眉月初上：新念头正冒芽，先轻轻记着就好。")),
            (8, 10, "上弦月", "🌓",
             ("上弦月半圆：往上走的日子，适合往前拱一小步。",
              "弦月半满：该使劲的事这两天别松手。")),
            (11, 14, "盈凸月", "🌔",
             ("月亮一天天鼓起来了——攒着的劲儿快圆了。",
              "盈凸月：快到顶的日子，收个尾冲一冲。")),
            (17, 22, "亏凸月", "🌖",
             ("月亮开始慢慢收了——该放的事松一松，不必都扛着。",
              "亏凸月：从满到收，盘点盘点手里这半月。")),
            (23, 25, "下弦月", "🌗",
             ("下弦月挂半边：收拾收拾上半月的尾巴，轻装走。",
              "弦月向西：旧事先清一清，别带进下个月。")),
            (26, 30, "残月", "🌘",
             ("残月将尽：这个月快到头了，歇口气等新月再来。",
              "月末残月：把没做完的轻轻放下，新月再开一页。")),
        ]
        for lo, hi, name, gl, lines in _tab:
            if lo <= ld <= hi:
                # R3452（审-P2-5）：凸月术语不直出——label 换白话，
                # phase 留术语给内部判据。
                _lbl = {"盈凸月": "月亮渐圆",
                        "亏凸月": "月亮渐收"}.get(name, name)
                return {"phase": name, "label": _lbl,
                        "glyph": gl, "action": None,
                        "line": lines[_rot % 2]}
    except Exception:
        pass
    return {}


def _retro_state(
        table: tuple[tuple[str, str], ...], d: date) -> dict:
    """d 这天的逆行状态：{on, day_no, until} / {on:False, next, days_to}。"""
    for s, e in table:
        ds, de = date.fromisoformat(s), date.fromisoformat(e)
        if ds <= d <= de:
            return {"on": True, "day_no": (d - ds).days + 1,
                    "until": e}
        if d < ds:
            return {"on": False, "next": s,
                    "days_to": (ds - d).days}
    return {"on": False, "next": "", "days_to": 0}


def _mercury_state(d: date) -> dict:
    return _retro_state(_MERCURY_RETRO, d)


# R3502：金逆（旧情复盘/审美重置话题）与火逆（行动力慢拍）同构状态。
def _venus_state(d: date) -> dict:
    return _retro_state(_VENUS_RETRO, d)


def _mars_state(d: date) -> dict:
    return _retro_state(_MARS_RETRO, d)


def mooncal(month: str | None) -> dict:
    """R3611 本月月历：整月逐日月相行——glyph/label/action/line
    全走 _moon_for 同源口径，闰月日缺省不标节点。"""
    try:
        y, m = int(month[:4]), int(month[5:7])
        base = date(y, m, 1)
    except Exception:
        base = date.today().replace(day=1)
    nxt = date(base.year + (1 if base.month == 12 else 0),
               1 if base.month == 12 else base.month + 1, 1)
    days = []
    dd = base
    while dd < nxt:
        mo = _moon_for(dd)
        days.append({
            "d": dd.isoformat(),
            "glyph": mo.get("glyph") or "🌙",
            "label": mo.get("label") or "",
            "action": mo.get("action") or "",
            "line": mo.get("line") or "",
        })
        dd += timedelta(days=1)
    return {"month": base.strftime("%Y-%m"), "days": days}


def _week_sky(d: date) -> list:
    """R3601：未来 7 天天象预告——初一/十五节点、逆行起止、节气日。

    全走确定性历表（lunar 农历日/逆行窗表/节气天文算法），
    表外年份/异常日静默略过该项。「下周早知道」行数据源。
    """
    evs = []
    try:
        for i in range(1, 8):
            dd = d + timedelta(days=i)
            lab = ("周" + _WEEKDAY[dd.weekday()] + " " + str(dd.month) +
                   "/" + str(dd.day))
            try:
                m = _moon_for(dd)
                # 只预告初一/十五两个仪式节点（次日不重复列）。
                if m.get("label") in ("新月许愿", "满月复盘"):
                    evs.append({"d": lab, "t": m["label"]})
            except Exception:
                pass
            try:
                tn = _term_name_for(dd)
                if tn:
                    evs.append({"d": lab, "t": tn})
            except Exception:
                pass
            # R4161：节日节点同进预告——重阳/双十一这类曾只靠
            # 当天节日行冒头，前瞻里零曝光（公历/农历/月第N周节
            # 与节日行同一条 _festival_for）。
            try:
                for _fe in _festival_for(dd):
                    evs.append({"d": lab, "t": _fe})
            except Exception:
                pass
            for tbl, nm in ((_MERCURY_RETRO, "水逆"),
                            (_VENUS_RETRO, "金逆"),
                            (_MARS_RETRO, "火逆")):
                for s, e in tbl:
                    if s == dd.isoformat():
                        evs.append({"d": lab, "t": "↩ " + nm + "起"})
                    if e == dd.isoformat():
                        evs.append({"d": lab, "t": "↩ " + nm + "止"})
            # R3976：时令窗开/关也进预告——签窗×3+塔罗限定×2+跨年封愿。
            try:
                _wm = {(10, 25): "捣蛋签开窗",
                       (11, 6): "桃花签开窗",
                       (11, 11): "桃花签关窗",
                       (10, 29): "万圣夜限定开窗",
                       (12, 20): "圣诞心愿限定开窗",
                       (12, 31): "跨年封愿关窗"}
                if (dd.month, dd.day) in _wm:
                    evs.append({"d": lab, "t": _wm[(dd.month, dd.day)]})
                # 11/1 捣蛋签+万圣夜限定同天关窗；12/25 圣诞关+封愿开。
                if (dd.month, dd.day) == (11, 1):
                    evs.append({"d": lab, "t": "捣蛋签·万圣夜限定关窗"})
                if (dd.month, dd.day) == (12, 25):
                    evs.append({"d": lab, "t": "圣诞心愿限定关窗"})
                    evs.append({"d": lab, "t": "跨年封愿开窗"})
                from guji import lunar as _lm2
                for _yy in (dd.year, dd.year + 1):
                    try:
                        if dd == _lm2.lunar_to_solar(
                                _yy - 1, 12,
                                _lm2.month_days(_yy - 1, 12)):
                            evs.append(
                                {"d": lab, "t": "🧧 福签开窗（除夕）"})
                        if dd == _lm2.lunar_to_solar(_yy, 1, 15):
                            evs.append(
                                {"d": lab, "t": "🧧 福签关窗（元宵）"})
                    except Exception:
                        pass
            except Exception:
                pass
    except Exception:
        pass
    return evs[:6]


# R2349l（R73-P1-4）：开运色/幸运数——当日日干五行为主轴，确定性可复验。
_LUCKY_COLOR = {"木": "青绿色", "火": "石榴红", "土": "鹅黄色",
              "金": "珍珠白", "水": "雾蓝色"}
_LUCKY_WORD = {"木": "生长舒展", "火": "明亮有劲", "土": "稳当踏实",
             "金": "干脆利落", "水": "灵活会转弯"}


def _lucky_for(d: date) -> dict:
    """当日开运三件套：日干五行 → 色/意象词/河图幸运数。
    全部确定性派生（同一天同值，可复验）。
    R3314（R3312-P1-3）：num 原是「干支序号 %9+1」的逐日滚动器，
    与当日五行河图数无关也无出处（庚金日河图应 4·9 实给 2）——
    改成与命盘能量卡同祖的河图数口径。"""
    out = {"color": "", "color_word": "", "num": ""}
    try:
        _gz, _idx = _bazi_day_ganzhi(
            datetime(d.year, d.month, d.day, 12))
        _wx = GAN_ELEM.get(_gz[0], "")
        out["color"] = _LUCKY_COLOR.get(_wx, "")
        out["color_word"] = _LUCKY_WORD.get(_wx, "")
        _ht = voice.HETU_NUMBERS.get(_wx, ())
        out["num"] = " · ".join(str(n) for n in _ht)
    except Exception:
        pass
    return out


# R3325：今日穿搭——五行穿衣主流行法（以当日天干五行为基准）。
# 大吉=生我（贵人色）、次吉=同我、平=我克（招财色）、慎用=我生（泄）、
# 忌=克我。确定性派生，随日卡缓存同口径。
_WX_SHENG = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}
_WX_GEN_BY = {_v: _k for _k, _v in _WX_SHENG.items()}
_WX_KE = {"木": "土", "土": "水", "水": "火", "火": "金", "金": "木"}
_WX_KE_BY = {_v: _k for _k, _v in _WX_KE.items()}
_WX_COLORS = {"木": "青·绿·翠", "火": "红·粉·紫", "土": "黄·棕·咖",
              "金": "白·金·银", "水": "黑·蓝·灰"}
_WX_HEX = {"木": "#6FAD8A", "火": "#D96A5F", "土": "#D9B36C",
           "金": "#E8E2D4", "水": "#5E7FA0"}


def _outfit_for(d: date) -> dict:
    """当日五行穿搭五档：大吉贵人/次吉幸运/平招财/慎用消耗/忌。
    全部确定性派生（同一天同值，可复验）。"""
    try:
        _gz, _idx = _bazi_day_ganzhi(datetime(d.year, d.month, d.day, 12))
        wx = GAN_ELEM.get(_gz[0], "")
        if not wx:
            return {}
        def _tier(tag, el, tip):
            return {"tag": tag, "wx": el, "colors": _WX_COLORS[el],
                    "hex": _WX_HEX[el], "tip": tip}
        return {
            "wx": wx,
            "tiers": [
                _tier("大吉", _WX_GEN_BY[wx], "贵人色：今天的主推，穿上省力"),
                _tier("次吉", wx, "幸运色：和今天同气，合作顺利"),
                _tier("平", _WX_KE[wx], "招财色：要主动点才见效"),
                _tier("慎用", _WX_SHENG[wx], "消耗色：当点缀就好，别主穿"),
                _tier("忌", _WX_KE_BY[wx], "不利色：今天先收进衣柜"),
            ],
        }
    except Exception:
        return {}


def _daily_lunar_str(d: date) -> str:
    """日卡农历锚行「农历八月廿三 · 庚戌日」。
    R3318（审-P1-2）：month_cn 已含「闰」前缀和「月」后缀——
    再拼一次是「八月月廿三」重字（日卡/壁纸/分享物全带）。"""
    try:
        _l2 = lunar.solar_to_lunar(d.year, d.month, d.day)
        _gz2, _i2 = _bazi_day_ganzhi(
            datetime(d.year, d.month, d.day, 12))
        return (f"农历{_l2.get('month_cn','')}{_l2.get('day_cn','')}"
                f" · {_gz2}日")
    except Exception:
        return ""


def _daily_card_for(d: date) -> dict:
    """R3317-G：今日牌——同日全站同一张大阿卡纳（含正/逆位）。
    确定性：seed=YYYYMMDD，牌位=seed%22、位向=seed//22 奇偶，
    与幸运三件套同口径（同日出同牌，不靠 LLM）。"""
    try:
        seed = d.year * 10000 + d.month * 100 + d.day
        n = len(tarot_mod.MAJOR_ARCANA)
        # seed+1→牌+1 是明晃晃的转盘序（今天恶魔明天必高塔）。
        # *7 跳步：gcd(7,22)=1 仍 22 天全覆盖，体感打散。
        name, up_kw, rev_kw, _desc = tarot_mod.MAJOR_ARCANA[(seed * 7) % n]
        # 位向不能再用 seed//22 奇偶——44 天才翻一次，半个月全是正位。
        # seed*31//22 的非整周期翻页，逐日近似随机交替且确定性。
        upright = ((seed * 31 // n) % 2) == 0
        # R3321-P1：meaning 一并下发——前端「牌意」展开不再另发
        # /api/tarot/draw（旧路径与 daily_card 不同 seed 会抽成另一张
        # 牌，且按同 id 覆写把「抽三张」入口抹掉）。
        return {"name": name, "upright": upright,
                "keywords": up_kw if upright else rev_kw,
                # R160：首屏今日提示——压缩关键词保留给深层/兼容路径，
                # 首页一行改用行动化人话，避免逆位被读成坏牌或人格批评。
                "hint": tarot_mod.major_daily_hint(name, upright),
                "meaning": _desc}
    except Exception:
        return {}


def _term_name_for(d: date) -> str:
    """公历日 d 当天交节的节气名（无 → ''）。term_time 有 lru_cache，
    单日调用近零成本。"""
    try:
        from guji.bazi import TERM_LONGITUDE, term_time
        for _tn in TERM_LONGITUDE:
            if (term_time(d.year, _tn) + timedelta(hours=8)).date() == d:
                return _tn
    except Exception:
        pass
    return ""


def _nth_weekday(y: int, m: int, wd: int, n: int) -> date:
    """y 年 m 月第 n 个 weekday（周一=0）的公历日。"""
    first_wd = date(y, m, 1).weekday()
    return date(y, m, 1 + (wd - first_wd) % 7 + 7 * (n - 1))


# R233v（R52-P2-4）：法定节假日放假表（国务院办公厅通知口径，
# 写死可核验；「节后上班/收假/小长假」这类词此前静默按今天判）。
# 行：(节日名, 放假起, 放假止, 调班上班日 tuple)
_LEGAL_SPANS: list[tuple[str, date, date, tuple]] = [
    ("元旦", date(2024, 1, 1), date(2024, 1, 1), ()),
    ("春节", date(2024, 2, 10), date(2024, 2, 17),
     (date(2024, 2, 4), date(2024, 2, 18))),
    ("清明", date(2024, 4, 4), date(2024, 4, 6), (date(2024, 4, 7),)),
    ("劳动节", date(2024, 5, 1), date(2024, 5, 5),
     (date(2024, 4, 28), date(2024, 5, 11))),
    ("端午", date(2024, 6, 8), date(2024, 6, 10), ()),
    ("中秋", date(2024, 9, 15), date(2024, 9, 17), (date(2024, 9, 14),)),
    ("国庆", date(2024, 10, 1), date(2024, 10, 7),
     (date(2024, 9, 29), date(2024, 10, 12))),
    ("元旦", date(2025, 1, 1), date(2025, 1, 1), ()),
    ("春节", date(2025, 1, 28), date(2025, 2, 4),
     (date(2025, 1, 26), date(2025, 2, 8))),
    ("清明", date(2025, 4, 4), date(2025, 4, 6), ()),
    ("劳动节", date(2025, 5, 1), date(2025, 5, 5), (date(2025, 4, 27),)),
    ("端午", date(2025, 5, 31), date(2025, 6, 2), ()),
    ("国庆中秋", date(2025, 10, 1), date(2025, 10, 8),
     (date(2025, 9, 28), date(2025, 10, 11))),
    ("元旦", date(2026, 1, 1), date(2026, 1, 3), (date(2026, 1, 4),)),
    ("春节", date(2026, 2, 15), date(2026, 2, 23),
     (date(2026, 2, 14), date(2026, 2, 28))),
    ("清明", date(2026, 4, 4), date(2026, 4, 6), ()),
    ("劳动节", date(2026, 5, 1), date(2026, 5, 5), (date(2026, 5, 9),)),
    ("端午", date(2026, 6, 19), date(2026, 6, 21), ()),
    ("中秋", date(2026, 9, 25), date(2026, 9, 27), ()),
    ("国庆", date(2026, 10, 1), date(2026, 10, 7),
     (date(2026, 9, 20), date(2026, 10, 10))),
]


_SPAN_NAME = {"国庆": "国庆", "春节": "春节", "过年": "春节",
              "中秋": "中秋", "五一": "劳动节", "劳动": "劳动节",
              "端午": "端午", "清明": "清明", "元旦": "元旦"}


def _span_phrase(msg_n: str, now: datetime):
    """假期间隔词 → (date, spoken)。「国庆节后第一天上班」=国庆假止日
    +1（法定表口径，不是国庆日+1）；「收假/假期最后一天」=在进行的或
    下一个假期的止日；「小长假/什么时候放假」=下一个假期起日；
    「调班/补班」=下一个调班上班日。消息里带节日名时钉死那一档。"""
    td = now.date()
    spans = sorted(_LEGAL_SPANS, key=lambda r: r[1])
    # 消息限定的节日档（「国庆中秋」合档对 国庆/中秋 同名命中）
    named = next((v for w, v in _SPAN_NAME.items() if w in msg_n), None)
    pool = [r for r in spans if not named
            or named in r[0] or r[0] in named]
    # R2349（R64-P1-4）：「国庆后第一天上班」——「后第N天」挂到假止日
    # 后数 N 天（原写法漏匹配，落「国庆」+后缀错算成 10/2）。
    _afm = re.search(r"后第([一二三四五1-5])天", msg_n)
    _afn = 1
    if _afm:
        _afn = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5}.get(
            _afm.group(1)) or int(_afm.group(1))
    # R3366（审-P2）：「节后一天」双口径——带上班/收假语标才走假表
    # 止日+1（「国庆节后第一天上班」）；裸「中秋节后一天」问的是节日
    # 次日，该交给 _abs_or_holiday 的 X+1 口径（此前一律按假止日判）。
    _worky = re.search(r"上班|收假|收心|复工|假期|开工|过完节", msg_n)
    if (_worky and re.search(
            r"(节后|假期后|过完节|收假|收心|假期结束|上班第一天)",
            msg_n)) or (_afm and named and _worky):
        nxt = [r for r in pool if r[2] >= td]
        _afw = ["", "一", "二", "三", "四", "五"][_afn]
        if nxt:
            return nxt[0][2] + timedelta(days=_afn), f"{nxt[0][0]}后第{_afw}天"
        done = [r for r in pool if r[2] < td]
        # R2359（R115-P1-3）：放假表有新鲜度——表外 >60 天的旧档不回，
        # 否则「春节后第一天上班」会拿一年前的复工日当答案。
        if done and (td - done[-1][2]).days <= 60:
            return done[-1][2] + timedelta(days=_afn), f"{done[-1][0]}后第{_afw}天"
    if re.search(r"假期最后一天|最后一天假|假期的尾巴", msg_n):
        live = [r for r in pool if r[1] <= td <= r[2]]
        nxt = [r for r in pool if r[1] > td]
        done = [r for r in pool if r[2] < td]
        # R2359（R115-P1-3）：done 档同样要新鲜度闸。
        tgt = live[0] if live else (nxt[0] if nxt else
                                    (done[-1] if done and
                                     (td - done[-1][2]).days <= 60 else None))
        if tgt:
            return tgt[2], f"{tgt[0]}假期最后一天"
    if re.search(r"小长假|什么时候放假|啥时候放假|放假", msg_n):
        nxt = [r for r in pool if r[1] >= td or r[2] >= td]
        if nxt:
            name, _a, _b, _mk = nxt[0]
            return _a, f"{name}假期"
    if re.search(r"调班|调休上班|补班", msg_n):
        mk = sorted({d for _n, _a, _b, mks in spans for d in mks})
        nxt = [d for d in mk if d >= td]
        if nxt:
            return nxt[0], "调班上班日"
    return None


def _holiday_candidates(name: str, now: datetime,
                        yoff: int | None = None) -> list:
    """节日词 → 候选公历 date 列表。yoff=None 取相邻三年就近；
    有年前缀（去年/明年…）时钉死那一年。"""
    from guji import lunar as lunar_mod
    out: list = []
    if name in _HOLIDAY_SOLAR:
        m, d = _HOLIDAY_SOLAR[name]
        yrs = range(now.year - 1, now.year + 2) if yoff is None \
            else [now.year + yoff]
        return [date(y, m, d) for y in yrs]
    if name in _HOLIDAY_NTH:
        m, wd, n = _HOLIDAY_NTH[name]
        yrs = range(now.year - 1, now.year + 2) if yoff is None \
            else [now.year + yoff]
        return [_nth_weekday(y, m, wd, n) for y in yrs]
    if name in ("除夕", "大年三十", "大年夜", "年三十"):
        try:
            ly0 = lunar_mod.solar_to_lunar(now.year, now.month,
                                           now.day)["year"]
        except ValueError:
            ly0 = now.year
        # R2359（R115-P1-1）：年前缀指公历年，农历年下标会差一年
        #（1月~除夕窗）——一律按发生日所在公历年过滤；除夕本就落在
        # 下个公历年，候选放宽到 ly0+3 再按 d.year 收。
        lys = range(ly0 - 3, ly0 + 3)
        for ly in lys:
            try:
                out.append(lunar_mod.lunar_to_solar(ly + 1, 1, 1)
                           - timedelta(days=1))
            except ValueError:
                pass
        if yoff is not None:
            out = [d for d in out if d.year == now.year + yoff]
        return out
    if name == "寒食节":
        from guji import bazi as bazi_mod
        yrs = range(now.year - 1, now.year + 2) if yoff is None \
            else [now.year + yoff]
        for y in yrs:
            try:
                out.append((bazi_mod.term_time(y, "清明")
                            + timedelta(hours=8)).date()
                           - timedelta(days=1))
            except Exception:
                pass
        return out
    if name in ("入伏", "三伏"):
        from guji import bazi as bazi_mod
        # 夏至后第三个庚日入伏（庚=天干第7）——逐日数干支可核验。
        yrs = range(now.year - 1, now.year + 2) if yoff is None \
            else [now.year + yoff]
        for y in yrs:
            try:
                xz = (bazi_mod.term_time(y, "夏至") + timedelta(hours=8)).date()
                cnt = 0
                for k in range(0, 40):
                    dd = xz + timedelta(days=k)
                    if bazi_mod.day_ganzhi(datetime(dd.year, dd.month,
                                                    dd.day))[0][0] == "庚":
                        cnt += 1
                        if cnt == 3:
                            out.append(dd)
                            break
            except Exception:
                pass
        return out
    if name in ("数九", "入九"):
        from guji import bazi as bazi_mod
        yrs = range(now.year - 1, now.year + 2) if yoff is None \
            else [now.year + yoff]
        for y in yrs:
            try:
                out.append((bazi_mod.term_time(y, "冬至")
                            + timedelta(hours=8)).date())
            except Exception:
                pass
        return out
    if name == "清明":
        from guji import bazi as bazi_mod
        yrs = range(now.year - 1, now.year + 2) if yoff is None \
            else [now.year + yoff]
        for y in yrs:
            try:
                out.append((bazi_mod.term_time(y, "清明")
                            + timedelta(hours=8)).date())
            except Exception:
                pass
        return out
    if name in _SOLAR_TERMS or name in _SOLAR_TERMS_AMBI:
        from guji import bazi as bazi_mod
        yrs = range(now.year - 1, now.year + 2) if yoff is None \
            else [now.year + yoff]
        for y in yrs:
            try:
                out.append((bazi_mod.term_time(y, name)
                            + timedelta(hours=8)).date())
            except Exception:
                pass
        return out
    if name in _HOLIDAY_LUNAR:
        lm, ld = _HOLIDAY_LUNAR[name]
        try:
            ly0 = lunar_mod.solar_to_lunar(now.year, now.month,
                                           now.day)["year"]
        except ValueError:
            ly0 = now.year
        # R2359（R115-P1-1）：同除夕——按公历年过滤。
        lys = range(ly0 - 3, ly0 + 4)
        for ly in lys:
            try:
                out.append(lunar_mod.lunar_to_solar(ly, lm, ld))
            except ValueError:
                pass
        if yoff is not None:
            out = [d for d in out if d.year == now.year + yoff]
    return out


def _day_suffix(msg_n: str, end: int) -> tuple[int, int]:
    """日期词后紧跟的「前一天/前两天/后/次日…」→ (天数偏移, 吃掉字符数)。"""
    tail = msg_n[end:end + 6]
    for pat, d in (("大前天", -3), ("的前三天", -3), ("后第三天", 3),
                   ("后的第三天", 3), ("的后三天", 3), ("前三天", -3),
                   ("的前三天", -3), ("前两天", -2), ("头两天", -2),
                   ("的前两天", -2), ("后第二天", 2), ("的第二天", 2),
                   ("后两天", 2), ("前一天", -1), ("头一天", -1),
                   ("的前一天", -1), ("之后", 1), ("次日", 1),
                   ("第二天", 1), ("后一天", 1), ("之前", -1),
                   ("前", -1), ("后", 1)):
        if tail.startswith(pat):
            return d, len(pat)
    return 0, 0


def _abs_or_holiday(msg: str, now: datetime,
                    _yoff_force: int | None = None):
    """绝对日期/节日/农历表达 → (datetime, 用户原词)；解不出返回 None。

    顺序就是特异性：农历先（不被公历数字式抢）、节日（长词优先且防
    「十一月」误命中）、下个月X号/这个月X号、M月D日/M-D/M/D、月底月初、
    裸 D号。过去的判定看语标（那天/过了/已经/当时/去了）。
    """
    msg_n = _t2s(msg)          # R229z：繁体节日/农历/语标先归一再匹配
    past = any(w in msg_n for w in ("那天", "过了", "已经", "当时", "去了"))
    # 「去年/明年/前年/后年」年前缀——约束节日与 M月D 的候选年
    # （「去年国庆」不能再就近到今年）。
    _ypre = {"前年": -2, "去年": -1, "今年": 0, "明年": 1, "后年": 2}
    yoff = (_yoff_force if _yoff_force is not None
            else next((v for w, v in _ypre.items() if w in msg_n), None))
    # R2355（R111-P1-3/P2-1）：显式 4 位年——「2099年12月31号」此前
    # 「年」被忽略就近解到当年同日（说错日比不答更伤）；「2027-02-29」
    # ISO 残片同理。显式年份按那一年解，越出历法表界/日子不存在
    # → None（交「黄历里没有这天」口径，不静默换日）。
    _xy = re.search(r"(?<!\d)(\d{4})\s*年", msg_n) or \
        re.search(r"(?<!\d)(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})",
                  msg_n)
    if _xy:
        _yy = int(_xy.group(1))
        if not (YEAR_LO <= _yy <= YEAR_HI):
            return None
        if _xy.re.pattern.endswith("年"):
            _md = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", msg_n)
            if not _md:
                # R2359（R115-P1-2）：显式年+节日/节气名（「2027年春节」）——
                # 剥掉年词走节日/农历通道，yoff 钉到该公历年；解不出才 None。
                _rest = (msg_n[:_xy.start()] + msg_n[_xy.end():]).strip()
                if _rest:
                    _rc = _abs_or_holiday(_rest, now, _yy - now.year)
                    if _rc is not None:
                        return _rc
                return None
            _mm2, _dd2 = int(_md.group(1)), int(_md.group(2))
        else:
            _mm2, _dd2 = int(_xy.group(2)), int(_xy.group(3))
        try:
            _xd = datetime(_yy, _mm2, _dd2, now.hour, now.minute)
        except ValueError:
            return None
        _spn = (msg_n[_xy.start():_md.end()] if _xy.re.pattern.endswith("年")
                else _xy.group(0))
        return _xd, _spn
    from guji import lunar as lunar_mod

    # 农历：可带「农历/阴历/旧历」前缀与「闰」标记；无前缀时只接
    # 正/冬/腊 三个纯农历月名（「八月十五」有歧义不放行）。
    lm = re.search(
        r"(农历|阴历|旧历)?(闰)?"
        r"([正一二两三四五六七八九十冬腊\d]{1,2})月"
        r"([初廿一二三四五六七八九十\d]{1,3})[日号]?", msg_n)
    if lm and not lm.group(1) and not lm.group(2) \
            and lm.group(3) not in ("正", "冬", "腊"):
        lm = None                     # 「八月十五」无前缀不猜农历
    if lm:
        md = _lunar_md(lm.group(3), lm.group(4))
        if md:
            is_leap = bool(lm.group(2))
            try:
                ly0 = lunar_mod.solar_to_lunar(now.year, now.month,
                                               now.day)["year"]
            except ValueError:
                ly0 = now.year
            lys = range(max(1900, ly0 - 3), min(2101, ly0 + 4))
            # 闰月稀疏（1900-2100 间十多年才一闰）——放宽到 ±12 个农历年
            # 并让 leap_month 把守，找真正带这个闰月的年份。
            # R2505（C-1）：leap_month/month_days 对表外年份抛 IndexError
            # （lunar_to_solar 才是 ValueError——except ValueError 接不住），
            # ly0 贴近 2100 的 base= 用户链直接 500。两路 range 一律钳到
            # LUNAR_INFO 表界 [1900, 2101)——表外年本来也产不出候选。
            if is_leap:
                lys = [ly for ly in range(max(1900, ly0 - 12),
                                          min(2101, ly0 + 13))
                       if lunar_mod.leap_month(ly) == md[0]]
            cands = []
            for ly in lys:
                try:
                    cands.append(lunar_mod.lunar_to_solar(ly, *md, is_leap))
                except ValueError:
                    pass
            # R2359（R115-P1-1）：「明年正月初一」按发生日公历年过滤，
            # 农历年下标加 yoff 会差一年（1月~除夕窗）。
            if yoff is not None:
                cands = [d for d in cands if d.year == now.year + yoff]
            if is_leap and cands:
                # 闰月稀疏（常隔十几年）——「闰六月十五」多数在说记忆里
                # 的那一天，按绝对就近取（过去语标仍优先落过去）。
                if past:
                    _ps = [d for d in cands if d <= now.date()]
                    pick = _ps[-1] if _ps else min(
                        cands, key=lambda d: abs((d - now.date()).days))
                else:
                    pick = min(cands,
                               key=lambda d: abs((d - now.date()).days))
            else:
                pick = _nearest_day(cands, now, past)
            if pick:
                _dl, _ln = _day_suffix(msg_n, lm.end())
                return (datetime.combine(pick + timedelta(days=_dl),
                                         now.time()),
                        msg_n[lm.start():lm.end() + _ln])

    # 「腊月底/正月末」：农历月末——无前缀同样只放纯农历月名。
    lme = re.search(
        r"(农历|阴历|旧历)?([正冬腊一二两三四五六七八九十]{1,2})月"
        r"(底|末)", msg_n)
    if lme and (lme.group(1)
                or lme.group(2) in ("正", "冬", "腊")):
        _mm = _lunar_md(lme.group(2), "初一")
        if _mm:
            try:
                ly0 = lunar_mod.solar_to_lunar(now.year, now.month,
                                               now.day)["year"]
            except ValueError:
                ly0 = now.year
            # R2505（C-1）：month_days 同 IndexError——钳 LUNAR_INFO 表界。
            lys = range(max(1900, ly0 - 3), min(2101, ly0 + 4))
            cands = []
            for ly in lys:
                try:
                    cands.append(lunar_mod.lunar_to_solar(
                        ly, _mm[0], lunar_mod.month_days(ly, _mm[0])))
                except ValueError:
                    pass
            # R2359（R115-P1-1）：同上按公历年过滤。
            if yoff is not None:
                cands = [d for d in cands if d.year == now.year + yoff]
            pick = _nearest_day(cands, now, past)
            if pick:
                _dl, _ln = _day_suffix(msg_n, lme.end())
                return (datetime.combine(pick + timedelta(days=_dl),
                                         now.time()),
                        msg_n[lme.start():lme.end() + _ln])

    for name in sorted(set(_HOLIDAY_SOLAR) | set(_HOLIDAY_LUNAR)
                       | set(_HOLIDAY_NTH) | _SOLAR_TERMS
                       | _SOLAR_TERMS_AMBI
                       | {"除夕", "清明", "清明節", "大年三十", "大年夜",
                          "年三十", "寒食节", "入伏", "三伏", "数九"},
                       key=len, reverse=True):
        w = "清明" if name == "清明節" else name
        if w not in msg_n:
            continue
        widx = msg_n.find(w)
        # 「双十一」误命中「十一」：数字节前一个字是数字/双 时跳过。
        if widx > 0 and msg_n[widx - 1] in "双十廿一二两三四五六七八九":
            continue
        idx = widx + len(w)
        # R3323-P0-2：双关节气词要带语境才作日期解——「大雪纷飞」
        # 不翻页，「大雪那天/大雪节气/节气大雪」翻。
        if w in _SOLAR_TERMS_AMBI:
            # R3330（审-中3）：问日句式补白——「大雪是哪天/什么时候/
            # 几日/几号」此前被双关闸整句静默（after 不是节气语境词）。
            _after = msg_n[idx:idx + 4]
            if not (_after.startswith(("节气", "那天", "当日", "这天",
                                       "那一天", "前后", "是哪天",
                                       "是几号", "什么时候", "几日",
                                       "几号", "何时", "是哪一天"))
                    or msg_n[:widx].endswith("节气")):
                continue
        if idx < len(msg_n) and msg_n[idx] in "月日号天個个年":
            # R233v：「三伏天/数九天」的「天」是词的一部分，不是计量字
            if not (w in ("三伏", "入伏", "数九") and msg_n[idx] == "天"):
                continue                  # 「十一月」之类误命中
        cands = _holiday_candidates("清明" if name == "清明節" else name,
                                  now, yoff)
        # R2349（R64-P0-B）：节日是年复一年的——「七夕那天领证」的「那天」
        # 只是回指节日，用户几乎总在问下一次；原 past 语标把她拽回今年
        # 已过的节日判忌。节日词对 past 免疫（yoff 年前缀仍钉死年份）。
        pick = _nearest_day(cands, now, False)
        # R2359（R115-P2-5）：段期词段内问锚当前段起日——数九 81 天/
        # 三伏 40 天里「数九/入伏」说的是正在进行的这段，不是明年起日。
        if name in ("入伏", "三伏", "数九", "入九"):
            _span = 40 if name in ("入伏", "三伏") else 81
            _in = [s for s in cands
                   if s <= now.date() < s + timedelta(days=_span)]
            if _in:
                pick = _in[-1]
        if pick:
            _dl, _ln = _day_suffix(msg_n, idx)
            _sp = msg_n[widx:idx + _ln]
            return (datetime.combine(pick + timedelta(days=_dl),
                                     now.time()), _sp or w)

    # R2355（R111-P2-2）：「下下个月」先接——「下下」里的「下个月」
    # 会被下面通配截胡差整一月。基准 = 再下一个月。
    nnm = re.search(r"下下[个個]?月" + _CN_DAY_RE +
                    r"[号日]?(?![线楼室幢座栋层院门])", msg_n)
    if nnm:
        d = _cn_day_int(nnm.group(1))
        _mo2 = now.month + 2
        ny, nmth = now.year + (_mo2 - 1) // 12, (_mo2 - 1) % 12 + 1
        try:
            _dl, _ln = _day_suffix(msg_n, nnm.end())
            return (datetime(ny, nmth, d) + timedelta(days=_dl),
                    msg_n[nnm.start():nnm.end() + _ln])
        except ValueError:
            # 「下下个月31号」而那个月只有 30 天——词命中但日子不存在；
            # 不许 fallthrough 让 nm 把「下个月31号」截胡成另一月。
            return None
    nm = re.search(r"下[个個]月" + _CN_DAY_RE +
                   r"[号日]?(?![线楼室幢座栋层院门])", msg_n)
    if nm:
        d = _cn_day_int(nm.group(1))
        ny, nmth = now.year + (now.month == 12), (now.month % 12) + 1
        try:
            _dl, _ln = _day_suffix(msg_n, nm.end())
            return (datetime(ny, nmth, d) + timedelta(days=_dl),
                    msg_n[nm.start():nm.end() + _ln])
        except ValueError:
            pass
    tm = re.search(r"这[个個]月" + _CN_DAY_RE +
                   r"[号日]?(?![线楼室幢座栋层院门])", msg_n)
    if tm:
        try:
            _dl, _ln = _day_suffix(msg_n, tm.end())
            return (datetime(now.year, now.month, _cn_day_int(tm.group(1)))
                    + timedelta(days=_dl),
                    msg_n[tm.start():tm.end() + _ln])
        except ValueError:
            pass

    pm = re.search(r"上[个個]月" + _CN_DAY_RE +
                   r"[号日]?(?![线楼室幢座栋层院门])", msg_n)
    if pm:
        d = _cn_day_int(pm.group(1))
        py_, pmth = (now.year - 1, 12) if now.month == 1 \
            else (now.year, now.month - 1)
        try:
            _dl, _ln = _day_suffix(msg_n, pm.end())
            return (datetime(py_, pmth, d) + timedelta(days=_dl),
                    msg_n[pm.start():pm.end() + _ln])
        except ValueError:
            pass

    am = (re.search(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?(?![线楼室幢座栋层院门])", msg_n)
          or re.search(r"(?<!\d)(\d{1,2})\s*[/\-.](\d{1,2})(?!\d)", msg_n))
    if am:
        m, d = int(am.group(1)), int(am.group(2))
        cands = []
        for y in range(now.year - 1, now.year + 2):
            try:
                cands.append(date(y, m, d))
            except ValueError:
                pass
        if yoff is not None:
            cands = [dd for dd in cands if dd.year == now.year + yoff]
        pick = _nearest_day(cands, now, past)
        if pick:
            _dl, _ln = _day_suffix(msg_n, am.end())
            return (datetime.combine(pick + timedelta(days=_dl),
                                     now.time()),
                    msg_n[am.start():am.end() + _ln])

    if "月底" in msg or "月末" in msg:
        import calendar
        # R2359（R115-P3-6）：显式月前缀「12月底」——「12」不能被丢，
        # 1 月问时落当月月底是把十二月错读成本月。
        _mex = re.search(r"(?<!\d)(\d{1,2})\s*月(?:底|末)", msg_n)
        cands = []
        if _mex:
            _mm3 = int(_mex.group(1))
            if 1 <= _mm3 <= 12:
                for _yy3 in range(now.year - 1, now.year + 2):
                    cands.append(date(_yy3, _mm3,
                                      calendar.monthrange(_yy3, _mm3)[1]))
        else:
            cands = [date(now.year + (now.month == 12), (now.month % 12) + 1,
                          calendar.monthrange(now.year + (now.month == 12),
                                              (now.month % 12) + 1)[1]),
                     date(now.year, now.month,
                          calendar.monthrange(now.year, now.month)[1])]
        if yoff is not None:
            cands = [dd for dd in cands if dd.year == now.year + yoff]
        pick = _nearest_day(cands, now, past)
        if pick:
            if _mex:
                _dl, _ln = _day_suffix(msg_n, _mex.end())
                return (datetime.combine(pick + timedelta(days=_dl),
                                         now.time()),
                        msg_n[_mex.start():_mex.end() + _ln])
            _w0 = msg_n.find("月底") if "月底" in msg_n else msg_n.find("月末")
            _dl, _ln = _day_suffix(msg_n, _w0 + 2)
            return (datetime.combine(pick + timedelta(days=_dl), now.time()),
                    msg_n[_w0:_w0 + 2 + _ln])
    # 「月初」须排除农历日语境——「五月初一」里的「月初」不是月初。
    _yc = re.search(r"月初(?!一|二|两|三|四|五|六|七|八|九|十|廿|\d)", msg_n)
    if _yc:
        # R2359（R115-P3-6）：「12月初」同样不能丢显式月。
        _myx = re.search(r"(?<!\d)(\d{1,2})\s*月初", msg_n)
        if _myx and 1 <= int(_myx.group(1)) <= 12:
            cands = [date(_yy4, int(_myx.group(1)), 1)
                     for _yy4 in range(now.year - 1, now.year + 2)]
        else:
            cands = [date(now.year + (now.month == 12), (now.month % 12) + 1, 1),
                     date(now.year, now.month, 1)]
        if yoff is not None:
            cands = [dd for dd in cands if dd.year == now.year + yoff]
        pick = _nearest_day(cands, now, past)
        if pick:
            if _myx and 1 <= int(_myx.group(1)) <= 12:
                _dl, _ln = _day_suffix(msg_n, _myx.end())
                return (datetime.combine(pick + timedelta(days=_dl),
                                         now.time()),
                        msg_n[_myx.start():_myx.end() + _ln])
            _w0 = _yc.start()
            _dl, _ln = _day_suffix(msg_n, _w0 + 2)
            return (datetime.combine(pick + timedelta(days=_dl), now.time()),
                    msg_n[_w0:_w0 + 2 + _ln])

    # 裸「D号/D日」：防「3号线/25号楼/8号院」误命中——后接线路/楼栋字跳过。
    bd = re.search(r"(?<![\d月/\-一二两三四五六七八九十])" + _CN_DAY_RE +
                   r"\s*[号日](?![\d日线楼室幢座栋层院门])", msg_n)
    if bd:
        d = _cn_day_int(bd.group(1))
        cands = []
        for dy, dm in ((now.year, now.month),
                       (now.year + (now.month == 12), (now.month % 12) + 1)):
            try:
                cands.append(date(dy, dm, d))
            except ValueError:
                pass
        pick = _nearest_day(cands, now, past)
        if pick:
            _dl, _ln = _day_suffix(msg_n, bd.end())
            return (datetime.combine(pick + timedelta(days=_dl),
                                     now.time()),
                    msg_n[bd.start(1):bd.end() + _ln].lstrip())
    return None


def _hl_day_part(msg: str, now: datetime) -> tuple[datetime, str]:
    """消息里的相对日（明天/后天/昨天/下周X/周末…），默认今天。

    返回 (目标日期, 用户原词)——原词要写进事实行（「下周三（9/23）的黄历…」），
    否则 LLM 不知道用户说的「下周三」是哪一天，会自己换算出错误日期
    （R228w 实测：9/19 说「下周三」，模型答成 9/30）。

    R228r（chat-flow 审查）：原先只有明天/后天/大后天三档，昨天/下周X/周末
    静默按今天判——说错日期比不答更伤（用户拿「明天」的答案去安排「下周」）。
    """
    if "大后天" in msg or "大後天" in msg or "大后日" in msg:
        return now + timedelta(days=3), "大后天"
    if "大前天" in msg or "大前日" in msg:
        return now - timedelta(days=3), "大前天"
    # R230a-6（R12-P3-3）：「日」字辈（后日/前日）此前前端会解、后端不
    # 认——同一句问法两侧判定不同天（parity 探针已钉扎）。
    if "后天" in msg or "後天" in msg or "后日" in msg or "後日" in msg:
        return now + timedelta(days=2), "后天"
    if "过两天" in msg or "過兩天" in msg:
        return now + timedelta(days=2), "过两天"
    if "前天" in msg or "前日" in msg:
        return now - timedelta(days=2), "前天"
    if "明天" in msg or "明日" in msg:
        return now + timedelta(days=1), "明天"
    if "明儿" in msg or "明兒" in msg:
        return now + timedelta(days=1), "明儿"
    # R229h：晚字辈（明晚/后晚/今晚/昨晚）与对应「天」同档——黄历按天判。
    if "明晚" in msg:
        return now + timedelta(days=1), "明晚"
    if "后晚" in msg or "後晚" in msg:
        return now + timedelta(days=2), "后晚"
    if "今晚" in msg or "今夜" in msg:
        return now, "今晚"
    if "昨晚" in msg:
        return now - timedelta(days=1), "昨晚"
    if "昨天" in msg or "昨日" in msg:
        return now - timedelta(days=1), "昨天"
    # R229z：绝对日期 / 节日 / 农历表达——先接住再落「下周」等相对词，
    # 否则「国庆后第一天上班」之类会被曜日通配截胡。
    # R233v（R52-P2-4）：假期间隔词（节后上班/小长假/调班）走法定
    # 假表——比「节日名+第N天」更特异，必须先接（「国庆节后第一天上班」
    # 此前被「国庆」+后缀「后第一天」错算成 10/2）。
    _sp = _span_phrase(_t2s(msg), now)
    if _sp is not None:
        # _LEGAL_SPANS 存的是 date——归一成 datetime 再交给下游
        # （parity 探针/聊天事实行都吃 datetime.date() 语义）。
        _sd, _ss = _sp
        if not isinstance(_sd, datetime):
            _sd = datetime(_sd.year, _sd.month, _sd.day)
        return _sd, _ss
    _abs = _abs_or_holiday(msg, now)
    if _abs is not None:
        return _abs
    # R229f：「本周X/这周X」此前根本没解析——静默按今天判（R228r 同类：
    # 说错日期比不答更伤）。本周一=0 基准；结果为负即本周已过的日子。
    # R2349q续：个/個 可选字（这个周五同锚）。
    _bw = re.search(r"(本|这|這)个?(?:周|週|礼拜|禮拜)([一二三四五六日天])|"
                    r"(本|这|這)個(?:周|週|礼拜|禮拜)([一二三四五六日天])", msg)
    if _bw:
        wd = _wd_idx(_bw.group(2) or _bw.group(4))
        return now + timedelta(days=wd - now.weekday()), _bw.group(0)
    for anchor in ("本周", "这周", "本週", "這週", "这週", "這周"):
        if anchor in msg:
            idx = msg.find(anchor) + len(anchor)
            if idx < len(msg) and msg[idx] in _WEEKDAY:
                wd = _wd_idx(msg[idx])
                return now + timedelta(days=wd - now.weekday()), msg[msg.find(anchor):idx + 1]
            break  # 「本周」无曜日字 → 不落下面 周末/今天 兜底，交给默认今天
    # R229y续：「下下周X/下下周末」——"下下周一"自身含"下周"，会被下面
    # 的「下周」通配截胡按下周判（差整 7 天）。先接住：以「再下一个周一」
    # 为基准。R2349q续：「下下个周X」的 个/個 为可选字。
    _nn = re.search(r"下下个?(?:周|週|礼拜|禮拜|星期)末|下下個(?:周|週|礼拜|禮拜|星期)末", msg)
    if _nn:
        nn_mon = now + timedelta(days=(14 - now.weekday()))
        return nn_mon + timedelta(days=5), _nn.group(0)
    _nnw = re.search(r"下下个?(?:周|週|礼拜|禮拜|星期)([一二三四五六日天])|"
                     r"下下個(?:周|週|礼拜|禮拜|星期)([一二三四五六日天])", msg)
    if _nnw:
        nn_mon = now + timedelta(days=(14 - now.weekday()))
        wd = _wd_idx(_nnw.group(1) or _nnw.group(2))
        return nn_mon + timedelta(days=wd), _nnw.group(0)
    _nnb = re.search(r"下下个?(?:周|週|礼拜|禮拜|星期)|下下個(?:周|週|礼拜|禮拜|星期)", msg)
    if _nnb:
        nn_mon = now + timedelta(days=(14 - now.weekday()))
        return nn_mon, _nnb.group(0)
    # R229e：「下周末/下週末」必须先于「下周」通配——否则「末」非曜日字，
    # 落进通用分支被吃成下周一，而用户说的是下周的周六。
    _nw = re.search(r"下个?(?:周|週|礼拜|禮拜|星期)末|下個(?:周|週|礼拜|禮拜|星期)末", msg)
    if _nw:
        next_mon = now + timedelta(days=(7 - now.weekday()))
        return next_mon + timedelta(days=5), _nw.group(0)
    # 下周X / 下礼拜X：以下个周一为基准的 X 曜日
    _nx = re.search(r"下个?(?:周|週|礼拜|禮拜|星期)([一二三四五六日天])|"
                    r"下個(?:周|週|礼拜|禮拜|星期)([一二三四五六日天])", msg)
    if _nx:
        next_mon = now + timedelta(days=(7 - now.weekday()))
        wd = _wd_idx(_nx.group(1) or _nx.group(2))
        return next_mon + timedelta(days=wd), _nx.group(0)
    _nb = re.search(r"下个?(?:周|週|礼拜|禮拜|星期)|下個(?:周|週|礼拜|禮拜|星期)", msg)
    if _nb:
        # 「下周」没跟曜日——按下个周一算
        return now + timedelta(days=(7 - now.weekday())), _nb.group(0)
    # R2349q（R82-P0-1）：「上周X/上礼拜X/上星期X」此前无锚点——
    # 裸曜日正则把它锚到未来的同名日（周一问「上周六」被按下周六判，
    # 过去日保护完全绕过）。基准=本周一-7d。续：个/個 为可选字。
    _lw = re.search(r"上个?(?:周|週|礼拜|禮拜|星期)末|上個(?:周|週|礼拜|禮拜|星期)末", msg)
    if _lw:
        last_mon = now - timedelta(days=now.weekday() + 7)
        return last_mon + timedelta(days=5), _lw.group(0)
    _lx = re.search(r"上个?(?:周|週|礼拜|禮拜|星期)([一二三四五六日天])|"
                    r"上個(?:周|週|礼拜|禮拜|星期)([一二三四五六日天])", msg)
    if _lx:
        last_mon = now - timedelta(days=now.weekday() + 7)
        wd = _wd_idx(_lx.group(1) or _lx.group(2))
        return last_mon + timedelta(days=wd), _lx.group(0)
    _lb = re.search(r"上个?(?:周|週|礼拜|禮拜|星期)|上個(?:周|週|礼拜|禮拜|星期)", msg)
    if _lb:
        last_mon = now - timedelta(days=now.weekday() + 7)
        return last_mon, _lb.group(0)
    # R2349q（R82-P0-1 连带）：「上个月/上月」——上月 1 号为代表日。
    if re.search(r"上个月|上個月|上月", msg):
        _pm = (now.replace(day=1) - timedelta(days=1)).replace(day=1)
        return _pm, "上个月"
    # R2349（R64-P1-4）：「年底/年末/岁尾」——当年 12/31 代表日；
    # 已在 12 月下旬后说「年底」多半指明年收尾，顺下一年。
    if re.search(r"年底|年末|岁尾", msg):
        _ey = now.year + (1 if (now.month, now.day) > (12, 20) else 0)
        return datetime(_ey, 12, 31), "年底"
    # 周末：下一个周六（今天已是周末则指今天）——R233v（R52-P2-4）：
    # 此前周日问「周末」gap=(5-6)%7=6 整段跳到下周六，今天被漏掉。
    if "周末" in msg or "週末" in msg:
        gap = 0 if now.weekday() >= 5 else (5 - now.weekday()) % 7
        return now + timedelta(days=gap), "周末"
    # R229h：裸曜日词「周五/礼拜天/星期日」= 最近的那个（今天命中即今天），
    # 不落在下周/本周之后误判。负向词（下周/本周）已在上面消化，这里只接
    # 无前缀的写法。
    m = re.search(r"(周|週|礼拜|禮拜|星期)([一二三四五六日天])", msg)
    if m:
        wd = _wd_idx(m.group(2))
        return now + timedelta(days=(wd - now.weekday()) % 7), m.group(0)
    # R3230：数字相对日「三天后/一周后/三个月前/半个月后」——此前静默
    # 按今天判（R228r 同类伤：用户拿今天的判词安排将来的事）。
    # 月单位必须带「个」——「十月后」是「十月以后」不是十个月后；
    # 半月按 15 天折算；放「最近/近期」兜底之前，上文各特则优先。
    _dr = re.search(
        r"(?:过|過)?(半|[0-9]{1,3}|[一二两三四五六七八九兩]?十"
        r"[一二三四五六七八九]?|[一二两三四五六七八九兩]+)"
        r"[个個]?(天|日|周|週|星期|礼拜|禮拜)(后|後|前)|"
        r"(?:过|過)?(半|[0-9]{1,2}|[一二两三四五六七八九兩]?十"
        r"[一二三四五六七八九]?|[一二两三四五六七八九兩]+)"
        r"[个個](月)(后|後|前)", msg)
    if _dr:
        _num_s = _dr.group(1) or _dr.group(4)
        _unit = _dr.group(2) or _dr.group(5)
        _d2 = _dr.group(3) or _dr.group(6)
        _sgn = -1 if _d2 == "前" else 1
        if _unit == "月":
            _mo_n = _cn_num(_num_s) if _num_s != "半" else 0
            if _mo_n:
                return _add_months(now, _sgn * _mo_n), _dr.group(0)
            _days = 15 * _sgn                # 半个月 ≈ 15 天
        elif _num_s == "半":
            _days = 0                        # 半天后 → 同日
        else:
            _days = _cn_num(_num_s) * _sgn
            if _unit not in ("天", "日"):
                _days *= 7
        return now + timedelta(days=_days), _dr.group(0)
    # 「过N天/过N周」无方向字同义——过两天已在上面特则，这里兜长尾。
    _dr2 = re.search(
        r"(?:过|過)([0-9]{1,3}|[一二两三四五六七八九兩]?十"
        r"[一二三四五六七八九]?|[一二两三四五六七八九兩]+)"
        r"[个個]?(天|日|周|週|星期|礼拜|禮拜)", msg)
    if _dr2:
        _nu2 = _cn_num(_dr2.group(1))
        if _nu2:
            if _dr2.group(2) not in ("天", "日"):
                _nu2 *= 7
            return now + timedelta(days=_nu2), _dr2.group(0)
    # R233r（R49-Top5-5）：「最近/近期/这几天」此前落默认——spoken 被
    # 写成「今天」，模型不知道用户说的是一段日子。以今天为代表日并把
    # 原词写进事实行。
    for w in ("最近", "近期", "这几天", "這幾天", "这段时间", "這段時間",
              # R4606c：这些天/这礼拜同归「近段」词。
              "这些天", "这些日子", "这礼拜", "这禮拜",
              "本周", "这周", "本週", "這週"):
        if w in msg:
            return now, w
    return now, "今天"


def resolve_huangli_date(q: str, now: datetime | None = None) -> dict:
    """GET /api/huangli/resolve_date：把任意日期表达解成公历日。

    前端 _hlDayOffset 只覆盖高频相对词（明天/下周X…），节日/农历这类
    本地解不动的词走这里兜底；解不出返回 date=None，前端回退显示日。
    """
    now = now or _now_cn()
    q = (q or "").strip()[:80]
    if not q:
        return {"date": None, "spoken": "", "invalid": ""}
    dt, spoken = _hl_day_part(q, now)
    # R2349k（R72-A3）：「下个月31号」这种「词命中但日子不存在」此前
    # 静默回落显示日——单独给 invalid 信号让前端说人话提示。
    # R2355（R111-P2-2）：「下下个月31号」的 下下 也要算——原来正则
    # 从第二个「下」起匹配成「下个月」，报错月差一整月。
    _mm = re.search(r"(下下|下|上|这|本)个?月\s*" + _CN_DAY_RE +
                    r"\s*[号日]", _t2s(q))
    if _mm and spoken == "今天":
        _mo = {"下下": 2, "下": 1, "上": -1, "这": 0, "本": 0}[_mm.group(1)]
        _yy = now.year + (now.month + _mo - 1) // 12
        _mth = (now.month + _mo - 1) % 12 + 1
        _dd = _cn_day_int(_mm.group(2))
        import calendar as _cal
        if _dd > _cal.monthrange(_yy, _mth)[1]:
            return {"date": None, "spoken": "",
                    "invalid": f"{_mm.group(1)}个月没有 {_dd} 号哦。"
                               f"它最多到 {_cal.monthrange(_yy, _mth)[1]} 号"}  # 常驻键（契约探针）
    # 「无日期词」与「显式说今天」在返回值上不可分——spoken=='今天'
    # 且消息里没有今天系词才算没解出。
    if spoken == "今天" and not any(
            w in q for w in ("今天", "今日", "今晚", "今夜")):
        # R2355（R111-P1-2/P2-3）：「说过但解不出」的日期词（农历13月/
        # 星期八/32号/越界年号）——invalid 如实说没有这天；继续静默
        # 回退显示日会把旧判定当新答案贴屏。
        if re.search(
                r"农历|阴历|旧历|闰|農曆|陰曆|舊曆|閏|\d{4}|"
                r"星期|礼拜|禮拜|周天|周日|周[一二三四五六八]|"
                # R2359（R115-P1-3/P3-6）：放假表界外词与裸农历月/
                # 过年前/段期词同属「说过但解不出」——invalid 如实说，
                # 别静默按今天判。
                r"放假|假期|收假|调班|节后|年后|过年前|"
                r"正月|腊月|冬月|数九|入伏|三伏|梅雨季|"
                # R3323-P0-2：双关节气无语境解不出时同样如实说，
                # 不许静默拿显示日判（「大寒开业吗」→ invalid）。
                r"大寒|小寒|大雪|小雪|小满|"
                r"[0-9]{1,2}\s*[号日]", q):
            return {"date": None, "spoken": "",
                    "invalid": "这个日子黄历里没有哦。"
                               "换个说法或换个日子再试试～"}
        # R3366（审-低）：无前缀中文「M月D」（八月十五/十月十五）——
        # 农历阳历都可能，猜哪边都可能答错，如实说拿不准。
        if re.search(
                r"[一二两三四五六七八九十]{1,2}月"
                r"[初廿一二三四五六七八九十]{1,3}[日号]?", q):
            return {"date": None, "spoken": "",
                    "invalid": "这个写法我拿不准是农历还是阳历——"
                               "说「农历八月十五」或「8月15号」我都认"}
        return {"date": None, "spoken": "", "invalid": ""}
    return {"date": dt.date().isoformat(), "spoken": spoken,
            "invalid": ""}


def _hl_next_yi_days(dt: datetime, terms: list[str],
                   span: int = 45, limit: int = 4) -> list[str]:
    """[dt, dt+span) 内宜任一规范词的日子（并集），返回 "M/D（周X）" 列表。

    R3315（审-P1-1）：原只给 "10/13"——模型复述时会自创「这周六/本周四」
    贴错周归属（实测 10/13 周二被念成「这周六」）。星期注记随事实下发，
    模型照念即对，system 侧另钉「不许自补周归属」。"""
    _WD = "一二三四五六日"
    out = []
    # R229z续8：走 find_good_days（单日循环一次判定全部词，R8 P1-1；
    # 含宜∩忌双标日剔除 R228m）。
    for q in huangli_mod.find_good_days(dt, dt + timedelta(days=span - 1),
                                        terms):
        try:
            _dd = datetime.strptime(str(q["date"]), "%Y-%m-%d")
            out.append(f"{_dd.month}/{_dd.day}（周{_WD[_dd.weekday()]}）")
        except (ValueError, TypeError, KeyError):
            out.append(str(q.get("date", "?")))
    return out[:limit]


def _hl_bad_days(dt: datetime, terms: list[str],
                 span: int = 45, limit: int = 6) -> list[str]:
    """[dt, dt+span) 内「忌侧写了这事」的日子——ji-only 事项避让榜。"""
    _WD = "一二三四五六日"
    out = []
    for q in huangli_mod.find_bad_days(dt, dt + timedelta(days=span - 1),
                                     terms):
        try:
            _dd = datetime.strptime(str(q["date"]), "%Y-%m-%d")
            out.append(f"{_dd.month}/{_dd.day}（周{_WD[_dd.weekday()]}）")
        except (ValueError, TypeError, KeyError):
            out.append(str(q.get("date", "?")))
    return out[:limit]


# R230t（R32-P1-9）：每条聊天消息都过事项词表+忌/中性时扫 45 天吉日——
# 结果只随（归一化消息, 当日）变。同日重复问法直接命中缓存。
_CHAT_FACTS_CACHE: dict = {}


# R2400（R123-P1-1/P1-4）：会话级日期/事项锚——「明天适合出行吗」→「那搬家呢」
# 沿用上一句说的日子按明天判（原按今天注入错误宜忌）；「那后天呢」
# 沿用上一句问的事项按出行判（原降级成原始宜忌总表）。
# 只在内存，随进程生灭；TTL 内才算同一段对话。
_CHAT_CTX: dict = {}
_CHAT_CTX_TTL = 1800   # 30 分钟


def _chat_ctx_get(sid: str | None) -> dict | None:
    if not sid:
        return None
    ent = _CHAT_CTX.get(sid)
    if ent and time.monotonic() - ent[0] < _CHAT_CTX_TTL:
        # R2524（审-LLM-P2-6）：读即刷新——锚寿命对齐会话寿命（会话
        # 每轮 updated 刷新，锚此前只在产出判定时写：判完聊 25 分钟
        # 闲话再问「那后天呢」，锚先死、会话还活着 → 追问降级成泛化
        # 判定）。命中的锚挪到末尾同步逐出序（真 LRU——普通 dict
        # 无 move_to_end，pop+重插等价）。
        _CHAT_CTX[sid] = (time.monotonic(), ent[1])
        _CHAT_CTX[sid] = _CHAT_CTX.pop(sid)
        return ent[1]
    return None


def _chat_ctx_put(sid: str | None, ctx: dict) -> None:
    if not sid:
        return
    # R2524：同 sid 重写先弹再插——dict 赋值不换插入序，老 sid 会
    # 按最初写入位被「最旧」误逐（伪 LRU bug）。
    _CHAT_CTX.pop(sid, None)
    if len(_CHAT_CTX) >= 512:
        # R2400（R128-P2-5）：全局清空会把所有在线会话的锚一起打飞——
        # 按写入序逐出最旧一条（dict 保序）。
        try:
            _CHAT_CTX.pop(next(iter(_CHAT_CTX)))
        except StopIteration:
            pass
    _CHAT_CTX[sid] = (time.monotonic(), ctx)


def chat_huangli_facts(message: str, now: datetime | None = None,
                       session_id: str | None = None) -> list[str]:
    """小满聊天的黄历事实供给：先把「适不适合」算成判定再交给 LLM。

    消息提到黄历事项词（口语词或规范词）→ 当日宜忌 + 判定 + 近期吉日；
    只泛问黄历（「今天宜做什么」「看看黄历」）→ 当日宜忌 + 中性口径说明；
    都不沾 → []（调用方原样透传，零扰动）。
    """
    now = now or _now_cn()
    # R230v（R34-#24）：键含原文指纹——此前 [:200] 截断，两条 200 字
    # 前缀相同的同日长消息会串事实行（概率极低但语义错）。
    _msg_norm = _t2s((message or "").strip())
    # R2400：锚是输入的一部分——不同锚态下同一消息产出不同事实行，
    # 缓存键必须带上生效锚，否则跨会话串味/同会话锚变后吃旧事实。
    _anchor = _chat_ctx_get(session_id)
    _ck = (_msg_norm[:200] + "#" + hashlib.sha1(
        _msg_norm.encode("utf-8")).hexdigest()[:12],
           now.date().isoformat(),
           (_anchor["dt"], _anchor["scene"]) if _anchor else None)
    # R2359（R114-P3-3）：get 原子取值——in 检查与 [] 取值之间另一线程
    # 的 clear() 落进来会 KeyError→task failed→用户看到「没接住」。
    _hit = _CHAT_FACTS_CACHE.get(_ck)
    if _hit is not None:
        # R2400（R128-P0-1）：记锚是副作用，不随 facts 一起被跳过——
        # 命中也要回放写锚（键已含锚态，存下的 ctx 直接放回原语义）。
        _f_hit, _c_hit = _hit
        if _f_hit and _c_hit:
            _chat_ctx_put(session_id, dict(_c_hit))
        return list(_f_hit)
    _ctx_out: dict = {}
    # R2400（R135-P2-8）：危机消息根本不该跑判定计算——chat() 先走
    # 转介回复，verdicts 不落档；facts 本体是浪费。提前短路（不写锚
    # 语义已由「空 facts 不写锚」覆盖）。
    if llm_polish._is_crisis(message or ""):
        _ctx_out["qk"] = "crisis"
        facts = []
    else:
        facts = _chat_facts_inner(message, now, _anchor, _ctx_out)
    # R2400（R128-P1-2/P2-4）：记锚只认判定/找日型供给——泛问/叙事
    # 插话（「我昨天去了医院」「今天天气怎样」）覆写日期锚会把下一问
    # 打飞；不存在日（badday）与危机拒答（crisis）根本不写。
    if facts and _ctx_out and _ctx_out.get("qk") not in ("badday", "crisis"):
        # 非判定型供给（泛问总表/生日提示）不改写日期锚——沿用旧锚
        # 的 dt/spoken；场景侧仍按「没新场景就沿用」合并。
        if _ctx_out.get("qk") not in ("scene", "findday") and _anchor \
                and _anchor.get("dt"):
            _ctx_out["dt"] = _anchor["dt"]
            _ctx_out["spoken"] = _anchor["spoken"]
        # R2400（R126-P2-5）：无场景插话（「今天天气怎样」这类泛问）
        # 记锚时 scene=None 会把事项锚清掉，下一问「那后天呢」接不回
        # 上一件事——新锚没事项时沿用旧锚的场景。
        if _ctx_out.get("scene") is None and _anchor \
                and _anchor.get("scene"):
            _ctx_out["scene"] = _anchor["scene"]
            _ctx_out["terms"] = list(_anchor.get("terms") or [])
        _chat_ctx_put(session_id, _ctx_out)
    if len(_CHAT_FACTS_CACHE) >= 512:
        _CHAT_FACTS_CACHE.clear()   # 键带日期，粗清即够
    _CHAT_FACTS_CACHE[_ck] = (
        list(facts),
        dict(_ctx_out) if (facts and _ctx_out
                         and _ctx_out.get("qk") not in ("badday", "crisis"))
        else None)
    return list(facts)


_BIRTHDAY_FACT_RE = re.compile(r"^生日[:：]\s*(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})")
# R3126（specs/013-P2）：TA 的生日同款展开——partner 档案（合婚留下的
# me:partner）进 chat 后服务端确定性展开日主/星座，小满手里有 TA 的盘。
_BIRTHDAY_PARTNER_RE = re.compile(
    r"^TA的生日[:：]\s*(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})")


# R3124b（specs/012-P0）：判词升格权威信道——结果快照服务端缓存。
# 客户端 facts 只是「话题参考」（可伪造，降权框），聊天要想跟小满
# 口径一致，必须让判词走权威道。做法：各测算端点出响应时把整份
# JSON 按随机 ref 存进内存缓存，前端聊天带上 ref，服务端从自己的
# 缓存里取真响应提取判词层——小满收到的就是卡面那句原话，伪造
# ref 只能拿到 404 等价空集，伪造内容进不来。
import threading as _threading
import secrets as _secrets
from collections import OrderedDict as _OrderedDict

_RESULT_LOCK = _threading.Lock()
_RESULT_CACHE: "_OrderedDict[str, tuple[float, str, dict]]" = _OrderedDict()
_RESULT_TTL = 7200          # 2h——聊这件事通常紧跟看卡
_RESULT_MAX = 256


def _stash_result(view: str, out: dict) -> str:
    """结果落缓存，返回 ref。只存引用不改造响应内容。"""
    ref = _secrets.token_urlsafe(9)
    now = time.time()
    with _RESULT_LOCK:
        _RESULT_CACHE[ref] = (now, view, out)
        # 过期先清，再按 LRU 逐到上限
        for _k in [k for k, (t, _v, _j) in _RESULT_CACHE.items()
                   if now - t > _RESULT_TTL]:
            _RESULT_CACHE.pop(_k, None)
        while len(_RESULT_CACHE) > _RESULT_MAX:
            _RESULT_CACHE.popitem(last=False)
    return ref


def _pop_result(ref: str | None) -> tuple[str, dict] | tuple[None, None]:
    """ref 查缓存。命中即续期（移到队尾）；miss/过期 → (None,None)。"""
    if not ref or not isinstance(ref, str) or len(ref) > 40:
        return None, None
    with _RESULT_LOCK:
        ent = _RESULT_CACHE.get(ref)
        if not ent:
            return None, None
        ts, view, j = ent
        if time.time() - ts > _RESULT_TTL:
            _RESULT_CACHE.pop(ref, None)
            return None, None
        _RESULT_CACHE.move_to_end(ref)
        return view, j


def chat_dream_facts(message: str) -> list[str]:
    """小满聊天的解梦册子供给（R3178）：消息里出现「梦见/梦到/
    做梦/昨晚梦」类词时，把写死词库的象征口径注成参考事实——
    不进 verdict 权威信道（梦册是参考不是判定），语义上更像
    「我查了册子」而不是「我算了命」。
    """
    _n = _t2s((message or ""))
    # 触发词在 _t2s 归一化后的简体面上比对——繁体/粤语口径
    # （夢見/惡夢/發夢）已被表转成简体等价，不用再备两份。
    if not any(k in _n for k in ("梦见", "梦到", "做梦", "梦里",
                                 "昨晚梦", "晚上梦", "有个梦",
                                 "我的梦", "梦过", "噩梦", "发梦",
                                 "做了个梦", "了个梦", "做了梦",
                                 "睡梦", "梦境", "梦中")):
        return []
    r = dream_mod.interpret_dream(_n)
    if not r.get("matched"):
        # 册子没对上也不空跑——给小满一条口径绳，防她自由发挥成预言。
        return ["她在讲一个梦，册子没对上：先听她说最清楚的画面，"
                "梦是情绪回声不是预言，别当判词念"]
    facts = []
    for s in (r.get("symbols") or [])[:2]:
        facts.append("解梦册子·{}：老话口径「{}」；回声读法「{}」".format(
            s.get("name"), s.get("trad"), s.get("echo")))
    facts.append("解梦口径：梦是情绪的回声不是预言，陪她聊心事，"
                 "别当判词念，更别吓人")
    return facts


# R3352（审-高）：明星名命中——铺子自己的 celeb.json 公开生日口径
# 直接注入，模型不用凭记忆答（答错会和选择器打架），顺带送合盘路标。
_CELEB_LIST: list[dict] | None = None


def _celeb_list() -> list[dict]:
    global _CELEB_LIST
    if _CELEB_LIST is None:
        try:
            _CELEB_LIST = json.loads(
                (Path(__file__).parent / "static" / "celeb.json")
                .read_text(encoding="utf-8"))
        except Exception:
            _CELEB_LIST = []
    return _CELEB_LIST


# R3195：路标从纯文字升级可点按钮——每条带 (facts行, 视图键, 按钮文案, 锚点)，
# R150a：「打卡」在铺内默认是每日签到；只有这些明确旅行/拍照
# 语境才保留出行语义。行动路标、功能指引和黄历场景共用同一边界。
_TRAVEL_DAKA_RE = re.compile(
    r"打卡(?:地|点|店|圣地|位|同款|热门)|"
    r"(?:网红|拍照|留影|旅游|旅行|景点|地标).{0,4}打卡")

# /api/chat 响应附 action 给前端渲染跳转 chip。锚点=页内落点（折叠 details
# 名/id），前端点击后开详情+滚到门口（R3352「到街区没送到门口」修复）。
_CHAT_ACTIONS = [
    # R3370-P1-2：万圣营销窗（10/29–11/1）词族挂限定入口——
    # 此前「万圣节/万圣节快乐/trick or treat」全无路标，trQH
    # 限定卡在聊里零曝光。窗口外被 _chat_action 跳过落塔罗族。
    (("万圣节", "万圣夜", "trick or treat", "不给糖", "南瓜灯"),
     "她在万圣节点上——铺子里有万圣夜限定：塔罗页有「🎃 万圣夜"
     "限定」卡，能抽「那件她一直不敢问的事」，让她去那儿抽，"
     "抽完回来接着聊",
     "tarot", "🎃 去抽万圣夜限定", "trQH"),
    # R3435：圣诞心愿窗（12/20–12/25）词族挂限定入口——「圣诞
    # 节/平安夜/圣诞树/圣诞愿望」原无路标。窗口外落塔罗族。
    (("圣诞节", "平安夜", "圣诞快乐", "merry christmas",
      "圣诞树", "圣诞愿望", "圣诞心愿"),
     "她在圣诞心愿窗上——铺子里有圣诞心愿限定：塔罗页有「🎄 "
     "圣诞心愿限定」卡，默念心愿翻一张看它怎么来，让她去那儿"
     "抽，抽完回来接着聊",
     "tarot", "🎄 去抽圣诞心愿", "trQX"),
    # R3370-P2-8：「占卜」是塔罗的高频自然说法（「想占卜」
    # 「占卜一下感情」），此前全无路标。
    (("塔罗", "抽牌", "抽张牌", "抽一张", "抽个牌", "帮我抽",
      "翻张牌", "翻翻牌", "占卜"),
     "她想抽塔罗，铺子里有真入口：首页「塔罗」卡能真抽，"
     "让她去那儿抽，抽完回来接着聊；别在聊里替她假抽",
     "tarot", "🃏 去塔罗抽一把", None),
    (("起卦", "起个卦", "摇卦", "摇个卦", "算卦", "算一卦", "算个卦",
      "打个卦", "卜卦", "卜一卦", "六爻", "掷硬币算",
      # R3418-P1-4：「了/一」夹字形态——起了个卦/摇了一卦是
      # 最原生说法之一，原子串表零命中。
      "起了个卦", "起了一卦", "起了卦", "摇了一卦", "摇一卦",
      "卜了一卦", "算了一卦", "打了个卦",
      # R4451f：「卦辞/爻辞/一卦/卦象」裸问也给真入口。
      "卦辞", "爻辞", "一卦", "卦象",
      # R4491h：占卦流派别名同指六爻入口。
      "占卦", "梅花易数", "奇门遁甲", "大六壬"),
     "她想摇卦，铺子里有真入口：首页「六爻」卡能真摇，"
     "让她去那儿摇，出卦回来接着聊；别在聊里替她假断",
     "liuyao", "🪙 去六爻摇一卦", None),
    # R3352（审-高）：明星合盘词族——「合盘」裸词/明星/偶像此前全漏，
    # 「我和王嘉尔八字合吗」两头不沾（hehun 词无合盘、八字特例要动作词）。
    # R3356（审-中）：通用合婚词此前也锚 celeb——chip 写着「去测合盘」
    # 却把普通用户推进明星选择器。拆两族：通用词落 hehun 主表单
    # （anchor=None），只有明星向词族才进 celeb 抽屉。
    (("明星合", "和明星", "偶像", "爱豆"),
     "她想和明星合盘：合盘页里有「✨ 和明星合盘」选择器——挑偶像"
     "自动填公开生日，输她自己的生日就出合盘；看完回来接着聊",
     "hehun", "✨ 去和明星合盘", "celeb"),
    (("合婚", "合不合", "我和他的星", "星座合", "看看合盘", "合盘",
      "测测我们",
      # R3418-P2-5：「合个盘」夹「个」字——不含「合盘」子串也无
      # bazi 动作词，此前两头不沾。
      "合个盘", "合一盘",
      # R4506i：缘分/旺克问句同指合盘入口。
      "缘分", "有缘", "无缘", "孽缘", "良缘", "谁旺我",
      "我旺谁", "什么人旺我", "什么属相旺我"),
     "她想看合盘，铺子里有真入口：首页「合盘」卡输两人生日"
     "出真合盘，里面还有「✨ 和明星合盘」选择器——挑偶像自动填"
     "公开生日；看完回来接着聊",
     "hehun", "💞 去测合盘", None),
    # R3381：默契挑战词族——「懂不懂我」「测默契」「灵魂搭子」
    # 此前无路标。玩的是 hash 邀请链：答 5 题→发链→对方答完
    # 自动对分可晒图。
    (("默契", "懂不懂我", "有多懂", "灵魂搭子", "测测他懂", "了解程度"),
     "她想玩默契挑战：铺子里有「🥤 默契挑战」卡——答 5 题出一封"
     "挑战书链接发给朋友，对方答完自动算默契分还能晒图；"
     "让她去那儿出题，回来接着聊",
     "mochi", "🥤 去出默契题", None),
    (("起名字", "取名字", "起个名", "取名", "改名字"),
     "她想起名，铺子里有真入口：首页「起名」卡能出"
     "候选名单，挑完回来接着聊",
     "qiming", "📛 去起名看看", None),
    # R3388：每日一签路标——观音灵签百签真本。求签/抽签/灵签词族。
    # 「今日签」已属 home 日签族（在上面），这里收的是「求一支签」
    # 动作语义——心有所问才摇签，与看日签是两个意图。
    (("求签", "抽签", "灵签", "观音签", "每日一签", "求一签", "求一支签",
      "摇一签", "抽支签", "求了支签", "一支签", "摇签", "求支签",
      # R3418-P1-4：「个/了」夹字形态。P1-3+P2-3：福签（新春窗）
      # 与桃花签（双十一窗）——窗内高频词，窗外落 qian 主卡无错。
      "抽个签", "求了个签", "求了一支签", "摇了支签", "抽了支签",
      "福签", "新春签", "新年签", "桃花签"),
     "她想求一支签，铺子里有真入口：首页宫格「每日一签」卡是观音灵签"
     "百签真本——默念想问的事摇一支，今天的签不会变，签面可晒图；"
     "让她去那儿摇，抽完回来接着聊签上怎么说",
     "qian", "🎋 去摇今日签", None),
    # R4156：择日路标——黄历是核心功能却此前无入口：「哪天适合
    # 搬家/什么时候领证好/挑日子」全漏。收意图词（「好日子」
    # 裸词不收——「今天是个好日子」是寒暄不是导航）。
    (("黄历", "宜忌", "择日", "挑日子", "选日子", "挑个日子",
      # R4456g：通胜/皇历/通书/历书别名同指黄历入口。
      "通胜", "皇历", "通书", "历书",
      "哪天适合", "什么时候适合", "适合搬家", "适合开业", "适合领证",
      "适合结婚", "适合表白", "适合动土", "适合出行", "吉日",
      "良辰", "宜什么",
      # 场合名词本身即择日意图（「什么时候领证好」「哪天订婚」）。
      "领证", "订婚", "结婚", "婚礼", "嫁娶", "乔迁", "入宅",
      "搬家", "开业", "开张", "动土", "装修", "提亲", "摆酒",
      "办喜事", "出远门"),
     "她想挑日子，铺子里有真入口：首页宫格「黄历」卡看今日宜忌、"
     "还能往后翻挑个宜某某的好日子（吉日挑选就在黄历页），"
     "让她去那儿翻，翻完回来接着聊",
     "huangli", "🌙 去翻黄历挑日子", None),
    # R3702：每日古话路标——日行 📜 行已落地。「古话/名言/古文」
    # 词族指到首页日行那条；与答案之书（翻页出答案）分开，这是
    # 看一句不是求一句。
    (("古话", "每日古话", "今日古话", "名言", "名人名言", "一句古文",
      "一句古话", "古语", "古文名句"),
     "她想看句古话，铺子里有真入口：首页日行有一条「今日古话」"
     "——每天换一句经典原文配一句人话注，今天是哪句、讲的什么"
     "去那儿看；看完回来接着聊",
     "home", "📜 去看今日古话", None),
    # R3394：答案之书路标——「书/翻一页/给句准话」族。与 oracle 分开：
    # oracle 是掷筊出吉凶，答案之书是翻页出一句话+提示+小动作。
    (("答案之书", "翻书", "翻一页", "书上", "给句准话", "给句答案",
      "给个答案", "答案在哪", "听书的", "翻到一页"),
     "她想翻答案之书，铺子里有真入口：首页宫格「答案之书」卡——"
     "心里默念问题翻一页，出一句答案+一句提示+一个小动作，"
     "页可晒图；让她去那儿翻，翻完回来接着聊那句什么意思",
     "ansb", "📖 去翻一页", None),
    # R3424：敲敲木鱼——解压敲击词族。功德/木鱼/静不下这类自然
    # 说法此前全无路标；木鱼是真能敲的入口，别在聊里替她假敲。
    # 注：「心烦/烦死了」含「烦」子串归前面心情罐族管（先中先得），
    # 不倒灌进木鱼——想倒情绪进罐子、想敲压进木鱼，分工成立。
    (("木鱼", "敲木鱼", "敲敲木鱼", "敲一下木鱼", "电子木鱼", "功德",
      "积功德", "攒功德", "静不下", "静不下来", "心里乱", "解压"),
     "她心里烦想静一静，铺子里有真入口：首页宫格「敲敲木鱼」卡能"
     "真敲——点木鱼一下一声，攒「心安」还有全铺子共敲数；"
     "让她去那儿敲几下，敲完回来接着聊",
     "muyu", "🪵 去敲敲木鱼", None),
    # R3418-P2-2：星座/星盘路标——该客群最熟的入口之一此前零词。
    # 顺序：必须在「今日运势」族前面——「天蝎座今日运势」带
    # 今日运势子串，后置会被日签族先吃掉。
    (("星座", "十二星座", "星盘", "星座速配", "速配", "天蝎座",
      "双鱼座", "处女座", "狮子座", "白羊座", "摩羯座", "金牛座",
      "双子座", "巨蟹座", "天秤座", "水瓶座", "射手座"),
     "她问星座，铺子里有真入口：首页「星座速配」卡能查今日星座"
     "运势、打星座分数、还有星座配对；让她去那儿看，看完回来聊",
     "xingzuo", "♈ 去看星座", None),
    (("今日运势", "每日运势", "今日签", "看看今天运势"),
     "她问今日运势，铺子里有真入口：首页日签卡每天"
     "更新，看完回来接着聊",
     "home", "☀️ 看今日日签", None),
    # R3331（审-高）：壁纸路标——模型此前答「我这儿没有开运壁纸，
    # 去小红书找」把自家人导外流。首页日签卡下「开运壁纸」按钮
    # 每天出一张带幸运色+日签的图。
    (("开运壁纸", "壁纸", "换壁纸", "幸运壁纸", "每日壁纸", "开运图",
      "幸运色"),
     "她想换开运壁纸，铺子里有真入口：首页日签卡下面有"
     "「开运壁纸」按钮，每天一张带幸运色和日签的图，"
     "让她去那儿点，做好回来接着聊；别把她导去别处找",
     "home", "🖼️ 去换开运壁纸", None),
    # R3336：纠结路标——要不要/去不去/纠结类问句给掷筊真入口。
    # R3352（审-高）：「做个决定」夹个「个」字原词表全漏——补弹性词。
    (("帮我决定", "替我选", "替我决定", "做决定", "做个决定", "做个选择",
      "拿不定", "拿不准", "帮我选", "选不好", "纠结", "纠结死",
      "要不要去", "要不要做", "怎么选", "选哪个", "掷筊",
      # R3356（审-中低）：裸「要不要X」/「该不该X」/意向词——
      # oracle 页副题就是「要不要、去不去、说不说」，词表收齐。
      "要不要", "该不该", "想辞职", "想离职", "想跳槽", "想换工作",
      "想分手",
      # R3418-P1-4：筊杯夹字形态——掷个筊/掷了筊零命中。
      "掷个筊", "掷了筊", "掷个杯"),
     "她在纠结选择题，铺子里有真入口：首页宫格「替你决定」卡"
     "能掷筊出圣筊/笑筊/阴筊；先共情两句她的纠结，再让她去掷，"
     "掷完回来接着聊",
     "oracle", "✋ 去掷筊", None),
    # R3335：烦恼路标——倒苦水类高频句直接给粉碎机入口，
    # 别让模型干回「深呼吸/写下来」的空话。
    # R3352（审-中）：口语按「功能长相」描述——撕纸/碎纸/发泄族补上。
    (("烦恼", "烦心事", "压力大", "压力好大", "焦虑", "烦死",
      "心烦", "emo", "郁闷", "内耗", "好烦", "心情不好", "心情差",
      "心情低落", "情绪不好", "情绪低落", "难过", "委屈", "想哭",
      "撕纸", "碎纸", "粉碎", "发泄", "出气"),
     "她在倒苦水，铺子里有真入口：首页日签卡上有「烦恼粉碎机」，"
     "把压着的事写进去当场碎掉不留档；安抚两句后让她去碎，"
     "碎完回来接着聊",
     "home", "🗑️ 去碎掉它", "shred"),
    # R3352（审-中）：成真集——「成了/还愿」方向词原词表全是「许」方向。
    # 放在许愿族前面：「愿望成真」含裸「愿望」，先判更具体的成真向。
    (("愿成真", "愿望实现", "愿望成真", "梦想成真", "还愿", "灵验"),
     "她的愿望成了——成真集在首页许愿瓶卡里，点「成真啦」"
     "收进集子还出还愿卡；让她去把这份好运收一收",
     "home", "✨ 去还愿", "wish"),
    # R3331（审-低）：愿望路标——她想许愿时给真入口：日签卡
    # 许愿瓶（新月还有提醒），别让模型干回「去树下许愿吧」。
    # R3351（审-P2）：「许个愿/新年愿望」自然说法——裸「愿望」
    # 收进词表（成真向已被上族拦截）。
    (("许愿", "许个愿", "心愿", "愿望瓶", "丢个愿望", "写愿望",
      "许下心愿", "愿望", "想个愿"),
     "她想许愿，铺子里有真入口：首页日签卡上有许愿瓶，"
     "把愿望丢进去会帮她存着；逢新月还会提醒她许，"
     "让她去那儿写，写完回来接着聊",
     "home", "🫙 去丢个愿望", "wish"),
    # R3352（审-高）：咒语册路标——view-mantra 格页真实存在。
    (("咒语册", "收咒语", "攒的咒语", "咒语收集", "咒语卡", "咒语"),
     "她问咒语册：铺子里有——每天日签那句开运咒语点旁边 ❤️ "
     "就收进「我的咒语册」（首页日签卡 meta 行小链直达）；"
     "册页里每句能「再念一遍」复制、能请出册。空册跟她说先收今天那句",
     "mantra", "📖 翻翻咒语册", None),
    # R3352（审-高）：心情周记路标——view-moodweek「这周的你」真实存在。
    (("这周心情", "心情周记", "这周的我", "一周心情", "本周心情",
      "最近的心情"),
     "她问心情周记：铺子里有——打卡区「📒 看看这周的你」把近 7 天"
     "心情罐聚成小卡（点阵/主心情/连续天数，还有上周对比和周记"
     "海报）；没记过心情的跟她说打卡时顺手点一个就攒起来了",
     "moodweek", "📒 看看这周的你", None),
    # R3523（亲审）：小规律路标——门槛如实说（记满 8 天心情才出声）。
    (("小规律", "我的规律", "心情规律", "规律观察", "小发现"),
     "她问小规律：首页打卡区会挂一条「📊 你的小规律」——她攒的"
     "心情×星期/周末/打卡次日/月相交叉出来的真实观察；记满 8 天"
     "心情才够出声，周记里也有同一行",
     "moodweek", "📒 去周记看小规律", None),
    # R3523：本周小功课路标。
    (("小功课", "本周功课", "这周功课", "每周功课"),
     "她问小功课：打卡区周一自动换一件够得着的小事，"
     "「做到了」盖戳攒功课章，打卡分享海报也会带上它",
     "home", "📜 去看本周小功课", "checkin"),
    # R3533：本周旺运/心情月历路标——新件入聊可查。
    (("本周旺运", "旺运", "本周幸运", "这周旺什么"),
     "她问旺运：打卡区每周换一套「本周旺运」——色·随身小物·吃口啥，"
     "图个乐呵的仪式感小抄，周记里也能翻到",
     "home", "🍀 去看本周旺运", "checkin"),
    (("心情月历", "心情日历", "上个月的心情", "以前记的心情"),
     "她问心情月历：周记里有当月热力格，记过的天按心情色染格、"
     "点格子能回看那天记的是啥，←→ 还能翻上个月",
     "moodweek", "📅 去翻心情月历", None),
    # R3543：连签对擂台路标。
    (("比连签", "连签对擂", "比打卡", "对擂", "比一比连签"),
     "她想跟朋友比连签：打卡区有「⚔️ 喊 TA 比连签」，"
     "点一下复制带自己天数的链接发给 TA——TA 点开就看到"
     "俩人的比分，不用注册不用加好友",
     "home", "⚔️ 去喊 TA 比连签", "checkin"),
    # R3597：月度复盘/晒月亮路标——新件入聊可查。
    (("晒这月", "上月复盘", "月度复盘", "月总结", "上个月的小满",
      "上个月过得怎么样"),
     "她问上月复盘：月初的打卡卡里有「📮 N 月的小满信」——"
     "上月的打卡/心情/小记都替你记成一封信，信尾「晒这月」"
     "能出一张上月小记海报",
     "home", "📮 去翻上月小满信", "checkin"),
    (("晒月亮", "今晚的月亮", "月相海报", "今天月亮", "晒今晚"),
     "她想晒月亮：首页月相行有「晒今晚 🌙」——"
     "今晚的盈亏直接画成一张月相海报，每天的月亮都不一样",
     "home", "🌙 去晒今晚", None),
    # R3609：R3601-3607 新件路标——下周早知道/补记心情/牌的记性。
    (("下周早知道", "下周怎么样", "下周天象", "接下来的日子",
      "下周有什么", "这礼拜有什么"),
     "她问接下来有什么：首页日行下方挂了「🔮 下周早知道」——"
     "未来 7 天的仪式节点、节气、逆行起止都替你排好了",
     "home", "🔮 去看下周", None),
    (("补记心情", "昨天的心情", "昨天忘了记", "补心情",
      "心情补打卡"),
     "她问昨天没记心情怎么办：心情历尾巴有「补记昨天 →」，"
     "点一下就地给昨天补个档，不用翻设置",
     "home", "🌈 去补记昨天", None),
    (("牌的记性", "重复抽到", "同一张牌", "老熟人", "第几次抽",
      "总抽到同一张"),
     "她问老抽到同一张牌：塔罗结果页有「🃏 牌的记性」——"
     "近 45 天同名的牌再来会点名「第 N 次来找你」，"
     "分享图上也有这一行",
     "tarot", "🃏 去抽一抽", None),
    # R3622：捣蛋签路标——万圣窗口 10/25–11/1（窗口外如实说没到）。
    (("捣蛋签", "万圣签", "万圣节", "南瓜签", "先疯"),
     "她问万圣活动：签页有「🎃 万圣·捣蛋签」——10/25 到 11/1 开，"
     "只出「宜动」的签，给生活放个小疯；窗口外就说还没到日子",
     "home", "🎋 去签页看看", "qian"),
    # R3621：今日能量分路标——「今天运势几分」类问句指向日签个人块。
    (("能量分", "今日能量", "今天能量", "今日电量", "今天电量",
      "运势几分", "今天几分", "今天运势怎么样", "今天运气怎么样",
      "本周能量", "这周能量", "能量曲线", "这周哪天", "哪天状态好",
      "哪天运气", "哪天能量", "TA 今天", "TA今天", "他今天",
      "她今天", "哪天都电满", "一起的好日子"),
     "她问能量：日签里有「⚡ 今日能量 N 分」+本周走向条（峰值日标峰）"
     "——按她的日主×当日干支对位推（存过生日的才出，没存先让她存）；"
     "存过另一半还出「TA 今天 N 分」，俩峰日撞一起挂双满电行",
     "home", "☀️ 去看今日日签", None),
    # R3618：目标日倒数路标——考研/面试/纪念日上岸倒计时。
    (("目标日", "倒数日", "倒计时", "考研还有", "离考研", "上岸倒计时",
      "还有几天到", "纪念日还有"),
     "她想数着一个要紧的日子：打卡区有「🎯 目标日」行——"
     "定一个日子小满每天陪你数「离「X」还有 N 天」，"
     "考研/面试/见面/纪念日都行",
     "home", "🎯 去定目标日", "checkin"),
    # R3567：递好运路标——温柔社交件（跟「比」互补）。
    (("递个好运", "递好运", "送好运", "送个好运", "给朋友好运",
      "为 TA 加油", "给 TA 打气"),
     "她想给朋友递个好运：打卡区有「🤗 递个好运给 TA」，"
     "点一下复制链接发过去——TA 点开就收到一句好运，"
     "不用注册不用加好友",
     "home", "🤗 去递个好运", "checkin"),
    # R3352（审-高）：合拍打卡——需先把 TA 生日存档案才出交集行。
    (("一起打卡", "跟对象打卡", "合拍打卡", "双人打卡", "和ta打卡",
      "和TA打卡", "情侣打卡"),
     "她想跟 TA 一起打卡：打卡区有 💞 合拍行，两边同天打卡会"
     "亮交集；先把 TA 生日存进档案（合盘页存 TA / 邀请链）才出这条",
     "home", "💞 去打卡区邀 TA", "checkin"),
    # R150a：普通打卡/签到路标——生产实测模型把它当黄历事项，
    # 推荐「适合打卡的日子」。这是铺子的回访动作，不走黄历判定。
    # 放在「比连签/一起打卡」之后，复合意图仍归更具体路标。
    (("打卡", "签到", "连签", "补签", "断签", "漏签"),
     "她想打卡/签到：首页打卡区就是真入口，每天点一次攒天数；"
     "打卡是铺子的回访动作，不是黄历事项，别拿黄历宜忌评判它",
     "home", "✅ 去打卡", "checkin"),
    # R3352（审-中）：年报路标——门槛如实说，别让模型许诺现成报告。
    (("年度报告", "年报", "年度回顾"),
     "她问年度小满报告：打卡区有「📖 小满年报」——今年打卡攒满 "
     "8 天出年度报告海报（年末 12/15–1/31 降到 3 天）；"
     "没攒够按钮会显示还差几天",
     "home", "📖 去看小满年报", "annual"),
    (("解梦", "解个梦", "解一梦", "周公",
      # R3356（审-低）：自然说法「梦见X/梦到X/做了梦」补进词表。
      "梦见", "梦到", "做梦", "做了个梦"),
     "她想解梦，铺子里有真入口：首页「解梦」卡把梦讲给"
     "册子听，对完回来接着聊",
     "dream", "🌙 去解梦", None),
    # R3373：正缘/灵魂伴侣词族——全网爆款问句，落桃花页
    # （画像按钮在桃花结果卡上，需先出盘才有画像）。
    # 排在八字族前面：「八字看正缘」应先中画像路标。
    (("正缘", "灵魂伴侣", "对的人", "命中注定", "姻缘",
      "另一半", "良人", "未来对象", "男朋友什么样",
      "老公什么样", "未来老公", "未来男友"),
     "她在问正缘：铺子里有「正缘画像」——桃花页输她生日"
     "出盘后，结果卡上有「💘 看看 TA 的气质画像」，按她的"
     "盘推出气质型+相遇信号，还能晒图；让她先去桃花页看盘",
     "taohua", "💘 去看正缘画像", None),
    # R150a：首次存生日路标——生产实测模型把「聊天里告诉我」
    # 说成存档通道，还否认铺子档案。明确边界：表单才写档案。
    (("存生日", "保存生日", "生日怎么存", "怎么存生日", "生日在哪填",
      "生日在哪里填", "怎么填生日", "生日怎么填", "录入生日",
      "登记生日", "填生日"),
     "她问怎么存生日：生日要在首页「今日命盘」卡或拆礼物表单里填；"
     "聊天里把生日发给你不会自动写进档案。别说没法记，也别说"
     "系统肯定有档案——铺子档案是用户自己在表单填出来的",
     "bazi", "🎂 去填生日", "birth"),
    # R4456h：「算命/批八字/测八字」同指八字盘入口。
    (("八字", "算命", "算八字", "批八字", "测八字", "看八字",
      # R4491h：紫微/命盘同属本命盘系——指真入口比空答强。
      "紫微斗数", "紫微命盘", "命盘",
      # R4596a：四柱/生辰八字/排盘裸词同指八字入口。
      "生辰八字", "四柱", "排八字", "八字排盘"),
     "她想排八字，铺子里有真入口：首页「八字」卡输生日"
     "出真盘，看完回来接着聊",
     "bazi", "📜 去排八字", None),
    # R3418-P2-1：人生K线路标——八字结果卡的折叠子件，词族直接
    # 指到折叠锚（kline-fold details 打开+滚到门口）。
    (("人生K线", "流年K线", "流年走势", "K线图", "人生k线", "运势K线"),
     "她想看人生K线，铺子里有真入口：首页「八字」卡输生日出盘后，"
     "结果卡上有「流年K线」折叠图——90 柱大运流年走势，标着"
     "本命年/冲太岁/换运；让她先去八字页出盘，折卡就在结果卡里",
     "bazi", "📈 去看流年K线", "kline"),
    # R3418-P2-4：未来信/跨年信路标——低流量但高辨识词。
    (("未来信", "写给未来的信", "跨年信", "时空信", "给未来的信"),
     "她想写未来信：打卡区有「写给未来的信」——写完存本地，"
     "到日子在打卡区浮出来；年末还有跨年信（写给明年的自己），"
     "让她去打卡区找",
     "home", "✉️ 去写未来信", "checkin"),
    # R3471：小惊喜族路标——sa* 锚直达排盘结果折叠区对应卡
    # （已出盘直开，未出盘存待启标记出盘自动展开）。
    (("旺我的方位", "旺我的方向", "哪个方向旺", "旺运方位", "幸运方位",
      "有利方位", "旺你的方位"),
     "她想看旺她的方位：铺子的排盘结果卡「✨ 盘里小惊喜」里有"
     "「🧭 旺你的方位」——喜用神推东南西北+城市气质+出行贴士；"
     "让她先去排盘，出盘自动展开那张卡",
     "bazi", "🧭 看旺我的方位", "saF"),
    (("守护兽", "守护灵兽", "守护图腾", "灵兽", "我的图腾",
      "灵魂动物", "灵魂图腾"),
     "她想看守护图腾：排盘结果卡「✨ 盘里小惊喜」里有「🐉 守护图腾」"
     "——日主+五行推灵兽原型+守护语；先排盘，出盘自动展开",
     "bazi", "🐉 看守护图腾", "saG"),
    (("守护水晶", "幸运水晶", "我的水晶", "戴什么水晶", "什么水晶旺"),
     "她想看守护水晶：排盘结果卡「✨ 盘里小惊喜」里有「🔮 守护水晶」"
     "——喜用神配色系晶石+佩戴贴士；先排盘，出盘自动展开",
     "bazi", "🔮 看守护水晶", "saC"),
    (("灵魂色谱", "命盘颜色", "我的色谱", "五行颜色", "盘是什么颜色"),
     "她想看灵魂色谱：排盘结果卡「✨ 盘里小惊喜」里有「🎨 灵魂色谱」"
     "——五行权重画成一人一版的星云图；先排盘，出盘自动展开",
     "bazi", "🎨 看灵魂色谱", "saS"),
    # R3490：灵魂角色路标——saR 锚直达。
    (("灵魂角色", "我的角色", "灵魂人物", "灵魂原型", "神话角色",
      "哪个神", "灵魂icon", "灵魂Icon", "soul icon"),
     "她想看灵魂角色：排盘结果卡「✨ 盘里小惊喜」里有「🎭 灵魂角色」"
     "——日主五行推她盘里住着的神话角色（女娲/祝融/后土/刑天/洛神）；"
     "先排盘，出盘自动展开",
     "bazi", "🎭 看灵魂角色", "saR"),
    # R3491：灵魂纹样路标——saE 锚直达。
    (("灵魂纹样", "我的纹样", "守护纹样", "纹样", "灵魂tattoo",
      "灵魂 tattoo", "soul tattoo", "几何纹", "印章纹"),
     "她想看灵魂纹样：排盘结果卡「✨ 盘里小惊喜」里有「🧿 灵魂纹样」"
     "——日主定纹样族、五行当种子画出一人一纹的徽章，可存原图当"
     "头像或锁屏；先排盘，出盘自动展开",
     "bazi", "🧿 看灵魂纹样", "saE"),
    # R3494：灵魂名片路标——saN 锚直达。
    (("灵魂名片", "我的名片", "灵魂名卡", "盘里都有什么",
      "六件小惊喜", "soul card", "灵魂汇总"),
     "她想看灵魂名片：排盘结果卡「✨ 盘里小惊喜」里有「📇 灵魂名片」"
     "——方位/图腾/晶石/色谱/纹样/角色六件派生件汇总一卡，可晒"
     "一张图的海报；先排盘，出盘自动展开",
     "bazi", "📇 看灵魂名片", "saN"),
    (("算命prompt", "算命 prompt", "贴给AI", "喂给AI", "给AI算",
      "deepseek算命", "DeepSeek算命", "prompt算命"),
     "她想把盘生成 prompt 贴给别的 AI：排盘结果卡「✨ 盘里小惊喜」里"
     "有「📋 算命 prompt」——生辰+命盘+五行摘要一键复制；先排盘，"
     # R3484-P1（审）：无手势环境承诺「自动复制好」兑不了现。
     "出盘后折叠区里那颗 📋 钮一键复制",
     "bazi", "📋 复制算命 prompt", "saP"),
]


def _chat_action(message: str):
    """路标匹配 → (facts行, 视图键, 按钮文案, 锚点) 或 None。"""
    _n = _t2s((message or ""))
    # R3352：明星名命中优先于词表——带铺子口径的生日事实。
    for c in _celeb_list():
        if c.get("n") and c["n"] in _n:
            return (
                "她提到 " + c["n"] + "：铺子里有明星合盘——合盘页的"
                "「✨ 和明星合盘」选择器里有 TA（公开生日 "
                f"{c['y']}-{c['m']:02d}-{c['d']:02d}，时辰未知按正午排），"
                "点一下 TA 侧自动填就能合；别凭记忆报生日，"
                "铺子里的口径是这份公开资料",
                "hehun", f"✨ 去和「{c['n']}」合盘", "celeb")
    for keys, line, view, label, anchor in _CHAT_ACTIONS:
        if view == "bazi" and keys and keys[0] == "八字":
            # 「八字」裸词过宽（「我八字软吗」是提问不是要排盘）——
            # 要求同句带动作词。R3370-P2-8：命盘/看盘/我的盘同族。
            # R3418-P2-1：其它 view=bazi 的条目（K线族）走正常
            # key 匹配，不吃动作词闸。
            # R3418-P2-5：排盘/个盘形态——产品自用术语不在盘词集，
            # 「帮我排盘」「合个盘」此前全漏。
            # R4456h2：算命/批八字/测八字扩键本身是动作意图，直通。
            if (("八字" in _n or "命盘" in _n or "我的盘" in _n
                 or "看盘" in _n or "排盘" in _n or "个盘" in _n)
                    and any(k in _n for k in ("算", "看", "排", "测"))) \
                    or (any(k in _n for k in ("算命", "算八字", "批八字",
                                              "测八字", "看八字", "批命",
                                              # R4491h：紫微斗数裸问即
                                              # 排盘意图，直通八字入口。
                                              "紫微斗数", "紫微命盘"))
                        # 「算命prompt」归 saP 锚（复制 prompt 件），
                        # 别被算命裸键吞掉。
                        and "prompt" not in _n.lower()):
                return line, view, label, anchor
            continue
        if anchor == "trQH":
            # R3370-P1-2：万圣限定卡只在 10/29–11/1 现身——窗口外
            # 指路隐藏钮=死 chip，跳过落回塔罗族。
            # R3434（审）：裸 date.today() 是 UTC 日——窗口首日 0-8 点
            # CN 用户看不到卡、末日 CN 20-24 点多给 8h。改 _today_cn。
            _nd = _today_cn()
            if not ((_nd.month == 10 and _nd.day >= 29)
                    or (_nd.month == 11 and _nd.day <= 1)):
                continue
        if anchor == "trQX":
            # R3435：圣诞心愿限定卡只在 12/20–12/25 现身。
            _nd = _today_cn()
            if not (_nd.month == 12 and 20 <= _nd.day <= 25):
                continue
        if label == "✅ 去打卡" and _TRAVEL_DAKA_RE.search(_n):
            # R150a：旅行/拍照语境的「打卡」不是铺子签到——黄历侧仍按
            # 出行判定，行动路标不误指到每日打卡区。
            continue
        if any(k in _n for k in keys):
            return line, view, label, anchor
    return None


def chat_action_facts(message: str) -> list[str]:
    """小满聊天的功能路标供给（R3180c）：「帮我抽张牌/起个卦」类
    请求——模型不知道产品里有真入口，会干说「我抽不了」。
    给她一条路标：真入口在哪、抽完可以回来接着聊。
    """
    _a = _chat_action(message)
    return [_a[0]] if _a else []


def chat_action_view(message: str) -> dict | None:
    """R3195：路标的可点跳转面，前端渲染「去 XX」chip。
    R3352：anchor=页内锚位（折叠 details 选择器名/id 键），
    前端落地时开详情+滚到位——「到了街区没送到门口」修复。"""
    _a = _chat_action(message)
    return {"view": _a[1], "label": _a[2], "anchor": _a[3]} if _a else None


# R3317-D 同款咒语池——服务端镜像（web/static/app.js _MANTRA_POOL
# 逐字同序）。同日同句是社群契约，改池子两边一起改。
_MANTRA_POOL = [
    '先把今天过好', '慢一点也在前进', '先照顾好自己', '今天只做能做的事',
    '事情多就一件件来', '把烦恼放下一点', '认真吃饭，好好睡觉',
    '小事做好，也算收获', '不着急，一步步来', '今天先从这里开始',
    '把该休息的时间留给自己', '先把眼前这件事看清', '今天允许自己喘口气',
    '把手边的事先做好', '少点纠结，多点行动', '愿望拆小，今天走一步',
    '愿今天少一点磕绊', '先稳住，再出发', '今天也值得被温柔对待',
    '把担心写下来，把心放轻', '认真过今天', '不必一次到位，持续就好',
    '疲惫时先休息，不硬撑', '把好心情留一点给自己', '今天的努力都算数',
    '一件做完，就少一件', '别和自己较劲', '先开始一小步', '今天有话慢慢说',
    '先把觉睡好', '给自己一点耐心', '今天的小步也算路', '把普通日子过踏实',
    '收好这一点好意头', '心事先放这，人先吃饭', '小满未满，慢慢就好']


def _day_mantra(date_str: str) -> str:
    """今日咒语——与前端 _dayPick(_MANTRA_POOL,'mantra|'+date) 同哈希。

    JS 版：str = 'mantra|<j.date>|<todayIso>'，h=(h*31+code)>>>0，
    pool[h%len]。j.date/todayIso 在常规用法里都=当天，故键为
    'mantra|<d>|<d>'；任一日期盐都是 ASCII，charCode=字节值。
    """
    s = f"mantra|{date_str}|{date_str}"
    h = 0
    for ch in s:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return _MANTRA_POOL[h % len(_MANTRA_POOL)]


def chat_daily_facts(message: str, now: datetime | None = None,
                     facts: list[str] | None = None) -> list[str]:
    """R3331（审-中2/3/4）：当日派生事实按问句主题注入——
    水逆/穿搭色/咒语问句此前零供给，小满自由发挥出口径分裂
    （答「今天没有水逆」当日正值水逆第 3 天；咒语每次现编
    与卡面不同句）。"""
    _n = _t2s((message or ""))
    # R4916a：儿化口语归一——「今儿/明儿/昨儿/前儿/后儿」各门
    # 照旧认；长词先排（大后儿先于后儿）。
    _n = re.sub(r"大后儿个?|后儿个", "大后天", _n)
    _n = re.sub(r"后儿", "后天", _n)
    _n = re.sub(r"前儿个?", "前天", _n)
    _n = re.sub(r"昨儿个?|夜儿个?", "昨天", _n)
    _n = re.sub(r"今儿个?", "今天", _n)
    _n = re.sub(r"明儿个?", "明天", _n)
    if not _n.strip():
        return []
    _d = (now or _now_cn()).date()
    out: list[str] = []
    # R4131：档案事实里挖生日→命名日 personal 档——「我生日那天
    # 穿什么/TA 生日那天月亮」与节气名同一条解析链。
    _personal: dict = {}
    for _pf in facts or []:
        _m5 = _BIRTHDAY_FACT_RE.match(str(_pf).strip())
        _p5 = _BIRTHDAY_PARTNER_RE.match(str(_pf).strip())
        if not _m5 and not _p5:
            continue
        _mm5 = _m5 or _p5
        try:
            _by, _bm, _bd = (int(_mm5.group(1)), int(_mm5.group(2)),
                             int(_mm5.group(3)))
            _nb5 = _bday_next(_d, _bm, _bd)
        except Exception:
            continue
        if _m5:
            for _k5 in ("我生日", "我的生日", "自己生日",
                        "我什么时候生日", "我的生日是",
                        "我几号生日", "我哪天生日",
                        "我什么时候过生日"):
                _personal[_k5] = _nb5
        else:
            for _k5 in ("TA生日", "他生日", "她生日", "对象生日",
                        "另一半生日", "伴侣生日", "TA什么时候生日",
                        "他什么时候生日", "她什么时候生日",
                        "TA的生日是", "TA几号生日", "TA哪天生日",
                        "TA的生日", "他的生日", "她的生日",
                        "对象的生日", "TA什么时候过生日",
                        "他什么时候过生日", "她什么时候过生日"):
                _personal[_k5] = _nb5
    try:
        # R3991/R3996：「明天/明日/第二天/后天」问句族——穿搭/月相/
        # 节日/星座共用一次判定，各块取 _dd/_pfx 出对应日数据。
        _tmr = any(k in _n for k in ("明天", "明日", "第二天"))
        _dat3 = "大后天" in _n
        _dat = "后天" in _n
        # R4011/R4056：反向问日——「昨天/前天/大前天」回溯也有真值
        #（大前天先判：它是「前天」的超集词）。
        _yst = "昨天" in _n
        _dbt3 = "大前天" in _n
        _dbt = "前天" in _n
        _dd = _d + timedelta(days=3) if _dat3 \
            else (_d + timedelta(days=2) if _dat
                  else (_d + timedelta(days=1) if _tmr
                        else (_d - timedelta(days=3) if _dbt3
                              else (_d - timedelta(days=1) if _yst
                                    else (_d - timedelta(days=2) if _dbt
                                          else _d)))))
        _pfx = "大后天" if _dat3 \
            else ("后天" if _dat else ("明日" if _tmr
                  else ("大前天" if _dbt3 else ("昨天" if _yst
                        else ("前天" if _dbt else "今日")))))
        # R4001/R4056：「周五/下周三/上周五」问日族——上=回上一周，
        # 下=再往后推一周；当天已过都算下一个。
        if not (_tmr or _dat or _dat3 or _yst or _dbt or _dbt3):
            _wdm = re.search(r"(上|下)?周([一二三四五六日天])", _n)
            if _wdm:
                _twd = "一二三四五六日天".index(_wdm.group(2)) % 7
                if _wdm.group(1) == "上":
                    _dl = -((_d.weekday() - _twd) % 7 or 7)
                else:
                    _dl = (_twd - _d.weekday()) % 7 or 7
                    if _wdm.group(1):
                        _dl += 7
                _dd = _d + timedelta(days=_dl)
                _pfx = _wdm.group(0)
            elif "周末" in _n:
                # R4006：周末=周六；今天周六即今天，周日说下周末
                # 指下个周六；「下周末」固定下个周六。
                if "下周末" in _n:
                    _dl = (5 - _d.weekday()) % 7 + 7
                    if _d.weekday() == 6:
                        _dl = 13
                else:
                    _dl = (5 - _d.weekday()) % 7
                    if _d.weekday() == 6:
                        _dl = 6
                _dd = _d + timedelta(days=_dl)
                _pfx = "下周末" if "下周末" in _n else "周末"
            # R4106：「立冬穿什么/中秋月亮圆不圆」命名日也走偏移——
            # 只在日值域问句生效（穿/开运色/星座/运势/月相），
            # 「中秋快乐」这类问候不挪日子。
            if _dd == _d and any(
                    k in _n for k in
                    ("穿", "开运色", "运势", "运气", "星座",
                     "月亮", "满月", "新月", "月相",
                     # R4171c：黄历坐标词同享命名日迁移——
                     # 「立冬那天冲什么」该出立冬的煞。
                     "值神", "冲煞", "冲什么", "煞哪", "彭祖", "百忌",
                     "建除", "黄道", "黑道", "吉神", "凶煞", "岁破",
                     "日课", "宜", "忌", "适合",
                     # R4181：日档/吉时/财神/幸运数同享迁移——
                     # 「立冬那天日子怎么样」出立冬的档。
                     "日子", "吉时", "财神", "幸运数字", "幸运数",
                     "时辰", "贵人", "五行", "干支", "吉不", "吉利",
                     "凶不", "顺不顺",
                     # R4226：今日牌同享迁移——「立冬那天的牌」出立冬牌。
                     "塔罗", "日签", "今日牌", "每日一牌", "的牌",
                     "抽什么牌",
                     # R4231：日课/食俗同享迁移——「立冬那天吃什么」。
                     "吃", "建议", "日课", "干嘛")):
                _ndn, _vn = _next_named_day(_n, _d, personal=_personal)
                if _ndn is not None:
                    _dd, _pfx = _ndn, _vn
        if any(k in _n for k in ("水逆", "水星逆行")):
            _m = _mercury_state(_d)
            if _m.get("on"):
                out.append(
                    f"今日水逆态：正在水逆，第{_m['day_no']}天，"
                    f"一直到{_m['until']}（日粒度历表）")
            elif _m.get("next"):
                out.append(
                    f"今日水逆态：今天不在水逆期，下一次"
                    f"{_m['next']}起（还有{_m['days_to']}天）")
            else:
                out.append("今日水逆态：今天不在水逆期")
        # R3502：金逆/火逆问句——同构状态行随问随行。
        if any(k in _n for k in ("金逆", "金星逆行")):
            _v = _venus_state(_d)
            if _v.get("on"):
                out.append(
                    f"今日金逆态：正在金星逆行，第{_v['day_no']}天，"
                    f"一直到{_v['until']}（日粒度历表）")
            elif _v.get("next"):
                out.append(
                    f"今日金逆态：今天不在金逆期，下一次"
                    f"{_v['next']}起（还有{_v['days_to']}天）")
            else:
                out.append("今日金逆态：今天不在金逆期")
        if any(k in _n for k in ("火逆", "火星逆行")):
            _r = _mars_state(_d)
            if _r.get("on"):
                out.append(
                    f"今日火逆态：正在火星逆行，第{_r['day_no']}天，"
                    f"一直到{_r['until']}（日粒度历表）")
            elif _r.get("next"):
                out.append(
                    f"今日火逆态：今天不在火逆期，下一次"
                    f"{_r['next']}起（还有{_r['days_to']}天）")
            else:
                out.append("今日火逆态：今天不在火逆期")
        # R3661：节气问句——当日交节给名+tip，非交节日给下一节气
        # （此前「立冬吃什么」零供给，小满靠常识答易与卡面 tip 打架）。
        if ("节气" in _n or "交节" in _n or
                any(k in _n for k in _SOLAR_TERMS)):
            _tb = _term_banner(_d)
            if _tb.get("name"):
                out.append(f"今日节气：{_tb['name']}"
                           + (f"（北京时间{_tb['time']}交节）" if _tb.get("time")
                              else "")
                           + (f"——{_tb['tip']}" if _tb.get("tip") else ""))
            else:
                try:
                    from guji.bazi import TERM_LONGITUDE, term_time
                    _nx = None
                    for _tn in TERM_LONGITUDE:
                        for _yy in (_d.year, _d.year + 1):
                            _tt = term_time(_yy, _tn) + timedelta(hours=8)
                            if _tt.date() > _d and (
                                    _nx is None or _tt.date() < _nx[0]):
                                _nx = (_tt.date(), _tn)
                    if _nx:
                        out.append(f"今日节气：今天不是交节日，"
                                   f"下一节气{_nx[1]}"
                                   f"（{_nx[0].month}月{_nx[0].day}日）")
                except Exception:
                    pass
        if any(k in _n for k in ("穿搭", "穿什么", "穿啥", "幸运色",
                                 "幸运颜色", "开运色", "什么颜色", "配色",
                                 # R4536：「穿红/穿绿」点名色问法与幸运物
                                 # 问法同收进穿搭档。
                                 "穿红", "穿绿色", "穿黑色", "穿白色",
                                 "穿黄", "穿蓝", "穿紫", "穿粉", "穿金",
                                 "穿银", "穿灰", "幸运物", "开运物",
                                 # R4751e：「幸运符」同档。
                                 "幸运符", "幸运饰品", "转运小物",
                                 # R4566b：幸运物长尾（石/花/草同名路）。
                                 "幸运宝石", "幸运花", "幸运石",
                                 "幸运草",
                                 # R4591f：裸颜色好不好同收穿搭档。
                                 "红色好不好", "绿色好不好",
                                 "黑色好不好", "白色好不好",
                                 "黄色好不好", "蓝色好不好",
                                 "紫色好不好", "粉色好不好",
                                 "灰色好不好", "橙色好不好",
                                 "青色好不好", "穿橙", "穿青",
                                 # R4591h：吉祥色别名同路。
                                 "吉祥色", "吉祥颜色")):
            # R3896：「明天穿什么」同式给明日数据——日签卡明天预告
            # 族已有同款，聊天不该只会报今天（_tmr/_dd/_pfx 共用于块首）。
            _lk = _lucky_for(_dd)
            _of = _outfit_for(_dd)
            if _lk.get("color"):
                out.append(f"{_pfx}开运色：{_lk['color']}"
                           f"（{_lk.get('color_word', '')}）")
            _t0 = (_of.get("tiers") or [{}])[0]
            if _t0.get("colors"):
                out.append(f"{_pfx}穿搭大吉档：{_t0['colors']}"
                           f"（{_t0.get('tip', '')}）")
        if any(k in _n for k in ("咒语", "好运语", "转运语", "今日一句",
                                 "口号", "许愿语")):
            out.append(f"今日咒语：{_day_mantra(_d.isoformat())}"
                       "（与日签卡同句，可直接念）")
        # R3872：季节签窗实时态——问签窗时手里有「开着呢/N 天后开」
        # 活事实，不让她对着静态日期自己猜今天到没到。捣蛋/桃花
        # 窗是固定公历段；新春福签窗=除夕→元宵走 lunar 表（与
        # 前端 _QIAN_CNY_WIN 同源核过 2027–2030 完全一致）。
        if any(k in _n for k in ("捣蛋签", "万圣签", "桃花签", "福签",
                                 "新春签", "新年签", "每日一签", "求签",
                                 "抽签", "摇签", "观音签", "灵签")):
            try:
                _qw = []
                # R4511：点名签只答点名窗——此前一窗开张时全窗齐发，
                # 「桃花签什么时候开」撞上捣蛋签开张日会答错窗。
                _named9 = next(
                    (k for k in ("捣蛋签", "万圣签", "桃花签",
                                 "福签", "新春签", "新年签")
                     if k in _n), None)
                if _named9 in ("捣蛋签", "万圣签"):
                    if (_d.month == 10 and _d.day >= 25) or \
                       (_d.month == 11 and _d.day <= 1):
                        _hs9 = "今天开张" if _d.month == 10 \
                            and _d.day == 25 \
                            else "今晚截止" if _d.month == 11 \
                            and _d.day == 1 \
                            else "明天截止" if _d.month == 10 \
                            and _d.day == 31 else "今天开着呢"
                        _qw.append(f"{_named9}窗：{_hs9}"
                                   "（10/25–11/1，只出宜动的签）")
                    else:
                        _hd9 = date(_d.year, 10, 25)
                        if _hd9 <= _d:
                            _hd9 = date(_d.year + 1, 10, 25)
                        _qw.append(
                            f"{_named9}：10月25日开窗"
                            f"（还有{(_hd9 - _d).days}天）")
                elif _named9 == "桃花签":
                    if _d.month == 11 and 6 <= _d.day <= 11:
                        _ts9 = "今天开张" if _d.day == 6 \
                            else "今晚截止" if _d.day == 11 \
                            else "明天截止" if _d.day == 10 \
                            else "今天开着呢"
                        _qw.append(f"桃花签窗：{_ts9}（11/6–11/11）")
                    else:
                        _td9 = date(_d.year, 11, 6)
                        if _td9 <= _d:
                            _td9 = date(_d.year + 1, 11, 6)
                        _qw.append(
                            f"桃花签：11月6日开窗"
                            f"（还有{(_td9 - _d).days}天）")
                elif _named9 in ("福签", "新春签", "新年签"):
                    from guji import lunar as _lm9
                    _cw9 = []
                    for _yy9 in (_d.year, _d.year + 1):
                        _cw9.append((
                            _lm9.lunar_to_solar(
                                _yy9 - 1, 12,
                                _lm9.month_days(_yy9 - 1, 12)),
                            _lm9.lunar_to_solar(_yy9, 1, 15)))
                    _ci9 = [w for w in _cw9 if w[0] <= _d <= w[1]]
                    if _ci9:
                        _cs9 = "除夕开张" if _d == _ci9[0][0] \
                            else "元宵截止" if _d == _ci9[0][1] \
                            else "今天开着呢"
                        _qw.append(
                            f"新春福签窗：{_cs9}"
                            f"（{_ci9[0][0].month}月"
                            f"{_ci9[0][0].day}日–{_ci9[0][1].month}"
                            f"月{_ci9[0][1].day}日，除夕开到元宵）")
                    else:
                        _cnx9 = [w for w in _cw9 if w[0] > _d]
                        if _cnx9:
                            _qw.append(
                                f"新春福签窗：{_cnx9[0][0].month}月"
                                f"{_cnx9[0][0].day}日除夕开"
                                f"（还有{(_cnx9[0][0] - _d).days}天）")
                elif not _named9:
                    _hwd = (date(_d.year, 10, 25) - _d).days
                    if (_d.month == 10 and _d.day >= 25) or \
                   (_d.month == 11 and _d.day <= 1):
                        # R3951：开张日/末日点名——与卡面同档。
                        _hws = "今天开张" if _d.month == 10 and _d.day == 25 \
                            else "今晚截止" if _d.month == 11 and _d.day == 1 \
                            else "明天截止" if _d.month == 10 and _d.day == 31 \
                            else "今天开着呢"
                        _qw.append(f"捣蛋签窗：{_hws}"
                                   "（10/25–11/1，只出宜动的签）")
                    elif 1 <= _hwd <= 5:
                        _qw.append(f"捣蛋签窗："
                                   f"{'明天开' if _hwd == 1 else str(_hwd) + '天后开'}"
                                   "（10/25–11/1）")
                    _tqd = (date(_d.year, 11, 6) - _d).days
                    if _d.month == 11 and 6 <= _d.day <= 11:
                        _tqs = "今天开张" if _d.day == 6 \
                            else "今晚截止" if _d.day == 11 \
                            else "明天截止" if _d.day == 10 else "今天开着呢"
                        _qw.append(f"桃花签窗：{_tqs}（11/6–11/11）")
                    elif 1 <= _tqd <= 5:
                        _qw.append(f"桃花签窗："
                                   f"{'明天开' if _tqd == 1 else str(_tqd) + '天后开'}"
                                   "（11/6–11/11）")
                    from guji import lunar as _lm
                    _cwin = []
                    for _yy in (_d.year, _d.year + 1):
                        _co = _lm.lunar_to_solar(
                            _yy - 1, 12, _lm.month_days(_yy - 1, 12))
                        _cc = _lm.lunar_to_solar(_yy, 1, 15)
                        _cwin.append((_co, _cc))
                    _cin = [w for w in _cwin if w[0] <= _d <= w[1]]
                    if _cin:
                        # R3961：除夕开张/元宵截止单日点名。
                        _cys = "除夕开张" if _d == _cin[0][0] \
                            else "元宵截止" if _d == _cin[0][1] \
                            else "明天截止" if _d == _cin[0][1] - timedelta(days=1) \
                            else "今天开着呢"
                        _qw.append(
                            f"新春福签窗：{_cys}"
                            f"（{_cin[0][0].month}月{_cin[0][0].day}日–"
                            f"{_cin[0][1].month}月{_cin[0][1].day}日，"
                            f"除夕开到元宵）")
                    else:
                        _cnext = [w for w in _cwin if w[0] > _d]
                        if _cnext:
                            _cd5 = (_cnext[0][0] - _d).days
                            if 1 <= _cd5 <= 5:
                                _qw.append(
                                    f"新春福签窗："
                                    f"{'明天开' if _cd5 == 1 else str(_cd5) + '天后开'}"
                                    f"（{_cnext[0][0].month}月"
                                    f"{_cnext[0][0].day}日–"
                                    f"{_cnext[0][1].month}月"
                                    f"{_cnext[0][1].day}日）")
                # R4346b：远窗反查——离窗超 5 天问「X什么时候开」
                # 原静默；点名窗给固定窗期+倒数，没点名给最近一窗。
                if not _qw:
                    _WK9 = {"捣蛋签": (10, 25, "只出宜动的签"),
                            "万圣签": (10, 25, "只出宜动的签"),
                            "桃花签": (11, 6, "桃花签")}
                    _hit9 = next((k for k in _WK9 if k in _n), None)
                    if _hit9:
                        _om9, _od9 = _WK9[_hit9][0], _WK9[_hit9][1]
                        _op9 = date(_d.year, _om9, _od9)
                        if _op9 <= _d:
                            _op9 = date(_d.year + 1, _om9, _od9)
                        out.append(
                            f"{_hit9}：{_om9}月{_od9}日开窗"
                            f"（还有{(_op9 - _d).days}天）")
                    elif any(k in _n for k in
                             ("福签", "新春签", "新年签")):
                        _cn9 = [w for w in _cwin if w[0] > _d]
                        if _cn9:
                            out.append(
                                f"新春福签窗：{_cn9[0][0].month}月"
                                f"{_cn9[0][0].day}日除夕开"
                                f"（还有{(_cn9[0][0] - _d).days}天）")
                out.extend(_qw)
            except Exception:
                pass
        # R3873：塔罗限定窗实时态——万圣夜(10.29–11.1)/圣诞心愿
        # (12.20–12.25) 同窗机制，问「限定/不敢问的/圣诞心愿」时
        # 手里有开着呢/N 天后开。
        if any(k in _n for k in ("万圣夜限定", "万圣限定", "不敢问",
                                 "圣诞心愿", "圣诞限定", "心愿限定",
                                 "塔罗限定")):
            try:
                _tw = []
                _htd = (date(_d.year, 10, 29) - _d).days
                if (_d.month == 10 and _d.day >= 29) or \
                   (_d.month == 11 and _d.day <= 1):
                    _hts = "今天开张" if _d.month == 10 and _d.day == 29 \
                        else "今晚截止" if _d.month == 11 and _d.day == 1 \
                        else "明天截止" if _d.month == 10 and _d.day == 31 \
                        else "今天开着呢"
                    _tw.append(f"万圣夜限定：{_hts}"
                               "（10/29–11/1，翻一张不敢问的事）")
                elif 1 <= _htd <= 5:
                    _tw.append(
                        f"万圣夜限定："
                        f"{'明天开' if _htd == 1 else str(_htd) + '天后开'}"
                               "（10/29–11/1）")
                _xtd = (date(_d.year, 12, 20) - _d).days
                if _d.month == 12 and 20 <= _d.day <= 25:
                    _xts = "今天开张" if _d.day == 20 \
                        else "今晚截止" if _d.day == 25 \
                        else "明天截止" if _d.day == 24 else "今天开着呢"
                    _tw.append(f"圣诞心愿限定：{_xts}"
                               "（12/20–12/25，默念心愿翻一张）")
                elif 1 <= _xtd <= 5:
                    _tw.append(
                        f"圣诞心愿限定："
                        f"{'明天开' if _xtd == 1 else str(_xtd) + '天后开'}"
                               "（12/20–12/25）")
                # R4346c：远窗反查同签窗——离窗超 5 天给窗期+倒数。
                if not _tw:
                    _TW9 = {"万圣夜限定": (10, 29), "万圣限定": (10, 29),
                            "不敢问": (10, 29),
                            "圣诞心愿": (12, 20), "圣诞限定": (12, 20),
                            "心愿限定": (12, 20), "塔罗限定": (12, 20)}
                    _th9 = next((k for k in _TW9 if k in _n), None)
                    if _th9:
                        _tm9, _td9 = _TW9[_th9]
                        _to9 = date(_d.year, _tm9, _td9)
                        if _to9 <= _d:
                            _to9 = date(_d.year + 1, _tm9, _td9)
                        out.append(
                            f"{_th9}：{_tm9}月{_td9}日开"
                            f"（还有{(_to9 - _d).days}天）")
                out.extend(_tw)
            except Exception:
                pass
        # R4466f：流星雨/日月食问——流星雨三大档静态表真值；
        # 日食月食没录档，直说不编。
        # R4796a：「看流星」同门。
        if "流星雨" in _n or "看流星" in _n:
            try:
                out.append("流星雨近档：英仙座 8/13 前后极盛、"
                           "狮子座 11/17 前后、双子座 12/14 前后"
                           "——观星选农历廿六到初四的月黑期")
            except Exception:
                pass
        if "日食" in _n or "月食" in _n:
            try:
                out.append("日食/月食：小满手里没录交食表——"
                           "这类天文预报以天文台口径为准")
            except Exception:
                pass
        # R3881：今日月相活事实——问「月亮/满月/新月」手里有
        # 当日相位+那句月相话（与日签卡 _moon_for 同源）。
        if "满月酒" not in _n and "百岁宴" not in _n and not any(
                # R4766b：「满月礼物/满月宴/过满月」是婴俗礼不是月相问。
                k in _n for k in ("满月礼", "满月宴", "办满月",
                                  "过满月", "满月糖", "满月蛋",
                                  "满月宝",
                                  # R4796b：蓝月亮/超级月亮/血月是
                                  # 天文俗称不是问今日月相；
                                  # 「月亮牌」是塔罗牌名。
                                  "蓝月亮", "超级月亮", "红月亮",
                                  "月亮牌")) and any(
                k in _n for k in ("月亮", "月相", "满月", "新月",
                                 "月圆", "月缺", "今晚的月亮",
                                 # R4466e：赏月/观星同源——观星先看
                                 # 当晚月相（新月期黑得透）。
                                 "赏月", "观星", "看星星", "星空",
                                 "看月亮", "看月色",
                                 # R4531b：朔望月族——初一十五/朔望晦
                                 # 都归月相门。
                                 "初一十五", "上弦月", "下弦月",
                                 "望月", "朔月", "晦日", "朔日")):
            try:
                _mo = _moon_for(_dd)
                if _mo.get("label"):
                    out.append(f"{_pfx}月相：{_mo['label']}"
                               f"（{_mo.get('line', '')}）")
                # R4531b：朔望月反查——今日农历日+下个朔（初一）/
                # 望（十五）真值，跟月相位同一张农历表。
                if any(k in _n for k in ("初一十五", "上弦月",
                                         "下弦月", "望月", "朔月",
                                         "晦日", "朔日")):
                    _ld9 = lunar.solar_to_lunar(
                        _dd.year, _dd.month, _dd.day)
                    _out9 = []
                    for _off9 in range(0, 4):
                        _mm9, _yy9 = _ld9["month"] + _off9, _ld9["year"]
                        while _mm9 > 12:
                            _mm9 -= 12
                            _yy9 += 1
                        for _ddt9, _nm9 in ((1, "朔（初一）"),
                                            (15, "望（十五）")):
                            _cd9 = lunar.lunar_to_solar(
                                _yy9, _mm9, _ddt9)
                            if _cd9 >= _dd:
                                _out9.append((_cd9, _nm9))
                    _out9.sort()
                    out.append(
                        f"农历日：今天{_ld9['month_cn']}{_ld9['day_cn']}"
                        f"——" + "，".join(
                            f"下个{_nm9}：{_cd9.month}月{_cd9.day}日"
                            f"（还有{(_cd9 - _dd).days}天）"
                            for _cd9, _nm9 in _out9[:2]))
                # R4111：「下次满月/新月什么时候」——只报今日相位
                # 不答日期的缺口补齐。仍走农历口径（初一/十五），
                # 与 _week_sky 许愿/复盘事件同表。
                # R4466e：观星向再问一句「什么时候」时，名点
                # 观星时段给一句月相门槛话（满月期观星差）。
                if any(k in _n for k in ("赏月", "观星", "看星星",
                                         "星空", "看月亮")):
                    out.append(f"{_pfx}观星话：月黑期（农历廿六到"
                               "初四前后）星星最多，满月期只适合赏月")
                if any(k in _n for k in ("什么时候", "几号", "哪天",
                                         "下次", "下一次", "还有几天")):
                    _want = ("满月" if ("满月" in _n or "月圆" in _n)
                             else ("新月" if ("新月" in _n or "月缺" in _n)
                                   else ""))
                    if _want:
                        _wlbl = {"满月": "满月复盘", "新月": "新月许愿"}[_want]
                        if _mo.get("label") == _wlbl:
                            out.append(f"下次{_want}：就是今天")
                        else:
                            for _i5 in range(1, 40):
                                _md5 = _d + timedelta(days=_i5)
                                if _moon_for(_md5).get("label") == _wlbl:
                                    out.append(
                                        f"下次{_want}：{_md5.month}月"
                                        f"{_md5.day}日（还有{_i5}天）")
                                    break
            except Exception:
                pass
        # R3886：当日节日名活事实——问「今天什么节/X节快乐」手里
        # 有真节日名（_festival_for 公历+月周+农历三源，与日签
        # 卡节日行同源），当天没节也说清，不让她瞎编。
        if any(k in _n for k in ("什么节", "啥节日", "节日", "过节",
                                 "国庆", "中秋", "端午", "七夕", "重阳",
                                 "腊八", "感恩", "圣诞", "平安夜", "万圣",
                                 "情人节", "妇女节", "植树", "愚人节",
                                 "劳动节", "青年节", "儿童节", "建党",
                                 "建军", "教师节", "母亲节", "父亲节",
                                 "中元", "下元", "寒衣", "元旦", "春节",
                                 "元宵", "清明", "小年", "除夕", "跨年",
                                 "双十一", "光棍", "黑五", "七夕节")):
            try:
                _fn = _festival_for(_dd, "")
                # R4116：命名日已把节日名挂在前缀（「中秋节穿什么」）
                # ——节日行复读同名属噪声，只剩「除夕、数九」式补充才留。
                _fkeep = [x for x in _fn
                          if x != _pfx and x not in _pfx] if _fn else []
                # R4896g：「除夕禁忌/端午禁忌」问的是那个节的
                # 老话忌不是今天过啥节——今日节行让位禁忌门。
                if _fkeep and "禁忌" not in _n:
                    _ft9 = _fest_tip(_fkeep[0])
                    out.append(f"{_pfx}节日：{'、'.join(_fkeep)}"
                               + (f"（{_ft9}）" if _ft9 else ""))
                elif not _fn and any(
                        k in _n for k in ("什么节", "啥节日", "节日",
                                          "过节")):
                    # R4196b：「重阳是什么节」点的是重阳不是今天——
                    # 能解出点名日就给它的真日期，别答「今天没节」。
                    _nd3, _v3 = _next_named_day(_n, _d,
                                                personal=_personal)
                    if _nd3 is not None:
                        _dl5 = (_nd3 - _d).days
                        _tip5 = _fest_tip(_v3)
                        out.append(
                            f"{_v3}：{_nd3.month}月{_nd3.day}日"
                            + ("（就是今天）" if _dl5 == 0
                               else f"（还有{_dl5}天）" if _dl5 > 0
                               else "")
                            + (f"（{_tip5}）" if _tip5 else ""))
                    elif not re.search(
                            # R4896h：「七月初七什么节」自有农历
                            # 日名专线——不报「今天没节」。
                            r"[一二三四五六七八九]月初[一二三四五六七八九十]|"
                            r"正月十[五六]|腊月[二廿]", _n):
                        _nopf = _pfx if _pfx != "今日" else "今天"
                        out.append(f"{_pfx}节日：{_nopf}没排上节日名")
            except Exception:
                pass
        # R4171：黄历坐标活事实——值神/冲煞/彭祖百忌/建除/日课，
        # 与黄历卡同源（huangli() 单日坐标），命名日迁移同享。
        # R4456：「冲牛吗/冲不冲鼠/对属牛的好吗」点名属相——
        # 属相后必须跟问句边界（冲马桶≠冲马），正则先行进门。
        _qa9m = (re.search(
            r"对属([鼠牛虎兔龙蛇马羊猴鸡狗猪])"
            r"(?=$|[吗呢好不行。？！?，,\s的])", _n)
            or re.search(
            r"(?:冲不冲|冲了没|冲)([鼠牛虎兔龙蛇马羊猴鸡狗猪])"
            r"(?=$|[吗呢好不行。？！?，,\s的])", _n))
        if _qa9m or any(k in _n for k in ("值神", "吉神", "凶煞", "黄道", "黑道",
                                 "冲什么", "冲啥", "冲属", "冲煞", "煞哪",
                                 "煞在", "冲哪个",
                                 # R4930a：「煞到哪儿/煞去哪边/
                                 # 克什么属相」口语变体同门。
                                 "煞到", "煞去哪", "煞在哪儿",
                                 "煞在哪边", "煞哪个方", "煞了哪",
                                 "克什么属相", "克哪个属相",
                                 "克啥属相", "克谁", "克哪一",
                                 "冲我", "克我", "旺我", "跟我冲",
                                 "犯冲",
                                 "跟我属相", "冲咱",
                                 "岁破", "日破", "月破", "四离", "四绝",
                                 "杨公", "受死", "彭祖", "百忌", "建除",
                                 "除日", "危日", "收日", "开日", "闭日",
                                 "执日", "破日", "成日", "平日", "定日",
                                 "满日", "建日", "日课")):
            try:
                _hl9 = huangli(_dd.isoformat())
                _zs9 = _hl9.get("zhishen")
                if _zs9 and any(k in _n for k in
                                ("值神", "吉神", "凶煞", "黄道", "黑道")):
                    out.append(
                        f"{_pfx}值神：{_zs9}"
                        f"（{'黑道日' if _hl9.get('zhishen_ji') else '黄道日'}）")
                _cs9 = _hl9.get("chongsha") or {}
                # R4431b：「TA旺我/克我」问人不问日——人称在句时今日
                # 冲煞行不跟，只发双人属相判（内层判定照常跑）。
                _tap9 = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象",
                             "我俩", "咱俩", "我们"))
                _taq9 = _tap9 and any(
                    k in _n for k in ("克我", "旺我", "冲我",
                                      "跟我冲", "跟我合", "对我"))
                # R4456b：点名句不重复发泛冲煞行。
                # R4930y：「克什么属相/克谁」——克+限定词进发射；
                # 裸「克」不加（巧克力/克星/相克全撞）。
                _ke9 = re.search(r"克(?:什么|啥|哪|谁|属)", _n)
                if (_cs9.get("chong_animal") and (any(
                        k in _n for k in ("冲", "煞", "克我", "旺我"))
                        or _ke9)) \
                        or _taq9:
                    if _cs9.get("chong_animal") and (any(
                            k in _n for k in
                            ("冲", "煞", "克我", "旺我")) or _ke9) \
                            and not _taq9 and not _qa9m \
                            and not (_tap9 and "犯冲" in _n) \
                            and "斜冲煞" not in _n \
                            and not re.search(
                                r"凶煞|凶神|煞星|煞神|恶煞|七煞|"
                                r"地煞|天罡|煞气|煞有介事|"
                                r"煞费苦心|煞白|抹煞|收煞|忒煞|闷煞|急煞|气煞|笑煞|饿煞|冷煞|热煞|吓煞|馋煞|冤煞|煞尾", _n):
                        out.append(
                            f"{_pfx}冲煞：冲{_cs9['chong_animal']}"
                            f"（{_cs9['chong']}），"
                            f"煞{_cs9.get('sha_fang', '')}方")
                    # R4246c：「冲我属相吗/克我吗/旺我吗」个人判定——
                    # 存了生日的人直接比今日冲煞与六合，给结论不绕。
                    if any(k in _n for k in (
                            "冲我", "克我", "旺我", "跟我冲", "跟我合",
                            "合不合我", "冲咱", "跟我属相", "对我")):
                        _SX9 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                        _m9 = next(
                            (_BIRTHDAY_FACT_RE.match(str(_fp).strip())
                             for _fp in facts or []
                             if _BIRTHDAY_FACT_RE.match(str(_fp).strip())),
                            None)
                        if _m9:
                            _lz9u = lunar.solar_to_lunar(
                                int(_m9.group(1)), int(_m9.group(2)),
                                int(_m9.group(3)))
                            _uz9 = _SX9[
                                "子丑寅卯辰巳午未申酉戌亥".index(
                                    _lz9u.get("ganzhi_year", "  ")[1])]
                            _czh9 = (_hl9.get("chongsha") or {}).get(
                                "chong", "")
                            _dz9c = (huangli_mod.day_ganzhi(datetime(
                                _dd.year, _dd.month, _dd.day, 12)
                            ) or ["", ""])[1]
                            _lh9c = LIU_HE.get(_dz9c, "")
                            _Z2A9 = {"子": "鼠", "丑": "牛", "寅": "虎",
                                     "卯": "兔", "辰": "龙", "巳": "蛇",
                                     "午": "马", "未": "羊", "申": "猴",
                                     "酉": "鸡", "戌": "狗", "亥": "猪"}
                            # R4431：「TA旺我吗/TA克我吗」问的是人不是
                            # 日——双人属相判定（六合/三合/冲/害/破/
                            # 刑/平常），出结论不发日冲答。
                            _ta9w = any(
                                k in _n for k in
                                ("TA", "ta", "他", "她", "对象"))
                            if _ta9w:
                                _m9p2 = next(
                                    (_BIRTHDAY_PARTNER_RE.match(
                                        str(_fp).strip())
                                     for _fp in facts or []
                                     if _BIRTHDAY_PARTNER_RE.match(
                                            str(_fp).strip())),
                                    None)
                                if _m9p2:
                                    _lz9v = lunar.solar_to_lunar(
                                        int(_m9p2.group(1)),
                                        int(_m9p2.group(2)),
                                        int(_m9p2.group(3)))
                                    _tz9w = _SX9[
                                        "子丑寅卯辰巳午未申酉戌亥".index(
                                            _lz9v.get(
                                                "ganzhi_year",
                                                "  ")[1])]
                                    _A2Z9w = {a: z
                                              for z, a in _Z2A9.items()}
                                    _uzw, _tzw = (_A2Z9w.get(_uz9, ""),
                                                  _A2Z9w.get(_tz9w, ""))
                                    _rel9w = "不冲不合，平常相处"
                                    if _uzw and _tzw:
                                        if LIU_HE.get(_uzw) == _tzw \
                                                or LIU_HE.get(_tzw) == _uzw:
                                            _rel9w = ("六合属相——"
                                                    "互相旺")
                                        elif frozenset((_uzw, _tzw)) in (
                                                {"申", "子", "辰"},
                                                {"巳", "酉", "丑"},
                                                {"寅", "午", "戌"},
                                                {"亥", "卯", "未"}):
                                            _rel9w = ("三合局中人——"
                                                      "很合得来")
                                        elif CHONG.get(_uzw) == _tzw \
                                                or CHONG.get(_tzw) == _uzw:
                                            _rel9w = ("六冲属相——"
                                                      "容易顶牛，慢一点处")
                                        elif XIANG_HAI.get(_uzw) == _tzw \
                                                or XIANG_HAI.get(
                                                    _tzw) == _uzw:
                                            _rel9w = "相害——小磕碰多"
                                        elif XIANG_PO.get(_uzw) == _tzw \
                                                or XIANG_PO.get(
                                                    _tzw) == _uzw:
                                            _rel9w = "相破——损耗多"
                                        elif (_uzw, _tzw) in XING or \
                                                (_tzw, _uzw) in XING or \
                                                (_uzw == _tzw and _uzw in
                                                 "辰午酉亥"):
                                            _rel9w = "相刑——别硬顶"
                                    out.append(
                                        f"对你们：TA属{_tz9w}、"
                                        f"你属{_uz9}——{_rel9w}")
                                    _uz9 = None
                            if _uz9 is None:
                                pass
                            elif _uz9 == _cs9.get("chong_animal"):
                                out.append(
                                    f"对你：属{_uz9}——今天冲的就是"
                                    f"你的属相（{_czh9}），诸事宜缓")
                            elif _Z2A9.get(_lh9c) == _uz9:
                                out.append(
                                    f"对你：属{_uz9}——今天日支跟你是"
                                    "六合，反而旺你")
                            else:
                                out.append(
                                    f"对你：属{_uz9}——今天冲的是"
                                    f"属{_cs9['chong_animal']}，不冲你")
                # R4456c：点名属相对冲判定（不必档案；不带冲煞字
                # 的问句也发——「对属牛的好吗」全靠它）。
                if _qa9m and _cs9.get("chong_animal"):
                    _qa9 = _qa9m.group(1)
                    if _qa9 == _cs9["chong_animal"]:
                        out.append(
                            f"{_pfx}点名：今天正冲属{_qa9}"
                            f"（{_cs9.get('chong', '')}）——"
                            "大事缓一天")
                    else:
                        out.append(
                            f"{_pfx}点名：今天冲属"
                            f"{_cs9['chong_animal']}，"
                            f"属{_qa9}不犯冲")
                _pz9 = _hl9.get("pengzu") or {}
                if _pz9.get("gan_text") and any(
                        k in _n for k in ("彭祖", "百忌")):
                    out.append(
                        f"{_pfx}彭祖百忌：{_pz9['gan_text']}；"
                        f"{_pz9['zhi_text']}")
                _jc9 = _hl9.get("jianchu")
                if _jc9 and any(k in _n for k in
                                ("建除", "除日", "危日", "收日", "开日",
                                 "闭日", "执日", "破日", "成日", "平日",
                                 "定日", "满日", "建日")):
                    out.append(f"{_pfx}建除十二神：{_jc9}日")
                _fl9 = _hl9.get("day_flags") or []
                if any(k in _n for k in ("岁破", "日破", "月破", "四离",
                                         "四绝", "杨公", "受死", "日课")):
                    out.append(
                        f"{_pfx}日课：{'、'.join(_fl9) if _fl9 else '无大凶课'}")
            except Exception:
                pass
        # R4176：宜忌活事实——与日行卡同源（do/dont 人话行）；
        # 「今天适合搬家吗」给宜忌清单让她自己判断，比空手乱答强。
        if any(k in _n for k in ("宜什么", "忌什么", "宜忌", "适合做什么",
                                 "适合干啥", "适不适合", "该不该", "能不能做",
                                 "宜出行", "宜搬", "宜领", "宜结", "宜动土",
                                 "宜开", "宜装修", "忌出行", "忌搬",
                                 "忌动土", "忌开", "忌装修", "忌结",
                                 "适合搬", "适合领", "适合结婚", "适合出行",
                                 "适合开业", "适合动土", "适合装修",
                                 "适合表白", "适合做什么",
                                 # R4896j：「今天有什么禁忌/忌讳」
                                 # 问法同门出今日忌行。
                                 "有什么禁忌", "今日禁忌", "今天禁忌",
                                 "今天忌讳", "今日忌讳",
                                 "忌讳什么", "忌讳啥", "最忌讳",
                                 # R4916d：宜啥忌啥短问法。
                                 "宜啥", "忌啥", "宜干啥",
                                 "忌干啥")):
            try:
                # 与 daily() 同源：day_query 真宜忌 + _hl_spoken 白话行。
                _dq9 = huangli_mod.day_query(
                    datetime(_dd.year, _dd.month, _dd.day, 12))
                _dyi9, _dji9 = _dq9.get("yi") or [], _dq9.get("ji") or []
                if _dyi9 or _dji9:
                    out.append(
                        f"{_pfx}宜忌：宜 {_hl_spoken(_dyi9) or '—'}｜"
                        f"忌 {_hl_spoken(_dji9) or '—'}")
            except Exception:
                pass
        # R4903a：宜忌动词单问判定门——「开张/入宅/剃头/嫁娶」
        # 裸词查今日宜忌栏有没有这词（宜栏有/忌栏有/都没列）。
        # 同义词归并到黄历正字；「哪天X」式日档/宜日榜照答不冲突。
        _YJ9 = {
            "开市": ("开张", "开业", "开市", "试营业", "剪彩"),
            "动土": ("动土", "动工", "开工", "开工大吉"),
            "修造": ("修造", "装修", "翻修", "修缮", "改建"),
            "上梁": ("上梁",),
            "入宅": ("入宅", "搬家", "乔迁", "搬新家", "交房"),
            "嫁娶": ("嫁娶", "结婚", "领证", "办喜事", "办婚礼",
                     "成婚"),
            "纳采": ("纳采", "提亲", "下聘"),
            "订盟": ("订盟", "定亲", "订婚", "定婚"),
            "安床": ("安床",), "安门": ("安门",),
            "作灶": ("作灶", "安灶"),
            "安葬": ("安葬", "下葬", "落葬"),
            "立碑": ("立碑",), "破土": ("破土",),
            "修坟": ("修坟",), "入殓": ("入殓",),
            "移柩": ("移柩",),
            "祭祀": ("祭祀", "祭拜", "上坟", "扫墓"),
            "祈福": ("祈福", "求福", "拜神", "祷告"),
            "求嗣": ("求嗣", "求子"),
            "求医": ("求医", "看病", "问诊"),
            "理发": ("理发", "剃头", "剪头", "剪发"),
            "沐浴": ("沐浴", "洗澡"),
            "扫舍": ("扫舍", "大扫除", "扫房", "扫尘"),
            "栽种": ("栽种", "种树", "栽树", "种菜"),
            "纳畜": ("纳畜",), "捕捉": ("捕捉",),
            "畋猎": ("畋猎", "打猎"),
            "取渔": ("取渔", "打鱼", "捕鱼"),
            "放水": ("放水",), "开池": ("开池",),
            "造桥": ("造桥",), "结网": ("结网",),
            "冠笄": ("冠笄", "冠礼", "笄礼"),
            "纳婿": ("纳婿", "入赘"),
            "会亲友": ("会亲友",),
            "移徙": ("移徙", "迁徙"),
            "出行": ("出行", "远行", "出门远行"),
            "赴任": ("赴任", "上任"),
            "入学": ("入学",),
            "纳财": ("纳财", "进财"),
            "开仓": ("开仓",), "出货财": ("出货",),
            "造仓": ("造仓",),
            "挂匾": ("挂匾", "挂牌"),
            "塑绘": ("塑绘",), "谢土": ("谢土",),
            "拆卸": ("拆卸", "拆房", "拆旧"),
            "起基": ("起基", "打地基"),
            "定磉": ("定磉",),
            "竖柱": ("竖柱", "立柱"),
            "造庙": ("造庙",), "开厕": ("开厕",),
            "造畜稠": ("造畜稠", "修畜圈"),
            "出火": ("出火",),
            "归宁": ("归宁", "回娘家"),
            "裁衣": ("裁衣", "做衣服"),
            "冠带": ("冠带",),
            "酝酿": ("酝酿", "酿酒"),
            "平治道涂": ("平治道涂", "修路"),
            "整手足甲": ("整手足甲", "剪指甲"),
            "塞穴": ("塞穴", "堵洞"),
            "置产": ("置产", "买房", "看房", "置业"),
            "立券": ("立券", "签约", "签合同", "立契"),
            "词讼": ("词讼", "打官司", "告状", "诉讼", "起诉",
                     "立案", "仲裁", "开庭", "宣判", "报警",
                     "报案"),
            "交易": ("交易",)}
        # R4903d：无黄历正字的现代事——诚实说宜忌栏没这词。
        _YJ9X = ("提车", "买车", "过户", "租房", "上牌",
                 "验车", "年检", "审车", "挂牌照", "办手续")
        if (any(any(k in _n for k in _sy9)
                for _sy9 in _YJ9.values())
                or any(k in _n for k in _YJ9X)) \
                and not re.search(
                    r"(?:结婚吧|嫁给我|娶我|跟我结婚|和我结婚|"
                    r"你娶我|你嫁我)", _n) \
                and not re.search(
                    # R4919b：「蚂蚁搬家/屎壳郎搬家」是惯用语不是搬
                    # 家择日——搬家键在入宅同义词里会被顶发。
                    r"(?:蚂蚁|屎壳郎|蜗牛|蚯蚓|蜜蜂|燕子|"
                    r"大雁|候鸟|老鼠|黄鼠狼|乌龟|河狸|松鼠|"
                    r"松鼠|候鸟)搬家", _n) \
                and not re.search(
                    # R4919g：「哪天X/什么时候X/下个月X」是找日问
                    # 法——归 findday 层出宜日榜，不拿今天判定充
                    # 数。
                    r"哪天|哪日|何日|何时|几时|什么时候|"
                    r"啥时候|几号|几月|哪月|哪年|哪个月|"
                    r"哪一年|明年|来年|下个月|下月|下周|"
                    r"下个星期|这周|本周|这个星期|"
                    r"挑日子|选日子|择日|黄道吉日|良辰吉日|"
                    r"吉日榜|什么日子|啥日子|哪个日子|"
                    r"几日|啥时|哪一天|哪一日", _n) \
                and "太岁" not in _n:
            try:
                _dq9v = huangli_mod.day_query(
                    datetime(_dd.year, _dd.month, _dd.day, 12))
                _vy9 = _dq9v.get("yi") or []
                _vj9 = _dq9v.get("ji") or []
                _vd9 = []
                for _can9, _syn9 in _YJ9.items():
                    if not any(k in _n for k in _syn9):
                        continue
                    if any(_can9 in _w for _w in _vy9):
                        _vd9.append(f"「{_can9}」宜栏有")
                    elif any(_can9 in _w for _w in _vj9):
                        _vd9.append(
                            f"「{_can9}」忌栏有（这天别办）")
                    else:
                        _vd9.append(f"「{_can9}」宜忌栏都没列")
                for _xw9 in _YJ9X:
                    if _xw9 in _n:
                        _vd9.append(
                            f"「{_xw9}」黄历宜忌没这词")
                if _vd9:
                    out.append(f"{_pfx}宜忌判定："
                               + "；".join(_vd9[:3]))
            except Exception:
                pass
        # R4181：日档/幸运数/财神方位/吉时活事实——日档与日签卡同源
        # （bazi_calc + fortune_level），财神走 huangli_mod.caishen_fang，
        # 吉时走黄历小时辰吉凶表。
        if (any(k in _n for k in ("日子怎么样", "什么日子", "吉日", "大吉",
                                  # R4930b：口语变体——外层门同补，
                                  # 不补外层内层键到不了。
                                  "日子咋样", "日子咋", "今天日子",
                                  "今儿日子", "今天的日子", "日子可好",
                                  "凶日", "日子好不", "日子如何", "什么档",
                                  "吉利", "吉不", "利不利", "顺不顺",
                                  "顺利吗", "顺利不",
                                  "幸运数字", "幸运数", "财神方位",
                                  # R4536：「吉数/吉利数字」别名。
                                  "吉数", "吉利数字",
                                  # R4566c：吉祥/密码/号问法同路。
                                  "吉祥数字", "幸运密码", "幸运号",
                                  "财神在哪", "财神向哪", "吉时", "好时辰",
                                  # R4923：「凶时/几点凶/坏时辰」问法同门。
                                  "凶时", "几点凶", "坏时辰",
                                  "几点好", "几点吉"))
            # R4536i：月域问法走下面的月榜行，不拿今日档充数。
                and not any(k in _n for k in (
                    "本月", "这个月", "本个月",
                    # R4791b：「大吉大利」是吉祥话成语，不是问日档。
                    "大吉大利"))):
            try:
                if any(k in _n for k in ("幸运数字", "幸运数",
                                         "吉数", "吉利数字",
                                         "吉祥数字", "幸运密码",
                                         "幸运号")):
                    _lk9 = _lucky_for(_dd)
                    if _lk9.get("num"):
                        out.append(
                            f"{_pfx}幸运数字：{_lk9['num']}"
                            f"（开运色{_lk9.get('color', '')}）")
                # R4276 起：财神/方位问句统一走方向神块（喜神/福神/
                # 贵人/煞方一口袋+方向判定），这里不再单发财神行。
                if any(k in _n for k in ("吉时", "好时辰", "几点好",
                                         "几点吉")):
                    _hrs = huangli(_dd.isoformat()).get("hours") or []
                    _gs = [f"{h['branch']}时（{h['shen']}）"
                           for h in _hrs if h.get("ji")]
                    out.append(
                        f"{_pfx}吉时：{'、'.join(_gs) if _gs else '没排上'}")
                # R4923：凶时榜对称——黑道六神临时同一张表。
                if any(k in _n for k in ("凶时", "几点凶", "坏时辰")):
                    _hrs2 = huangli(_dd.isoformat()).get("hours") or []
                    _xs = [f"{h['branch']}时（{h['shen']}）"
                           for h in _hrs2 if not h.get("ji")]
                    out.append(
                        f"{_pfx}凶时：{'、'.join(_xs) if _xs else '没排上'}")
                # R4341b：点名时辰问（午时吉不吉）不发日档——归
                # R4341 的时辰判定答，别混层级。
                if any(k in _n for k in ("日子怎么样", "什么日子", "吉日",
                                         # R4930b：「今儿日子咋样/
                                         # 今天日子好不好」口语变体。
                                         "日子咋样", "日子咋",
                                         "今天日子", "今儿日子",
                                         "今天的日子", "日子可好",
                                         "大吉", "凶日", "日子好不",
                                         "日子如何", "什么档", "顺不顺",
                                         "顺利吗", "顺利不",
                                         "吉利", "吉不", "利不利")) \
                        and not re.search(
                            r"[子丑寅卯辰巳午未申酉戌亥]时", _n) \
                        and not re.search(
                            r"(?:开门|开工|开市|开业|开张|出行|"
                            r"新春|新年|今年|明年)大吉|大吉大利|"
                            # R4919a：溜之大吉/大吉签不是问日档。
                            r"溜之大吉|大吉签|抽到大吉|"
                            r"诸[事旦]大吉|开工利是|开张利是", _n):
                    _b9 = bazi_compute(_dd.year, _dd.month, _dd.day, 12, "男")
                    _lv9 = fortune_level(
                        bazi_calc(_b9, ask_date=_dd.isoformat()),
                        day=datetime(_dd.year, _dd.month, _dd.day, 12))
                    _lvh = {"吉": "吉日", "小吉": "小吉日",
                            "平": "平常日", "凶": "避雷日"}.get(_lv9, _lv9)
                    out.append(f"{_pfx}日档：{_lvh}")
            except Exception:
                pass
        # R4186：贵人属相活事实——与日签卡 noble/noble_liuhe 同源：
        # 天乙贵人（日干推）+ 日支六合合拍生肖。
        if any(k in _n for k in ("贵人", "帮我", "合伙", "合拍",
                                 "找谁", "搭伙")) \
                and not re.search(
                    r"帮我(?:抽|算|看|查|翻|测|起|找|买|点|记|选|"
                    r"挑|定|拿|带|做|写|念|约|订|叫|喊|问|想|"
                    # R4930d：帮我转给闺蜜/帮我干啥——动作动词
                    # 语境不是求贵人。
                    r"转|发|干|弄|办|存|删|改|换|退|装|关|"
                    r"下|保|邀|拉|评|说|讲|介|推|救)", _n) \
                and not any(k in _n for k in
                            ("转给", "发给", "转发", "发出去",
                             "分享", "传给", "传回")):
            try:
                _dt9 = datetime(_dd.year, _dd.month, _dd.day, 12)
                _gr9 = huangli_mod.guiren(_dt9)
                _dz9 = (huangli_mod.day_ganzhi(_dt9) or ["", ""])[1]
                _lh9 = LIU_HE.get(_dz9, "")
                _an = {"子": "鼠", "丑": "牛", "寅": "虎", "卯": "兔",
                       "辰": "龙", "巳": "蛇", "午": "马", "未": "羊",
                       "申": "猴", "酉": "鸡", "戌": "狗", "亥": "猪"}
                _gra = "、".join(
                    f"属{_an.get(z, z)}" for z in _gr9)
                if _gra or _lh9:
                    out.append(
                        f"{_pfx}贵人：{_gra or '—'}"
                        + (f"，合拍属{_an.get(_lh9, _lh9)}"
                           if _lh9 else ""))
            except Exception:
                pass
        # R4191：日干支/日干五行活事实——与黄历卡 ganzhi_day_cn 同源。
        # R4246b：「我属什么/我五行缺什么」是问人不问日——人称词在句
        # 就跳过（profile_facts 档已给生肖/日主五行），别拿日干支充数。
        if any(k in _n for k in ("五行", "干支", "属什么", "纳音",
                                 "天干地支", "什么日")) \
                and "五行并下" not in _n \
                and not any(k in _n for k in (
                    "我属", "我什么命", "我五行", "TA属", "ta属", "他属",
                    "她属", "俺属", "对象属", "老公属", "老婆属",
                    "男朋友属", "女朋友属", "TA的五行", "TA什么命",
                    # R4451：的/裸写变体——「TA五行/我的五行/他的
                    # 五行」照样是问人，别发日干支。
                    "TA五行", "ta五行", "我的五行", "他的五行",
                    "她的五行", "对象的五行", "俺的五行",
                    # R4396b：「我什么日主/TA的日柱/我的天干地支」
                    # 是问人八字柱——归 R4396 个人柱答，别发日干支。
                    "日主", "日柱", "年柱", "月柱", "时柱", "三柱",
                    "四柱", "八字", "我的天干地支", "TA的天干地支",
                    "ta的天干地支", "他的天干地支", "她的天干地支",
                    "年属", "属什么年", "什么年", "岁次", "干支年",
                    # R4906g：家属/宠物/小满本人「X属什么」
                    # 是问人问物——不发今日日干支。
                    "你属", "您属", "猫属", "狗属", "宠物属",
                    "妈妈属", "爸爸属", "女儿属", "儿子属",
                    "孩子属", "娃属", "婆婆属", "公公属",
                    "奶奶属", "爷爷属", "姥姥属", "姥爷属",
                    "闺蜜属", "室友属", "同事属", "兄弟属",
                    "姐妹属", "媳妇属", "父母属", "亲家属",
                    "家人属", "舅属", "叔属", "姨属", "姑属",
                    "侄属", "外甥属", "妯娌属", "连襟属")) \
                and not re.search(
                    r"(?:19|20)\d\d\s*年?\s*属|"
                    r"[\d一二两三四五六七八九十]{1,4}岁.{0,5}属",
                    _n):
            try:
                _gd9 = huangli_mod.day_ganzhi(
                    datetime(_dd.year, _dd.month, _dd.day, 12))
                _g9, _z9 = _gd9[0], _gd9[1]
                _wx9 = {"甲": "木", "乙": "木", "丙": "火", "丁": "火",
                        "戊": "土", "己": "土", "庚": "金", "辛": "金",
                        "壬": "水", "癸": "水"}
                out.append(
                    f"{_pfx}日干支：{_g9}{_z9}日"
                    f"（日干{_g9}属{_wx9.get(_g9, '')}）")
            except Exception:
                pass
        # R4286：属相配对活事实——六合/三合/六冲/六害/相刑/相破
        # 表上判定。三种问法：
        # ①点两名「我属马他属鼠合不合」→ 两属相判定；
        # ②「我们属相合吗」→ 我+TA 生辰各出一属相再判；
        # ③「我适合找什么属相」→ 个人六合/三合/六冲名单。
        if not any(k in _n for k in ("属什么", "几几年属")) and (
                len(re.findall(
                    r"属[鼠牛虎兔龙蛇马羊猴鸡狗猪]", _n)) >= 2
                or re.search(
                    r"[鼠牛虎兔龙蛇马羊猴鸡狗猪]{2}"
                    r"(?:相冲|相合|相克|相刑|相害|相破|相配|"
                    r"合不合|不合|犯冲)", _n)
                # R4891a2：「都属龙/也属龙/同是属龙」自相问放行。
                or re.search(
                    r"(?:都|也|同是|俩)属[鼠牛虎兔龙蛇马羊猴鸡狗猪]",
                    _n)
                or (any(k in _n for k in ("属相", "生肖"))
                    and any(k in _n for k in
                            ("合", "配", "婚配", "般配", "相冲", "相克",
                             "相刑", "相害", "相破", "犯冲", "找", "适合",
                             "不合适", "相合", "不合")))):
            try:
                _SXz = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                _ZH9 = "子丑寅卯辰巳午未申酉戌亥"
                _A2Z9 = {_SXz[i]: _ZH9[i] for i in range(12)}
                _Z2A9z = {_ZH9[i]: _SXz[i] for i in range(12)}
                _SH9 = [{"申", "子", "辰"}, {"巳", "酉", "丑"},
                        {"寅", "午", "戌"}, {"亥", "卯", "未"}]

                def _sxv9(za: str, zb: str) -> str:
                    """两生肖判定行（白话，六合>三合>冲>刑害破>平常）。"""
                    if za == zb:
                        return "同属相：不算合也不犯冲，看性格磨合"
                    if LIU_HE.get(_A2Z9[za]) == _A2Z9[zb]:
                        return "六合：属相里最合的一对"
                    if any(za in g and zb in g for g in
                           ({_Z2A9z[z] for z in s} for s in _SH9)):
                        return "三合：很合的一组"
                    if CHONG.get(_A2Z9[za]) == _A2Z9[zb]:
                        return "六冲：属相里最冲的一对，多磨合"
                    if ((_A2Z9[za], _A2Z9[zb]) in XING
                            or (_A2Z9[zb], _A2Z9[za]) in XING):
                        return "相刑：有些磕绊，说话留点软"
                    if XIANG_HAI.get(_A2Z9[za]) == _A2Z9[zb]:
                        return "六害：容易互相误会，多把话说明"
                    if XIANG_PO.get(_A2Z9[za]) == _A2Z9[zb]:
                        return "相破：小有摩擦，别计较小节"
                    return "不冲不合：平常配，看两个人怎么处"

                def _sx_of9(_mk) -> str:
                    _lz9 = lunar.solar_to_lunar(
                        int(_mk.group(1)), int(_mk.group(2)),
                        int(_mk.group(3)))
                    return _SXz[_ZH9.index(
                        _lz9.get("ganzhi_year", "  ")[1])]

                # 句内点名两属相：先收「属X」点名（保序），不足再
                # 收「X和Y/X跟Y」连词对——「马虎」这类连字不判。
                _named9 = re.findall(
                    r"属([鼠牛虎兔龙蛇马羊猴鸡狗猪])", _n)
                if len(_named9) < 2:
                    _cn9 = re.search(
                        r"([鼠牛虎兔龙蛇马羊猴鸡狗猪])"
                        r"[和跟与配×、]"
                        r"([鼠牛虎兔龙蛇马羊猴鸡狗猪])", _n)
                    if not _cn9:
                        # 「龙虎相冲」连写式：两生肖贴一起后跟判词。
                        _cn9 = re.search(
                            r"([鼠牛虎兔龙蛇马羊猴鸡狗猪])"
                            r"([鼠牛虎兔龙蛇马羊猴鸡狗猪])"
                            r"(?:相冲|相合|相克|相刑|相害|相破|相配|"
                            r"合不合|不合|犯冲)", _n)
                    if _cn9:
                        _named9 = [_cn9.group(1), _cn9.group(2)]
                _me9 = None
                _mm9 = re.search(
                    r"[我俺].{0,2}属([鼠牛虎兔龙蛇马羊猴鸡狗猪])", _n)
                if _mm9:
                    _me9 = _mm9.group(1)
                _pair9 = None
                if _me9:
                    _oth9 = [c for c in _named9 if c != _me9]
                    if _oth9:
                        _pair9 = (_me9, _oth9[0])
                    elif len(_named9) >= 2 and _named9[0] == _me9 \
                            and _named9[1] == _me9:
                        _pair9 = (_me9, _me9)
                elif len(_named9) >= 2:
                    _pair9 = (_named9[0], _named9[1])
                # R4891a：「都属龙/也属龙」自相问——两人同一属相
                # 也出判定（辰午酉亥老话自刑）。
                elif _named9 and ("都属" in _n or "也属" in _n
                                  or "同是属" in _n):
                    _pair9 = (_named9[0], _named9[0])
                # 「我们属相合吗/属相合不合」：档案里我+TA 生日各出
                # 一属相（前提句里没点名两个属相）。
                if _pair9 is None and facts:
                    _my9 = next(
                        (_BIRTHDAY_FACT_RE.match(str(_x).strip())
                         for _x in facts
                         if _BIRTHDAY_FACT_RE.match(str(_x).strip())),
                        None)
                    _ta9 = next(
                        (_BIRTHDAY_PARTNER_RE.match(str(_x).strip())
                         for _x in facts
                         if _BIRTHDAY_PARTNER_RE.match(str(_x).strip())),
                        None)
                    # 「合不合适」这类泛问前提得句里真有属相词——
                    # 「马虎了事合不合适」不能当生肖对判。
                    if _my9 and _ta9 and len(_named9) < 2 \
                            and "属" in _n \
                            and not any(k in _n for k in (
                                "找", "适合", "婚配", "配什么",
                                "配我", "合拍属相", "什么属相",
                                "克表", "配表", "婚表", "冲表",
                                "合表")):
                        _pair9 = (_sx_of9(_my9), _sx_of9(_ta9))
                if _pair9:
                    out.append(
                        f"属{_pair9[0]}×属{_pair9[1]}："
                        f"{_sxv9(_pair9[0], _pair9[1])}")
                elif any(k in _n for k in
                         ("相克表", "婚配表", "配对表", "合婚表",
                          "相冲表", "相合表", "属相表")):
                    # 「属相相克表」要的是通用表——六冲+六合对全列。
                    out.append(
                        "属相六冲对：鼠×马、牛×羊、虎×猴、"
                        "兔×鸡、龙×狗、蛇×猪")
                    out.append(
                        "属相六合对：鼠×牛、虎×猪、兔×狗、"
                        "龙×鸡、蛇×猴、马×羊")
                elif any(k in _n for k in
                         ("找", "适合", "婚配", "配什么", "配我",
                          "合拍属相", "跟什么属相", "什么属相配",
                          "相合属相")):
                    # 开放问：本人属相（句内点名或档案生日）→ 名单。
                    _self9 = _me9
                    if not _self9:
                        _fs9 = next(
                            (c for c in _SXz if c in _n), None)
                        _self9 = _fs9
                    if not _self9 and facts:
                        _my9b = next(
                            (_BIRTHDAY_FACT_RE.match(str(_x).strip())
                             for _x in facts
                             if _BIRTHDAY_FACT_RE.match(
                                     str(_x).strip())),
                            None)
                        if _my9b:
                            _self9 = _sx_of9(_my9b)
                    if _self9:
                        _z9 = _A2Z9[_self9]
                        _lh9 = _Z2A9z.get(LIU_HE.get(_z9, ""), "")
                        _grp9 = next(
                            (s for s in _SH9 if _z9 in s), set())
                        _san9 = [_Z2A9z[z] for z in _grp9
                                 if z != _z9]
                        _ch9 = _Z2A9z.get(CHONG.get(_z9, ""), "")
                        _best9 = ([_lh9] if _lh9 else []) + _san9
                        out.append(
                            f"属{_self9}的合拍属相：最合"
                            f"{'、'.join('属' + a for a in _best9)}"
                            + (f"，最冲属{_ch9}" if _ch9 else ""))
            except Exception:
                pass
        # R4206：合拍日支信号——已存 CP 时问「我们合拍吗/跟TA合不合」
        # 给当日日支信号（与合拍页 _sig 同式：今日日支 vs 双方日支
        # 的合/冲/半合/害/刑/破；分数要全盘，这里给感受标签）。
        if any(k in _n for k in ("合拍指数", "合拍吗", "合不合",
                                 "我们合", "我俩", "跟TA", "跟ta",
                                 "跟对象", "和对象", "跟另一半",
                                 # R4591e：配不配/般配问法同门——
                                 # 双人日支信号只在双生日在档时发。
                                 "我们配吗", "我俩配吗", "配不配",
                                 "般配", "我们般配", "我们合适吗",
                                 "我俩合适", "我们合适不",
                                 "合得来吗", "合不来吗")):
            try:
                _ub9 = _pb9 = None
                for _pf9 in facts or []:
                    _m9 = _BIRTHDAY_FACT_RE.match(str(_pf9).strip())
                    _p9 = _BIRTHDAY_PARTNER_RE.match(str(_pf9).strip())
                    if _m9:
                        _ub9 = (int(_m9.group(1)), int(_m9.group(2)),
                                int(_m9.group(3)))
                    elif _p9:
                        _pb9 = (int(_p9.group(1)), int(_p9.group(2)),
                                int(_p9.group(3)))
                if _ub9 and _pb9:
                    _tz9 = _bazi_day_ganzhi(
                        datetime(_dd.year, _dd.month, _dd.day))[0][1]
                    _uz9 = _bazi_day_ganzhi(datetime(*_ub9))[0][1]
                    _pz9 = _bazi_day_ganzhi(datetime(*_pb9))[0][1]

                    def _sg9(dz):
                        if hehun_mod.SIX_COMBINE.get(_tz9) == dz:
                            return "合"
                        if hehun_mod.SIX_CLASH.get(_tz9) == dz:
                            return "冲"
                        if hehun_mod.half_combine(_tz9, dz):
                            return "半合"
                        if hehun_mod.is_harm(_tz9, dz):
                            return "害"
                        if hehun_mod.is_xing(_tz9, dz):
                            return "刑"
                        if hehun_mod.is_break(_tz9, dz):
                            return "破"
                        return ""

                    _sigs = [_sg9(_uz9), _sg9(_pz9)]
                    _tag9 = ""
                    if "冲" in _sigs:
                        _tag9 = "今天你们容易顶起来，别翻旧账"
                    elif "合" in _sigs:
                        _tag9 = "今天你们格外对味，适合把话说开"
                    elif "半合" in _sigs:
                        _tag9 = "今天你们慢慢对味，适合一起做点小计划"
                    elif "害" in _sigs or "刑" in _sigs or "破" in _sigs:
                        _tag9 = "今天你们容易有小别扭，多点耐心就好"
                    else:
                        _tag9 = "今天你们信号平平，正常过就好"
                    out.append(f"{_pfx}合拍信号：{_tag9}")
            except Exception:
                pass
        # R4211：个人能量/十神行——存了生日的人问「我今天怎么样/
        # 我的运势/今天能量」给 daily(bday=) 的 personal 真行
        # （日主×十神日 + 电量分 + 盘冲合），与能量卡同源。
        if any(k in _n for k in ("我的运势", "我今天怎么样", "我今天如何",
                                 "今天能量", "我的能量", "今天电量",
                                 "我今天适合", "我今天的运势", "我运势",
                                 "我明天怎么样", "我明天运势",
                                 "明天的运势", "明天能量", "我后天",
                                 "TA今天", "ta今天", "TA的运势",
                                 "TA今天怎么样", "TA今天运气",
                                 "他今天", "她今天", "对象今天",
                                 # R4431c：TA 电量/十神日补键。
                                 "TA的电量", "TA电量", "ta电量",
                                 "他的电量", "她的电量", "TA的状态",
                                 "TA的十神日", "TA明天电量",
                                 # R4461e：「倒霉/走背运/运气差/今天
                                 # 不顺」情绪句也给真值打底。
                                 "倒霉", "走背运", "运气差",
                                 "最近不顺", "今天不顺", "水逆",
                                 # R4756b：运势口话族同门——走运/点背/
                                 # 旺运都给十神日真值打底。
                                 "走运", "不走运", "点背", "霉运",
                                 "旺运", "助运", "时运", "运数",
                                 "今天怎么样", "今天好不好")):
            try:
                # R4381b：TA 人称同链——「TA今天怎么样」取 TA 生日
                # 的 personal 行，称呼换 TA。
                _ta10 = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象"))
                _re10 = (_BIRTHDAY_PARTNER_RE if _ta10
                         else _BIRTHDAY_FACT_RE)
                _who10 = "TA" if _ta10 else "你"
                _ub10 = None
                for _pf10 in facts or []:
                    _m10 = _re10.match(str(_pf10).strip())
                    if _m10:
                        _ub10 = (int(_m10.group(1)), int(_m10.group(2)),
                                 int(_m10.group(3)))
                        break
                if _ub10:
                    _per = daily(_dd.isoformat(),
                                 bday="{:04d}-{:02d}-{:02d}".format(
                                     *_ub10)).get("personal") or {}
                    _eg = _per.get("energy") or {}
                    # 判词模板写死「你的…」，TA 问法换成 TA。
                    def _w10(s: str) -> str:
                        return (s or "").replace(
                            "你的日主", "TA的日主").replace(
                            "今天是你的", "今天是TA的").replace(
                            "你的日支", "TA的日支").replace(
                            "你的", "TA的") if _ta10 else (s or "")
                    if _per.get("line"):
                        out.append(
                            f"{_pfx}{_who10}的十神日："
                            f"{_w10(_per['line'])}")
                    if _eg.get("line"):
                        out.append(
                            f"{_pfx}{_who10}的电量："
                            f"{_w10(_eg['line'])}"
                            + (f"（{_eg.get('score')}/100）"
                               if _eg.get("score") is not None else ""))
                    _mn = _per.get("mine") or {}
                    if _mn.get("line") and _mn.get("tone") != "flat":
                        out.append(
                            f"{_pfx}{_who10}的盘：{_w10(_mn['line'])}")
            except Exception:
                pass
        # R4226：今日牌问句——与卡面「🃏 今日牌」同源（daily 确定性
        # 日 seed，同日全站同一张大阿卡纳）。
        if any(k in _n for k in ("塔罗", "日签", "今日牌", "每日一牌",
                                 "的牌", "抽到什么牌", "抽什么牌")) \
                and not re.search(
                    r"(几张|多少张|怎么玩|怎么学|入门|历史|起源|"
                    r"准吗|能信|教程|原理|牌阵|的书|塔罗书|塔罗师|"
                    r"海报)", _n):
            try:
                _dc9 = daily(_dd.isoformat()).get("daily_card") or {}
                if _dc9.get("name"):
                    out.append(
                        f"{_pfx}塔罗牌：{_dc9['name']}"
                        f"（{'正位' if _dc9['upright'] else '逆位'}）"
                        f"——{_dc9.get('keywords') or ''}；"
                        f"{_dc9.get('meaning') or ''}")
            except Exception:
                pass
        # R4236：「现在几点/几点了」——中国时区时钟真值。
        # R4736c：「美国/纽约现在几点」不是问本地钟——时差门
        # 接管，报本地钟是错答（外国词从本门排除）。
        if (any(k in _n for k in ("几点了", "几点钟", "现在几点",
                                  "现在时间", "什么时候了",
                                  "上午还是下午", "早上还是晚上",
                                  # R4716c：北京时间≡现在——铺子的钟
                                  # 就是中国时区。
                                  "北京时间", "中国时间", "国内几点"))
                and not any(k in _n for k in (
                    "美国", "纽约", "伦敦", "巴黎", "东京", "首尔",
                    "悉尼", "洛杉矶", "柏林", "国外", "外国", "时差",
                    "那边", "当地"))):
            try:
                _now9 = now or _now_cn()
                out.append(
                    f"现在：{_now9.hour}点{_now9.minute:02d}分"
                    f"（{_d.month}月{_d.day}日）")
            except Exception:
                pass
        # R4256：「现在什么时辰/子时到了吗」——十二时辰可真算：
        # 点映射（子 23-1 / 丑 1-3 / 寅 3-5 / 卯 5-7 / 辰 7-9 /
        # 巳 9-11 / 午 11-13 / 未 13-15 / 申 15-17 / 酉 17-19 /
        # 戌 19-21 / 亥 21-23），问「X时到了吗」点名时给还差几小时。
        # R4886a：「午时三刻」是问老话行刑点不是现在。
        if any(k in _n for k in ("时辰", "子时", "丑时", "寅时",
                                 "卯时", "辰时", "巳时", "午时",
                                 "未时", "申时", "酉时", "戌时",
                                 "亥时")) \
                and "午时三刻" not in _n:
            try:
                _now9 = now or _now_cn()
                _SH9 = "子丑寅卯辰巳午未申酉戌亥"
                _h9 = _now9.hour
                _sh9 = _SH9[((_h9 + 1) // 2) % 12]
                _sw9 = f"{(2 * ((_h9 + 1) // 2) - 1) % 24}点到" \
                       f"{(2 * ((_h9 + 1) // 2) + 1) % 24}点"
                # R4711a：三种语境分流——
                # ① 点名时辰+定义问法（「子时是什么/几点算子时」）→
                #    出区间白话不再报当前时辰；
                # ② 档案语境（「我的时辰/改时辰/我几点生」）→ 让位给
                #    下方档案回声/指引门；
                # ③ 其余照旧报现在什么时辰。
                _named9 = [s for s in _SH9 if f"{s}时" in _n]
                _def9 = any(k in _n for k in
                            ("是什么", "什么是", "是几点", "几点算",
                             "啥意思", "几点到几点", "几点开始",
                             "几点钟", "是啥时候", "指几点"))
                _prof9 = any(k in _n for k in
                             ("我的时辰", "我时辰", "改时辰", "忘记时辰",
                              "不记得", "填错", "几点生", "我是几点",
                              "时辰能改", "能改时辰",
                              "算哪天", "算次日", "算明天", "算当天"))
                # R4711e：显式点数反查——「晚上11点算什么时辰」
                # 出那个点的时辰名，不报现在。
                _hm9 = re.search(r"(\d{1,2})\s*点", _n)
                _hask9 = _hm9 and int(_hm9.group(1)) <= 23 and any(
                    k in _n for k in ("什么时辰", "啥时辰", "算",
                                      "哪个时辰", "几时"))
                if _named9 and _def9:
                    out.append(
                        "老话时辰白话：" + "，".join(
                            f"{_s}时≈{(2 * _SH9.index(_s) - 1) % 24}点到"
                            f"{(2 * _SH9.index(_s) + 1) % 24}点"
                            for _s in _named9)
                        + "（晚 11 点后老话算次日）")
                elif _prof9:
                    pass
                elif _hask9:
                    _eh9 = int(_hm9.group(1))
                    # R4711g：口语 PM 折算——「下午3点/晚上11点」
                    # 是 15/23 点不是 3/11 点。「晚」单字只在 6–11 点
                    # 档折算（「夜里2点」是凌晨不是 14 点）。
                    if _eh9 < 12 and (any(k in _n for k in
                                          ("下午", "晚上", "傍晚", "天黑"))
                                      or ("晚" in _n and _eh9 >= 6)):
                        _eh9 += 12
                    _eb9 = _SH9[((_eh9 + 1) // 2) % 12]
                    out.append(
                        f"{_eh9}点≈{_eb9}时（"
                        f"{(2 * ((_eh9 + 1) // 2) - 1) % 24}点到"
                        f"{(2 * ((_eh9 + 1) // 2) + 1) % 24}点）")
                else:
                    _ask9 = next(
                        (_s for _s in _SH9
                         if f"{_s}时" in _n and _s != _sh9),
                        None)
                    _vd9 = ""
                    if _ask9 and any(k in _n for k in
                                     ("到了吗", "到没", "来了吗", "过了吗",
                                      "几点到", "几点是")):
                        _ia9 = _SH9.index(_ask9)
                        _st9 = (2 * _ia9 - 1) % 24
                        _gap9 = (_st9 - _h9) % 24
                        _vd9 = (f"；{_ask9}时（{_st9}点起）"
                                f"还有{_gap9}小时"
                                if _gap9 else f"；{_ask9}时马上")
                    out.append(
                        f"现在：{_sh9}时（{_sw9}）{_vd9}")
            except Exception:
                pass
        # R4711b：时辰档案回声——「我的时辰/我几点生的」报档案值，
        # 没记明说+指路（称骨/排盘都要时辰）。
        if any(k in _n for k in ("我的时辰", "我时辰", "我几点生",
                                 "几点生的", "我是几点", "几点出生",
                                 "时辰不记得", "不知道几点")) and \
                not any(k in _n for k in
                        ("现在", "几点了", "几点钟", "几点了")):
            _hf = None
            for _cf in facts or []:
                _m9h = re.match(r"^时辰：(\d{1,2})", str(_cf).strip())
                if _m9h and int(_m9h.group(1)) <= 23:
                    _hf = int(_m9h.group(1))
            if _hf is not None:
                _SHH = "子丑寅卯辰巳午未申酉戌亥"
                _bhh = _SHH[((_hf + 1) // 2) % 12]
                out.append(
                    f"你记的时辰：{_bhh}时（{_hf}点）——"
                    "档案卡点「改」能改")
            else:
                out.append(
                    "档案里没记时辰——首页「我的小档案」卡点「改」"
                    "补上，称骨、排盘都要它")
        # R4711c：跨日口径——「11点算当天还是第二天/24点算哪天」
        # 给晚子时定式（与称骨/排盘同口径）。
        if any(k in _n for k in ("算哪天", "算次日", "算明天", "算当天")) and \
                any(k in _n for k in ("点", "时辰", "凌晨", "半夜", "晚上")):
            out.append(
                "老规矩是晚 11 点（子时头）后算次日——铺子里称骨、"
                "排盘都照这个数")
        # R4291：时间坐标族——ISO 周数/下周日期段/当月天数/闰年/
        # 任意日星期反查（M月D日星期几）。
        if any(k in _n for k in ("第几周", "几周了", "周数",
                                 "下周哪", "下周是", "这个月几",
                                 "这个月有", "这个月还有",
                                 "这个月过了", "这个月剩",
                                 "今年有", "今年多少天", "闰年",
                                 "几天", "多少天", "星期几",
                                 "礼拜几", "是周几", "是星期",
                                 # R4911a：「下个月几号/这个月还剩
                                 # 几天」同月域坐标。
                                 "下个月", "下月", "这个月几号")) and \
                (not any(k in _n for k in
                        ("还有几天", "剩几天", "过几天", "几天后",
                         "今天星期", "明天星期", "昨天星期"))
                 or "这个月" in _n or "本月" in _n
                 or "下个月" in _n or "下月" in _n):
            try:
                import calendar as _cal9
                _ISO9 = _d.isocalendar()
                if any(k in _n for k in ("第几周", "几周了", "周数")):
                    _w9 = _ISO9[1]
                    _ws9 = _d - timedelta(days=_d.weekday())
                    _we9 = _ws9 + timedelta(days=6)
                    out.append(
                        f"本周：今年第{_w9}周"
                        f"（{_ws9.month}月{_ws9.day}日周一到"
                        f"{_we9.month}月{_we9.day}日周日）")
                if "下周" in _n:
                    _nx9 = _d - timedelta(days=_d.weekday()) \
                        + timedelta(days=7)
                    _ne9 = _nx9 + timedelta(days=6)
                    out.append(
                        f"下周：{_nx9.month}月{_nx9.day}日"
                        f"（周一）到{_ne9.month}月{_ne9.day}日"
                        "（周日）")
                _mmq9 = re.search(r"(\d{1,2})月", _n)
                _qm9v = int(_mmq9.group(1)) if _mmq9 else None
                if _qm9v is None:
                    # 中文数字月：十月/腊月/正月/十一月
                    _mcn9 = re.search(
                        r"(十一|十二|十|腊|正|[一二三四五六七八九])月",
                        _n)
                    if _mcn9:
                        _CM9 = {"正": 1, "一": 1, "二": 2, "三": 3,
                                "四": 4, "五": 5, "六": 6, "七": 7,
                                "八": 8, "九": 9, "十": 10,
                                "十一": 11, "十二": 12, "腊": 12}
                        _qm9v = _CM9.get(_mcn9.group(1))
                _wkq9 = any(k in _n for k in
                            ("星期几", "礼拜几", "是周几", "是星期"))
                if "下个月" in _n or "下月" in _n:
                    _nm9 = (_d.year, _d.month + 1) if _d.month < 12 \
                        else (_d.year + 1, 1)
                    _nd9 = _cal9.monthrange(*_nm9)[1]
                    out.append(
                        f"下个月：{_nm9[0]}年{_nm9[1]}月"
                        f"（1日到{_nd9}日，共{_nd9}天）")
                elif "这个月" in _n or (_qm9v and not _wkq9):
                    if _qm9v and "这个月" not in _n:
                        if 1 <= _qm9v <= 12:
                            _qy9 = _d.year + 1 if "明年" in _n \
                                else _d.year + (
                                    1 if _qm9v < _d.month else 0)
                            out.append(
                                f"{_qy9}年{_qm9v}月：共"
                                f"{_cal9.monthrange(_qy9, _qm9v)[1]}天")
                    else:
                        _dim9 = _cal9.monthrange(
                            _d.year, _d.month)[1]
                        out.append(
                            f"这个月：{_d.month}月共{_dim9}天，"
                            f"过了{_d.day - 1}天，"
                            f"还剩{_dim9 - _d.day}天")
                # 任意日星期反查：「11月1日星期几/12月25号是周几」。
                if _wkq9:
                    _wd9 = re.search(
                        r"(?:(\d{4})年)?(\d{1,2})月"
                        r"(\d{1,2})[日号]", _n)
                    if _wd9:
                        _wy9 = int(_wd9.group(1)) if _wd9.group(1) \
                            else _d.year + (1 if (
                                int(_wd9.group(2)),
                                int(_wd9.group(3))) < (
                                    _d.month, _d.day) else 0)
                        try:
                            _wd9d = date(_wy9, int(_wd9.group(2)),
                                         int(_wd9.group(3)))
                            out.append(
                                f"{_wd9d.month}月{_wd9d.day}日："
                                f"星期{'一二三四五六日'[_wd9d.weekday()]}"
                                f"（{_wy9}年，"
                                f"{'还有' + str((_wd9d - _d).days) + '天' if _wd9d >= _d else '已过' + str((_d - _wd9d).days) + '天'}）")
                        except ValueError:
                            pass
                if "今年" in _n or "闰年" in _n or "第几天" in _n:
                    _yy9 = _d.year + (1 if "明年" in _n else 0)
                    _lp9 = _cal9.isleap(_yy9)
                    _diy9 = _dd.timetuple().tm_yday
                    _tot9 = 366 if _lp9 else 365
                    if "第几天" in _n and "今年" not in _n \
                            and "闰年" not in _n:
                        out.append(
                            f"今天是今年第{_d.timetuple().tm_yday}天")
                    else:
                        out.append(
                            f"{'明年' if _yy9 != _d.year else '今年'}："
                            f"{_yy9}年{'是闰年' if _lp9 else '是平年'}"
                            f"（{_tot9}天）"
                            + (f"，今天是第{_diy9}天"
                               if _yy9 == _d.year else ""))
            except Exception:
                pass
        # R4296：年干支/生肖年问——「今年什么年/明年属什么/
        # 2027年是羊年吗/今年是不是蛇年」全真值（农历年界）。
        if (any(k in _n for k in ("什么年", "属什么年", "什么生肖年",
                                 "年属", "是鼠年", "是牛年", "是虎年",
                                 "是兔年", "是龙年", "是蛇年", "是马年",
                                 "是羊年", "是猴年", "是鸡年", "是狗年",
                                 "是猪年", "干支年", "岁次")) or \
                re.search(r"((?:19|20)\d\d|明|今|后|去|前)年.{0,4}"
                          r"(属|是|什么|啥)", _n) or \
                re.search(r"(?:19|20)\d\d年?[^年]{0,5}属", _n)) \
                and not re.search(r"[那哪]一?年", _n):
            try:
                _yq9 = None
                _ym9 = re.search(r"((?:19|20)\d\d)年?", _n)
                if _ym9:
                    _yq9 = int(_ym9.group(1))
                elif "明年" in _n:
                    _yq9 = _d.year + 1
                elif "后年" in _n:
                    _yq9 = _d.year + 2
                elif "去年" in _n or "前年" in _n:
                    _yq9 = _d.year - (2 if "前年" in _n else 1)
                elif "今年" in _n or "什么年" in _n \
                        or "岁次" in _n or "年属" in _n:
                    _yq9 = _d.year
                if _yq9:
                    # 年中取农历年干支（春节界与跨年误差免谈）。
                    _ly9 = lunar.solar_to_lunar(_yq9, 7, 1)
                    _gy9 = _ly9.get("ganzhi_year", "  ")
                    _sy9 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"[
                        "子丑寅卯辰巳午未申酉戌亥".index(_gy9[1])]
                    _tag9 = "今年" if _yq9 == _d.year else (
                        "明年" if _yq9 == _d.year + 1 else
                        "后年" if _yq9 == _d.year + 2 else
                        "去年" if _yq9 == _d.year - 1 else
                        "前年" if _yq9 == _d.year - 2 else f"{_yq9}年")
                    _vy9 = f"{_tag9}：{_gy9}年，属{_sy9}年"
                    _ck9 = re.search(
                        r"是([鼠牛虎兔龙蛇马羊猴鸡狗猪])年", _n)
                    if _ck9:
                        _vy9 += (f"，{'对' if _ck9.group(1) == _sy9 else '不是'}"
                                 f"（是{_sy9}年）")
                    out.append(_vy9)
            except Exception:
                pass
        # R4930e：两位数/中文两位数年号属相——「88年属啥/
        # 九零年生的属啥/零零后属啥的多」世纪规则归位
        #（≤29→2000s，否则 1900s）；「X零后」报整代属相段。
        _m2y = re.search(
            r"(?<!\d)(\d{2})年[^年]{0,5}(?:属|生肖|什么年|啥年)|"
            r"([零一二三四五六七八九]{2})年[^年]{0,5}"
            r"(?:属|生肖|什么年|啥年)|"
            r"(?<!\d)(\d{2})后[^后]{0,4}(?:属|生肖)|"
            r"([零一二三四五六七八九]{2})后[^后]{0,4}(?:属|生肖)", _n)
        if _m2y:
            try:
                _ANZ = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                _ZBZ = "子丑寅卯辰巳午未申酉戌亥"
                _CNY = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3,
                        "四": 4, "五": 5, "六": 6, "七": 7, "八": 8,
                        "九": 9}
                _y2 = None
                _cohort = False
                for _gi2, _gv2 in enumerate(_m2y.groups()):
                    if _gv2:
                        _cohort = _gi2 >= 2
                        _y2 = (int(_gv2) if _gv2.isdigit()
                               else int("".join(str(_CNY[c])
                                                for c in _gv2)))
                        break
                if _y2 is not None:
                    _y2 += 2000 if _y2 <= 29 else 1900
                    if _cohort:
                        _g02 = lunar.solar_to_lunar(
                            _y2, 7, 1).get("ganzhi_year", "  ")
                        _g92 = lunar.solar_to_lunar(
                            _y2 + 9, 7, 1).get("ganzhi_year", "  ")
                        out.append(
                            f"{_y2 % 100:02d}后（{_y2}-"
                            f"{_y2 + 9}年生）：{_y2}年{_g02}"
                            f"（属{_ANZ[_ZBZ.index(_g02[1])]}）起到"
                            f"{_y2 + 9}年{_g92}"
                            f"（属{_ANZ[_ZBZ.index(_g92[1])]}）止")
                    else:
                        _gy2 = lunar.solar_to_lunar(
                            _y2, 7, 1).get("ganzhi_year", "  ")
                        out.append(
                            f"{_y2}年：{_gy2}年，"
                            f"属{_ANZ[_ZBZ.index(_gy2[1])]}年")
            except Exception:
                pass
        # R4911e：岁数↔属相互查——「X岁属什么/NN年生今年多大/
        # 属X的今年多大/我属X吗」全是手里可算真值。
        try:
            _AN9 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
            _ZB9 = "子丑寅卯辰巳午未申酉戌亥"
            def _sx_of(_yy):
                return _AN9[_ZB9.index(
                    lunar.solar_to_lunar(_yy, 7, 1)
                    .get("ganzhi_year", "  ")[1])]
            _CN9 = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
                    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
            def _cnum9(_t):
                if _t.isdigit():
                    return int(_t)
                if "十" in _t:
                    _a, _b = _t.split("十", 1)
                    return (_CN9.get(_a, 1) if _a else 1) * 10 \
                        + _CN9.get(_b, 0)
                return _CN9.get(_t, 0)
            _mg9 = re.search(
                r"([一二两三四五六七八九]{0,2}十[一二三四五六七八九]?"
                r"|[一二三四五六七八九]|\d{1,3})\s*岁.{0,5}"
                r"属(?:什么|啥)", _n)
            if _mg9:
                _ag = _cnum9(_mg9.group(1))
                if _ag:
                    _y1, _y2 = _d.year - _ag, _d.year - _ag + 1
                    out.append(
                        f"今年{_ag}岁：周岁算{_y1}年生"
                        f"属{_sx_of(_y1)}（虚岁算{_y2}年生"
                        f"属{_sx_of(_y2)}）")
            _mb9 = re.search(
                r"(?:(19|20)?(\d{2}))年(?:生|出生)?.{0,6}"
                r"(?:多大|几岁|多少岁)", _n)
            if _mb9:
                if _mb9.group(1):
                    _yy9 = int(_mb9.group(1)) * 100 \
                        + int(_mb9.group(2))
                else:
                    _yy9 = 2000 + int(_mb9.group(2))
                    if _yy9 > _d.year:
                        _yy9 = 1900 + int(_mb9.group(2))
                if _yy9 <= _d.year:
                    out.append(
                        f"{_yy9}年生：今年{_d.year - _yy9}周岁"
                        f"（虚岁{_d.year - _yy9 + 1}）")
            _ma9 = re.search(
                r"属([鼠牛虎兔龙蛇马羊猴鸡狗猪])的?"
                r"(?:今年)?(?:多大|几岁|多少岁)", _n)
            if _ma9:
                _w9 = _ma9.group(1)
                _br9 = [y for y in range(_d.year, _d.year - 96, -1)
                        if _sx_of(y) == _w9][:6]
                out.append(
                    f"属{_w9}的今年周岁："
                    + "、".join(f"{y}年生{_d.year - y}岁"
                              for y in _br9))
            _mv9 = re.search(
                r"(我|俺|TA|ta|他|她)属"
                r"([鼠牛虎兔龙蛇马羊猴鸡狗猪])(?:吗|么|不|呢)", _n)
            if _mv9:
                _pm9 = _mv9.group(1) in ("TA", "ta", "他", "她")
                _bm9 = next(
                    ((_BIRTHDAY_PARTNER_RE if _pm9
                      else _BIRTHDAY_FACT_RE).match(str(_cf).strip())
                     for _cf in facts or [] if
                     (_BIRTHDAY_PARTNER_RE if _pm9
                      else _BIRTHDAY_FACT_RE).match(str(_cf).strip())),
                    None)
                if _bm9:
                    _ry9 = _sx_of(int(_bm9.group(1)))
                    _wh9 = "TA" if _pm9 else "你"
                    out.append(
                        f"{_wh9}属{_ry9}——"
                        + ("对，就属" + _mv9.group(2)
                           if _ry9 == _mv9.group(2)
                           else f"不是属{_mv9.group(2)}，"
                                f"是属{_ry9}"))
        except Exception:
            pass
        # R4911f：大事年表——「建国多少年/香港回归多少周年」定点
        # 年差可算真值，不用她编。
        _YEAR9 = {"建党": 1921, "新中国成立": 1949, "建国": 1949,
                  "国庆": 1949, "建军": 1927, "香港回归": 1997,
                  "澳门回归": 1999, "抗战胜利": 1945,
                  "台湾光复": 1945, "二战结束": 1945,
                  "抗美援朝": 1950, "改革开放": 1978,
                  "恢复高考": 1977, "高考恢复": 1977,
                  "深圳特区": 1980, "浦东开发": 1990, "南巡": 1992,
                  "申奥成功": 2001, "北京奥运": 2008, "奥运": 2008,
                  "奥运会": 2008,
                  "上海世博": 2010, "广州亚运": 2010, "入世": 2001,
                  "非典": 2003, "神舟五号": 2003, "汶川地震": 2008,
                  "一带一路": 2013, "港珠澳大桥": 2018,
                  "嫦娥探月": 2007, "天宫空间站": 2021,
                  "北斗组网": 2020, "祝融号": 2021, "新冠": 2020,
                  "五四运动": 1919, "辛亥革命": 1911, "九一八": 1931,
                  "七七事变": 1937, "南京大屠杀": 1937,
                  "清朝灭亡": 1912, "清朝": 1912, "民国": 1912,
                  "汶川": 2008, "唐山大地震": 1976,
                  "两弹一星": 1964}
        if any(k in _n for k in ("多少年", "几年了", "多少周年",
                                 "周年", "哪一年", "哪年", "多久",
                                 "多少年头", "几个年头", "距今",
                                 "距现在", "过去了多少")):
            _hy9 = [(k, v) for k, v in _YEAR9.items() if k in _n]
            # R4917a：短键⊂长键去重（奥运会只吃奥运会这条）。
            _hy9 = [(k, v) for k, v in _hy9
                    if not any(k != o and k in o for o, _ in _hy9)]
            if _hy9:
                _hy9.sort(key=lambda _x: -len(_x[0]))
                for _kh9, _yyh9 in _hy9[:2]:
                    _n9h = _d.year - _yyh9
                    out.append(
                        f"{_kh9}：{_yyh9}年的事——"
                        f"今年第{_n9h + 1}个年头（{_n9h}年整）")
        # R4297：昼夜极值反查——「白天最长/最短哪天」→ 夏至/冬至。
        if any(k in _n for k in ("白天最长", "白天最短", "黑夜最长",
                                 "黑夜最短", "昼最长", "夜最长",
                                 "天长夜短", "日最长", "日最短")):
            try:
                from guji.bazi import term_time as _ttx
                _want9 = "夏至" if any(
                    k in _n for k in ("白天最长", "昼最长", "日最长",
                                      "天长夜短")) else "冬至"
                _lb9 = ("白天最长" if _want9 == "夏至"
                        else "黑夜最长" if any(
                            k in _n for k in ("黑夜最长", "夜最长"))
                        else "白天最短")
                for _yx9 in (_d.year - 1, _d.year, _d.year + 1):
                    _tx9 = (_ttx(_yx9, _want9)
                            + timedelta(hours=8)).date()
                    if _tx9 >= _d:
                        _dv9 = (_tx9 - _d).days
                        out.append(
                            f"{_lb9}的一天：{_tx9.month}月"
                            f"{_tx9.day}日{_want9}"
                            + (f"（还有{_dv9}天）" if _dv9
                               else "（就是今天）"))
                        break
            except Exception:
                pass
        # R4301：闰月/双春年民俗问——「今年闰几月/有闰月吗」
        #「双春年/无春年/寡妇年」全真值（农历年口径）。
        if any(k in _n for k in ("闰几月", "有闰月", "闰月",
                                 "双春年", "无春年", "寡妇年",
                                 "盲年", "两个立春", "双立春")):
            try:
                from guji.bazi import term_time
                _ym9b = re.search(r"(20\d\d)年", _n)
                _yq9b = int(_ym9b.group(1)) if _ym9b else (
                    _d.year + 1 if "明年" in _n else
                    _d.year + 2 if "后年" in _n else
                    _d.year - 1 if "去年" in _n else
                    _d.year - 2 if "前年" in _n else _d.year)
                _ly9b = lunar.solar_to_lunar(_yq9b, 7, 1)["year"]
                _gy9b = lunar.solar_to_lunar(
                    _yq9b, 7, 1).get("ganzhi_year", "")
                _cny9 = lunar.lunar_to_solar(_ly9b, 1, 1)
                _cny9e = lunar.lunar_to_solar(_ly9b + 1, 1, 1)
                _tag9b = "今年" if _yq9b == _d.year else (
                    "明年" if _yq9b == _d.year + 1 else
                    "后年" if _yq9b == _d.year + 2 else
                    "去年" if _yq9b == _d.year - 1 else f"{_yq9b}年")
                # 闰月：显式 20XX 年才由本块答——今年/明年/后年
                # 归 R4262（含「闰正月/闰腊月」点名扫描）。
                if (_ym9b or "去年" in _n or "前年" in _n) and any(
                        k in _n for k in ("闰几月", "有闰月", "闰月")):
                    _lm9b = lunar.leap_month(_ly9b)
                    if _lm9b:
                        _ls9 = lunar.lunar_to_solar(
                            _ly9b, _lm9b, 1, True)
                        _le9 = _ls9 + timedelta(
                            days=lunar.leap_days(_ly9b) - 1)
                        out.append(
                            f"{_tag9b}（{_gy9b}年）：闰"
                            f"{lunar.MONTH_CN[_lm9b - 1]}月，"
                            f"{_ls9.month}月{_ls9.day}日到"
                            f"{_le9.month}月{_le9.day}日")
                    else:
                        out.append(
                            f"{_tag9b}（{_gy9b}年）：没有闰月")
                elif any(k in _n for k in (
                        "双春年", "无春年", "寡妇年",
                        "盲年", "两个立春", "双立春")):
                    if "是什么意思" in _n or "什么是" in _n:
                        out.append(
                            "无春年：整个农历年里没有立春的年份，"
                            "老辈叫寡年/盲年——只是历法巧合，照常过日子")
                    # 双春/无春：本农历年[初一, 次年初一) 内的立春数。
                    _spr9 = sum(
                        1 for _ys9 in (_cny9.year, _cny9e.year)
                        if _cny9 <= (term_time(_ys9, "立春")
                                     + timedelta(hours=8)).date() < _cny9e)
                    _lb9b = {2: "双春年（年内两个立春）",
                             1: "单春年（年内一个立春）",
                             0: "无春年（年内没有立春，也叫寡年）"}[_spr9]
                    out.append(f"{_tag9b}（{_gy9b}年）：{_lb9b}")
            except Exception:
                pass
        # R4306：民俗忌日问——「今天天赦日吗/杨公忌哪天/月忌日/
        # 四离四绝/岁破月破/受死日」全与黄历卡 day_flags 同源真值。
        if any(k in _n for k in ("天赦日", "天赦", "杨公忌", "杨公",
                                 "月忌日", "月忌", "四离", "四绝",
                                 # R4901b：三娘煞（初三初七十三
                                 # 十八廿二廿七）农历日定式同门。
                                 "三娘煞", "三娘忌",
                                 "岁破", "月破", "受死日", "受死",
                                 "诸事不宜", "大凶日", "凶日",
                                 "凶不凶", "不凶")):
            try:
                def _flg9(dd9):
                    return set((huangli_mod.day_query(datetime(
                        dd9.year, dd9.month, dd9.day, 12))
                        or {}).get("day_flags") or [])

                def _ts9(dd9):
                    return bool((huangli_mod.day_query(datetime(
                        dd9.year, dd9.month, dd9.day, 12))
                        or {}).get("shensha", {}).get("tianshe"))

                def _scan9(pred9, lim9=400):
                    _fd9 = _dd
                    while _fd9 <= _dd + timedelta(days=lim9):
                        if pred9(_fd9):
                            return _fd9
                        _fd9 += timedelta(days=1)
                    return None

                def _lv9(dd9):
                    return f"{dd9.month}月{dd9.day}日"
                if "天赦" in _n:
                    _t9 = _ts9(_dd)
                    _nx9 = _scan9(_ts9, 200)
                    out.append(
                        f"{_pfx}天赦日：{'是' if _t9 else '不是'}"
                        + ("" if _t9 else
                           f"——下一个是{_lv9(_nx9)}"
                           if _nx9 else ""))
                if "杨公" in _n:
                    _fltoday9 = _flg9(_dd)
                    _t9 = "杨公忌" in _fltoday9
                    _soft9 = "杨公忌（闰月异说）" in _fltoday9
                    _nx9 = _scan9(
                        lambda x: "杨公忌" in _flg9(x), 120)
                    if _soft9:
                        out.append(
                            f"{_pfx}杨公忌：闰月有异说——有的通书算、"
                            "有的不另设，别把它当硬忌")
                    else:
                        out.append(
                            f"{_pfx}杨公忌：{'是' if _t9 else '不是'}"
                            + ("" if _t9 else
                               f"——下一个是{_lv9(_nx9)}"
                               if _nx9 else ""))
                if "月忌" in _n:
                    _ld9 = lunar.solar_to_lunar(
                        _dd.year, _dd.month, _dd.day)
                    _t9 = _ld9.get("day") in (5, 14, 23) \
                        and not _ld9.get("is_leap")
                    _nx9 = _scan9(
                        lambda x: (
                            lunar.solar_to_lunar(
                                x.year, x.month, x.day).get("day")
                            in (5, 14, 23)
                            and not lunar.solar_to_lunar(
                                x.year, x.month, x.day).get(
                                "is_leap")), 30)
                    out.append(
                        f"{_pfx}月忌日（初五/十四/廿三）："
                        f"{'是' if _t9 else '不是'}"
                        + ("" if _t9 else
                           f"——下一个是{_lv9(_nx9)}"
                           if _nx9 else ""))
                if "三娘煞" in _n or "三娘忌" in _n:
                    _ld9 = lunar.solar_to_lunar(
                        _dd.year, _dd.month, _dd.day)
                    _t9 = _ld9.get("day") in (3, 7, 13, 18, 22, 27) \
                        and not _ld9.get("is_leap")
                    _nx9 = _scan9(
                        lambda x: (
                            lunar.solar_to_lunar(
                                x.year, x.month, x.day).get("day")
                            in (3, 7, 13, 18, 22, 27)
                            and not lunar.solar_to_lunar(
                                x.year, x.month, x.day).get(
                                "is_leap")), 30)
                    out.append(
                        f"{_pfx}三娘煞（初三初七十三十八廿二廿七）："
                        f"{'是' if _t9 else '不是'}"
                        + ("" if _t9 else
                           f"——下一个是{_lv9(_nx9)}"
                           if _nx9 else ""))
                if "四离" in _n or "四绝" in _n:
                    _fl9 = _flg9(_dd)
                    _t9 = bool(_fl9 & {"四离", "四绝"})
                    _nx9 = _scan9(
                        lambda x: bool(
                            _flg9(x) & {"四离", "四绝"}), 120)
                    _w9 = ("、".join(_fl9 & {"四离", "四绝"})
                           if _t9 else "")
                    out.append(
                        f"{_pfx}四离四绝："
                        + (f"是（{_w9}）" if _t9 else "不是")
                        + ("" if _t9 else
                           f"——下一个是{_lv9(_nx9)}"
                           if _nx9 else ""))
                if any(k in _n for k in ("岁破", "月破", "受死",
                                         "诸事不宜", "大凶日",
                                         "凶不凶", "不凶")) \
                        or ("凶日" in _n and any(
                            k in _n for k in ("是", "吗", "不"))):
                    _fl9 = sorted(_flg9(_dd))
                    out.append(
                        f"{_pfx}凶标："
                        + ("、".join(_fl9)
                           if _fl9 else "无——这天不犯月破/"
                           "岁破/四离四绝/杨公忌/受死"))
                if "凶日" in _n and not any(
                        k in _n for k in ("是", "吗", "不")):
                    _HARD9 = {"月破", "四离", "四绝", "杨公忌",
                              "岁破", "受死"}
                    _hb9 = []
                    _fd9 = _dd + timedelta(days=1)
                    while len(_hb9) < 4 \
                            and _fd9 <= _dd + timedelta(days=60):
                        _hf9 = sorted(_flg9(_fd9) & _HARD9)
                        if _hf9:
                            _hb9.append(
                                f"{_fd9.month}/{_fd9.day}"
                                f"{'、'.join(_hf9)}")
                        _fd9 += timedelta(days=1)
                    if _hb9:
                        out.append(
                            "近60天凶日榜："
                            + "、".join(_hb9)
                            + "（大事尽量避开）")
            except Exception:
                pass
        # R4261：本命年/犯太岁个人判定——流年支 × 生年支真算
        #（同支本命年、六冲冲太岁、刑/害/破犯太岁，口径与
        # bazi_calc 流年K线同一套表），不犯就直说还给下个本命年。
        if (any(k in _n for k in ("本命年", "犯太岁", "冲太岁", "太岁",
                                 "流年")) and not re.search(
                    r"流年似水|似水流年|逝水流年|急景流年|"
                    r"锦瑟流年|流年光影|流年岁月|流年芳华", _n)) or (
                any(k in _n for k in ("今年我", "今年TA", "今年他",
                                      "今年她", "今年对象", "TA今年",
                                      "他今年", "她今年", "我今年",
                                      "对象今年")) and any(
                    k in _n for k in ("运", "怎么样", "如何",
                                      "顺不", "好不好"))):
            try:
                # R4376c：TA 人称同链——「TA今年运势」取档案里
                # TA 的生日，判词称呼换 TA。
                _ta9x = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象"))
                _re9x = (_BIRTHDAY_PARTNER_RE if _ta9x
                         else _BIRTHDAY_FACT_RE)
                _m9 = next(
                    (_re9x.match(str(_fp).strip())
                     for _fp in facts or []
                     if _re9x.match(str(_fp).strip())),
                    None)
                _w9x = "TA" if _ta9x else "你"
                _yb9 = (bazi_compute(_dd.year, _dd.month, _dd.day, 12,
                                     "男").year or "  ")
                _yz9 = _yb9[1]
                _SX9 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                _ygan9 = _yb9[0]
                out.append(
                    f"今年流年：{_yb9}年（{_SX9['子丑寅卯辰巳午未申酉戌亥'.index(_yz9)]}年）")
                if _m9:
                    _lz9 = lunar.solar_to_lunar(
                        int(_m9.group(1)), int(_m9.group(2)),
                        int(_m9.group(3)))
                    _uzhi9 = _lz9.get("ganzhi_year", "  ")[1]
                    _uan9 = _SX9[
                        "子丑寅卯辰巳午未申酉戌亥".index(_uzhi9)]
                    if _uzhi9 == _yz9:
                        out.append(
                            f"对{_w9x}：属{_uan9}——今年就是"
                            f"{_w9x}的本命年，红绳系好")
                    elif CHONG.get(_yz9) == _uzhi9:
                        out.append(
                            f"对{_w9x}：属{_uan9}——今年冲太岁，"
                            "求稳别硬闯")
                    elif ((_yz9, _uzhi9) in XING
                          or (_uzhi9, _yz9) in XING
                          or XIANG_HAI.get(_yz9) == _uzhi9
                          or XIANG_PO.get(_yz9) == _uzhi9):
                        out.append(
                            f"对{_w9x}：属{_uan9}——今年犯太岁，"
                            "宜守不宜冲")
                    else:
                        _ui9 = "子丑寅卯辰巳午未申酉戌亥".index(_uzhi9)
                        _nxb9 = _dd.year + 1
                        while (_nxb9 - 4) % 12 != _ui9:
                            _nxb9 += 1
                        out.append(
                            f"对{_w9x}：属{_uan9}——今年不犯太岁；"
                            f"{_w9x}的本命年是{_nxb9}年")
                    # R4316：流年十神——「今年我的运势/今年流年」
                    # 手里有日主×年干真值（与八字盘年度块同源）。
                    try:
                        _dmz9, _ = _bazi_day_ganzhi(
                            datetime(int(_m9.group(1)),
                                     int(_m9.group(2)),
                                     int(_m9.group(3))))
                        _tg9 = ten_god(_dmz9[0], _ygan9)
                        _TT9 = {"比肩": "同行者多，互助也分力",
                                "劫财": "财来财去，守为上",
                                "食神": "产出顺，宜展示宜享受",
                                "伤官": "想法多也易顶撞，收着点",
                                "偏财": "外财流动，宜副业宜社交",
                                "正财": "实干进账，稳打稳扎",
                                "七杀": "压力大但出活，扛住就赢",
                                "正官": "名分正位，宜求稳宜上进",
                                "偏印": "偏门学问旺，想多做少",
                                "正印": "贵人帮扶，宜学宜养"}
                        out.append(
                            f"今年{_w9x}的流年十神：{_tg9}年"
                            + (f"（{_TT9.get(_tg9, '')}）"
                               if _tg9 in _TT9 else ""))
                    except Exception:
                        pass
            except Exception:
                pass
        # R4461：话题运问——事业/学业/健康/转运/犯小人不必再给
        # 太岁判，直接发流年十神真值行（与 R4316 同一张表）。
        if any(k in _n for k in ("事业运", "工作运", "学业运",
                                 "健康运", "转运", "改运", "开运",
                                 "犯小人", "小人")) \
                and "小人书" not in _n \
                and "扎小人" not in _n \
                and "打小人" not in _n \
                and not re.search(
                    r"无耻小人|卑鄙小人|小人得志|小人之心|"
                    r"以小人|势利小人|市井小人|小人行径|"
                    r"小人嘴脸|真小人|伪君子|小人长戚戚", _n):
            try:
                _ta9l = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象"))
                _re9l = (_BIRTHDAY_PARTNER_RE if _ta9l
                         else _BIRTHDAY_FACT_RE)
                _m9l = next(
                    (_re9l.match(str(_fp).strip())
                     for _fp in facts or []
                     if _re9l.match(str(_fp).strip())),
                    None)
                if _m9l:
                    _yb9l = (bazi_compute(
                        _dd.year, _dd.month, _dd.day, 12, "男").year
                        or "  ")
                    _dmz9l, _ = _bazi_day_ganzhi(
                        datetime(int(_m9l.group(1)),
                                 int(_m9l.group(2)),
                                 int(_m9l.group(3))))
                    _tg9l = ten_god(_dmz9l[0], _yb9l[0])
                    _TT9l = {"比肩": "同行者多，互助也分力",
                             "劫财": "财来财去，守为上",
                             "食神": "产出顺，宜展示宜享受",
                             "伤官": "想法多也易顶撞，收着点",
                             "偏财": "外财流动，宜副业宜社交",
                             "正财": "实干进账，稳打稳扎",
                             "七杀": "压力大但出活，扛住就赢",
                             "正官": "名分正位，宜求稳宜上进",
                             "偏印": "偏门学问旺，想多做少",
                             "正印": "贵人帮扶，宜学宜养"}
                    out.append(
                        f"今年{'TA' if _ta9l else '你'}的流年十神："
                        f"{_tg9l}年"
                        + (f"（{_TT9l.get(_tg9l, '')}）"
                           if _tg9l in _TT9l else ""))
            except Exception:
                pass
        # R4461b：「我适合什么工作/职业/行业/创业」——日主五行
        # 老话行当向（与 R4336 日主五行同口径）。
        if any(k in _n for k in ("适合什么工作", "适合什么职业",
                                 "适合什么行业", "做什么行业",
                                 "做什么工作", "适合创业", "适合干啥",
                                 "适合干什么", "适合什么生意")):
            try:
                _ta9w = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象"))
                _re9w = (_BIRTHDAY_PARTNER_RE if _ta9w
                         else _BIRTHDAY_FACT_RE)
                _m9w2 = next(
                    (_re9w.match(str(_fp).strip())
                     for _fp in facts or []
                     if _re9w.match(str(_fp).strip())),
                    None)
                if _m9w2:
                    _dg9c = _bazi_day_ganzhi(
                        datetime(int(_m9w2.group(1)),
                                 int(_m9w2.group(2)),
                                 int(_m9w2.group(3))))[0][0]
                    _e9c = GAN_ELEM.get(_dg9c, "")
                    _IND9 = {"金": "金融/机械/五金/珠宝",
                             "木": "文教/出版/绿植/家居",
                             "水": "物流/水产/旅游/饮品",
                             "火": "能源/餐饮/传媒/娱乐",
                             "土": "地产/建筑/农业/仓储"}
                    out.append(
                        f"{'TA' if _ta9w else '你'}的日主：{_dg9c}"
                        f"（五行属{_e9c}）——老话讲宜"
                        f"{_IND9.get(_e9c, '')}类行当，当参考")
            except Exception:
                pass
        # R4321：流月十神——「这个月我怎么样/下个月运势/今年哪个月
        # 顺」在档生日给月干×日主真值（与八字盘年度块 12 流月同源）。
        if ("这个月" in _n or "本月" in _n or "下个月" in _n
                or "下月" in _n or "哪个月" in _n
                or "几月" in _n) and any(
                k in _n for k in ("运", "怎么样", "如何", "顺",
                                  "好不好", "我", "TA", "ta",
                                  "他", "她")) \
                and "生日" not in _n:
            try:
                # R4381：TA 人称同链——「TA这个月运势」取 TA 生日。
                _ta9c = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象"))
                _re9c = (_BIRTHDAY_PARTNER_RE if _ta9c
                         else _BIRTHDAY_FACT_RE)
                _who9c = "TA" if _ta9c else "你"
                _m9c = next(
                    (_re9c.match(str(_fp).strip())
                     for _fp in facts or []
                     if _re9c.match(str(_fp).strip())),
                    None)
                if _m9c:
                    _dmz9c, _ = _bazi_day_ganzhi(
                        datetime(int(_m9c.group(1)),
                                 int(_m9c.group(2)),
                                 int(_m9c.group(3))))
                    _dmg9 = _dmz9c[0]
                    _TT9c = {"比肩": "同行者多，互助也分力",
                             "劫财": "财来财去，守为上",
                             "食神": "产出顺，宜展示宜享受",
                             "伤官": "想法多也易顶撞，收着点",
                             "偏财": "外财流动，宜副业宜社交",
                             "正财": "实干进账，稳打稳扎",
                             "七杀": "压力大但出活，扛住就赢",
                             "正官": "名分正位，宜求稳宜上进",
                             "偏印": "偏门学问旺，想多做少",
                             "正印": "贵人帮扶，宜学宜养"}
                    _EASY9 = {"正财", "偏财", "正官", "正印",
                              "食神", "比肩"}
                    if "哪个月" in _n or "几月" in _n:
                        _ez9, _hd9 = [], []
                        for _mm9 in range(1, 13):
                            _mg9 = bazi_compute(
                                _dd.year, _mm9, 15, 12, "").month
                            _rg9 = ten_god(_dmg9, _mg9[0])
                            (_ez9 if _rg9 in _EASY9 else _hd9).append(
                                f"{_mm9}月{_rg9}")
                        out.append(
                            f"今年{_who9c}的顺月："
                            f"{'、'.join(_ez9[:5])}"
                            + (f"；硬月：{'、'.join(_hd9[:4])}"
                               if _hd9 else ""))
                    else:
                        _nb9m = 1 if ("下个月" in _n
                                      or "下月" in _n) else 0
                        if _nb9m:
                            _ym9, _mm9 = _dd.year, _dd.month + 1
                            if _mm9 > 12:
                                _mm9, _ym9 = 1, _ym9 + 1
                            _md9 = date(_ym9, _mm9, 15)
                        else:
                            # 「这个月」按当日真柱——节气换月点前后的
                            # 公历月头几天其实还属上一节气月。
                            _md9 = _dd
                        _mg9 = bazi_compute(
                            _md9.year, _md9.month, _md9.day,
                            12, "").month
                        _rg9 = ten_god(_dmg9, _mg9[0])
                        _lb9m = "下个月" if _nb9m else "这个月"
                        out.append(
                            f"{_lb9m}{_who9c}的流月十神：{_mg9}月"
                            f"（{_rg9}）"
                            + (f"——{_TT9c.get(_rg9, '')}"
                               if _rg9 in _TT9c else ""))
            except Exception:
                pass
        # R4326：周内吉日榜——「这周/下周哪天最顺·搬家好」逐日
        # 日档+宜词命中（fortune_level 与日档同源、yi 与黄历同源）。
        if any(k in _n for k in ("哪天", "哪几天", "最顺", "最好",
                                 "适合", "挑一", "选一")) and any(
                k in _n for k in ("这周", "本周", "下周")) \
                and "星期" not in _n:
            try:
                _wk9 = 1 if "下周" in _n else 0
                _mon9 = _d - timedelta(days=_d.weekday()) \
                    + timedelta(days=7 * _wk9)
                # 事项词：口语词表优先，规范词兜底（≥2字防「安」误抓）。
                _af9 = None
                _afw9 = ""
                # R4471：场景键小写比对——「这周去 KTV」同因漏配。
                _n_lc = _n.lower()
                for _w9 in sorted(_CHAT_SCENE_TERMS, key=len,
                                  reverse=True):
                    if _w9.lower() in _n_lc:
                        _af9 = _CHAT_SCENE_TERMS[_w9]
                        _afw9 = _w9
                        break
                if _af9 is None:
                    for _w9 in sorted(_HUANGLI_VOCAB, key=len,
                                      reverse=True):
                        if len(_w9) >= 2 and _w9 in _n:
                            _af9 = [_w9]
                            _afw9 = _w9
                            break
                _rows9 = []
                for _i9 in range(7):
                    _dx9 = _mon9 + timedelta(days=_i9)
                    _b9w = bazi_compute(
                        _dx9.year, _dx9.month, _dx9.day, 12, "男")
                    _lv9w = fortune_level(
                        bazi_calc(_b9w, ask_date=_dx9.isoformat()),
                        day=datetime(_dx9.year, _dx9.month,
                                     _dx9.day, 12))
                    _yi9 = set((huangli_mod.day_query(
                        datetime(_dx9.year, _dx9.month,
                                 _dx9.day, 12)) or {}).get("yi") or [])
                    _hit9 = bool(_af9) and any(
                        t in _yi9 for t in _af9)
                    _rows9.append((_dx9, _lv9w, _hit9))
                _tag9w = "下周" if _wk9 else "本周"
                _WL9 = "一二三四五六日"
                if _af9:
                    _hs9 = [r for r in _rows9 if r[2]]
                    if _hs9:
                        out.append(
                            f"{_tag9w}{_afw9}好："
                            + "、".join(
                                f"周{_WL9[r[0].weekday()]}"
                                f"{r[0].month}/{r[0].day}"
                                for r in _hs9[:3]))
                    else:
                        out.append(
                            f"{_tag9w}{_afw9}：整周都没排上宜"
                            f"{_af9[0]}的日子")
                else:
                    _gs9 = [r for r in _rows9
                            if r[1] in ("吉", "小吉")]
                    if _gs9:
                        out.append(
                            f"{_tag9w}吉日："
                            + "、".join(
                                f"周{_WL9[r[0].weekday()]}"
                                f"{r[0].month}/{r[0].day}"
                                f"（{r[1]}）" for r in _gs9[:4]))
                    else:
                        _bs9 = [r for r in _rows9 if r[1] == "平"]
                        out.append(
                            f"{_tag9w}吉日：没排上吉档——"
                            + ("相对稳的是"
                               + "、".join(
                                   f"周{_WL9[r[0].weekday()]}"
                                   f"{r[0].month}/{r[0].day}"
                                   for r in _bs9[:3])
                               if _bs9 else "整周都是避雷日"))
            except Exception:
                pass
        # R4331：时辰问——「现在什么时辰/午时是几点」+ 出生日月相
        #「我出生那天月亮」全真值（时辰=时支两小时段；月相与
        # 首页月相行同源 _moon_for）。
        if any(k in _n for k in ("什么时辰", "哪个时辰", "时辰是",
                                 "时是几点", "时是什么时候", "几点到几点",
                                 "出生那天月亮", "出生那天月相",
                                 "出生那晚", "那天月相")):
            try:
                _ZHI9H = "子丑寅卯辰巳午未申酉戌亥"
                _ZH9 = {z: ((23 + i * 2) % 24, (25 + i * 2) % 24)
                        for i, z in enumerate(_ZHI9H)}
                if "出生" in _n or "那天月相" in _n:
                    _bf9 = None
                    for _fp9 in facts or []:
                        _mm9 = (_BIRTHDAY_PARTNER_RE.match(
                            str(_fp9).strip())
                                if ("TA" in _n or "ta" in _n
                                    or "他" in _n or "她" in _n
                                    or "对象" in _n)
                                else _BIRTHDAY_FACT_RE.match(
                                    str(_fp9).strip()))
                        if _mm9:
                            _bf9 = date(int(_mm9.group(1)),
                                        int(_mm9.group(2)),
                                        int(_mm9.group(3)))
                            break
                    if _bf9:
                        _mp9 = _moon_for(_bf9)
                        if _mp9:
                            # 出生月相用白话 label；label 是动作名
                            #（新月许愿/满月复盘）时退回相位词，
                            #「盈凸月」术语走 label 白话（R3452 同口径）。
                            _lb9m = _mp9.get('label', '')
                            _ph9 = (_mp9.get('phase', '')
                                    if _lb9m.endswith(('许愿', '复盘'))
                                    else (_lb9m or _mp9.get('phase', '')))
                            out.append(
                                f"{'TA' if 'TA' in _n or '对象' in _n else '你'}"
                                f"出生那天：{_mp9.get('glyph', '')}"
                                f"{_ph9}"
                                f"（{_bf9.month}月{_bf9.day}日）")
                else:
                    # 「现在什么时辰」归 R4256；这里只补「X时是几点」
                    # 静态反查（它那边只在「到了吗/几点到」给倒计时）。
                    _zq9 = re.search(
                        r"([子丑寅卯辰巳午未申酉戌亥])时", _n)
                    # R4711f：R4711a 白话行已答定义问法——同义行不双发。
                    if _zq9 and any(
                            k in _n for k in
                            ("几点", "什么时候", "是几", "到几点")) and \
                            not any("时辰白话" in _x for _x in out):
                        _h9 = _ZH9[_zq9.group(1)]
                        out.append(
                            f"{_zq9.group(1)}时：{_h9[0]}点到"
                            f"{_h9[1]}点（{_zq9.group(1)}时段）")
            except Exception:
                pass
        # R4336：五行缺行+守护星——「我五行缺什么/五行全吗」三柱
        # 六字分布（年/月/日柱干支各取本气，与起名「没填时辰按三柱」
        # 同口径）；「我的守护星/命主星」太阳星座→守护星表。
        if any(k in _n for k in ("五行缺", "缺金", "缺木", "缺水",
                                 "缺火", "缺土", "五行全", "守护星",
                                 "守护行星", "命主星", "守护星座")):
            try:
                _ta9 = any(k in _n for k in
                           ("TA", "ta", "他", "她", "对象", "另一半"))
                _m9w = next(
                    ((_BIRTHDAY_PARTNER_RE if _ta9
                      else _BIRTHDAY_FACT_RE).match(str(_fp).strip())
                     for _fp in facts or []
                     if (_BIRTHDAY_PARTNER_RE if _ta9
                         else _BIRTHDAY_FACT_RE).match(
                             str(_fp).strip())),
                    None)
                if _m9w:
                    _by9, _bm9, _bd9i = (int(_m9w.group(1)),
                                         int(_m9w.group(2)),
                                         int(_m9w.group(3)))
                    _who9 = "TA" if _ta9 else "你"
                    if any(k in _n for k in
                           ("五行", "缺金", "缺木", "缺水",
                            "缺火", "缺土")):
                        from guji.voice import ZHI_ELEMENT as _ZE9
                        _bp9 = bazi_compute(_by9, _bm9, _bd9i, 12, "")
                        _cnt9 = {e: 0 for e in "金木水火土"}
                        for _pl9 in (_bp9.year, _bp9.month, _bp9.day):
                            _ge9 = GAN_ELEM.get(_pl9[0], "")
                            if _ge9:
                                _cnt9[_ge9] += 1
                            _ze9 = _ZE9.get(_pl9[1], "")
                            if _ze9:
                                _cnt9[_ze9] += 1
                        _miss9 = [e for e in "金木水火土"
                                  if _cnt9.get(e, 0) == 0]
                        _dis9 = "·".join(
                            f"{e}{_cnt9[e]}" for e in "金木水火土")
                        out.append(
                            f"{_who9}的五行分布（三柱）：{_dis9}"
                            + (f"——缺{'、'.join(_miss9)}"
                               if _miss9 else "——五行齐全"))
                    if "守护" in _n or "命主星" in _n:
                        from guji.xingzuo import sun_sign as _ss9
                        _RL9 = {"白羊": "火星", "金牛": "金星",
                                "双子": "水星", "巨蟹": "月亮",
                                "狮子": "太阳", "处女": "水星",
                                "天秤": "金星", "天蝎": "冥王星",
                                "射手": "木星", "摩羯": "土星",
                                "水瓶": "天王星", "双鱼": "海王星"}
                        _sg9 = _ss9(_bm9, _bd9i, year=_by9) or ""
                        _rl9 = _RL9.get(_sg9, "")
                        if _rl9:
                            out.append(
                                f"{_who9}的守护星：{_rl9}"
                                f"（{_sg9}座）")
            except Exception:
                pass
        # R4341：点名时辰吉凶+「几点出门好」——吉时榜已有（R4181），
        # 缺点名判定与办事问法；与卡面同走 huangli hours 表。
        if (re.search(r"[子丑寅卯辰巳午未申酉戌亥]时", _n) and any(
                k in _n for k in ("吉不", "好不", "怎么样", "吉吗",
                                  "行吗", "能去", "能出门", "适合"))) \
                or ("几点" in _n and any(
                    k in _n for k in ("出门", "办事", "动身",
                                      "启程", "去办"))):
            try:
                _h9l = huangli(_dd.isoformat()).get("hours") or []
                _zq9h = re.search(
                    r"([子丑寅卯辰巳午未申酉戌亥])时", _n)
                if _zq9h:
                    _he9 = next(
                        (h for h in _h9l
                         if h.get("branch") == _zq9h.group(1)), None)
                    if _he9:
                        out.append(
                            f"{_zq9h.group(1)}时："
                            f"{'吉时' if _he9.get('ji') else '凶时'}"
                            f"（{_he9.get('shen', '')}）")
                else:
                    _gs9h = [f"{h['branch']}时"
                             for h in _h9l if h.get("ji")]
                    out.append(
                        f"{_pfx}好时段："
                        + ('、'.join(_gs9h) if _gs9h
                           else "没排上吉时"))
            except Exception:
                pass
        # R4346：桃花运命盘——「我桃花运/桃花旺不旺」在档生日走
        # taohua 咸池/红鸾/天喜定式表（与合婚同源），桃花年/桃花月
        # 折算公历反查。「桃花签」是产品窗名，归窗事实不管。
        # R4506a：咸池/红鸾/天喜点名星名同进此门（表内本来就算）。
        if (any(k in _n for k in ("桃花", "咸池", "红鸾", "天喜",
                                  # R4751f：姻缘/缘分/红线问法同门。
                                  "姻缘", "缘分", "有缘人", "红线"))
                and "桃花签" not in _n):
            try:
                _ta9 = any(k in _n for k in
                           ("TA", "ta", "他", "她", "对象", "另一半"))
                _m9w = next(
                    ((_BIRTHDAY_PARTNER_RE if _ta9
                      else _BIRTHDAY_FACT_RE).match(str(_fp).strip())
                     for _fp in facts or []
                     if (_BIRTHDAY_PARTNER_RE if _ta9
                         else _BIRTHDAY_FACT_RE).match(
                             str(_fp).strip())),
                    None)
                if _m9w:
                    from guji import taohua as _th9
                    _bp9 = bazi_compute(int(_m9w.group(1)),
                                        int(_m9w.group(2)),
                                        int(_m9w.group(3)), 12, "")
                    _th9r = _th9.compute(_bp9)
                    _who9 = "TA" if _ta9 else "你"
                    _SX9t = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                    _ZI9t = "子丑寅卯辰巳午未申酉戌亥"
                    _pz9 = _th9r.peach_zhi
                    _pz9i = _ZI9t.index(_pz9)
                    # 桃花年：下个年支=桃花支的年；桃花月：支序月份
                    #（寅月≈2月…子月≈12月，节气月粗口径）。
                    _ny9 = _dd.year
                    while (_ny9 - 4) % 12 != _pz9i:
                        _ny9 += 1
                    _PM9 = {"寅": 2, "卯": 3, "辰": 4, "巳": 5,
                            "午": 6, "未": 7, "申": 8, "酉": 9,
                            "戌": 10, "亥": 11, "子": 12, "丑": 1}
                    out.append(
                        f"{_who9}的桃花星：{_pz9}（属"
                        f"{_SX9t[_pz9i]}位）——{_ny9}年是{_who9}的"
                        f"桃花年，{_PM9.get(_pz9, '?')}月前后是桃花月")
                    _PC9 = {"year": "年柱（早年人缘）",
                            "month": "月柱（同辈异性缘）",
                            "day": "日柱（婚恋缘分位）",
                            "hour": "时柱（晚缘）"}
                    if _th9r.hit_pillars:
                        out.append(
                            "桃花落宫："
                            + "、".join(_PC9.get(p, p)
                                        for p in _th9r.hit_pillars))
                    out.append(
                        f"红鸾：{_th9r.hongluan}·天喜：{_th9r.tianxi}"
                        f"（逢{_SX9t[_ZI9t.index(_th9r.hongluan)]}年/"
                        f"{_SX9t[_ZI9t.index(_th9r.tianxi)]}年"
                        "婚恋信号强）")
                # R4930f：没存生日时的桃花问——诚实指路不留空
                #（「今年有桃花吗」原先静默被平年事实抢答）。
                elif any(k in _n for k in
                         ("我的", "我桃", "咱", "啥时候",
                          "什么时候", "哪年", "哪个月", "今年",
                          "明年", "来不来", "旺不旺", "有没有",
                          "多不多", "几月", "多久")):
                    out.append(
                        "桃花要按生日排——生日存进「我的小档案」"
                        "就给你桃花星和桃花年；排盘屋的桃花盘"
                        "也是同一张盘")
            except Exception:
                pass
        # R4506b：神煞四星——驿马/华盖/将星按年支三合组定，禄神按
        # 日主天干定（通行定式表，与桃花同一张盘）。
        _ss9 = [k for k in ("驿马", "华盖", "将星", "禄神", "禄星")
                if k in _n]
        if _ss9:
            try:
                _ta9s = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象", "另一半"))
                _m9s = next(
                    ((_BIRTHDAY_PARTNER_RE if _ta9s
                      else _BIRTHDAY_FACT_RE).match(str(_fp).strip())
                     for _fp in facts or []
                     if (_BIRTHDAY_PARTNER_RE if _ta9s
                         else _BIRTHDAY_FACT_RE).match(
                             str(_fp).strip())),
                    None)
                if _m9s:
                    _b9s = bazi_compute(int(_m9s.group(1)),
                                        int(_m9s.group(2)),
                                        int(_m9s.group(3)), 12, "")
                    _who9s = "TA" if _ta9s else "你"
                    _ZHI9s = "子丑寅卯辰巳午未申酉戌亥"
                    # 年支→三合组；日干→禄支。
                    _yz9s = (getattr(_b9s, "year", "") or "")[-1:]
                    _dg9s = (getattr(_b9s, "day", "") or "")[:1]
                    _GRP9s = (("申子辰", "寅午戌", "巳酉丑", "亥卯未"))
                    _gi9s = next(
                        (_i for _i, _g in enumerate(_GRP9s)
                         if _yz9s in _g), None)
                    _YIMA = ("寅", "申", "亥", "巳")
                    _HUAG = ("辰", "戌", "丑", "未")
                    _JIAX = ("子", "午", "酉", "卯")
                    _LUSH = {"甲": "寅", "乙": "卯", "丙": "巳",
                             "丁": "午", "戊": "巳", "己": "午",
                             "庚": "申", "辛": "酉", "壬": "亥",
                             "癸": "子"}
                    _SX9s = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                    _row9s = []
                    if _gi9s is not None:
                        if "驿马" in _ss9:
                            _b = _YIMA[_gi9s]
                            _row9s.append(
                                f"驿马：{_b}（属{_SX9s[_ZHI9s.index(_b)]}位"
                                "——老话讲驿马主跑动迁移）")
                        if "华盖" in _ss9:
                            _b = _HUAG[_gi9s]
                            _row9s.append(
                                f"华盖：{_b}（属{_SX9s[_ZHI9s.index(_b)]}位"
                                "——老话讲华盖主孤高学艺）")
                        if "将星" in _ss9:
                            _b = _JIAX[_gi9s]
                            _row9s.append(
                                f"将星：{_b}（属{_SX9s[_ZHI9s.index(_b)]}位"
                                "——老话讲将星主掌事）")
                    if ("禄神" in _ss9 or "禄星" in _ss9) and _dg9s in _LUSH:
                        _b = _LUSH[_dg9s]
                        _row9s.append(
                            f"禄神：{_dg9s}禄在{_b}（属"
                            f"{_SX9s[_ZHI9s.index(_b)]}位"
                            "——老话讲禄是食禄之位）")
                    if _row9s:
                        out.append(
                            f"{_who9s}的神煞星：" + "；".join(_row9s))
            except Exception:
                pass
        # R4351：值日星宿/太岁方/文昌位——「今天什么星宿」走
        # day_query.xiu+宿宜忌表；「今年太岁在哪」年支方位；
        # 「文昌位/明天考试」日干预文昌贵人支→方位。
        if any(k in _n for k in ("星宿", "什么宿", "值日宿",
                                 "太岁在", "太岁方位", "太岁方",
                                 "文昌", "考试", "复习", "逢考",
                                 "明天考", "后天考",
                                 # R4551a：学业考问法族补键。
                                 "考研", "考公", "考编", "教资",
                                 "期末", "期中", "答辩", "论文",
                                 "开题", "毕业设计", "毕业答辩",
                                 "毕业论文", "演讲", "发言", "试讲",
                                 "公开课", "复读", "上岸", "笔试",
                                 "考级", "考证",
                                 # R4571a：升学事务长尾同文昌门。
                                 "保研", "调剂", "找导师", "选导师", "换导师",
                                 "见导师", "查重",
                                 # R4901e：求职考问法同文昌门——
                                 # 「面试能成吗/offer」原静默。
                                 "面试", "offer", "录取", "被录",
                                 "考上", "考得上", "应聘", "求职",
                                 # R4901j：同上族——外层门先放。
                                 "找工作", "找活儿", "校招", "社招",
                                 "猎头", "内推", "简历", "招聘",
                                 "入职", "跳槽", "裸辞", "辞职",
                                 "离职", "换工作", "换岗", "转行",
                                 "改行", "晋升", "竞聘", "述职",
                                 "转正", "升职", "提干", "提拔",
                                 "评职称", "职称", "评级", "评优",
                                 "返聘",
                                 "降重", "盲审", "中期",
                                 # R4776a：考试证名长尾——四六级/驾照/
                                 # 公考编制同问考运。
                                 "四六级", "英语四级", "英语六级",
                                 "雅思", "托福", "教师资格证",
                                 "普通话", "计算机二级", "驾照",
                                 "考驾照", "科目一", "科目二",
                                 "科目三", "科目四", "自考", "成考",
                                 "专升本", "推免", "复试", "报录比",
                                 "学硕", "专硕", "国考", "省考",
                                 "事业编", "三支一扶", "选调生",
                                 "村官", "事业单位", "公务员",
                                 "二战", "三战", "弃考", "裸考",
                                 "挂科", "重修", "补考", "缓考",
                                 "绩点", "奖学金", "助学金")):
            try:
                if any(k in _n for k in ("星宿", "什么宿", "值日宿")):
                    _xq9 = (huangli_mod.day_query(
                        datetime(_dd.year, _dd.month, _dd.day, 12))
                        or {}).get("xiu", "")
                    if _xq9:
                        _QG9 = {"角": "东方青龙", "亢": "东方青龙",
                                "氐": "东方青龙", "房": "东方青龙",
                                "心": "东方青龙", "尾": "东方青龙",
                                "箕": "东方青龙",
                                "斗": "北方玄武", "牛": "北方玄武",
                                "女": "北方玄武", "虚": "北方玄武",
                                "危": "北方玄武", "室": "北方玄武",
                                "壁": "北方玄武",
                                "奎": "西方白虎", "婁": "西方白虎",
                                "胃": "西方白虎", "昴": "西方白虎",
                                "畢": "西方白虎", "觜": "西方白虎",
                                "參": "西方白虎",
                                "井": "南方朱雀", "鬼": "南方朱雀",
                                "柳": "南方朱雀", "星": "南方朱雀",
                                "張": "南方朱雀", "翼": "南方朱雀",
                                "軫": "南方朱雀"}
                        _xy9 = (huangli_mod.XIUXIU_YIJI.get(_xq9) or {})
                        out.append(
                            f"{_pfx}星宿：{_xq9}宿"
                            f"（{_QG9.get(_xq9, '')}）"
                            + (f"——宜{'、'.join((_xy9.get('yi') or [])[:2])}"
                               if _xy9.get('yi') else ""))
                if any(k in _n for k in ("太岁在", "太岁方位", "太岁方")):
                    _yt9 = (bazi_compute(_dd.year, _dd.month,
                                         _dd.day, 12, "").year or "  ")[1]
                    _td9 = _ZHI_DIR.get(_yt9, "")
                    if _td9:
                        out.append(
                            f"今年太岁方：{_td9}"
                            f"（{_yt9}方，宜静不宜动土）")
                if any(k in _n for k in ("文昌", "考试", "复习",
                                         "逢考", "明天考", "后天考",
                                         # R4551a：同上族。
                                         "考研", "考公", "考编", "教资",
                                         "期末", "期中", "答辩", "论文",
                                         "开题", "毕业设计", "毕业答辩",
                                         "毕业论文", "演讲", "发言",
                                         "试讲", "公开课", "复读",
                                         "上岸", "笔试", "考级", "考证",
                                         # R4571a：同上族。
                                         "保研", "调剂", "找导师", "选导师",
                                         "换导师", "见导师",
                                         "查重", "降重", "盲审", "中期",
                                         # R4776b：同上族——内外两表
                                         # 同构补。
                                         "四六级", "英语四级", "英语六级",
                                         "雅思", "托福", "教师资格证",
                                         "普通话", "计算机二级", "驾照",
                                         "考驾照", "科目一", "科目二",
                                         "科目三", "科目四", "自考",
                                         "成考", "专升本", "推免",
                                         "复试", "报录比", "学硕", "专硕",
                                         "国考", "省考", "事业编",
                                         "三支一扶", "选调生", "村官",
                                         "事业单位", "公务员", "二战",
                                         "三战", "弃考", "裸考", "挂科",
                                         "重修", "补考", "缓考", "绩点",
                                         "奖学金", "助学金",
                                         # R4901e：求职考问法同上族。
                                         "面试", "offer", "录取", "被录",
                                         "考上", "考得上", "应聘",
                                         "求职",
                                         # R4901j：求职跳槽晋升族
                                         # 同上族。
                                         "找工作", "找活儿", "校招",
                                         "社招", "猎头", "内推",
                                         "简历", "招聘", "入职",
                                         "跳槽", "裸辞", "辞职",
                                         "离职", "换工作", "换岗",
                                         "转行", "改行", "晋升",
                                         "竞聘", "述职", "转正",
                                         "升职", "提干", "提拔",
                                         "评职称", "职称", "评级",
                                         "评优", "返聘")) \
                and not any(k in _n for k in
                            # R4791a：「文昌鸡/文昌鱼」是名菜水产
                            # 不是文昌运。
                            ("文昌鸡", "文昌鱼", "文昌虫")):
                    _WC9 = {"甲": "巳", "乙": "午", "丙": "申",
                            "丁": "酉", "戊": "申", "己": "酉",
                            "庚": "亥", "辛": "子", "壬": "寅",
                            "癸": "卯"}
                    _dg9 = (huangli_mod.day_ganzhi(
                        datetime(_dd.year, _dd.month, _dd.day, 12))
                        or ["", ""])[0]
                    _wc9 = _WC9.get(_dg9, "")
                    if _wc9:
                        out.append(
                            f"{_pfx}文昌位：{_ZHI_DIR.get(_wc9, '')}"
                            f"（{_wc9}方——复习/考试朝这坐沾点文气）")
            except Exception:
                pass
        # R4356：月段坐标+节后上班——「月底几号/月初月中」月历段
        # 反查；「国庆后哪天上班/节后上班」_LEGAL_SPANS 段尾+1。
        if any(k in _n for k in ("月底", "月末", "月初", "月中",
                                 "节后上班", "后上班", "假期结束",
                                 "上班第一天", "哪天上班", "几号上班",
                                 "什么时候上班")):
            try:
                import calendar as _cal9b
                _WD9b = "一二三四五六日"
                if any(k in _n for k in ("节后", "后上班", "假期结束",
                                         "上班", "几号上班", "哪天上班")) \
                        and not any(k in _n for k in ("月底", "月末",
                                                      "月初", "月中")):
                    # 假期口语别名→规范名（五一→劳动节、十一→国庆）。
                    _AL9 = {"五一": "劳动", "十一": "国庆",
                            "年假": "春节", "过年": "春节"}
                    _qn9 = _n
                    for _ak9, _av9 in _AL9.items():
                        if _ak9 in _qn9:
                            _qn9 = _qn9.replace(_ak9, _av9)
                    _nm9 = [r for r in _LEGAL_SPANS
                            if (r[0][:2] in _qn9
                                or any(t in _qn9 for t in
                                       ("国庆", "春节", "五一", "劳动",
                                        "清明", "端午", "中秋", "元旦")
                                       if t in r[0]))]
                    _sp9 = next(
                        (r for r in _nm9
                         if r[2] >= _d - timedelta(days=7)), None)
                    if _sp9 is None and _nm9:
                        _sp9 = next(
                            (r for r in sorted(
                                _nm9, key=lambda r: r[1])
                             if r[2] >= _d), None)
                    if _sp9 is None and not _nm9:
                        _sp9 = next(
                            (r for r in sorted(
                                _LEGAL_SPANS, key=lambda r: r[1])
                             if r[2] >= _d), None)
                    if _sp9 is None and _nm9:
                        out.append(
                            f"{_nm9[0][0]}：下一个假期表还没排到")
                    if _sp9:
                        _bk9 = _sp9[2] + timedelta(days=1)
                        out.append(
                            f"{_sp9[0]}后上班：{_bk9.month}月{_bk9.day}日"
                            f" 星期{_WD9b[_bk9.weekday()]}"
                            + (f"（还有{(_bk9 - _d).days}天）"
                               if _bk9 > _d else ""))
                else:
                    _lm9b = _cal9b.monthrange(_dd.year, _dd.month)[1]
                    if "月底" in _n or "月末" in _n:
                        _me9 = date(_dd.year, _dd.month, _lm9b)
                        out.append(
                            f"{_dd.month}月月底：{_lm9b}日"
                            f"（星期{_WD9b[_me9.weekday()]}"
                            + (f"，还有{(_me9 - _d).days}天"
                               if _me9 > _d else "") + "）")
                    elif "月初" in _n and not re.search(
                            # R4896b：「五月初五」是农历日不是
                            # 问「月初」。
                            r"[一二三四五六七八九十冬腊正]月初", _n):
                        out.append(
                            f"{_dd.month}月月初：1日"
                            f"（今天已过{_dd.day - 1}天）")
                    elif "月中" in _n:
                        _mm9d = date(_dd.year, _dd.month, 15)
                        out.append(
                            f"{_dd.month}月月中：15日前后"
                            + (f"（还有{(_mm9d - _d).days}天）"
                               if _mm9d > _d else "（过了）"))
            except Exception:
                pass
        # R4361：个人属性问——「我属什么/我几岁/我什么星座/我是什么命/
        # 我五行属啥」有档必答（与档案层同源真值）；上升/月亮星座
        # 要时辰排盘，档案没时辰就直说。
        if any(k in _n for k in ("我属什么", "我属相", "我几岁",
                                 "我多大", "我什么星座", "我哪个星座",
                                 "TA属什么", "TA几岁", "TA什么星座",
                                 "他属什么", "她属什么", "我是什么命",
                                 "我什么命", "属啥", "上升星座",
                                 "月亮星座", "几岁", "多大年纪",
                                 # R4401：TA/他/她多大·星座·农历生日补键。
                                 "TA多大", "他多大", "她多大", "他几岁",
                                 "她几岁", "TA星座", "他星座", "她星座",
                                 "对象星座", "TA的太阳星座",
                                 # R4581a：「太阳星座」点名问法同门。
                                 "太阳星座", "我的太阳星座",
                                 "他的星座", "她的星座",
                                 # R4421：TA 人称连写/语序变体补键。
                                 "TA属相", "TA的属相", "TA生肖",
                                 "TA生肖属相", "TA是什么星座",
                                 "TA什么命", "TA是什么命", "他什么命",
                                 "她什么命", "TA今年多大", "TA今年几岁",
                                 "他今年多大", "她今年多大",
                                 "农历生日", "阴历生日",
                                 "农历几", "阴历几",
                                 # R4406b：「我/TA 出生星期几」出生日星期
                                 # 反查（不同于生日倒数）。
                                 "出生星期", "出生在星期", "出生是星期",
                                 "出生那天星期", "出生周几",
                                 # R4451：TA 的·我的 连写变体——
                                 # 五行/星座/上升裸写同属个人档。
                                 "TA的五行", "TA五行", "ta五行",
                                 "他的五行", "她的五行",
                                 "对象的五行", "我的五行",
                                 # R4521b：「我五行」无的变体补键
                                 #（TA 侧旧表已收）。
                                 "我五行", "我的日主", "我日主",
                                 "TA的星座", "ta的星座",
                                 "对象的星座", "的上升",
                                 # R4566g：实岁/毛岁别名同岁门。
                                 # R4726a：「周岁」同门（此前静默）。
                                 "虚岁", "实岁", "毛岁", "周岁")):
            try:
                _ta9 = any(k in _n for k in
                           ("TA", "ta", "他", "她", "对象", "另一半"))
                _m9w = next(
                    ((_BIRTHDAY_PARTNER_RE if _ta9
                      else _BIRTHDAY_FACT_RE).match(str(_fp).strip())
                     for _fp in facts or []
                     if (_BIRTHDAY_PARTNER_RE if _ta9
                         else _BIRTHDAY_FACT_RE).match(
                             str(_fp).strip())),
                    None)
                _who9 = "TA" if _ta9 else "你"
                # R4451c：「我的上升」裸写同诚实答（无时辰直说）。
                if "上升" in _n or "月亮星座" in _n:
                    out.append(
                        f"{_who9}的{'上升' if '上升' in _n else '月亮'}"
                        "星座：得出生时辰才排得出来——档案只存了日期，"
                        "去八字盘补个时辰再看")
                elif _m9w:
                    _by9, _bm9, _bd9i = (int(_m9w.group(1)),
                                         int(_m9w.group(2)),
                                         int(_m9w.group(3)))
                    # R4401b：「我/TA农历生日」——存档公历转农历真值。
                    if ("农历" in _n or "阴历" in _n) \
                            and "生日" in _n:
                        _lb9v = lunar.solar_to_lunar(
                            _by9, _bm9, _bd9i)
                        out.append(
                            f"{_who9}的农历生日：{_lb9v.get('month_cn','')}"
                            f"{_lb9v.get('day_cn','')}"
                            f"（{_lb9v.get('ganzhi_year','')}年）")
                    elif any(k in _n for k in
                             ("出生星期", "出生在星期", "出生是星期",
                              "出生那天星期", "出生周几")):
                        _wb9 = date(_by9, _bm9, _bd9i).weekday()
                        out.append(
                            f"{_who9}出生那天：星期"
                            f"{'一二三四五六日'[_wb9]}")
                    elif any(k in _n for k in ("虚岁", "毛岁")):
                        out.append(
                            f"{_who9}的虚岁："
                            f"{_d.year - _by9 + 1}岁")
                    elif ("实岁" in _n or "周岁" in _n) \
                            and "周岁宴" not in _n \
                            and "周岁照" not in _n \
                            and "过周岁" not in _n:
                        # R4726d：周岁要扣未过生日——旧式只减年份
                        # 会把没到老日的人虚加一岁。
                        # R4816a：周岁宴/周岁照是婴俗礼/拍照不是问岁。
                        out.append(
                            f"{_who9}的实岁（周岁）："
                            f"{_d.year - _by9 - ((_d.month, _d.day) < (_bm9, _bd9i))}岁")
                    # R4451b：「TA的五行/我的五行」——日主+五行
                    # （与「金木水火土我属啥」同口径）。
                    elif "五行" in _n:
                        _dg9w2 = _bazi_day_ganzhi(
                            datetime(_by9, _bm9, _bd9i))[0][0]
                        out.append(
                            f"{_who9}的日主：{_dg9w2}"
                            f"（五行属{GAN_ELEM.get(_dg9w2, '')}）")
                    elif any(k in _n for k in ("属什么", "属相", "属啥",
                                               "生肖", "几岁", "多大",
                                               "年纪")) \
                            and "星座" not in _n and "命" not in _n \
                            and not any(k in _n for k in
                                        # R4771a：「猫几岁/狗多大」问
                                        # 宠物不是问你——报你岁数是错答。
                                        ("猫", "狗", "仓鼠", "兔子",
                                         "鹦鹉", "金鱼", "乌龟",
                                         "宠物", "多肉")):
                        if "五行" in _n or "金木水火土" in _n:
                            # 「金木水火土我属啥」问的是日主五行。
                            _dg9w = _bazi_day_ganzhi(
                                datetime(_by9, _bm9, _bd9i))[0][0]
                            out.append(
                                f"{_who9}的日主：{_dg9w}"
                                f"（五行属{GAN_ELEM.get(_dg9w, '')}）")
                        else:
                            if any(k in _n for k in
                                   ("属什么", "属相", "生肖")):
                                _lz9 = lunar.solar_to_lunar(
                                    _by9, _bm9, _bd9i)
                                _zz9 = _lz9.get(
                                    "ganzhi_year", "  ")[1]
                                _sx9 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"[
                                    "子丑寅卯辰巳午未申酉戌亥".index(
                                        _zz9)]
                                out.append(
                                    f"{_who9}的生肖：属{_sx9}")
                        _ag9 = _d.year - _by9 - (
                            (_d.month, _d.day) < (_bm9, _bd9i))
                        if any(k in _n for k in
                               ("几岁", "多大", "年纪")):
                            _ay9 = _d.year + (
                                1 if "明年" in _n else
                                2 if "后年" in _n else 0)
                            out.append(
                                f"{_who9}现在：{_ag9}周岁"
                                + (f"（{_ay9}年满{_ay9 - _by9}岁）"
                                   if _ay9 != _d.year else "")
                                + f"·虚岁{_d.year - _by9 + 1}岁")
                    if "星座" in _n:
                        from guji.xingzuo import sun_sign as _ss9c
                        _sg9c = _ss9c(_bm9, _bd9i, year=_by9) or ""
                        if _sg9c:
                            out.append(
                                f"{_who9}的太阳星座：{_sg9c}")
                    if "什么命" in _n or ("命" in _n
                                          and "属" in _n):
                        _bp9n = bazi_compute(_by9, _bm9, _bd9i, 12, "")
                        _ny9n = (_bp9n.nayin or [""])[0]
                        if _ny9n:
                            out.append(
                                f"{_who9}的年命纳音：{_ny9n}命"
                                f"（{_bp9n.year}年）")
            except Exception:
                pass
        # R4376a：星座配对——「天蝎配狮子/我们星座配吗」走
        # xzmatch 同一套四象分（与星座卡/合婚页同表）。句内点名两
        # 座直判；「我们/我俩」取档案双生日星座。
        if ("配" in _n or "合不合" in _n or "合适吗" in _n
                or "合吗" in _n) and (
                any(k in _n for k in
                    ("白羊", "金牛", "双子", "巨蟹", "狮子", "处女",
                     "天秤", "天蝎", "射手", "摩羯", "水瓶", "双鱼"))
                or "星座" in _n):
            try:
                _SIG9 = ("白羊", "金牛", "双子", "巨蟹", "狮子",
                         "处女", "天秤", "天蝎", "射手", "摩羯",
                         "水瓶", "双鱼")
                _nm9 = [s for s in _SIG9 if s in _n]
                _pa9 = None
                if len(_nm9) >= 2:
                    _pa9 = (_nm9[0], _nm9[1])
                elif not _nm9 and any(
                        k in _n for k in ("我们", "我俩", "我和她",
                                          "我和他", "我跟她",
                                          "我跟他", "两个人")):
                    _b9a = next(
                        (_BIRTHDAY_FACT_RE.match(str(_x).strip())
                         for _x in facts or []
                         if _BIRTHDAY_FACT_RE.match(
                             str(_x).strip())), None)
                    _b9b = next(
                        (_BIRTHDAY_PARTNER_RE.match(str(_x).strip())
                         for _x in facts or []
                         if _BIRTHDAY_PARTNER_RE.match(
                             str(_x).strip())), None)
                    if _b9a and _b9b:
                        from guji.xingzuo import sun_sign as _ss9x
                        _sa9 = _ss9x(int(_b9a.group(2)),
                                     int(_b9a.group(3)),
                                     year=int(_b9a.group(1)))
                        _sb9 = _ss9x(int(_b9b.group(2)),
                                     int(_b9b.group(3)),
                                     year=int(_b9b.group(1)))
                        if _sa9 and _sb9:
                            _pa9 = (_sa9, _sb9)
                if _pa9:
                    _xm9 = xzmatch(_pa9[0], _pa9[1])
                    if _xm9:
                        out.append(
                            f"{_pa9[0]}×{_pa9[1]}："
                            f"{_xm9.get('score', '')}分·"
                            f"{_xm9.get('label', '')}——"
                            f"{_xm9.get('line', '')}")
            except Exception:
                pass
        # R4376b：属相流年——「属羊今年运势/我属羊今年怎么样」
        # 本人或点名属相×当年太岁支，值/合/冲/刑/害/破白话判
        #（与 R4286 属相对判同一张关系表）。
        if ("属" in _n) and any(k in _n for k in
                               ("今年", "明年", "后年", "流年",
                                # R4576d：「属X的事业」无年词默认判当年。
                                "事业", "婚姻", "学业", "健康",
                                "感情", "工作", "桃花", "财运")) \
                and any(k in _n for k in
                        ("运势", "运", "怎么样", "好不好", "顺不",
                         "犯太岁", "冲不冲", "合不合",
                         # R4576d：「属X的今年/话题运」变体补键。
                         "的今年", "的明年", "的后年", "的流年",
                         "事业", "婚姻", "学业", "健康", "感情",
                         "工作", "桃花", "财运", "本命")):
            try:
                _SXz2 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                _ZI9z = "子丑寅卯辰巳午未申酉戌亥"
                _mz9 = None
                for _c9 in _SXz2:
                    if f"属{_c9}" in _n:
                        _mz9 = _c9
                        break
                _who9z = ""
                if _mz9 is None:
                    _ta9z = any(k in _n for k in
                                ("TA", "ta", "他", "她"))
                    _re9z = (_BIRTHDAY_PARTNER_RE if _ta9z
                             else _BIRTHDAY_FACT_RE)
                    _m9z = next(
                        (_re9z.match(str(_x).strip())
                         for _x in facts or []
                         if _re9z.match(str(_x).strip())),
                        None)
                    if _m9z:
                        _lz9z = lunar.solar_to_lunar(
                            int(_m9z.group(1)), int(_m9z.group(2)),
                            int(_m9z.group(3)))
                        _mz9 = _SXz2[_ZI9z.index(
                            _lz9z.get("ganzhi_year", "  ")[1])]
                        _who9z = "TA" if _ta9z else "你"
                if _mz9:
                    _yz9f = _d.year + (1 if "明年" in _n else
                                       2 if "后年" in _n else 0)
                    _yv9 = bazi_compute(_yz9f, 7, 1, 12, "").year
                    _yz2 = _yv9[1]
                    _uz2 = _ZI9z[_SXz2.index(_mz9)]
                    _tri9 = [frozenset(t) for t in (
                        ("申", "子", "辰"), ("巳", "酉", "丑"),
                        ("寅", "午", "戌"), ("亥", "卯", "未"))]
                    # 值/冲/害/破/六合/三合/刑/平白话判。
                    if _uz2 == _yz2:
                        _vd9 = (f"{_yz9f}年是{_mz9}的本命年（值太岁）"
                                f"——宜稳不宜大动，红色小物压一压")
                    elif CHONG.get(_yz2) == _uz2:
                        _vd9 = (f"属{_mz9}{_yz9f}年冲太岁"
                                f"——变动多的年份，大事多留个后手")
                    elif XIANG_HAI.get(_yz2) == _uz2:
                        _vd9 = (f"属{_mz9}{_yz9f}年害太岁"
                                f"——小事磕绊多，人际留点神")
                    elif XIANG_PO.get(_yz2) == _uz2:
                        _vd9 = (f"属{_mz9}{_yz9f}年破太岁"
                                f"——损耗位，钱财合同细点看")
                    elif LIU_HE.get(_yz2) == _uz2:
                        _vd9 = (f"属{_mz9}{_yz9f}年与太岁六合"
                                f"——贵人运在线，宜合作宜推进")
                    elif frozenset((_uz2, _yz2)) in _tri9:
                        _vd9 = (f"属{_mz9}{_yz9f}年与太岁三合"
                                f"——人缘助力足，团队里吃香")
                    elif any((_uz2 == a and _yz2 == b) or
                             (_uz2 == b and _yz2 == a)
                             for (a, b) in XING):
                        _vd9 = (f"属{_mz9}{_yz9f}年刑太岁"
                                f"——容易拧巴的年份，少硬碰硬")
                    else:
                        _vd9 = (f"属{_mz9}{_yz9f}年：与太岁无刑冲"
                                f"——平常年，节奏自己定")
                    out.append((_who9z + "：" if _who9z else "")
                               + _vd9)
            except Exception:
                pass
        # R4366：犯太岁属相榜——「今年/明年哪些属相犯太岁」值+冲+
        # 刑+害+破五档（与 R4261 个人判定同一张关系表）。
        if ("犯太岁" in _n or "太岁" in _n) and any(
                k in _n for k in ("哪些", "什么属相", "哪些属相",
                                  "属相犯", "名单", "有哪几个",
                                  "几个属相", "犯太岁的属相")):
            try:
                _ay9t = _d.year + (1 if "明年" in _n else
                                   2 if "后年" in _n else 0)
                _yb9t = (bazi_compute(_ay9t, 7, 1, 12, "").year
                         or "  ")
                _yz9t = _yb9t[1]
                _ZI9x = "子丑寅卯辰巳午未申酉戌亥"
                _SX9x = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                _rows9 = [("值", _yz9t), ("冲", CHONG.get(_yz9t, "")),
                          ("害", XIANG_HAI.get(_yz9t, "")),
                          ("破", XIANG_PO.get(_yz9t, ""))]
                _xing9 = [z for (a, b) in XING
                          for z in (b if a == _yz9t else
                                    a if b == _yz9t else "")
                          if z]
                # 自刑（辰午酉亥）也计入刑档。
                if _yz9t in "辰午酉亥":
                    _xing9.append(_yz9t)
                _rows9.insert(2, ("刑", _xing9[0] if _xing9 else ""))
                _parts9 = [f"{_SX9x[_ZI9x.index(z)]}（{t}）"
                           for t, z in _rows9 if z]
                out.append(
                    f"{_ay9t}年犯太岁属相："
                    + "、".join(_parts9)
                    + "——刑冲害破从重到轻，属这几位的朋友"
                      "那年宜稳不宜闯")
            except Exception:
                pass
        # R4262：「今年有闰月吗」——lunar.leap_month 天文表真值；
        # 「闰正月/闰腊月」点名问扫 1901-2099 全表（闰正/闰腊天文上
        # 极罕见，本世纪没有就直说，不编）。
        if ("闰月" in _n or "闰几" in _n or any(
                k in _n for k in ("闰正", "闰腊", "闰十二"))) \
                and not re.search(r"(20\d\d|去|前)年", _n):
            try:
                _lm9 = lunar.leap_month(_dd.year)
                _MN9 = ["", "正", "二", "三", "四", "五", "六", "七",
                        "八", "九", "十", "冬", "腊"]
                if "闰正" in _n or "闰一" in _n:
                    _hit9 = next(
                        (_ry9 for _ry9 in range(1901, 2100)
                         if lunar.leap_month(_ry9) == 1), None)
                    out.append(
                        "闰正月：" + (
                            f"{_hit9}年有" if _hit9
                            else "1901-2099 整两百年都没有（天文上极罕见）"))
                elif "闰腊" in _n or "闰十二" in _n:
                    _hit9 = next(
                        (_ry9 for _ry9 in range(1901, 2100)
                         if lunar.leap_month(_ry9) == 12), None)
                    out.append(
                        "闰腊月：" + (
                            f"{_hit9}年有" if _hit9
                            else "1901-2099 整两百年都没有（天文上极罕见）"))
                elif "明年" in _n or "后年" in _n:
                    _oy9 = _dd.year + (2 if "后年" in _n else 1)
                    _olm9 = lunar.leap_month(_oy9)
                    out.append(
                        f"{'后年' if '后年' in _n else '明年'}闰月："
                        + (f"闰{_MN9[_olm9]}月" if _olm9 else "没有"))
                elif _lm9:
                    out.append(
                        f"今年闰月：闰{_MN9[_lm9]}月")
                else:
                    _ly9 = _dd.year + 1
                    while _ly9 <= _dd.year + 5 \
                            and not lunar.leap_month(_ly9):
                        _ly9 += 1
                    _lmn9 = lunar.leap_month(_ly9)
                    out.append(
                        f"今年闰月：没有（{_ly9}年"
                        + (f"闰{_MN9[_lmn9]}月" if _lmn9 else "也没有")
                        + "）")
            except Exception:
                pass
        # R4263：「看黄历/黄历说今天」一句总览——坐标五连打包，
        # 与黄历卡同一份单日数据。
        if any(k in _n for k in ("看黄历", "翻黄历", "老黄历", "黄历说",
                                 "今天黄历", "黄历上",
                                 # R4756a：黄历裸名与别名同门——裸问也出
                                 # 今日总览（「黄历是啥」另带白话定义）。
                                 "黄历", "皇历", "通书", "通胜")):
            try:
                _hl9 = huangli(_dd.isoformat())
                _cs9 = _hl9.get("chongsha") or {}
                _yi9 = "、".join((_hl9.get("yi") or [])[:4]) or "—"
                _ji9 = "、".join((_hl9.get("ji") or [])[:4]) or "—"
                out.append(
                    f"{_pfx}黄历：值神{_hl9.get('zhishen') or '—'}"
                    f"（{'黑道日' if _hl9.get('zhishen_ji') else '黄道日'}），"
                    f"冲{(_cs9.get('chong_animal') or '—')}，"
                    f"宜{ _yi9}｜忌{_ji9}")
            except Exception:
                pass
        # R4264：诞生石/生日花/本命佛静态域——存了生日就有真值
        #（月→石/花、生肖→本命佛，均为通行口径）。
        if any(k in _n for k in ("诞生石", "生日石", "生日花", "本命佛",
                                 "守护佛", "生辰石", "月份花",
                                 # R4751d：守护石别名同门。
                                 "守护石", "守护神")):
            try:
                # R4406：TA 人称同链——「TA本命佛/TA的守护石」取
                # TA 生日（原一律用我档，答错人）。
                _ta9b = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象"))
                _re9b = (_BIRTHDAY_PARTNER_RE if _ta9b
                         else _BIRTHDAY_FACT_RE)
                _who9b = "TA" if _ta9b else "你"
                _m9 = next(
                    (_re9b.match(str(_fp).strip())
                     for _fp in facts or []
                     if _re9b.match(str(_fp).strip())),
                    None)
                if _m9:
                    _y9, _mo9, _dy9 = (int(_m9.group(1)),
                                       int(_m9.group(2)),
                                       int(_m9.group(3)))
                    _ST9 = ["", "石榴石", "紫水晶", "海蓝宝", "钻石",
                            "祖母绿", "珍珠", "红宝石", "橄榄石",
                            "蓝宝石", "碧玺", "黄水晶", "绿松石"]
                    _FL9 = ["", "康乃馨", "紫罗兰", "水仙", "雏菊",
                            "铃兰", "玫瑰", "飞燕草", "剑兰",
                            "紫菀", "万寿菊", "菊花", "冬青"]
                    _BF9 = {"鼠": "千手观音", "牛": "虚空藏菩萨",
                            "虎": "虚空藏菩萨", "兔": "文殊菩萨",
                            "龙": "普贤菩萨", "蛇": "普贤菩萨",
                            "马": "大势至菩萨", "羊": "大日如来",
                            "猴": "大日如来", "鸡": "不动尊菩萨",
                            "狗": "阿弥陀佛", "猪": "阿弥陀佛"}
                    if any(k in _n for k in ("诞生石", "生日石", "生辰石",
                                             # R4751g：守护石=诞生石别名
                                             # 内层发射分支补键。
                                             "守护石")):
                        out.append(
                            f"{_who9b}的诞生石：{_ST9[_mo9]}"
                            f"（{_mo9}月）")
                    if "生日花" in _n or "月份花" in _n:
                        out.append(
                            f"{_who9b}的生日花：{_FL9[_mo9]}"
                            f"（{_mo9}月）")
                    if any(k in _n for k in ("本命佛", "守护佛",
                                             "守护神")):
                        _lz9b = lunar.solar_to_lunar(_y9, _mo9, _dy9)
                        _zz9b = _lz9b.get("ganzhi_year", "  ")[1]
                        _sx9 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"[
                            "子丑寅卯辰巳午未申酉戌亥".index(_zz9b)]
                        out.append(
                            f"{_who9b}的本命佛：{_BF9[_sx9]}"
                            f"（属{_sx9}）")
            except Exception:
                pass
        # R4396：八字/柱域——「我的八字/TA的日柱/我什么日主」
        # 三柱干支现算（时柱缺时直说去八字盘补）。
        if any(k in _n for k in ("八字", "生辰八字", "三柱", "四柱",
                                 "年柱", "月柱", "日柱", "时柱",
                                 "日主", "天干地支")) and any(
                k in _n for k in ("我", "TA", "ta", "他", "她",
                                  "对象", "自己")):
            try:
                _ta9p = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象"))
                _re9p = (_BIRTHDAY_PARTNER_RE if _ta9p
                         else _BIRTHDAY_FACT_RE)
                _m9p = next(
                    (_re9p.match(str(_x).strip())
                     for _x in facts or []
                     if _re9p.match(str(_x).strip())),
                    None)
                if _m9p:
                    _who9p = "TA" if _ta9p else "你"
                    _bp9z = bazi_compute(
                        int(_m9p.group(1)), int(_m9p.group(2)),
                        int(_m9p.group(3)), 12, "")
                    if "年柱" in _n:
                        out.append(
                            f"{_who9p}的年柱：{_bp9z.year}")
                    elif "月柱" in _n:
                        out.append(
                            f"{_who9p}的月柱：{_bp9z.month}")
                    elif "日柱" in _n or "日主" in _n:
                        out.append(
                            f"{_who9p}的日柱：{_bp9z.day}"
                            f"（日主{_bp9z.day[0]}）")
                    elif "时柱" in _n:
                        out.append(
                            f"{_who9p}的时柱：得出生时辰才排——"
                            "档案只存了日期，去八字盘补个时辰")
                    else:
                        out.append(
                            f"{_who9p}的八字（三柱）：{_bp9z.year}年·"
                            f"{_bp9z.month}月·{_bp9z.day}日"
                            "（时辰没存，第四柱去八字盘补）")
            except Exception:
                pass
        # R4381c：「我们差几岁/TA比我大几岁」——双生日在档出
        # 真差值（与 profile_facts 年龄差行同口径）。
        if ("差几岁" in _n or "差多少" in _n or "年龄差" in _n
                or "大几岁" in _n or "小几岁" in _n
                or "比我大" in _n or "比我小" in _n):
            try:
                _ba9 = next(
                    (_BIRTHDAY_FACT_RE.match(str(_x).strip())
                     for _x in facts or []
                     if _BIRTHDAY_FACT_RE.match(str(_x).strip())),
                    None)
                _bb9 = next(
                    (_BIRTHDAY_PARTNER_RE.match(str(_x).strip())
                     for _x in facts or []
                     if _BIRTHDAY_PARTNER_RE.match(str(_x).strip())),
                    None)
                if _ba9 and _bb9:
                    _da9 = (date(int(_bb9.group(1)),
                                 int(_bb9.group(2)),
                                 int(_bb9.group(3)))
                            - date(int(_ba9.group(1)),
                                   int(_ba9.group(2)),
                                   int(_ba9.group(3)))).days
                    _ya9 = abs(_da9) / 365.25
                    if _da9 > 0:
                        out.append(
                            f"年龄差：TA比你小{_ya9:.1f}岁")
                    elif _da9 < 0:
                        out.append(
                            f"年龄差：TA比你大{_ya9:.1f}岁")
                    else:
                        out.append("年龄差：你们同年同月同日生")
            except Exception:
                pass
        # R4371：「TA/我生日送什么」——拿档案生日给个有据方向
        #（诞生石/生肖本命佛都是现成礼意象），不空泛说「送心意」。
        if "生日" in _n and any(k in _n for k in
                                ("送什么", "送礼", "礼物", "送点")):
            try:
                _ta9g = any(k in _n for k in
                            ("TA", "ta", "他", "她", "对象", "另一半"))
                _m9g = next(
                    ((_BIRTHDAY_PARTNER_RE.match(str(_fp).strip())
                      if _ta9g else
                      _BIRTHDAY_FACT_RE.match(str(_fp).strip()))
                     for _fp in facts or []
                     if (_BIRTHDAY_PARTNER_RE.match(str(_fp).strip())
                         if _ta9g else
                         _BIRTHDAY_FACT_RE.match(str(_fp).strip()))),
                    None)
                if _m9g:
                    _gy9, _gm9 = (int(_m9g.group(1)),
                                  int(_m9g.group(2)))
                    _who9g = "TA" if _ta9g else "你"
                    _lz9g = lunar.solar_to_lunar(
                        _gy9, _gm9, int(_m9g.group(3)))
                    _zg9 = _lz9g.get("ganzhi_year", "  ")[1]
                    _sg9 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"[
                        "子丑寅卯辰巳午未申酉戌亥".index(_zg9)]
                    _SG9 = ["", "石榴石", "紫水晶", "海蓝宝", "钻石",
                            "祖母绿", "珍珠", "红宝石", "橄榄石",
                            "蓝宝石", "碧玺", "黄水晶", "绿松石"]
                    out.append(
                        f"{_who9g}生日送礼小方向：{_gm9}月生属{_sg9}"
                        f"——{_SG9[_gm9]}色系的小物或本命佛挂件"
                        f"都沾边；手写的比贵的更入心")
            except Exception:
                pass
        # R4231：「做什么好/吃点什么/有什么建议」——日课白话行
        #（daily.do 与卡面日课同源）+ 时令食俗（节气日 tip 或
        # 命名日 _fest_tip，与横幅/tip 同一张）。
        if any(k in _n for k in ("做什么", "干什么", "该干嘛", "干嘛好",
                                 "什么建议", "有啥建议", "吃点什么",
                                 "吃什么好", "吃什么", "喝什么",
                                 "今晚吃什么", "饿了", "吃啥",
                                 "想吃", "吃东西", "没胃口")) \
                and "饿了么" not in _n \
                and not re.search(r"(?:你|您|小满)饿", _n) \
                and not re.search(
                    r"(?:你|您|小满|铺子|软件|app|它|这)"
                    r"(?:能|可以|会|都会|都有)?.{0,3}(?:什么|啥|哪些)",
                    _n) \
                and not re.search(
                    r"^(?:能|可以|都会|都可以|有啥|有什么|哪些|什么)"
                    r"(?:做什么|干什么|做什么用|干嘛|干啥|什么用)",
                    _n):
            try:
                _do9 = daily(_dd.isoformat()).get("do") or ""
                if _do9:
                    out.append(f"{_pfx}日课：{_do9}")
                _tb9 = _term_banner(_dd)
                if _tb9.get("tip"):
                    out.append(f"{_pfx}节气食俗：{_tb9['tip']}")
                else:
                    _ndf, _nvf = _next_named_day(
                        _n, _d, personal=_personal)
                    if (_ndf == _dd and _nvf):
                        _tf9 = _fest_tip(_nvf)
                        if _tf9:
                            out.append(f"{_pfx}食俗：{_tf9}")
            except Exception:
                pass
        # R4276：方向神活事实——财神/喜神/福神/贵人/煞方一口袋
        #（财神走 huangli_mod.caishen_fang 同源，喜神/福神按天干
        # 通行表，贵人方=天乙贵人支的方位，煞方=冲煞 sha_fang）。
        # 带「往/朝+方位」的问句给方向判定（吉方/煞方/中性）。
        if any(k in _n for k in ("方位", "方向", "往哪", "朝哪",
                                 "喜神", "福神", "贵神", "煞哪",
                                 "煞方", "煞", "往", "朝", "向", "去",
                                 # R4541o：「坐哪/座位」问法同收。
                                 "坐哪", "坐哪边", "坐哪头", "座位",
                                 # R4456d：财神爷/睡哪头/办公桌朝向
                                 # 变体补键。
                                 "财神", "财神在哪", "财神方位",
                                 # R4566d：财位问法同方位门。
                                 "财位", "财位在哪",
                                 "什么方位", "哪头", "睡哪",
                                 # R4461c：财运族点名也发方位行。
                                 "财运", "偏财", "正财", "破财",
                                 "漏财", "守财", "旺财", "发财")):
            try:
                _dt9 = datetime(_dd.year, _dd.month, _dd.day, 12)
                _gd9 = huangli_mod.day_ganzhi(_dt9) or ["", ""]
                _XIF9 = {"甲": "东北", "己": "东北", "乙": "西北",
                         "庚": "西北", "丙": "西南", "辛": "西南",
                         "丁": "南", "壬": "南", "戊": "东南",
                         "癸": "东南"}
                _FUF9 = {"甲": "北", "己": "北", "乙": "西南",
                         "庚": "西南", "丙": "东", "辛": "东",
                         "丁": "东南", "壬": "东南", "戊": "东北",
                         "癸": "东北"}
                _Z2D9 = {"子": "北", "丑": "东北", "寅": "东北",
                         "卯": "东", "辰": "东南", "巳": "东南",
                         "午": "南", "未": "西南", "申": "西南",
                         "酉": "西", "戌": "西北", "亥": "西北"}
                _cs9 = huangli(_dd.isoformat()).get("chongsha") or {}
                _cai9 = huangli_mod.caishen_fang(_dt9)
                _gr9 = huangli_mod.guiren(_dt9)
                _grd9 = [_Z2D9.get(z, z) for z in _gr9]
                _xi9 = _XIF9.get(_gd9[0], "")
                _fu9 = _FUF9.get(_gd9[0], "")
                _sha9 = _cs9.get("sha_fang", "")
                _em9 = False
                if "喜神" in _n:
                    out.append(f"{_pfx}喜神方位：{_xi9 or '—'}")
                    _em9 = True
                if "福神" in _n:
                    out.append(f"{_pfx}福神方位：{_fu9 or '—'}")
                    _em9 = True
                if "贵神" in _n or "贵人方位" in _n:
                    out.append(
                        f"{_pfx}贵人方位：{'、'.join(_grd9) or '—'}")
                    _em9 = True
                if any(k in _n for k in ("财神", "财运", "偏财",
                                         "正财", "旺财", "发财",
                                         "破财", "漏财", "守财",
                                         # R4566d：财位问法同名内门。
                                         "财位")) \
                        and not any(k in _n for k in
                                    # R4771b：「发财树/摇钱树」是绿植名。
                                    ("发财树", "摇钱树", "金钱树")) \
                        and not any(k in _n for k in
                                    # R4930g：财神诞问的是日子
                                    # 不是方位。
                                    ("生日", "诞辰", "出生", "过节",
                                     "接财神", "迎财神")):
                    out.append(f"{_pfx}财神方位：{_cai9}")
                    _em9 = True
                    # R4461d：破财/漏财问句附煞方避忌一句。
                    if any(k in _n for k in ("破财", "漏财")):
                        out.append(
                            f"{_pfx}煞方{_sha9 or '—'}——"
                            "今天避开这方向动大钱")
                # R4930g：财神诞/接财神问日——老话正月初五定式。
                if any(k in _n for k in ("财神生日", "财神诞",
                                         "财神爷生日", "财神过节",
                                         "接财神", "迎财神",
                                         "财神过生日")):
                    out.append(
                        "财神诞：老话正月初五接财神——商铺开市"
                        "最讲究这口（赵公明诞辰三月十五是另一说）")
                    _em9 = True
                # 「煞北/煞方」裸词给煞方；带「冲/凶」的问句由黄历
                # 坐标块出冲煞行（含煞方），不重复。
                # R4901a：桃花煞/红艳煞/三娘煞这类神煞名
                # 不是问方位煞——不发今日煞方。
                if "煞" in _n and "冲" not in _n and "凶" not in _n \
                        and "煞在" not in _n \
                        and not any(k in _n for k in (
                            "桃花煞", "红艳煞", "三娘煞", "灾煞",
                            "劫煞", "亡神煞", "羊刃煞", "白虎煞",
                            "天狗煞", "吊客煞", "披麻煞", "七煞",
                            "天煞", "孤煞", "煞气",
                            # R4906a：风水形煞名同不发方位煞。
                            "天斩煞", "穿堂煞", "尖角煞", "反光煞",
                            "割脚煞", "镰刀煞", "枪煞", "烟囱煞",
                            "独阴煞", "孤阳煞", "光煞", "声煞",
                            "味煞", "电磁煞", "飞刃煞", "廉贞煞",
                            "蜈蚣煞", "顶心煞", "开口煞", "虎口煞",
                            "火形煞", "水煞", "阴煞", "阳煞",
                            "剪刀煞", "尖射煞", "斜冲煞", "冲心煞",
                            "卷帘煞", "峤煞", "孤峰煞", "探头煞",
                            "凹风煞", "树荫煞", "枯井煞", "埋儿煞",
                            "刺面煞", "官门煞", "斗口煞",
                            # R4916c：凶煞/煞星是神煞名、煞白/
                            # 煞费苦心是成语——都不发方位煞。
                            "煞星", "恶煞", "凶煞", "煞神",
                            "凶神", "地煞", "天罡", "煞白",
                            "煞有介事", "煞费苦心", "抹煞",
                            "收煞", "折煞", "扎煞", "熬煞",
                             "忒煞", "闷煞", "急煞", "气煞",
                             "笑煞", "馋煞", "冤煞", "煞尾",
                             "饿煞", "冷煞", "热煞", "吓煞",)):
                    out.append(f"{_pfx}煞方：{_sha9 or '—'}")
                    _em9 = True
                # 「往东走好吗/朝南开行吗」点名方向判定——
                # 吉方=财神/喜神/福神/贵人所含方位，煞方回避。
                _dm9 = re.search(
                    r"[往朝向奔去走]?\s*(东南|东北|西南|西北|东|南|西|北)",
                    _n)
                if _dm9 and any(k in _n for k in
                                ("往", "朝", "向", "奔", "走", "去")) \
                        and not any(k in _n for k in
                                    ("方位", "方向", "哪")) \
                        and not re.search(
                            # R4920a：驾鹤西去/归西是死的婉语——
                            # 「去+西」撞方向判定会答非所问。
                            r"驾鹤|归西|西去|西归|西逝|西沉|"
                            r"西行取经|西天取经|西征|西伐",
                            _n):
                    _wd9 = _dm9.group(1)
                    _good9 = []
                    if _cai9 == _wd9:
                        _good9.append("财神")
                    if _xi9 == _wd9:
                        _good9.append("喜神")
                    if _fu9 == _wd9:
                        _good9.append("福神")
                    if _wd9 in _grd9:
                        _good9.append("贵人")
                    if _sha9 == _wd9:
                        out.append(
                            f"{_pfx}向{_wd9}：今天是煞方，能换方向"
                            "就换一个")
                    elif _good9:
                        out.append(
                            f"{_pfx}向{_wd9}：好方向——"
                            f"今天是{'、'.join(_good9)}方")
                    else:
                        out.append(
                            f"{_pfx}向{_wd9}：不犯煞也不临吉，"
                            "平常走没问题")
                    _em9 = True
                # 泛方向问（往哪/朝哪/去哪/什么方位）没点名→方位四件一把给。
                # R4746a：抽象「方向」（没方向/人生方向）是迷惘话不是
                # 朝向问——发方位四件是错答，留人格域。
                if not _em9 and any(k in _n for k in
                                    ("往哪", "朝哪", "去哪", "方位",
                                     "方向", "朝向", "哪头", "睡哪",
                                     # R4541o：「坐哪/座位」问法同收。
                                     "坐哪", "坐哪边", "坐哪头", "座位")) \
                        and not any(k in _n for k in
                                    ("没方向", "找不到方向", "找不着方向",
                                     "方向感", "人生方向", "职业方向",
                                     "发展方向", "努力方向", "学习方向",
                                     # 「个方向」会误排「朝哪个方向睡」
                                     "迷茫", "的方向")):
                    out.append(
                        f"{_pfx}方位四件：财神{_cai9}、"
                        f"喜神{_xi9 or '—'}、"
                        f"贵人{'、'.join(_grd9) or '—'}、"
                        f"煞{_sha9 or '—'}")
                elif not _em9 and "方位" in _n:
                    out.append(f"{_pfx}财神方位：{_cai9}")
            except Exception:
                pass
        # R4216：时令日内坐标+农历行——「今天几九/几伏/农历几号」。
        # R4401c：「我/TA 农历生日」归个人属性块，别连发今日农历行。
        if any(k in _n for k in ("农历", "阴历", "旧历")) \
                and "生日" not in _n:
            try:
                out.append(f"{_pfx}{_daily_lunar_str(_dd)}")
            except Exception:
                pass
        if any(k in _n for k in ("几九", "数九", "出九",
                                 # R4581e：交九/入九/九九天别名同门。
                                 "交九", "入九", "九九天",
                                 # R4911c：进九/九九歌同门。
                                 "进九", "九九歌", "数九歌",
                                 "消寒图")):
            try:
                from guji.bazi import term_time as _ttn
                _hit9 = False
                for _yyn in (_dd.year, _dd.year - 1):
                    _dzn = (_ttn(_yyn, "冬至") + timedelta(hours=8)).date()
                    _d99n = _dzn + timedelta(days=80)
                    if _dzn <= _dd <= _d99n:
                        _ofs = (_dd - _dzn).days
                        _jn = "一二三四五六七八九"[_ofs // 9]
                        out.append(
                            f"{_pfx}数九：{_jn}九第{_ofs % 9 + 1}天"
                            f"（{_d99n.month}月{_d99n.day}日出九）")
                        _hit9 = True
                        break
                if (not _hit9
                        and not any(k in _n for k in
                                    ("什么时候", "几号", "哪天", "还有几"))):
                    _nx9 = (_ttn(_dd.year, "冬至")
                            + timedelta(hours=8)).date()
                    if _nx9 <= _dd:
                        _nx9 = (_ttn(_dd.year + 1, "冬至")
                                + timedelta(hours=8)).date()
                    out.append(
                        f"{_pfx}数九：今天不在数九期，"
                        f"{_nx9.month}月{_nx9.day}日起")
            except Exception:
                pass
        # R4272：点名数九段——「三九哪天/六九什么时候/九九出九」
        # 窗口外也给段内日期（本冬或下一冬，冬至天文表同源）。
        # R4841c：三九感冒灵/三九胃泰是药名不是数九段。
        if any(k in _n for k in ("一九", "二九", "三九", "四九",
                                 "五九", "六九", "七九", "八九",
                                 "九九", "数九", "出九")) \
                and not any(k in _n for k in
                            ("感冒灵", "胃泰", "999", "三九贴")):
            try:
                from guji.bazi import term_time as _ttj
                _JN9 = "一二三四五六七八九"
                _sj9 = next(
                    (_i for _i, _c in enumerate(_JN9)
                     if f"{_c}九" in _n), None)
                _is_out9 = "出九" in _n and _sj9 is None
                if _is_out9:
                    _sj9 = 9   # 出九 = 九九最后一天（冬至+80，与窗内同口径）
                if _sj9 is not None:
                    for _yyj in (_dd.year - 1, _dd.year):
                        _dzj = (_ttj(_yyj, "冬至")
                                + timedelta(hours=8)).date()
                        _sg9 = _dzj + timedelta(
                            days=80 if _is_out9 else _sj9 * 9)
                        _eg9 = _sg9 + (timedelta(days=0) if _is_out9
                                     else timedelta(days=8))
                        if _dd > _eg9:
                            continue
                        _cj9 = "出九" if _is_out9 else f"{_JN9[_sj9]}九"
                        if _sg9 <= _dd <= _eg9:
                            out.append(
                                f"{_cj9}：就是今天" if _is_out9
                                else f"{_cj9}：今天是{_cj9}第"
                                     f"{(_dd - _sg9).days + 1}天"
                                     f"（{_sg9.month}月{_sg9.day}日到"
                                     f"{_eg9.month}月{_eg9.day}日）")
                        else:
                            out.append(
                                f"{_cj9}：{_sg9.month}月{_sg9.day}日"
                                + ("" if _is_out9 else
                                   f"到{_eg9.month}月{_eg9.day}日")
                                + f"（还有{(_sg9 - _dd).days}天"
                                + ("" if _is_out9 else "起") + "）")
                        break
            except Exception:
                pass
        if any(k in _n for k in ("几伏", "三伏", "入伏了", "出伏了",
                                 "在伏天", "伏天",
                                 # R4911d：「距入伏/头伏末伏」别名同门。
                                 "入伏", "头伏", "初伏", "中伏",
                                 "末伏")):
            try:
                _ru9, _mo9 = _sanfu(_dd.year)
                if _ru9 <= _dd <= _mo9:
                    _mf9 = _mo9 - timedelta(days=9)   # 末伏首日
                    if _dd < _ru9 + timedelta(days=10):
                        _ph9 = "初伏"
                        _dn9 = (_dd - _ru9).days + 1
                    elif _dd < _mf9:
                        _ph9 = "中伏"
                        _dn9 = (_dd - _ru9).days - 9
                    else:
                        _ph9 = "末伏"
                        _dn9 = (_dd - _mf9).days + 1
                    out.append(
                        f"{_pfx}三伏：{_ph9}第{_dn9}天"
                        f"（{_mo9.month}月{_mo9.day}日出伏）")
                elif not any(k in _n for k in
                             ("什么时候", "几号", "哪天", "还有几")):
                    # 过了今年出伏给明年入伏日；问句态让给反查块答。
                    _rv9 = _ru9
                    if _dd > _mo9:
                        _rv9 = _sanfu(_dd.year + 1)[0]
                    out.append(
                        f"{_pfx}三伏：今天不在伏天，"
                        f"{_rv9.month}月{_rv9.day}日入伏")
            except Exception:
                pass
        # R4141：放假/调休问句——_LEGAL_SPANS 与黄历「节后上班」同表：
        # 点名假期给该段，没点名给「今天在不在放/下一假期/补班日」。
        if any(k in _n for k in ("放假", "假期", "调休", "补班",
                                 "几天假", "放不放假", "天假")):
            try:
                import re as _re9
                _named9 = next(
                    (r for r in sorted(
                        _LEGAL_SPANS, key=lambda r: r[1])
                     if r[2] >= _d
                     and any(t in _n for t in _re9.findall(r"..", r[0]))),
                    None)
                if _named9:
                    _n9, _s9, _e9, _a9 = _named9
                    _d9 = (_s9 - _d).days
                    out.append(
                        f"{_n9}假期：{_s9.month}月{_s9.day}日到"
                        f"{_e9.month}月{_e9.day}日"
                        f"（{(_e9 - _s9).days + 1}天）"
                        + ("（就是这几天）" if _s9 <= _d <= _e9
                           else f"（还有{_d9}天）" if _d9 > 0 else ""))
                elif _d in tuple(x for r in _LEGAL_SPANS for x in r[3]):
                    _r9 = next(r for r in _LEGAL_SPANS if _d in r[3])
                    out.append(
                        f"调休：今天是{_r9[0]}补班日（{_r9[1].month}月"
                        f"{_r9[1].day}-{_r9[2].month}月{_r9[2].day}假期调的）")
                else:
                    _inn = next(
                        (r for r in _LEGAL_SPANS if r[1] <= _d <= r[2]),
                        None)
                    if _inn:
                        out.append(
                            f"{_inn[0]}假期：今天就在放假（{_inn[1].month}月"
                            f"{_inn[1].day}日到{_inn[2].month}月{_inn[2].day}日）")
                    else:
                        _nx9 = next(
                            (r for r in sorted(
                                _LEGAL_SPANS, key=lambda r: r[1])
                             if r[1] > _d), None)
                        if _nx9:
                            out.append(
                                f"下一假期{_nx9[0]}：{_nx9[1].month}月"
                                f"{_nx9[1].day}日起放"
                                f"{(_nx9[2] - _nx9[1]).days + 1}天"
                                f"（还有{(_nx9[1] - _d).days}天）")
            except Exception:
                pass
        # R4061：「X什么时候/几号」反查＋「今年还剩几天」——节气走
        # term_time 天文表（与节气横幅同源），节日走公历/农历双表，
        # 除夕走腊月末日；已过自动取明年。
        if "今年还剩" in _n or ("今年" in _n and "几天" in _n) \
                or ("今年" in _n and "倒计时" in _n):
            try:
                out.append(
                    f"今年还剩{(date(_d.year, 12, 31) - _d).days}天")
            except Exception:
                pass
        if any(k in _n for k in ("什么时候", "几号", "哪天", "哪一天",
                                 "还有几天", "还有多少天", "快到了",
                                 "还有多久", "星期几", "周几",
                                 # R4586f：礼拜说法同门。
                                 "礼拜几", "礼拜天", "今天礼拜",
                                 # R4531h：「多久过年/多久放假」——
                                 # 「多久X」语序补键。
                                 "多久", "多长时间",
                                 "什么日子")):
            try:
                # R4106：反查解析抽成 _next_named_day——「什么时候」
                # 反查与「X那天穿什么」命名日偏移共用一条，顺序
                # 节气→跨年/新年→公历节→除夕→农历节。
                _nd, _v = _next_named_day(_n, _d, allow_ambi=True,
                                          personal=_personal)
                # R4101：节日/节气名都没命中时，「星期几/周几/几号/什么
                # 日子」要的是日期本身——按日偏移链的 _dd/_pfx 回声。
                # （「生日几号」留给 profile_facts 的生日倒数答，别抢话。）
                # R4111：月亮词问「几号」由月相块答「下次新月/满月」，
                # 日期回声别抢话。
                if (_nd is None and "生日" not in _n and "出生" not in _n
                        and not any(
                            k in _n for k in
                            ("月亮", "满月", "新月", "月圆", "月缺",
                             "月相"))
                        and any(
                            k in _n for k in
                            ("星期几", "周几", "几号", "什么日子",
                             # R4586f：礼拜说法同收内门。
                             "礼拜几"))
                        # R4591c：座号房号类「几号」问法不归日期
                        # ——归上面的号码老话门。
                        and not any(k in _n for k in (
                            "选几号", "几号位", "坐几号", "几号门",
                            "几号房", "几号楼", "几号车厢", "几号桌",
                            "几号床", "几号机", "房号", "住几号房"))):
                    _wdn2 = "一二三四五六日"
                    out.append(
                        f"{_pfx}：{_dd.month}月{_dd.day}日 "
                        f"星期{_wdn2[_dd.weekday()]}")
                if _nd is not None:
                    _dl3 = (_nd - _d).days
                    # R4241b：段内同名假优先——「国庆还有几天」在
                    # 假期内问，不能答明年倒数。
                    _sp3 = next(
                        (r for r in _LEGAL_SPANS
                         if r[1] <= _d <= r[2]
                         and (r[0][:2] in _v or _v[:2] in r[0])),
                        None)
                    if _sp3 is not None:
                        _left3 = (_sp3[2] - _d).days
                        out.append(
                            f"{_sp3[0]}假期：今天是假期第"
                            f"{(_d - _sp3[1]).days + 1}天"
                            f"（{_sp3[1].month}月{_sp3[1].day}日到"
                            f"{_sp3[2].month}月{_sp3[2].day}日，"
                            + (f"还剩{_left3}天，共"
                               f"{(_sp3[2] - _sp3[1]).days + 1}天）"
                               if _left3 else "今天收尾）"))
                    else:
                        # R4371b：人称变体键回显归一——「我什么时候
                        # 生日」命中也报「我生日：…」不念整串问法。
                        _lb3 = _v
                        if "生日" in _v and _v in _personal:
                            _lb3 = ("我生日" if _v.startswith(
                                ("我", "自己")) else "TA生日")
                        out.append(
                            f"{_lb3}：{_nd.month}月{_nd.day}日"
                            + (f" 星期{'一二三四五六日'[_nd.weekday()]}"
                               if "星期" in _n or "周几" in _n else "")
                            + ("（就是今天）" if _dl3 == 0
                               else f"（还有{_dl3}天）" if _dl3 > 0
                               else "（今年已过）"))
            except Exception:
                pass
        # R4451d：裸报名曰——「TA的生日/我的生日」整句即档案键，
        # 按同一命名日回声出日期+倒数（别等问句词）。
        try:
            _nkey9 = _n.strip("？?。!.，,~～ ")
            if _nkey9 in _personal:
                _nd9 = _personal[_nkey9]
                _dl9 = (_nd9 - _d).days
                _lb9 = ("我生日" if _nkey9.startswith(("我", "自己"))
                        else "TA生日")
                out.append(
                    f"{_lb9}：{_nd9.month}月{_nd9.day}日"
                    + ("（就是今天）" if _dl9 == 0
                       else f"（还有{_dl9}天）" if _dl9 > 0
                       else "（今年已过）"))
        except Exception:
            pass
        # R4451e：胎神档未录——直说没有，不编。
        if "胎神" in _n:
            out.append(
                "胎神方位这档小满还没录——要查去专业黄历，"
                "今天的宜忌以卡面为准")
        # R4456e：看相/测字/风水铺子没这门——直说+指手里有的。
        if any(k in _n for k in ("看相", "相面", "测字", "看风水",
                                 "风水",
                                 # R4491h：看相族长尾——手相面相
                                 # 骨相痣相堪舆同路直答。
                                 "看手相", "看面相", "看骨相",
                                 "痣相", "堪舆", "手相", "面相",
                                 # R4566f：身体征向同诚实答。
                                 "断掌", "掌纹", "下巴长", "下巴短",
                                 "下巴尖", "额头高", "额头窄", "眉相",
                                 "眉毛稀", "眉毛浓", "耳朵大", "耳朵小",
                                 "耳垂", "嘴型", "眼型",
                                 # R4596f：手相线名同门——掌纹线没学直说。
                                 "生命线", "感情线", "事业线",
                                 "智慧线", "婚姻线", "手相线",
                                 # R4876b：命运线同门。
                                 "命运线")):
            out.append(
                "看相测字看风水这门小满没学——挑日子、看方位"
                "黄历页和日签卡里有，去那儿翻翻")
        # R4456f：作息老话——亥时睡卯时起（民俗时辰养生口径一句）。
        if any(k in _n for k in ("几点睡", "几点起", "几点钟睡",
                                 "几点钟起", "什么时候睡",
                                 "什么时候起", "晚睡",
                                 # R4471：作息问法长尾——失眠/睡不
                                 # 着是情绪句，留人格域（有钉）。
                                 "作息", "早睡早起")):
            out.append(
                "老话讲亥时（21–23 点）躺下、卯时（5–7 点）起"
                "最养人——作息按自己节奏，当参考")
        # R4591a：餐次/喝水/澡发老话——老话时辰作息白话。
        if any(k in _n for k in (
                "几点吃早饭", "几点吃午饭", "几点吃晚饭",
                "几点吃饭", "早饭几点", "午饭几点", "晚饭几点",
                "夜宵", "不吃早饭", "早饭不吃", "喝多少水",
                "几点喝水", "八杯水", "多喝水", "午睡", "午觉",
                "下午几点困", "下午犯困", "下午困", "中午睡多久",
                "睡前玩手机", "睡前能玩", "睡前看手机", "睡前刷手机",
                "睡前看手机好", "睡前喝奶", "睡前喝牛奶", "睡前喝水",
                "几天洗一次澡", "多久洗一次澡", "几天洗一次头",
                "多久洗一次头", "多久剪一次头", "多久理发",
                "什么时候剪头", "什么时候理发", "几点洗澡",
                "晚上洗澡好")):
            out.append(
                "老话作息表：辰时（7–9 点）早饭养胃、午时（11–13）"
                "午饭、酉时（17–19）晚饭；睡前少碰手机，牛奶泡脚"
                "助眠老话都认——按你的节奏来，老话做参考")
        # R4501a：天气/物候/日出日落门——铺子手里没有实况数据，
        # 此前落「宜忌中性」是错答（黄历本就不报天）。直说+指路；
        # 天亮天黑/日出入梅同归此门。物候「桂花开了」类同（没录
        # 当年实况）。
        if any(k in _n for k in _CHAT_WEATHER_TERMS) \
                and not re.search(
                    # R4920b：「通风大圣」是猕猴王号——大圣不
                    # 是问天通风。
                    r"大圣|齐天|平天|通风大圣", _n):
            out.append(
                "天气实况这门小满手里没数据——她管的是日子和节气，"
                "看天带伞还是看天气预报准；今天节气坐标和幸运色"
                "黄历页和日签卡里有")
        # R4736d：时差真值门——时区偏移是定数能给真表（此前跟
        # 天气门混发「没数据」是错答；夏令时挪一小时已注明）。
        if any(k in _n for k in ("时差", "跟北京差", "比北京快",
                                 "比北京慢", "差几小时", "差几个小时",
                                 "美国几", "美国现在", "美国那边",
                                 "美国时间", "日本几", "日本现在",
                                 "日本那边", "日本时间", "英国几",
                                 "英国现在", "英国那边", "英国时间",
                                 "纽约", "伦敦", "巴黎", "东京",
                                 "首尔", "悉尼", "洛杉矶", "柏林",
                                 "多伦多", "国外几", "外国几",
                                 "那边几点", "当地时间", "国外时间",
                                 "外国时间")):
            out.append(
                "老话时区表：东京、首尔比北京快 1 小时；悉尼快"
                " 2–3；巴黎、柏林慢 6–7；伦敦慢 7–8；纽约、多伦多"
                "慢 12–13；洛杉矶慢 15–16——夏令时会挪一小时，"
                "以世界时钟为准")
        # R4736e：出行导航诚实门——路线/路况/限行/导航实况没
        # 数据直说（日期型问法走宜出行榜，not 守它）。
        if (any(k in _n for k in ("怎么走", "怎么去", "坐地铁",
                                  "坐公交", "公交怎么", "打车多",
                                  "开车多久", "去机场", "去火车站",
                                  "堵车", "路况", "限行", "限号",
                                  "单双号", "停车费", "导航", "地图",
                                  "定位", "我在哪", "这是哪", "多远",
                                  "多少公里", "充电桩", "ETC", "etc"))
                and not any(d in _n for d in ("哪天", "什么日子",
                                              "吉日", "好日子", "宜"))
                # R4914a：「导航栏/导航页」是界面导航不是问路。
                and not re.search(
                    r"导航(?:栏|页|菜单|键|按钮)|(?:底部|侧边|顶部)导航",
                    _n)):
            out.append(
                "路怎么走铺子手里没地图——路线路况限行看地图 App"
                "和交管号准；出门挑日子老话讲看黄历，宜出行榜在"
                "日签卡和聊天问「哪天出行好」")
        # R4736f：季节白话门——月份老话四季定式（与顺时养生门
        # 同表：3-5春/6-8夏/9-11秋/12-2冬）。
        if any(k in _n for k in ("什么季节", "啥季节", "这个季节",
                                 "几月份了", "现在什么季节", "深秋",
                                 "初秋", "隆冬", "盛夏", "初春",
                                 "晚秋", "初冬", "暮春")):
            _ss9 = {1: "隆冬", 2: "隆冬", 3: "春", 4: "春", 5: "春",
                    6: "夏", 7: "盛夏", 8: "盛夏", 9: "秋", 10: "深秋",
                    11: "深秋", 12: "初冬"}
            out.append(
                f"老话季节：{_dd.month}月属{_ss9[_dd.month]}季——"
                "老话四季定式春生夏长秋收冬藏")
        # R4716d：行情/快讯诚实门——金价股价油价房价汇率与开奖号
        # 都是实况域，手里没数据直说不编（彩票号码随机，谁都算
        # 不准——手气老话走偏财门不拦）。
        if any(k in _n for k in ("金价", "黄金价格", "股价", "股票能",
                                 "基金涨", "基金跌", "比特币", "币价",
                                 "油价", "汽油", "房价", "汇率", "美元兑",
                                 "人民币汇率", "大盘", "股市", "牛市",
                                 # R4716f：词序变体——「基金今天涨吗」
                                 # 基金涨 不连中。
                                 "基金今天", "基金行情", "基金走势",
                                 "基金亏", "基金赚", "买基金", "股票今天",
                                 "股市行情", "股票涨", "股票跌",
                                 "熊市", "彩票号码", "双色球号码",
                                 "大乐透号码", "下期双色球", "开奖号码",
                                 "中奖号码", "新闻联播", "快讯")):
            out.append(
                "行情快讯这门小满手里没数据——她管日子和老话，"
                "行情开奖看正经 App 准；号码是随机出的，谁也"
                "算不准")
        # R4821c：灾害实况门——地震海啸不是行情，应急通报口径。
        # R4917b：汶川/唐山/非典这类年表命中的历史事件走年差
        # 真值，不发「没数据」顶一句。
        if any(k in _n for k in ("地震", "海啸", "火山", "洪水",
                                 "山洪", "干旱", "龙卷风", "泥石流",
                                 "滑坡", "塌方", "雪崩", "疫情",
                                 "核酸")) \
                and not any(k in _n for k in _YEAR9):
            out.append(
                "灾害实况这门小满手里没数据——官方预警通报为准；"
                "黄历管的是日子和老话")
        # R4716e：翻译门——没学直说，不硬翻。
        if any(k in _n for k in ("英语怎么说", "英文怎么说", "翻译一下",
                                 "帮我翻译", "英文翻译", "英语翻译")):
            out.append(
                "翻译这门小满没学——日常话她听得懂，正经翻文件"
                "找翻译软件准")
        # R4501b：天光刻词老话——拂晓/黎明/正午/黄昏/凌晨/夜半
        # 给时辰白话坐标（民俗时辰对表，非实况）。
        _hlg = {"拂晓": "寅时（3–5 点）", "黎明": "卯时（5–7 点）",
                "清晨": "卯时（5–7 点）", "正午": "午时（11–13 点）",
                "日中": "午时（11–13 点）", "黄昏": "酉时（17–19 点）",
                "傍晚": "酉末戌初（18–20 点）",
                "凌晨": "寅卯之交（3–7 点）", "夜半": "子时（23–1 点）",
                "半夜": "子时（23–1 点）", "三更": "子时（23–1 点）",
                "五更": "寅时（3–5 点）",
                # R4561a：十二时辰雅称+一更补。
                "鸡鸣": "丑时（1–3 点）", "平旦": "寅时（3–5 点）",
                "隅中": "巳时（9–11 点）", "日昳": "未时（13–15 点）",
                "哺时": "申时（15–17 点）", "日入": "酉时（17–19 点）",
                "人定": "亥时（21–23 点）", "一更": "戌时（19–21 点）",
                "二更": "亥时（21–23 点）", "四更": "丑时（1–3 点）"}
        _hlg_hits = [k for k in _hlg if k in _n]
        # R4816b：黄昏恋是恋爱型不是刻词；黄昏晓/黄昏市场同理不扣。
        if "黄昏恋" in _n or "黄昏晓" in _n or "黄昏市场" in _n:
            _hlg_hits = [k for k in _hlg_hits if k != "黄昏"]
        # R4918c：「甜半夜」是枣的俗名不是夜里十一点。
        if "甜半夜" in _n:
            _hlg_hits = [k for k in _hlg_hits if k != "半夜"]
        if _hlg_hits:
            out.append(
                "老话时辰白话："
                + "，".join(f"{_k}≈{_hlg[_k]}" for _k in _hlg_hits))
        # R4506c：年龄称谓老话表——及笄/弱冠/而立/不惑…期颐全谱
        # （孔门段+民俗称谓）。
        _ag9 = {"及笄": "女十五岁成人礼", "弱冠": "男二十岁冠礼",
                "而立": "三十岁", "不惑": "四十岁", "知天命": "五十岁",
                "花甲": "六十岁", "耳顺": "六十岁", "古稀": "七十岁",
                "耄耋": "八九十岁", "期颐": "百岁",
                "从心所欲": "七十岁（从心所欲不逾矩）",
                "三十而立": "三十岁", "四十不惑": "四十岁",
                "五十知天命": "五十岁", "六十花甲": "六十岁",
                "七十古稀": "七十岁", "八十耄耋": "八十岁",
                "百岁期颐": "百岁", "成人礼": "十八岁（老话冠笄礼）",
                # R4903b：幼龄/婚龄/寿龄称谓补全。
                "襁褓": "不满周岁的婴儿", "孩提": "两三岁的幼儿",
                "垂髫": "三四岁到八九岁的孩童",
                "总角": "八九岁到十三四岁的孩童",
                "黄口": "十岁以下的孩童",
                "豆蔻年华": "女十三四岁", "金钗之年": "女十二岁",
                "舞勺之年": "男十三到十五岁",
                "舞象之年": "男十五到二十岁",
                "桃李年华": "女二十岁", "花信年华": "女二十四岁",
                "摽梅之年": "女到出嫁年纪",
                "半老徐娘": "中年妇女的风韵说法",
                "杖家": "五十岁（五十杖于家）",
                "杖乡": "六十岁（六十杖于乡）",
                "杖国": "七十岁（七十杖于国）",
                "杖朝": "八十岁（八十杖于朝）",
                "鲐背": "九十岁（背如鲐鱼斑）",
                "悬车": "七十岁辞官——悬车致仕",
                "喜寿": "七十七岁（喜字草体像七十七）",
                "米寿": "八十八岁（米字拆开八十八）",
                "白寿": "九十九岁（百字少一横）",
                "茶寿": "一百零八岁（茶字拆廿加八十八）",
                "虚岁": "落地算一岁——比周岁大一两岁",
                "周岁": "实足年龄——满一年算一岁"}
        _ag9h = [k for k in _ag9 if k in _n]
        if _ag9h:
            out.append("老话年龄称谓："
                       + "，".join(f"{_k}={_ag9[_k]}" for _k in _ag9h))
        # R4751a：星座日期门——十二星座公历日期段是定数。点名座给
        # 点名段，泛问给「你的太阳座」+全表一句；「X座」定式防裸词
        # 误中（双子→双胞胎、处女→非座词）。
        _SG9 = {"白羊": "3/21–4/19", "金牛": "4/20–5/20",
                "双子": "5/21–6/21", "巨蟹": "6/22–7/22",
                "狮子": "7/23–8/22", "处女": "8/23–9/22",
                "天秤": "9/23–10/23", "天蝎": "10/24–11/22",
                "射手": "11/23–12/21", "摩羯": "12/22–1/19",
                "水瓶": "1/20–2/18", "双鱼": "2/19–3/20"}
        _sg9 = [s for s in _SG9 if f"{s}座" in _n]
        # R4923：「X月X日什么星座」点名公历日直出该座——
        # 不再附全表（sun_sign 节气精判，边界日不错座）。
        _mdz9 = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", _n)
        _mm9 = _dd9 = None
        if _mdz9:
            _mm9, _dd9 = int(_mdz9.group(1)), int(_mdz9.group(2))
        else:
            # R4930h：中文数字月日——「十月五号啥星座」同接星座反查
            #（腊/冬/正月是农历词不算公历段，不转）。
            _mcn9 = re.search(
                r"(十一|十二|十|[一二三四五六七八九])月"
                r"(三十一|三十|二十[一二三四五六七八九]?|"
                r"十[一二三四五六七八九]?|廿[一二三四五六七八九]?|"
                r"[一二三四五六七八九])(?:日|号)", _n)
            if _mcn9:
                _CMM9 = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                         "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
                         "十一": 11, "十二": 12}
                def _cnd9(_t):
                    _t = _t.replace("廿", "二十")
                    if _t.isdigit():
                        return int(_t)
                    if "十" in _t:
                        _a, _bb = _t.split("十", 1)
                        return _CMM9.get(_a or "一", 0) * 10 \
                            + _CMM9.get(_bb, 0)
                    return _CMM9.get(_t, 0)
                _mm9 = _CMM9.get(_mcn9.group(1))
                _dd9 = _cnd9(_mcn9.group(2))
        if _mm9 and _dd9 and "星座" in _n:
            try:
                from guji.xingzuo import sun_sign as _ss9m
                _sgn9 = _ss9m(_mm9, _dd9, year=_dd.year)
                if _sgn9:
                    out.append(
                        f"{_mm9}月{_dd9}日："
                        f"{_sgn9}座（按公历生日段算）")
            except Exception:
                pass
        elif _sg9 or any(k in _n for k in
                       ("星座日期", "几月星座", "十二星座",
                        "星座划分", "星座月份", "什么星座")):
            if _sg9:
                out.append(
                    "、".join(f"{_s}座：{_SG9[_s]}" for _s in _sg9)
                    + "（按公历生日段算）")
            else:
                # 个人问（我什么星座）属性门已答太阳座——不再附全表。
                if not any("星座：" in _o or "星座（" in _o
                           for _o in out):
                    out.append(
                        "十二星座按公历生日段分：白羊3/21–4/19、金牛4/20–"
                        "5/20、双子5/21–6/21、巨蟹6/22–7/22、狮子7/23–"
                        "8/22、处女8/23–9/22、天秤9/23–10/23、天蝎10/24–"
                        "11/22、射手11/23–12/21、摩羯12/22–1/19、"
                        "水瓶1/20–2/18、双鱼2/19–3/20")
        # R4751b：合盘指路门——「合不合/八字合吗」泛问给合盘入口。
        if any(k in _n for k in
               ("合不合", "八字合", "合婚", "般配", "配不配",
                "相配吗", "我们配", "配吗", "合得来", "合不合得来",
                # R4751h：「不合/合不来」问法同指。
                "八字不合", "合不来", "属相不合",
                # R4891b：「属相相合吗/属相相配」问法同指。
                "属相合", "属相配", "属相相合",
                # R4751i：「双子配对/星座配对」问法同指。
                "座配对", "座配", "星座配", "配什么", "配谁",
                "和谁配", "跟谁配")) \
                and not any(k in _n for k in
                            # R4751j：「你配吗/配得上」是怼人话不是合婚问。
                            ("你配", "配不配我", "配得上", "配不上")):
            out.append(
                "合不合看合盘——首页「合盘」卡输两人生日出真合盘"
                "（还有「✨ 和明星合盘」选择器）")
        # R4521：黄历行话白话表——问「X是什么意思」给定义行。
        _glo9 = {"黄历": "老黄历——按干支记日、标宜忌的老皇历"
                         "（也叫通书/通胜）",
                 "皇历": "黄历的旧称，同一本",
                 "通书": "黄历的南方叫法，同一本",
                 "通胜": "通书的吉利写法，同黄历",
                 "冲煞": "跟当天生肖相冲的属相+要避的方位",
                 "蛊惑": "惑人心窍的邪法——也指用话迷住人",
                 # R4919f：歇后语上句裸问——出下句正解。
                 "猪八戒照镜子": "歇后语——里外不是人",
                 "黄鼠狼给鸡拜年": "歇后语——没安好心",
                 "水仙不开花": "歇后语——装蒜",
                 "泥菩萨过江": "歇后语——自身难保",
                 "哑巴吃黄连": "歇后语——有苦说不出",
                 "竹篮打水": "歇后语——一场空",
                 "芝麻开花": "歇后语——节节高",
                 "小葱拌豆腐": "歇后语——一清二白",
                 "十五个吊桶": "歇后语——七上八下",
                 "骑驴看唱本": "歇后语——走着瞧",
                 "猫哭耗子": "歇后语——假慈悲",
                 "狗拿耗子": "歇后语——多管闲事",
                 "肉包子打狗": "歇后语——有去无回",
                 "外甥打灯笼": "歇后语——照旧（舅）",
                 "孔夫子搬家": "歇后语——尽是输（书）",
                 "韩信点兵": "歇后语——多多益善",
                 "姜太公钓鱼": "歇后语——愿者上钩",
                 "周瑜打黄盖": "歇后语——一个愿打一个愿挨",
                 "徐庶进曹营": "歇后语——一言不发",
                 "门缝里看人": "歇后语——把人看扁了",
                 "热锅上的蚂蚁": "歇后语——团团转",
                 "丈二和尚": "歇后语——摸不着头脑",
                 "八仙过海": "歇后语——各显神通",
                 "鲁班门前弄大斧": "歇后语——自不量力",
                 "关公门前耍大刀": "歇后语——自不量力",
                 "皇帝不急太监急": "老话——该急的人不急旁人白急",
                 "皇上不急太监急": "老话——该急的人不急旁人白急",
                 # R4920c：收尾批——龙宫厕神床神/星号歇后语。
                 "癞蛤蟆想吃天鹅肉": "老话——痴心妄想",
                 "癞蛤蟆": "老话——「癞蛤蟆想吃天鹅肉」前句",
                 "水晶宫": "老话龙王住的海底宫殿",
                 "龙宫": "老话龙王住的海底宫殿",
                 "东海龙宫": "老话龙王住的海底宫殿",
                 "床婆": "老话床神——保小孩夜里安睡",
                 "床头婆婆": "老话床神——保小孩夜里安睡",
                 "坑三姑": "厕神紫姑的别名",
                 "三姑娘": "厕神紫姑的别名",
                 "天罡地煞": "水浒星号——三十六天罡七十二地煞",
                 "三十六天罡": "水浒星号——三十六天罡七十二地煞",
                 "七十二地煞": "水浒星号——三十六天罡七十二地煞",
                 "三太子": "哪吒/龙王子的俗称",
                 "龙太子": "老话龙王之子",
                 "太子爷": "老话对储君的口语尊称",
                 "驾鹤西去": "老话——人过世的婉语",
                 "西去": "老话婉语可指过世——也指往西走",
                 "归西": "老话——人过世的婉语",
                 "老黄牛": "比喻任劳任怨的人",
                 "孺子牛": "比喻甘为大众服务的人",
                 "哈巴狗": "比喻驯顺的奴才相",
                 "走狗": "比喻受人豢养的帮凶",
                 "替罪羊": "比喻代人受过的人",
                 "应声虫": "比喻随声附和的人",
                 "跟屁虫": "老话——跟人后头转的（戏称）",
                 "寄生虫": "比喻不劳而获依附他人",
                 "糊涂虫": "老话骂糊涂人",
                 "可怜虫": "老话骂/怜人词",
                 "磕头虫": "旧时指一味讨好的人",
                 "凶煞": "凶神恶煞——老话不祥的神煞",
                 "煞星": "老话凶神——凶神恶煞那个煞",
                 "冲": "跟当天属相相冲的意思",
                 "煞": "要避的那个方位",
                 "宜": "这天适合做的事",
                 "忌": "这天要避的事",
                 "诸事不宜": "什么事都不宜办（硬凶日）",
                 "大事勿用": "大事别挑这天办",
                 "余事勿取": "除了宜栏列的，其他都别办",
                 "值日": "今天值班的神——黄道黑道看它",
                 "值神": "今天值班的神——黄道黑道看它",
                 "建除十二神": "建除满平定执破危成收开闭轮值",
                 "太岁": "当年值班的岁神，犯它的属相叫犯太岁",
                 "冲太岁": "跟当年太岁属相相冲",
                 "刑太岁": "跟当年太岁属相相刑",
                 "害太岁": "跟当年太岁属相相害",
                 "破太岁": "跟当年太岁属相相破",
                 "值太岁": "就是本命年，属相跟太岁相同",
                 "日主": "八字日柱的天干，代表你自己",
                 "纳音": "六十甲子两两配一个五行名，比如路旁土",
                 "五行": "金木水火土",
                 "相生相克": "木生火火生土土生金金生水水生木；"
                             "木克土土克水水克火火克金金克木",
                 # R4751c：相生/相克拆词独立键（原只挂在合并词下）。
                 "相生": "木生火火生土土生金金生水水生木",
                 "相克": "木克土土克水水克火火克金金克木",
                 # R4791c：年俗口彩族白话。
                 "守岁": "除夕夜不睡守到新年——辞旧迎新的老规矩",
                 "压岁钱": "长辈给晚辈的压祟钱——原写『压祟』辟邪",
                 "利是": "南方叫法同压岁钱，图个利市口彩",
                 "福倒": "福字倒贴——『倒』谐『到』，福到了",
                 "祭灶": "腊月廿三/廿四送灶王爷上天——小年旧称祭灶节",
                 "做九不做十": "老话做寿做虚岁逢九——九谐久图长久",
                 "男不做三女不做四": "老话男不庆三十女不庆四十——嫌『三散四死』口彩",
                 "寿面": "过寿吃的长面——不断条图长寿口彩",
                 "寿桃": "过寿供的桃形饽饽——西王母蟠桃典故图长寿",
                 # R4796c：月象俗称白话。
                 "蓝月亮": "一个阳历月里第二次满月的俗称",
                 "超级月亮": "近地点满月——看着更大更亮的月亮",
                 "血月": "月全食时月亮发红的说法",
                 "金木水火土": "五行——相生相克的老话底子",
                 "天干地支": "甲乙丙丁戊己庚辛壬癸配子丑寅卯"
                             "辰巳午未申酉戌亥，六十组一轮",
                 "干支": "天干地支的合称",
                 "甲子": "干支表第一组，六十年一轮的开头",
                 # R4541l：奇门八门词——铺子没排奇门盘，如实说+指路。
                 "生门": "奇门遁甲八门里的大吉门（铺子没排奇门盘，"
                         "方位四件就是简化版）",
                 "死门": "奇门遁甲八门里的凶门（同上简化看方位）",
                 "合婚": "两个人八字摆一起看合不合",
                 "合盘": "合婚的口语说法",
                 # R4536j：属相关系档+贵人阴阳+物候词补白话。
                 "六合": "六对最合的属相——子丑合、寅亥合、"
                         "卯戌合、辰酉合、巳申合、午未合",
                 "三合": "三个属相抱团——申子辰合水、寅午戌合火、"
                         "巳酉丑合金、亥卯未合木",
                 "相刑": "属相间的磕碰档，比冲轻（寅巳申三刑这类）",
                 "相害": "属相间暗中拧巴的档（子未害这类）",
                 "相破": "属相间的小摩擦档，比刑害还轻",
                 "阳贵": "白天使的贵人方位（阳贵人）",
                 "阴贵": "夜里使的贵人方位（阴贵人）",
                 "物候": "万物应节气来的样子（桃始华、蝉始鸣这类）",
                 "候应": "同物候——五天为一候，一节气三候",
                 "七十二候": "一年二十四节气各分三候，"
                             "合七十二候的老话历",
                 "贴秋膘": "立秋后吃肉补夏亏的老话",
                 "冬病夏治": "冬天的老毛病趁三伏天贴膏药调",
                 "咬春": "立春吃春饼萝卜的老话",
                 # R4546f：神煞名+紫微宫位白话——铺子排八字盘，
                 # 宫盘看紫微表，如实说。
                 "孤鸾": "孤鸾煞——老话讲的孤星说（别当真，旧说）",
                 "童子": "童子命——民间说法讲前世仙童",
                 "童子命": "民间说法讲前世仙童（还替身是法事的说法，"
                           "铺子没这门）",
                 "魁罡": "庚辰/庚戌/壬辰/戊戌四日主，"
                         "老话主聪明刚烈",
                 "金舆": "神煞名，老话主车马福气",
                 "羊刃": "神煞名，日主禄前一位，老话主刚强",
                 "天德": "吉神名，老话主逢凶化吉",
                 "月德": "吉神名，与天德常并提",
                 "红艳煞": "桃花煞的一种老话名",
                 "命宫": "紫微宫位名——总格（铺子排八字盘，"
                          "宫盘看紫微表）",
                 "身宫": "紫微宫位名——后天趋向（同上）",
                 "官禄宫": "紫微宫位名——看事业（同上）",
                 "迁移宫": "紫微宫位名——看外出变动（同上）",
                 "财帛宫": "紫微宫位名——看钱财（同上）",
                 "夫妻宫": "紫微宫位名——看婚姻（同上）",
                 "子女宫": "紫微宫位名——看子女缘（同上）",
                 "福德宫": "紫微宫位名——看福气心境（同上）",
                 "父母宫": "紫微宫位名——看父母缘（同上）",
                 "兄弟宫": "紫微宫位名——看同辈缘（同上）",
                 "田宅宫": "紫微宫位名——看家宅产（同上）",
                 "疾厄宫": "紫微宫位名——看健康（同上）",
                 # R4556e：深层命理术语白话——铺子排八字盘，
                 # 术语照解不装懂。
                 "藏干": "地支里藏着的天干（巳藏丙戊庚这类）",
                 "通根": "天干在地支藏干里有根——有根才有力气",
                 "透干": "藏干透出到天干——藏着的力露出来",
                 "合化": "两干支合成一个五行（甲己合化土这类）",
                 "拱夹": "两柱中间虚夹出一个字的老话看",
                 "盲派": "命理流派一支，口诀断事向",
                 "子平": "子平法——八字主流派（年月日时四柱那套）",
                 "滴天髓": "命理古籍名，讲格局理气",
                 "岁运并临": "流年干支和大运干支相同的年——"
                             "老话讲看喜忌",
                 "甲己合": "甲和己五合——合化土",
                 "乙庚合": "乙和庚五合——合化金",
                 "天克地冲": "天干相克+地支相冲同时发生——"
                             "老话讲大动",
                 # R4556f：风水术语白话——深讲风水铺子没学。
                 "明堂": "屋前开阔地带（老话讲要亮堂）",
                 "朱雀": "屋前方位名（南方位）",
                 "青龙": "屋左方位名（老话讲青龙宜高）",
                 "白虎": "屋右方位名（老话讲白虎宜低）",
                 "靠山": "屋后要有靠（老话讲背后有靠）",
                 "来水去水": "水口的来去向（风水看水口）",
                 "五黄": "九宫飞星的凶星（五黄廉贞）",
                 "二黑": "九宫飞星的病星（二黑巨门）",
                 "九宫飞星": "九星飞布九宫那套风水盘——"
                             "铺子没排飞星盘",
                 # R4556g：易经卦词白话。
                 "泰卦": "地天泰——通达的卦（否极泰来那个泰）",
                 "乾卦": "六阳爻第一卦，主刚健",
                 "坤卦": "六阴爻，主厚德载物",
                 "否极泰来": "坏到尽头转好的老话",
                 "亢龙有悔": "飞太高要悔——过犹不及",
                 "潜龙勿用": "时机没到先藏着",
                 "飞龙在天": "时机正好放手干",
                 # R4561b：农历月雅称白话。
                 "正月": "农历一月（一年开月）",
                 "腊月": "农历十二月（腊祭月）",
                 "冬月": "农历十一月（冬至所在的月）",
                 "端月": "农历一月雅称",
                 "杏月": "农历二月雅称（杏花月）",
                 "桐月": "农历三月雅称（桐花月）",
                 "梅月": "农历四月雅称（梅雨月）",
                 "蒲月": "农历五月雅称（蒲艾月）",
                 "荷月": "农历六月雅称（荷花月）",
                 "兰月": "农历七月雅称（兰秋月）",
                 "桂月": "农历八月雅称（桂花月）",
                 "菊月": "农历九月雅称（菊花月）",
                 "阳月": "农历十月雅称（小阳春）",
                 "葭月": "农历十一月雅称（葭苇月）",
                 "辜月": "农历十一月雅称（辜=故，吐故纳新）",
                 # R4566j：年龄法定词。
                 "法定婚龄": "男22周岁、女20周岁（现行规定）",
                 "试用期": "最长6个月（合同期越短试用期越短）",
                 "五险一金": "养老+医疗+失业+工伤+生育保险，加公积金",
                 "违约金": "劳动合同一般不讹违约金（培训/竞业例外）",
                 "法定年龄": "成年18周岁（完全民事行为能力）",
                 "成年": "18周岁起",
                 # R4561c：星象老话白话。
                 "荧惑守心": "火星守在心宿的天象（老话讲大凶，"
                             "实际是行星留）",
                 "七星连珠": "几星连一线的天象（老话讲奇观）",
                 "五星连珠": "五星连一线的天象（老话讲奇观）",
                 "日晕": "太阳周围光环——老话「日晕三更雨」",
                 "月晕": "月亮周围光环——老话「月晕午时风」",
                 "彗星": "扫把星本星——古人忌讳，现在是天文常客",
                 "扫把星": "彗星老话名（也借来骂人）",
                 # R4576a：通胜吉神名白话——铺子吉凶看建除+临日
                 # 神煞，通胜神名表本身没排（给释义不编值）。
                 "天恩": "通胜吉神名，主上天降恩",
                 "母仓": "通胜吉神名，主孕育收藏",
                 "时阳": "通胜吉神名，主阳气和暖",
                 #（生气/天后撤出——情绪/歌手高频词不敌冷僻神名）
                 "益后": "通胜吉神名，主后续得益",
                 "金匮": "通胜吉神名，主财库收藏",
                 "宝光": "通胜吉神名，主光彩吉庆",
                 "王日": "通胜吉神名（王神当值日）",
                 "玉堂": "通胜吉神名，主贵气门第",
                 "福生": "通胜吉神名，主福气相生",
                 "月恩": "通胜吉神名，主月德之恩",
                 "四相": "通胜吉神名，主四时相助",
                 "守日": "通胜吉神名，主守成安定",
                 "天巫": "通胜吉神名，主医祷祛邪",
                 "月空": "通胜凶神名，主虚空不利",
                 "岁德": "通胜吉神名，主岁神之德",
                 "阴德": "通胜吉神名，主暗中积福",
                 "五富": "通胜吉神名，主财禄丰足",
                 "天贵": "通胜吉神名，主天赐贵气",
                 # R4686a：称骨族白话——刚落地的新件，行话也要会解。
                 "称骨": "年月日时各配一个重量，合计斤两对歌诀的民俗算法",
                 "骨重": "称骨算出来的重量——二两一到七两二共五十一等",
                 "称骨歌": "骨重对应的四句歌诀（袁天罡称骨歌）",
                 "袁天罡": "唐代星象家——称骨算命托名在他名下",
                 "几两命": "口语问骨重——称骨合计出来的斤两",
                 "相日": "通胜吉神名，主相助相宜",
                 "普护": "通胜吉神名，主普遍护佑",
                 "天医": "通胜吉神名，主医病得愈",
                 "六仪": "通胜吉神名，主礼仪周备",
                 # R4576b：婚俗物件/六礼白话。
                 "纳采": "老话六礼第一步——男方提亲送礼",
                 "问名": "老话六礼——问女方名字生辰",
                 "纳吉": "老话六礼——问卜得吉后定亲",
                 "纳征": "老话六礼——送聘礼正式定婚",
                 "请期": "老话六礼——男方择定婚期求允",
                 "亲迎": "老话六礼——新郎亲去迎新娘",
                 "跨火盆": "老话新娘进门跨火盆去晦气",
                 "坐帐": "老话新人入帐坐福（坐床帐）",
                 "凤冠霞帔": "老话新娘盛装——凤冠加霞帔",
                 "盖头": "老话新娘红盖头，入洞房才挑",
                 "合卺": "老话交杯酒（合卺礼）",
                 "结发": "结发夫妻的由来礼——新婚束发",
                 "洞房": "老话新房（洞房花烛夜）",
                 "压箱底": "老话嫁妆压箱的钱物（体己）",
                 "陪嫁": "老话娘家随嫁的财物",
                 "聘礼": "老话男方下聘的彩礼",
                 # R4576c：丧俗术语白话（R4586a：「百日」改「百日祭」
                 # ——裸「百日」会误中「百日宴」庆生席）。
                 "百日祭": "老话逝者百日祭",
                 "做七": "老话逝者每七天一祭到七七",
                 "烧七": "老话做七时烧纸祭祀",
                 "守灵": "老话灵前守夜陪最后一程",
                 "寿衣": "老话给老人备的寿服",
                 "纸钱": "老话祭祀烧的冥币",
                 # R4581b：八字术语残尾白话。
                 "偏官": "七杀的别名（压力出活那位）",
                 "建禄": "日主临官禄地——老话主自立",
                 "月刃": "月令羊刃（羊刃落月柱）",
                 "化格": "干支合化成局——特殊格局",
                 "专旺": "一行独旺成格（曲直/炎上这类）",
                 "调候": "论寒暑燥湿补偏（冬火夏水）",
                 "通关": "两行相战取中间那位调和",
                 "病药": "有病方为贵——找毛病下药",
                 "扶抑": "弱了扶旺了抑——取平衡的派",
                 "红艳": "神煞名，老话主多情",
                 "孤辰": "神煞名，老话主孤",
                 "寡宿": "神煞名，与孤辰并提",
                 "空亡": "地支虚位——老话主落空不实",
                 # R4581c：三式/宫位残词。
                 "奇门遁甲": "三式之一——排盘看方位时辰（铺子没排）",
                 "六壬": "三式之一大六壬（同上没排）",
                 "太乙": "三式之一太乙神数（同上没排）",
                 "事业宫": "紫微宫位名——看事业（同官禄）",
                 "奴仆宫": "紫微宫位名——看下属朋友缘",
                 # R4581d：节气三候白话。
                 "一候": "节气前五天",
                 "二候": "节气中五天",
                 "三候": "节气后五天（一节气三候共十五天）",
                 "初候": "同一候（节气前五天）",
                 "次候": "同二候（节气中五天）",
                 "末候": "同三候（节气后五天）",
                 "鸿雁来": "白露一候——鸿雁南来",
                 "獭祭鱼": "雨水一候——水獭摆鱼如祭",
                 "桃始华": "惊蛰一候——桃花始开",
                 "蝉始鸣": "夏至二候——蝉开始叫",
                 "半夏生": "夏至三候——半夏药草生",
                 "虹始见": "清明三候——雨后虹现",
                 "雷始收声": "秋分一候——雷收声",
                 "水始涸": "秋分三候——水始干",
                 "豺乃祭兽": "霜降一候——豺摆猎如祭",
                 "刑": "属相相刑（寅巳申/丑戌未/子卯/自刑）",
                 "忙年歌": "老话腊月忙年谣——二十三糖瓜粘起",
                 # R4586c：神明白话——铺子没神坛，给老话身份一句。
                 "月老": "老话姻缘神——牵线那位（求姻缘看红鸾天喜年）",
                 "文曲星": "老话文运星——管文章考运（文昌位看日签卡）",
                 "魁星": "老话考运星——魁星点斗主金榜",
                 "灶王爷": "灶神——老话腊月廿三上天言好事",
                 "土地公": "地方土地神——老话保一方平安",
                 "城隍": "城池守护神——老话管一方阴阳",
                 "关帝": "关圣帝君——老话忠义+武财神",
                 "妈祖": "海神——老话护航出海（妈祖诞三月廿三）",
                 "观音": "观世音菩萨——老话送子救苦（观音诞二月十九）",
                 "如来": "释迦牟尼——佛号（浴佛节四月初八）",
                 "阎王": "老话阴司之主——管生死簿",
                 "判官": "老话阴司判官——掌生死簿笔",
                 "孟婆": "老话奈何桥送汤的婆婆——喝了忘前尘",
                 # R4586d：婚龄称谓白话——纸棉皮木锡钢银金钻一路数。
                 "纸婚": "婚龄老话：结婚一年",
                 "棉婚": "婚龄老话：结婚二年",
                 "皮婚": "婚龄老话：结婚三年",
                 "花果婚": "婚龄老话：结婚四年",
                 "木婚": "婚龄老话：结婚五年",
                 "糖婚": "婚龄老话：结婚六年",
                 "铜婚": "婚龄老话：结婚七年",
                 "陶婚": "婚龄老话：结婚八年",
                 "柳婚": "婚龄老话：结婚九年",
                 "锡婚": "婚龄老话：结婚十年",
                 "钢婚": "婚龄老话：结婚十一年",
                 "丝婚": "婚龄老话：结婚十二年",
                 "花边婚": "婚龄老话：结婚十三年",
                 "象牙婚": "婚龄老话：结婚十四年",
                 "水晶婚": "婚龄老话：结婚十五年",
                 "瓷婚": "婚龄老话：结婚二十年",
                 "银婚": "婚龄老话：结婚二十五年",
                 "珍珠婚": "婚龄老话：结婚三十年",
                 "珊瑚婚": "婚龄老话：结婚三十五年",
                 "红宝石婚": "婚龄老话：结婚四十年",
                 "蓝宝石婚": "婚龄老话：结婚四十五年",
                 "金婚": "婚龄老话：结婚五十年",
                 "翡翠婚": "婚龄老话：结婚五十五年",
                 "钻石婚": "婚龄老话：结婚六十年",
                 # R4601e：春年老话白话——婚期看人不看年。
                 "单春年": "年内一个立春——老话讲婚期看人不看年",
                 "双春年": "年内两个立春——老话「双春兼闰月」宜嫁",
                 "寡妇年": "年内无立春的老话叫法——婚期看人不看年",
                 "无春年": "年内无立春——老话叫盲年，婚期看人不看年",
                 "盲年": "年内无立春老话叫盲年——婚期看人不看年",
                 # R4816c：婚俗礼词族白话（民俗定式，非建议）。
                 "彩礼": "男方下聘给女方的礼钱礼钱物",
                 "嫁妆": "女方出嫁陪送的箱笼财物",
                 "三金": "婚俗三金——金戒指、金项链、金耳环",
                 "改口费": "新人敬茶改口叫爸妈时长辈给的红包",
                 "下车礼": "新娘下轿下车时给的礼钱红包",
                 "离娘肉": "婚俗——女婿送岳家的谢娘肉礼",
                 "伴娘": "婚礼上陪新娘的未婚女伴",
                 "伴郎": "婚礼上陪新郎的未婚男伴",
                 "花童": "婚礼上撒花引路的小孩子",
                 "证婚人": "婚礼上作证婚词的尊长贵宾",
                 "主婚人": "主持婚礼的人——多由尊长担任",
                 # R4816c：恋爱型态族白话（名词义非支招）。
                 "异地恋": "两人两地分隔谈的恋爱",
                 "异国恋": "两人不同国谈的恋爱",
                 "网恋": "网上认识谈的恋爱",
                 "姐弟恋": "女方年长的恋爱",
                 "忘年恋": "年龄差大的恋爱",
                 "黄昏恋": "老年人的恋爱",
                 "师生恋": "师生之间的恋爱",
                 "地下恋": "不公开的恋爱",
                 "办公室恋情": "同事间谈的恋爱",
                 "闪婚": "认识不久就领证结婚",
                 "裸婚": "没房没车没彩礼直接领证",
                 "隐婚": "结了婚不对外声张",
                 "试婚": "婚前同居试过日子",
                 "婚前同居": "领证前先住在一起",
                 "回门": "婚后三朝新娘回娘家省亲",
                 # R4821i：神佛仙族白话（民俗信仰词义）。
                 "佛祖": "释迦牟尼的尊称",
                 "菩萨": "菩提萨埵——观音地藏文殊普贤都是",
                 "罗汉": "阿罗汉——佛弟子果位",
                 "达摩": "禅宗初祖——一苇渡江那位",
                 "济公": "道济和尚——活佛老号",
                 "八仙": "铁拐李汉钟离张果老何仙姑蓝采和吕洞宾韩湘子曹国舅",
                 "红娘": "西厢记牵线的丫鬟——媒人的代称",
                 "黑白无常": "阴司勾魂差——一黑一白两位",
                 "牛头马面": "阴司差役——牛头马面两位",
                 "小鬼": "阴司小差（口语也骂机灵鬼）",
                 "冤魂": "老话含冤未散的魂",
                 "孤魂野鬼": "老话没人祭祀的魂",
                 "魑魅魍魉": "老话山林精怪——泛指坏人",
                 "狐仙": "东北五大仙胡仙（狐狸）",
                 "黄大仙": "黄鼠狼仙黄仙（也是港九仙号）",
                 "蛇仙": "柳仙（五大仙之一）",
                 "柳仙": "蛇的仙号（五大仙之一）",
                 "灰仙": "老鼠仙（五大仙之一）",
                 "白仙": "刺猬仙（五大仙之一）",
                 "五大仙": "胡黄白柳灰——狐黄鼠刺猬蛇鼠",
                 "出马仙": "东北仙家看事的民俗",
                 "保家仙": "供在家里护宅的仙",
                 "仙家": "对仙的敬称",
                 "神婆": "民间看事的妇人",
                 "神汉": "民间看事的男子",
                 "萨满": "北方民族通神的巫者",
                 "巫师": "通神作法的人",
                 "真言": "密宗咒言（六字真言类）",
                 "手印": "密宗手结印契",
                 "结印": "手印的结法",
                 "妖精": "老话物老成精",
                 "精怪": "老话精魅妖怪",
                 # R4826d：戏曲曲艺民乐内功族白话（非遗词义）。
                 "京剧": "国剧——皮黄腔，生旦净丑",
                 "昆曲": "百戏之祖——昆山腔水磨调",
                 "越剧": "浙江嵊州戏——才子佳人腔",
                 "黄梅戏": "安徽地方戏——天仙配那腔",
                 "评剧": "冀东地方戏",
                 "豫剧": "河南梆子腔",
                 "秦腔": "陕西梆子腔——吼起来那位",
                 "川剧": "四川地方戏——变脸吐火绝活",
                 "变脸": "川剧绝活——抹脸变脸谱",
                 "皮影": "灯影戏——兽皮剪影唱戏",
                 "木偶": "傀儡戏——提线布袋都是",
                 "相声": "说学逗唱的曲艺",
                 "评书": "一人说部的曲艺——醒木一拍",
                 "快板": "竹板数来宝曲艺",
                 "大鼓": "京韵大鼓类说唱曲艺",
                 "魔术": "手法障眼把戏",
                 "杂技": "蹬技顶碗绝活戏",
                 "马戏": "驯兽杂技老戏班",
                 "舞龙": "元宵闹灯龙灯舞",
                 "舞狮": "南狮北狮节庆舞",
                 "秧歌": "北方社火扭秧歌",
                 "腰鼓": "陕北鼓舞红绸飞",
                 "古筝": "二十一弦弹拨乐器",
                 "古琴": "七弦琴——文人四艺之首",
                 "二胡": "两根弦胡琴",
                 "琵琶": "曲颈弹拨乐器",
                 "唢呐": "唢呐一响黄金万两——婚丧两用老话",
                 "笛子": "横吹竹笛",
                 "箫": "竖吹竹管",
                 "太极拳": "内家拳——以柔克刚",
                 "八段锦": "八节导引功——宋传至今",
                 "五禽戏": "华佗仿虎鹿熊猿鸟五戏",
                 "站桩": "站式桩功——以站养气",
                 "打坐": "盘坐静功",
                 "冥想": "静心思虑练习",
                 "气功": "导引吐纳功夫",
                 "禅修": "禅宗静修",
                 "葫芦丝": "云南傣味葫芦笙乐器",
                 # R4826e：亲属称谓白话（老话称呼词义）。
                 "妯娌": "兄弟媳妇们互称",
                 "连襟": "姐妹丈夫们互称（一担挑）",
                 "姑父": "姑妈的丈夫",
                 "姨父": "姨妈的丈夫",
                 "表哥": "姑姨舅家年长的男亲",
                 "表姐": "姑姨舅家年长的女亲",
                 "堂弟": "叔伯家年幼的男亲",
                 "堂姐": "叔伯家年长的女亲",
                 "侄女": "兄弟的女儿",
                 "外甥": "姐妹的儿子",
                 "外甥女": "姐妹的女儿",
                 "妗子": "舅妈的北方叫法",
                 "小姨子": "妻子的妹妹",
                 "大伯子": "丈夫的哥哥",
                 "小舅子": "妻子的弟弟",
                 "亲家": "儿女亲家两家互称",
                 "干爹": "认的干亲爹",
                 "干妈": "认的干亲妈",
                 "继父": "母亲再嫁的丈夫",
                 "继母": "父亲再娶的妻子",
                 "养子": "收养的儿子",
                 "养女": "收养的女儿",
                 "岳父": "妻子的父亲",
                 "岳母": "妻子的母亲",
                 "丈母娘": "岳母的口语叫法",
                 "公婆": "丈夫的父母",
                 "婆婆": "丈夫的母亲",
                 "公公": "丈夫的父亲",
                 "儿媳妇": "儿子的媳妇",
                 "女婿": "女儿的丈夫",
                 "嫂子": "哥哥的妻子",
                 "弟妹": "弟弟的妻子",
                 "姐夫": "姐姐的丈夫",
                 "妹夫": "妹妹的丈夫",
                 "小叔子": "丈夫的弟弟",
                 "小姑子": "丈夫的妹妹",
                 "大姑子": "丈夫的姐姐",
                 "侄儿": "兄弟的儿子",
                 "侄子": "兄弟的儿子",
                 "外孙": "女儿的儿子",
                 "孙女": "儿子的女儿",
                 "曾孙": "孙子的儿子",
                 "重孙": "曾孙的口语",
                 "远房亲戚": "宗族疏远的亲戚",
                 "七大姑八大姨": "老话——亲戚多得数不过来",
                 "祖宗": "先人祖辈",
                 "族谱": "宗族世系册",
                 "家谱": "一家世系册",
                 "辈分": "宗族里的排行代次",
                 "老幺": "家里最小的孩子",
                 "独生子": "家里唯一的儿子",
                 "独生女": "家里唯一的女儿",
                 "龙凤胎": "一男一女的双胞胎",
                 # R4826f：古代身份科举白话（民俗词义）。
                 "状元": "科举殿试头名",
                 "榜眼": "殿试第二名",
                 "探花": "殿试第三名",
                 "秀才": "科举生员",
                 "举人": "乡试中榜",
                 "进士": "殿试及第",
                 "翰林": "翰林院官",
                 "太医": "宫廷医官",
                 "御医": "给皇家看病的医官",
                 "郎中": "古代医官——也说大夫",
                 "镖师": "押镖护货的武师",
                 "掌柜": "店铺东家",
                 "伙计": "店里学徒工",
                 "小二": "店家跑堂",
                 "丫鬟": "贴身女仆",
                 "管家": "管家务的总执事",
                 "家丁": "富户家仆",
                 "侍卫": "皇家护卫",
                 "太监": "宫廷宦官",
                 "宫女": "宫廷女侍",
                 "秀女": "候选入宫的女子",
                 "妃子": "皇帝的妾室",
                 "贵妃": "高阶妃位",
                 "皇后": "皇帝的正妻",
                 "皇帝": "天子",
                 "陛下": "对皇帝的敬称",
                 "王爷": "封王的宗室",
                 "公主": "皇帝的女儿",
                 "郡主": "亲王之女",
                 "格格": "满洲旗人女儿的称呼",
                 "驸马": "公主的丈夫",
                 "侠客": "仗义的武人",
                 "大侠": "侠义高手",
                 "女侠": "侠义女子",
                 "掌门": "一派之主",
                 "教主": "一教之主",
                 "盟主": "盟约之首",
                 "帮主": "一帮之主",
                 "寨主": "山寨之主",
                 # R4836a：神话传说人物族白话（民俗词义）。
                 "盘古": "开天辟地的创世神",
                 "女娲": "抟土造人炼石补天的女神",
                 "伏羲": "画八卦教渔猎的人祖",
                 "神农": "尝百草教稼穑的炎帝",
                 "黄帝": "华夏共祖——炎黄子孙的黄",
                 "炎帝": "华夏共祖——炎黄子孙的炎",
                 "蚩尤": "上古战神——涿鹿败给炎黄",
                 "大禹": "治水三过家门不入",
                 "精卫": "衔石填海的神鸟",
                 "愚公": "移山那位倔老头",
                 "夸父": "追日的巨人",
                 "嫦娥": "奔月的仙子——住广寒宫",
                 "后羿": "射九日的英雄——嫦娥丈夫",
                 "吴刚": "月宫砍桂树的",
                 "玉兔": "月宫捣药的兔子",
                 "牛郎织女": "七夕鹊桥相会那对",
                 "七仙女": "玉帝七女儿——配董永那位",
                 "董永": "卖身葬父感天仙的老话主角",
                 "孟姜女": "哭倒长城寻夫的老话主角",
                 "梁山伯": "化蝶故事的男角",
                 "祝英台": "化蝶故事的女角",
                 "梁祝": "梁山伯祝英台——化蝶爱情故事",
                 "西厢记": "王实甫的崔莺莺张生故事",
                 "牡丹亭": "汤显祖还魂记——杜丽娘",
                 "包青天": "包拯的尊称——黑脸月牙",
                 "牛郎星": "河鼓二——牵牛星",
                 "织女星": "天琴座亮星——七夕对岸",
                 "白娘子": "白蛇传的蛇仙白素贞",
                 "许仙": "白蛇传的书生丈夫",
                 "法海": "金山寺收白蛇的和尚",
                 "宝莲灯": "沉香劈山救母那盏灯",
                 "哪咤": "三太子——风火轮乾坤圈",
                 "二郎神": "杨戬——三只眼带哮天犬",
                 "孙悟空": "齐天大圣——大闹天宫那位",
                 "猪八戒": "天蓬元帅投胎的猪",
                 "唐僧": "西天取经的玄奘法师",
                 "沙僧": "卷帘大将——挑担那位",
                 "白骨精": "三打的那位妖精",
                 "龙王": "四海龙宫之主司雨",
                 "哪咤闹海": "抽龙筋的老话故事",
                 "花木兰": "代父从军的女儿",
                 "岳飞": "精忠报国的岳武穆",
                 "关公": "关羽——忠义武圣敬称",
                 "关羽": "忠义武圣——红脸长须",
                 "包拯": "包青天——额上月牙",
                 "诸葛亮": "卧龙先生——草船借箭",
                 "刘备": "刘皇叔——三顾茅庐那位",
                 "曹操": "乱世枭雄——挟天子令诸侯",
                 "张飞": "豹头环眼喝断桥",
                 "赵云": "常山赵子龙",
                 "秦始皇": "统一六国的始皇帝",
                 "汉武帝": "刘彻——开西域的汉武",
                 "唐太宗": "李世民——贞观之治",
                 "康熙": "清圣祖——六十一年长朝",
                 "乾隆": "清高宗——十全老人",
                 "武则天": "唯一女皇帝",
                 "杨贵妃": "杨贵妃玉环——马嵬坡那位",
                 "西施": "四大美人之首——沉鱼",
                 "貂蝉": "四大美人——闭月",
                 "王昭君": "四大美人——落雁和亲",
                 "林黛玉": "红楼梦葬花的林妹妹",
                 "贾宝玉": "红楼含玉生的宝二爷",
                 "薛宝钗": "红楼金钗那位",
                 "王熙凤": "红楼凤辣子",
                 "武松": "景阳冈打虎行者",
                 "潘金莲": "水浒里的潘氏",
                 "西门庆": "水浒里的西门大官人",
                 "武大郎": "卖炊饼的武家老大",
                 "西游记": "四大名著——取经故事",
                 "水浒传": "四大名著——一百单八将",
                 "三国演义": "四大名著——三国故事",
                 "红楼梦": "四大名著——宝黛故事",
                 "封神榜": "武王伐纣封神故事",
                 "聊斋": "蒲松龄的鬼狐集",
                 "山海经": "先秦神话地理奇书",
                 # R4836b：菜系茶酒族白话（饮食文化词义）。
                 "川菜": "四大菜系——麻辣鲜香",
                 "粤菜": "四大菜系——清鲜生猛",
                 "鲁菜": "四大菜系——北方官府菜",
                 "淮扬菜": "四大菜系——刀工精细",
                 "湘菜": "八大菜系——香辣湖南味",
                 "闽菜": "八大菜系——佛跳墙那系",
                 "浙菜": "八大菜系——杭帮清甜",
                 "徽菜": "八大菜系——皖南山货",
                 "八大菜系": "鲁川粤苏闽浙湘徽",
                 "四大菜系": "鲁川粤淮扬",
                 "铁观音": "安溪青茶名品——观音韵",
                 "龙井": "杭州绿茶名品——明前最俏",
                 "碧螺春": "洞庭绿茶——吓煞人香",
                 "普洱": "云南大叶种——越陈越香",
                 "大红袍": "武夷岩茶名丛",
                 "毛尖": "信阳毛尖——绿芽细茶",
                 "功夫茶": "潮汕工夫茶——三杯品工夫",
                 "盖碗茶": "三才碗——天地人一盏",
                 "酥油茶": "藏地酥油茶",
                 "杜康": "酒的代称——杜康造酒老话",
                 "茅台": "酱香酒——国酒名号",
                 "五粮液": "五粮浓香酒",
                 "女儿红": "绍兴黄酒——生女埋藏嫁女开坛",
                 "花雕": "绍兴黄酒雕花坛装",
                 # R4836c：棋牌老话白话（国粹棋艺词义）。
                 "象棋": "楚河汉界——车马炮将",
                 "围棋": "黑白子围地——古称手谈",
                 "五子棋": "五子连珠",
                 "跳棋": "跳格子的彩珠棋",
                 "军棋": "军衔大小的陆战棋",
                 "麻将": "筒条万中发白——国粹牌戏",
                 "扑克": "五十四张纸牌",
                 "斗地主": "三人抢地主纸牌",
                 "牌九": "骨牌比点老戏法",
                 "骰子": "色子——六面点数",
                 "观棋不语": "老话看棋不插嘴才是真君子",
                 "落子无悔": "老话棋落不悔——做事同这理",
                 # R4841a：花木禽兽口彩白话（老话词义）。
                 "牡丹": "花中之王——富贵口彩",
                 "梅花": "岁寒三友——傲雪报春",
                 "兰花": "花中君子——幽香清远",
                 "竹子": "岁寒三友——有节虚心",
                 "菊花": "花中隐士——傲霜耐寒",
                 "荷花": "出淤泥不染——花中君子",
                 "莲花": "佛家圣花——清净口彩",
                 "桂花": "月中仙种——蟾宫折桂的桂",
                 "茉莉": "夏至香雪——窨茶好伴侣",
                 "海棠": "花中神仙——解语花",
                 "杜鹃": "杜鹃是花也是鸟——映山红",
                 "玫瑰": "爱情花——带刺的",
                 "蔷薇": "攀援香花——玫瑰亲缘",
                 "月季": "月月红——花中皇后",
                 "栀子": "栀子花香白如雪",
                 "杏花": "杏花春雨江南",
                 "梨花": "一树梨花压海棠",
                 "梧桐": "凤凰栖梧老话——引凤树",
                 "杨柳": "送别折柳的柳",
                 "松柏": "岁寒然后知松柏之后凋",
                 "岁寒三友": "松竹梅——寒冬三君子",
                 "四君子": "梅兰竹菊",
                 "梅兰竹菊": "花中四君子",
                 "富贵竹": "转运竹口彩绿植",
                 "发财树": "马拉巴栗——讨彩绿植",
                 "仙人掌": "沙漠硬汉——好养",
                 "多肉": "肥厚叶片的懒人植物",
                 "绿萝": "好养水培绿植",
                 "吊兰": "垂蔓绿植",
                 "文竹": "文气案头竹",
                 "仙鹤": "老话松鹤延年——长寿口彩",
                 "锦鲤": "好运口彩鱼——转锦鲤那梗",
                 "鸿雁": "书信代称——大雁传书",
                 "蝉": "知了——居高声自远",
                 "蝴蝶": "庄生梦蝶——梁祝化蝶那位",
                 "蛐蛐": "蟋蟀——秋夜鸣虫",
                 "蝈蝈": "冬鸣虫——葫芦里养",
                 "孔雀": "百鸟之丽——开屏求偶",
                 "八哥": "学舌鸟",
                 "鹦鹉": "鹦哥学舌",
                 "百灵": "草原歌鸟",
                 "萤火虫": "囊萤映雪那点光",
                 "鸣虫": "蟋蟀蝈蝈油葫芦一族",
                 # R4841b：节气谚语白话（老话定式）。
                 "春捂秋冻": "老话春天慢脱衣秋天慢加衣",
                 "冬吃萝卜夏吃姜": "老话时令吃法——不劳医生开药方",
                 "头伏饺子": "头伏饺子二伏面三伏烙饼摊鸡蛋",
                 "数九": "冬至起九九八十一天寒天",
                 "三九": "数九最冷段——三九四九冰上走",
                 "冬九九": "数九歌里八十一天",
                 "三伏": "夏至三庚数头伏——最热段",
                 "腊七腊八": "老话冻掉下巴的日子",
                 "啃秋": "立秋啃瓜的老话",
                 "清明前后种瓜点豆": "老话农时谚语",
                 "冬至饺子夏至面": "老话时令吃法",
                 "立夏蛋": "立夏吃蛋拄心的老话",
                 # R4851a：术数基础词白话（命理词义）。
                 "阴阳": "万物两仪——黑白相济",
                 "八卦": "乾兑离震巽坎艮坤",
                 "天干": "甲乙丙丁戊己庚辛壬癸",
                 "地支": "子丑寅卯辰巳午未申酉戌亥",
                 "属相": "生肖的通称",
                 "生肖": "十二属相——鼠到猪",
                 "八字": "生辰八字——年月日时四柱干支",
                 "四柱": "年月日时四根柱——八字的架",
                 "排盘": "把四柱铺开看——排盘屋里真排",
                 "小运": "一年一换的小运——大运营细账",
                 "旬空": "旬中空亡——日柱轮不到的两位",
                 "墓库": "五行归库——辰戌丑未",
                 "长生": "十二长生头一位——生气之始",
                 "胎元": "受胎之月——命里添参",
                 "星座": "黄道十二宫分属",
                 "水星": "太阳系行星——占星司沟通",
                 "金星": "太阳系行星——占星司爱财",
                 "火星": "太阳系行星——占星司行动",
                 "木星": "太阳系行星——占星司扩张",
                 "土星": "太阳系行星——占星司历练",
                 "本命盘": "出生时刻的星图",
                 "逆行": "占星行星逆行——俗称倒退",
                 "二十四节气": "太阳黄道二十四段——节气谱",
                 "小满": "小得盈满——也是本铺名字的来历",
                 "小雪": "冬令第二节气",
                 "大寒": "二十四节气收尾——最冷段",
                 # R4856a：老话度量衡与功夫词白话（旧制概数）。
                 "一丈": "旧制十尺——约三米三",
                 "一尺": "旧制约三十三厘米",
                 "一寸": "旧制约三厘米三",
                 "一里": "旧制五百米——半公里",
                 "一亩": "旧制约六百六十七平方米",
                 "一升": "旧制约一公斤米——今一公升",
                 "一斗": "旧制十升",
                 "一石": "旧制十斗——读担",
                 "一担": "旧制百斤——挑夫的挑",
                 "一吊钱": "老话一串铜钱——约千文",
                 "一贯钱": "老话一千文铜钱",
                 "一文钱": "一枚铜钱——老话一文难倒英雄汉",
                 "一两银子": "老白银单位——明清值钱",
                 "半斤八两": "老话十六两制——半斤就是八两",
                 "一炷香": "老话约摸半小时",
                 "一盏茶": "老话约摸一刻钟",
                 "一袋烟": "老话一袋烟的工夫——几分钟",
                 "一刹那": "老话瞬间——佛家一念",
                 "一弹指": "老话一弹指顷——六十刹那",
                 "一须臾": "老话一日三十分之一的须臾",
                 "一刻钟": "十五分钟——旧漏刻一刻",
                 # R4861a：老行当旧地名词白话（民俗词义）。
                 "货郎": "摇拨浪鼓走街卖货的",
                 "剃头匠": "挑剃头挑子的老理发师",
                 "补锅匠": "锔锅锔碗的老手艺",
                 "磨刀匠": "磨剪子戗菜刀的吆喝",
                 "篾匠": "编竹器的老手艺",
                 "鲁班": "木匠祖师——公输班",
                 "木匠": "做木作的师傅——鲁班门生",
                 "铁匠": "打铁的——趁热打的老话",
                 "石匠": "凿石刻碑的",
                 "瓦匠": "砌墙盖瓦的",
                 "皮匠": "缝皮修鞋的——三个臭皮匠",
                 "银匠": "打银饰的",
                 "弹棉花": "弓弦弹絮的老行当",
                 "纤夫": "拉纤逆水行船的",
                 "脚夫": "挑脚运货的",
                 "轿夫": "抬轿的",
                 "更夫": "打更报夜的",
                 "打更": "更夫夜里敲梆报时",
                 "衙役": "衙门当差的",
                 "捕快": "缉捕办案的差役",
                 "师爷": "官府幕僚——绍兴师爷出名",
                 "账房": "管账的房间——也说管账人",
                 "账房先生": "管账的老先生",
                 "教书先生": "私塾授课的老先生",
                 "私塾": "民间家塾学堂",
                 "学堂": "老话学校",
                 "书院": "讲学藏书的老学府",
                 "贡院": "乡试考场——号舍考棚",
                 "当铺": "典当东西的老铺子",
                 "票号": "晋商汇兑的老银号",
                 "镖局": "押镖护镖的老行当",
                 "驿站": "官道换马歇脚处",
                 "客栈": "老话旅店——打尖住店",
                 "茶馆": "吃茶歇脚听书处",
                 "酒楼": "老话大饭馆",
                 "戏班": "走码头的戏班子",
                 "科班": "戏班学徒制——坐科出身",
                 "堂会": "宅门里包场的堂会戏",
                 "堂倌": "饭馆跑堂伙计",
                 "跑堂": "饭馆里跑堂上菜的",
                 "货郎担": "货郎的挑子",
                 "剃头挑子": "剃头匠的家当——一头热",
                 "吹糖人": "吹糖塑形的街头手艺",
                 "捏面人": "面塑手艺",
                 "糖画": "糖稀画画的街头手艺",
                 "布袋戏": "掌上木偶戏",
                 "拉洋片": "西洋镜拉片——看图听唱",
                 "西洋镜": "拉洋片的木箱镜",
                 "说书": "评话讲古——醒木惊堂",
                 "双簧": "一人前脸一人后背的曲艺",
                 "口技": "拟声绝活——京中有善口技者",
                 "杂耍": "把式卖艺的总称",
                 "猴戏": "耍猴的老把式",
                 "走江湖": "跑码头卖艺谋生",
                 "算命先生": "摆摊批八字的老行当",
                 "阴阳先生": "看风水的民间先生",
                 "媒婆": "说媒的婆子",
                 "牙婆": "旧时人口买卖牵线婆",
                 "稳婆": "接生婆——收生的",
                 "接生婆": "稳婆收生——老话接生",
                 "奶娘": "乳母——喂奶带孩子",
                 "乳母": "奶娘——受雇哺乳",
                 "教书匠": "私塾先生的贬称",
                 "刀笔吏": "管文书的吏——刀笔",
                 "仵作": "验尸的老行当",
                 "刽子手": "行刑的刀手",
                 "牢头": "牢里管事的",
                 "狱卒": "看牢的差役",
                 "巡夜": "夜里巡街的",
                 "挑夫": "挑担送货的脚力",
                 "货郎鼓": "货郎的拨浪鼓",
                 "拨浪鼓": "货郎手鼓——不郎不郎响",
                 # R4866a：婚俗丧葬白话（老话礼俗词义）。
                 "闹新房": "老话闹洞房——戏谑新人添热闹",
                 "喜糖": "办喜事分的糖",
                 "喜酒": "婚宴的老话叫法",
                 "喜帖": "婚礼请柬",
                 "请柬": "请帖——红白事都用",
                 "司仪": "典礼上掌仪式的",
                 "媒人": "撮合亲事的——媒婆媒公",
                 "聘金": "下聘的礼钱",
                 "六礼": "纳采问名纳吉纳征请期亲迎",
                 "拜堂": "老话拜天地——成亲大礼",
                 "拜天地": "一拜天地二拜高堂夫妻对拜",
                 "交杯酒": "合卺酒——新人交臂而饮",
                 "上头": "老话新娘梳妆加笄礼",
                 "开脸": "老话新娘绞面开脸的礼",
                 "哭嫁": "老话新娘出嫁哭别娘家的俗",
                 "拦门": "老话迎亲拦门讨彩头的俗",
                 "堵门": "接亲时伴娘拦门的老话",
                 "抢亲": "老话抢婚旧俗",
                 "入赘": "男到女家落户——招赘",
                 "招赘": "招女婿上门——入赘",
                 "倒插门": "入赘的俗话",
                 "续弦": "妻死再娶——琴瑟弦续",
                 "填房": "嫁给丧偶男做续弦的",
                 "改嫁": "老话寡妇再嫁",
                 "二婚": "再婚的俗话",
                 "头婚": "头一次成婚",
                 "寡妇": "丧夫的妇人",
                 "鳏夫": "丧妻的男人",
                 "披麻戴孝": "老话重孝服——麻衣孝帽",
                 "守孝": "老话居丧之期",
                 "灵堂": "设灵受吊的堂",
                 "灵柩": "装殓的棺——停灵那口",
                 "棺材": "寿材——老话也叫棺木",
                 "冥币": "纸钱——阴司钱的老话",
                 "纸扎": "扎纸人马屋宅烧化的",
                 "花圈": "吊丧的纸花环",
                 "挽联": "悼挽的对联",
                 "讣告": "报丧的文告",
                 "奔丧": "闻丧赶回的老话",
                 "吊唁": "吊丧慰问——老话吊孝",
                 "吊丧": "吊唁的老话叫法",
                 "出殡": "抬灵下葬的仪程",
                 "送葬": "送灵上山的老话",
                 "下葬": "灵柩入土",
                 "安葬": "埋骨安灵",
                 "入殓": "装棺入殓的仪程",
                 "停灵": "灵柩暂厝待葬",
                 "头七": "老话死后第七日祭",
                 "二七": "老话第二个七日祭",
                 "五七": "老话第五个七日祭",
                 "七七": "老话七个七日祭——断七",
                 "祭祖": "祭先人的老话",
                 "墓碑": "坟前石碑",
                 "坟地": "葬坟的地——老话阴宅",
                 "祖坟": "祖上坟莹",
                 "迁坟": "移坟另葬的老话",
                 "骨灰": "火化后的骨殖",
                 "骨灰盒": "盛骨灰的匣",
                 "殡仪馆": "治丧火化的地方",
                 "火葬": "火化安葬",
                 "土葬": "老话棺葬入土",
                 "海葬": "骨灰撒海的葬法",
                 "天葬": "藏地鸟葬旧俗",
                 "公墓": "公共墓地",
                 "陵园": "墓园——安葬的园林",
                 # R4871a：敬谦称白话（老话称呼词义）。
                 "令尊": "敬称对方父亲",
                 "令堂": "敬称对方母亲",
                 "令郎": "敬称对方儿子",
                 "令爱": "敬称对方女儿——也说令媛",
                 "家父": "谦称自己父亲",
                 "家母": "谦称自己母亲",
                 "家严": "家父的旧称",
                 "家慈": "家母的旧称",
                 "家兄": "谦称自己哥哥",
                 "家姐": "谦称自己姐姐",
                 "舍弟": "谦称自己弟弟",
                 "舍妹": "谦称自己妹妹",
                 "犬子": "谦称自己儿子",
                 "小女": "谦称自己女儿",
                 "拙荆": "谦称自己妻子",
                 "贱内": "谦称自己妻子（旧称）",
                 "内人": "对人称自己的妻子",
                 "外子": "对人称自己的丈夫",
                 "夫君": "妻子称丈夫",
                 "娘子": "老话称妻子/少妇",
                 "官人": "老话妻称夫",
                 "相公": "老话妻称夫/称读书人",
                 "老爷": "旧称主子/对人称夫",
                 "夫人": "尊称对方妻子",
                 "太太": "对已婚女士的称呼",
                 "少爷": "旧称主人家的儿子",
                 "小姐": "对未婚女士的称呼",
                 "公子": "旧称人子/风流少年",
                 "姑娘": "对年轻女子的称呼",
                 "阁下": "敬称对方——公函体面话",
                 "足下": "敬称同辈朋友（旧）",
                 "仁兄": "敬称同辈年长者",
                 "贤弟": "敬称同辈年幼者",
                 "贤侄": "敬称晚辈子侄",
                 "恩师": "有恩的师长",
                 "师父": "授艺的师——一日为师",
                 "师傅": "对有技艺者的称呼",
                 "师母": "师父的妻子",
                 "师娘": "师父的妻子（口语）",
                 "师兄": "同门年长的男同学",
                 "师弟": "同门年幼的男同学",
                 "师姐": "同门年长的女同学",
                 "师妹": "同门年幼的女同学",
                 "徒儿": "师父对徒弟的称呼",
                 "弟子": "学生门徒自称",
                 "门生": "老师的学生",
                 "晚生": "后辈对前辈的谦称",
                 "后生": "年轻后辈",
                 "前辈": "年长的先行者",
                 "后辈": "晚辈后人",
                 "同僚": "旧时同事",
                 "同窗": "老同学",
                 "父老": "乡里长者",
                 "长辈": "辈分大的亲属",
                 "晚辈": "辈分小的",
                 "平辈": "同辈人",
                 # R4871b：亲属称呼白话补尾（老话叫法）。
                 "表叔": "表兄弟辈的叔",
                 "表舅": "母亲的表兄弟",
                 "姑婆": "祖父的姐妹",
                 "姨婆": "祖母的姐妹",
                 "舅公": "祖母的兄弟",
                 "叔公": "祖父的弟弟",
                 "太爷爷": "曾祖父的口语",
                 "太奶奶": "曾祖母的口语",
                 "太姥爷": "外曾祖父的口语",
                 "太姥姥": "外曾祖母的口语",
                 "太公": "曾祖的老话叫法",
                 "太婆": "曾祖母的老话叫法",
                 "老爷子": "对老者的称呼/称自己父亲",
                 "老太太": "对老妇的称呼/称自己母亲",
                 "老伴": "老来夫妻互称",
                 "老丈人": "岳父的口语",
                 "丈人": "岳父的老话",
                 "丈母": "岳母的老话",
                 "小姨": "母亲的妹妹",
                 "小姑": "父亲的妹妹",
                 "小舅": "母亲的弟弟",
                 "大舅": "母亲的哥哥",
                 "大姨妈": "母亲的大姐/月经的戏称",
                 "大姨": "母亲的大姐",
                 "二姨": "母亲二姐类排称",
                 "三叔": "父亲三弟类排称",
                 "大伯": "父亲的大哥",
                 "二伯": "父亲的二哥",
                 "三姑": "父亲三妹类排称",
                 "四婶": "四叔的妻子类排称",
                 "舅舅": "母亲的兄弟",
                 "舅妈": "舅舅的妻子",
                 "姑妈": "父亲的姐妹",
                 "姨妈": "母亲的姐妹",
                 "叔叔": "父亲的弟弟/对男客称呼",
                 "婶婶": "叔叔的妻子",
                 "伯伯": "父亲的哥哥/对长者称呼",
                 "伯母": "伯伯的妻子",
                 "阿姨": "母亲姐妹/对女客称呼",
                 "大哥": "兄长/对男客称呼",
                 "大姐": "姐姐/对女客称呼",
                 "大嫂": "大哥的妻子/对妇称呼",
                 "大爷": "大伯/对老者的称呼",
                 "大娘": "大伯的妻子/对老妇称呼",
                 "大叔": "对中年男的称呼",
                 "大婶": "对中年妇的称呼",
                 # R4876c：佛道法器/婚俗物/丧俗物/节令食俗/
                 # 年俗物/旧器物白话（老话词义）。
                 "念珠": "念佛数的珠——一百单八颗",
                 "佛珠": "念珠的佛家叫法",
                 "线香": "细支的供香",
                 "檀香": "檀香木的香料",
                 "香炉": "焚香的炉",
                 "莲花灯": "荷花灯——中元放的灯",
                 "长明灯": "佛前长燃的灯",
                 "佛龛": "供佛的小阁",
                 "神龛": "供神主的小阁",
                 "供桌": "摆供品的桌",
                 "蒲团": "跪拜打坐的圆垫",
                 "袈裟": "僧人的法衣",
                 "道袍": "道人的袍服",
                 "拂尘": "道人手里的尘尾",
                 "照妖镜": "神话里照妖的镜",
                 "乾坤圈": "哪吒手里的金圈",
                 "混天绫": "哪吒身上的红绫",
                 "金箍棒": "孙悟空的定海神针铁",
                 "紧箍咒": "唐僧收服孙悟空的咒",
                 "玉佩": "身上佩的玉饰",
                 "长命锁": "小儿戴的锁形银饰——讨长命",
                 "银锁": "长命锁的银件",
                 "铜镜": "照面的铜鉴",
                 "铜钱": "外圆内方的老钱",
                 "古钱": "老铜钱",
                 "算盘": "珠算的老算具",
                 "杆秤": "老称重的秤杆",
                 "戥子": "称金银药材的小秤",
                 "日晷": "看日影计时的高晷",
                 "漏刻": "水漏计时的老钟",
                 "沙漏": "流沙计时的器",
                 "龙凤烛": "花烛——婚房点的龙凤烛",
                 "花轿": "老话娶亲的彩轿",
                 "喜帕": "新娘的红盖头",
                 "凤冠": "凤冠霞帔的冠——新娘冠",
                 "霞帔": "凤冠霞帔的帔——新娘披肩",
                 "绣球": "抛绣球招亲的彩球",
                 "同心结": "盘长结——同心口彩",
                 "同心锁": "情人锁——锁在桥廊的口彩",
                 "纸人纸马": "纸扎人马——烧化的",
                 "引魂幡": "老话引路的丧幡",
                 "孝幡": "孝家打的丧幡",
                 "灵位": "写名受供的牌位",
                 "牌位": "灵位木牌",
                 "神主": "牌位的老话叫法",
                 "遗像": "先人留下的像",
                 "遗照": "遗像的照片",
                 "青团": "清明寒食艾草团",
                 "艾草": "端午挂门驱五毒的艾",
                 "菖蒲": "端午挂的蒲剑",
                 "雄黄酒": "端午洒涂驱五毒的酒",
                 "茱萸": "重阳插戴的茱萸枝",
                 "菊花酒": "重阳节的菊酒",
                 "月饼": "中秋团圆饼",
                 "粽子": "端午角黍——祭屈原的粽",
                 "汤圆": "元宵浮圆子——团圆口彩",
                 "年糕": "年年高的谐音糕",
                 "灶糖": "小年祭灶的糖瓜",
                 "麻糖": "灶糖芝麻糖",
                 "糖瓜": "小年祭灶糖",
                 "屠苏酒": "元日喝的屠苏酒",
                 "门神": "门上贴的秦琼敬德",
                 "窗花": "剪的窗纸花",
                 "灯谜": "元宵灯上猜的谜",
                 "花灯": "元宵扎的彩",
                 "鞭炮": "爆竹成串——驱年兽的响",
                 "爆竹": "爆竿——最早的鞭炮",
                 "年货": "腊月备的年货",
                 "桃符": "春联的老根——桃木板",
                 "春联": "桃符演来的对子",
                 "福字": "倒贴的福——福到了",
                 # R4881a：古代官职白话（老话词义）。
                 "县令": "一县之长——七品官",
                 "知府": "一府之长",
                 "巡抚": "一省之长",
                 "总督": "管数省的封疆大吏",
                 "尚书": "六部的首长",
                 "侍郎": "尚书的副手",
                 "御史": "纠劾百官的言官",
                 "丞相": "百官之长",
                 "将军": "领兵的将",
                 "校尉": "军中校官",
                 "都尉": "武职都尉",
                 "刺史": "一州之长",
                 "太守": "一郡之长",
                 "知县": "县令的宋后叫法",
                 "县丞": "县令的佐官",
                 "主簿": "管文书簿籍的佐官",
                 "捕头": "捕快的头儿",
                 "提督": "一省武职长官",
                 "总兵": "绿营镇守将",
                 "参将": "总兵下的将",
                 "千总": "绿营千总之职",
                 "把总": "千总下的小官",
                 "太后": "皇帝的母亲",
                 "太上皇": "退位的皇帝",
                 "太子": "册立的储君",
                 "皇子": "皇帝的儿子",
                 "世子": "王爵的嫡嗣",
                 "国公": "公爵的俗称",
                 "侯爷": "侯爵的俗称",
                 # R4881b：旧建筑/老地名白话。
                 "衙门": "官府的厅堂",
                 "县衙": "县官的衙门",
                 "府衙": "府官的衙门",
                 "城门": "城垣的门",
                 "城墙": "围城的墙垣",
                 "烽火台": "燃烟报警的高台",
                 "城楼": "城门上的楼",
                 "鼓楼": "击鼓报时的楼",
                 "钟楼": "撞钟报时的楼",
                 "牌坊": "旌表的门楼——贞节坊功德坊",
                 "祠堂": "祭祖的祠宇",
                 "家庙": "一族的祠堂",
                 "宗庙": "帝王祭祖之庙",
                 "太庙": "皇家的宗庙",
                 "文庙": "孔庙",
                 "武庙": "关岳庙",
                 "土地庙": "供土地的小庙",
                 "山神庙": "供山神的庙",
                 "道观": "道士的庙观",
                 "佛寺": "供佛的寺",
                 "寺庙": "庙的通称",
                 "庵堂": "尼姑的寺",
                 "藏经阁": "藏经卷的楼",
                 "宝塔": "佛塔的俗称",
                 "舍利塔": "瘗舍利的塔",
                 "石窟": "山崖凿的佛龛群",
                 "胡同": "元大都留下的巷名",
                 "弄堂": "江南的窄巷",
                 "四合院": "北地四面的宅院",
                 "天井": "院中天开的一口",
                 "影壁": "门口挡冲的壁",
                 "照壁": "影壁的别称",
                 "回廊": "回环的廊",
                 "水榭": "临水的榭",
                 "轿子": "抬人的肩舆",
                 "马车": "马拉的车",
                 "牛车": "牛拉的车",
                 "独轮车": "鸡公车",
                 "黄包车": "人力车",
                 "帆船": "张帆的船",
                 "乌篷船": "绍兴的乌篷小舟",
                 "画舫": "雕饰的游船",
                 "渡船": "摆渡的船",
                 "集市": "赶集的场",
                 "赶场": "赶集",
                 "墟市": "乡间的集",
                 "米市": "粮米交易市",
                 "钱庄": "老式的银钱铺",
                 "银号": "钱庄的别称",
                 # R4881c：老文书契约白话。
                 "地契": "田地买卖的契",
                 "房契": "房产的契",
                 "契书": "契约文书",
                 "契约": "立下为凭的文约",
                 "借据": "借钱的字据",
                 "当票": "典当取赎的票",
                 "银票": "票号兑银的票",
                 "汇票": "异地汇兑的票",
                 "路引": "远行过关的凭照",
                 "文书": "公文契卷的统称",
                 "告示": "官府张贴的榜",
                 "榜文": "张榜的文",
                 "通缉令": "缉拿人的文书",
                 "状纸": "告状的状",
                 "画押": "签押画十字",
                 "中人": "买卖的中证",
                 "保人": "作保的人",
                 "见证人": "作证的人",
                 # R4881d：老话时间白话。
                 "晨钟暮鼓": "寺院晨钟暮鼓——也喻警世",
                 "日上三竿": "太阳升得很高——起晚的戏谑",
                 "晌午": "中午",
                 "平明": "天刚亮",
                 # R4886b：古代刑罚白话（老话词义）。
                 "凌迟": "老话千刀万剐的极刑",
                 "斩首": "砍头的刑",
                 "绞刑": "绞缢的刑",
                 "充军": "发配边疆充军的流刑",
                 "流放": "远流放的刑",
                 "刺配": "刺面发配的刑",
                 "杖刑": "杖责的刑",
                 "笞刑": "笞打的轻刑",
                 "枷号": "戴枷示众的刑",
                 "站笼": "立枷站死的酷刑",
                 "大辟": "死刑的古称",
                 "五刑": "墨劓剕宫大辟五刑",
                 "诛九族": "老话株连九族的极诛",
                 "满门抄斩": "全家处斩的极诛",
                 "秋后问斩": "老话秋后行刑——斩监候待秋审",
                 "午时三刻": "老话行刑的点——约11点45",
                 "法场": "行刑的场",
                 "斩监候": "斩刑候秋审再决",
                 "秋审": "老话秋后复核死囚的审",
                 # R4886c：科举白话。
                 "童生": "未进学的考生——不论年纪",
                 "监生": "国子监的生员",
                 "贡生": "选送入监的生员",
                 "廪生": "吃官廪的生员",
                 "庠生": "府县学的生员——秀才学名",
                 "解元": "乡试头名",
                 "会元": "会试头名",
                 "传胪": "殿试唱名——二甲头名",
                 "殿试": "金殿的终试",
                 "会试": "京师的春闱",
                 "乡试": "省城的秋闱",
                 "院试": "进学的末考——中者为秀才",
                 "童试": "考秀才的试",
                 "连中三元": "解元会元状元连中",
                 "金榜": "殿试的榜",
                 "题名": "写上名字——金榜题名",
                 "杏榜": "会试的榜（杏花放时）",
                 "桂榜": "乡试的榜（桂花放时）",
                 "蟾宫折桂": "老话登科——月中折桂",
                 "独占鳌头": "老话中状元——站鳌头前",
                 "名落孙山": "孙山外——老话落榜",
                 "及第": "考中了",
                 "落第": "没考中",
                 "二甲": "进士出身第二甲",
                 "一甲": "状元榜眼探花三人",
                 "琼林宴": "新进士的御宴",
                 "鹿鸣宴": "新举人的官宴",
                 # R4886d：婚俗流程白话。
                 "送亲": "女家送新娘的仪",
                 "迎亲": "男家迎新娘的仪",
                 "添箱": "女家亲朋添嫁妆",
                 "催妆": "老话催新娘上妆的礼",
                 "铺床": "婚前一晚铺新床的口彩",
                 # R4886e：丧俗流程白话。
                 "送终": "老话送老人最后一程",
                 "报丧": "向亲友报信的丧仪",
                 "成服": "穿孝服的仪",
                 "戴孝": "穿孝服服丧",
                 "入土": "老话入土为安",
                 "安坟": "安厝坟茔",
                 "圆坟": "下葬三日复土的仪",
                 "除服": "服满脱孝",
                 "庐墓": "结庐守坟的古礼",
                 "丁忧": "遭父母丧守孝的制",
                 "夺情": "老话夺情起复——丁忧被起用",
                 # R4886f：精怪神鬼白话。
                 "阎罗王": "阴司之主阎罗",
                 "地藏王": "地狱不空的地藏菩萨",
                 "山神爷": "山神的尊称",
                 "河伯": "河神——冯夷",
                 "龙女": "龙宫之女",
                 "龙王爷": "四海龙王之尊称",
                 "虾兵蟹将": "龙宫兵将——泛喻喽啰",
                 "吊死鬼": "老话缢死的魂",
                 "替身": "替人顶的——也说影戏替身",
                 "还魂": "魂归复活的讲法",
                 "借尸还魂": "魂附他人身还阳的讲法",
                 "魂魄": "老话三魂七魄的魂",
                 "三魂七魄": "老话魂三魄七",
                 "元神": "老话魂神——道家元神",
                 "出窍": "元神离体的讲法",
                 # R4886g：中医老话白话。
                 "风邪": "老话六淫之风",
                 "痰湿": "老话湿聚成痰",
                 "气血": "老话气与血",
                 "血瘀": "血行不畅的讲法",
                 "经络": "老话气血行的道",
                 "穴位": "经络上的点",
                 "把脉": "搭脉看脉象",
                 "号脉": "把脉的又叫法",
                 "望闻问切": "老话四诊——望闻问切",
                 "汤药": "煎服的汤剂",
                 "药引子": "引药入经的引",
                 "偏方": "民间的单方",
                 "土方": "民间的土法",
                 "抓药": "照方配药",
                 "煎药": "熬汤药",
                 "药渣": "煎剩的药渣",
                 "坐堂": "郎中坐店看诊",
                 "悬壶": "悬壶济世——行医的雅称",
                 "杏林": "医界的雅称——董奉杏林",
                 "岐黄": "岐伯黄帝——中医的代称",
                 # R4886h：历法白话。
                 "日历": "记日的历",
                 "月历": "按月翻的历",
                 "阳历": "公历——太阳历",
                 "夏历": "农历的旧称",
                 # R4896f：本命佛/守护神/阴阳气白话。
                 "本命佛": "生肖各自的护佛——老话说属各有本命佛",
                 "守护神": "护身的神——老话各属相有本命佛",
                 "阳气": "老话向阳暖的气——阳气足人精神",
                 "阴气": "老话背阴寒的气——阴重阳轻",
                 # R4901h：神煞名白话（老话词义）。
                 "禄神": "神煞名，老话主衣食俸禄",
                 "驿马": "神煞名，老话主奔波走动",
                 "华盖": "神煞名，老话主孤高艺缘",
                 "灾煞": "神煞名，老话主灾厄",
                 "劫煞": "神煞名，老话主劫夺",
                 "亡神": "神煞名，与劫煞对",
                 "桃花煞": "神煞名，桃花成煞的老话",
                 "天狗煞": "神煞名，老话忌小孩",
                 "白虎煞": "神煞名，老话主血光",
                 "披麻煞": "神煞名，老话主孝服",
                 "枭神": "偏印的别名——十神之一",
                 "三娘煞": "老话忌嫁娶的煞日——初三初七十三十八廿二廿七",
                 # R4901k：养老社保白话。
                 "退休": "老话致仕还乡——干到头歇身",
                 "养老金": "养老的钱——社保发的那份",
                 "医保": "看病报销的那份保险",
                 "商业保险": "自己掏钱买的保险",
                 "理赔": "出险后保险公司赔的钱",
                 "五险": "养老+医疗+失业+工伤+生育五种保险",
                 # R4902c：纳音三十名白话（年柱干支配对名）。
                 "海中金": "纳音名——配甲子乙丑年生",
                 "炉中火": "纳音名——配丙寅丁卯年生",
                 "大林木": "纳音名——配戊辰己巳年生",
                 "路旁土": "纳音名——配庚午辛未年生",
                 "剑锋金": "纳音名——配壬申癸酉年生",
                 "山头火": "纳音名——配甲戌乙亥年生",
                 "涧下水": "纳音名——配丙子丁丑年生",
                 "城头土": "纳音名——配戊寅己卯年生",
                 "白蜡金": "纳音名——配庚辰辛巳年生",
                 "杨柳木": "纳音名——配壬午癸未年生",
                 "泉中水": "纳音名——配甲申乙酉年生",
                 "屋上土": "纳音名——配丙戌丁亥年生",
                 "霹雳火": "纳音名——配戊子己丑年生",
                 "松柏木": "纳音名——配庚寅辛卯年生",
                 "长流水": "纳音名——配壬辰癸巳年生",
                 "沙中金": "纳音名——配甲午乙未年生",
                 "山下火": "纳音名——配丙申丁酉年生",
                 "平地木": "纳音名——配戊戌己亥年生",
                 "壁上土": "纳音名——配庚子辛丑年生",
                 "金箔金": "纳音名——配壬寅癸卯年生",
                 "覆灯火": "纳音名——配甲辰乙巳年生",
                 "天河水": "纳音名——配丙午丁未年生",
                 "大驿土": "纳音名——配戊申己酉年生",
                 "钗钏金": "纳音名——配庚戌辛亥年生",
                 "桑柘木": "纳音名——配壬子癸丑年生",
                 "大溪水": "纳音名——配甲寅乙卯年生",
                 "沙中土": "纳音名——配丙辰丁巳年生",
                 "天上火": "纳音名——配戊午己未年生",
                 "石榴木": "纳音名——配庚申辛酉年生",
                 "大海水": "纳音名——配壬戌癸亥年生",
                 # R4911g：塔罗牌白话（牌系/牌阵/位向词义）。
                 "塔罗牌": "西洋占卜牌78张——22张大阿卡纳加56张小阿卡纳",
                 "塔罗": "西洋占卜牌78张——22大阿卡纳加56小阿卡纳",
                 "大阿卡纳": "塔罗22张主牌——愚人到世界是一趟愚人之旅",
                 "小阿卡纳": "塔罗56张小牌——权杖圣杯宝剑星币四花色各14张",
                 "愚人之旅": "大阿卡纳22张连成的愚人一生历程",
                 "牌阵": "抽牌的排布法——圣三角三张表过去现在未来",
                 "圣三角": "塔罗三张牌阵——过去、现在、未来",
                 "凯尔特十字": "塔罗十张牌阵——经典大阵问详事",
                 "正位": "塔罗牌正放——按本义解",
                 "逆位": "塔罗牌倒放——义反解或提个醒",
                 "伟特塔罗": "最通行的塔罗牌版本——韦特系",
                 "韦特塔罗": "最通行的塔罗牌版本——伟特音译",
                 "马赛塔罗": "塔罗老版本之一——欧洲古法画风",
                 "透特塔罗": "克劳利系塔罗——近代神秘学版",
                 "权杖牌": "塔罗小阿卡纳火象花色——主行动干劲",
                 "圣杯牌": "塔罗小阿卡纳水象花色——主感情心意",
                 "宝剑牌": "塔罗小阿卡纳风象花色——主思虑是非",
                 "星币牌": "塔罗小阿卡纳土象花色——主钱财实务",
                 # R4902d：修行民俗白话。
                 "皈依": "皈投依止——老话入佛门受戒",
                 "出家": "剃发出家入僧门",
                 "法会": "僧众集会的佛事",
                 "道场": "做法事的场子",
                 "法事": "僧道做的祈福超度仪式",
                 "念经": "诵持经文",
                 "抄经": "手抄经文净心",
                 "放生": "把生灵放回自然积德",
                 "布施": "舍财舍物结缘行善",
                 "结缘": "结善缘——送物结缘",
                 "香火": "庙里烧的香——也指传承不断",
                 "托梦": "老话说亡人入梦传话",
                 "预知梦": "老话梦见后应验的梦",
                 "第六感": "超出五官的直觉",
                 "直觉": "不经过推理的直接感觉",
                 "心有灵犀": "灵犀相通——心意相通",
                 "显灵": "神灵显现应验",
                 "求愿": "向神佛许下心愿",
                 "愿望成真": "心愿实现——老话口彩",
                 "心想事成": "口彩话——心里想的事都成",
                 "禅定": "禅那入定——静坐摄心",
                 "参禅": "参究禅理——打坐明心",
                 "悟道": "参透道理的老话",
                 "得道": "老话修成大道",
                 "成仙": "老话修成神仙",
                 "飞升": "老话白日飞升——成仙登天",
                 "历劫": "老话过劫数——神仙下凡历难",
                 "渡劫": "老话过劫难关卡",
                 "仙缘": "跟神仙有缘的老话",
                 "佛缘": "跟佛法有缘的老话",
                 "慧根": "老话生来的悟性底子",
                 "悟性": "领会参透的资质",
                 "舍利子": "高僧火化后结的珠状骨物",
                 "禅杖": "僧人持的法杖",
                 "钵盂": "僧人化斋的饭碗",
                 "化缘": "僧人托钵求布施",
                 "斋僧": "供僧人吃饭斋食",
                 "供僧": "供养僧众",
                 "挂单": "行脚僧借住寺庙",
                 "云游": "四方游历的行脚",
                 "苦行": "苦身修行的老话",
                 "头陀": "苦行僧的别称",
                 "比丘": "受过具足戒的男僧",
                 "和尚": "出家男僧的通称",
                 "尼姑": "出家女僧的通称",
                 "道士": "修道的人——玄门弟子",
                 "道姑": "出家女冠的通称",
                 "真人": "道家称得道的人",
                 "法师": "通经说法的僧道尊称",
                 "方丈": "寺观主事的尊称",
                 "住持": "寺观掌管的尊称",
                 "长老": "年高德重的僧道尊称",
                 "沙弥": "初出家的小僧",
                 "居士": "在家修行的信徒",
                 "善男信女": "信奉佛道的男女信众",
                 "施主": "僧道对布施者的称呼",
                 "香客": "进香的人",
                 "朝拜": "进香礼拜",
                 "朝圣": "到圣地进香礼拜",
                 "进香": "上庙烧香礼拜",
                 "跪拜": "下跪叩拜的礼",
                 "闭关": "闭门谢客静修",
                 "服气": "道家吐纳食气法",
                 "导引": "老话导气引体的养生功",
                 "吐纳": "吐故纳新的呼吸法",
                 "内丹": "炼气成丹的内修",
                 "外丹": "炉火烧炼的丹药",
                 "金丹": "道家炼的丹——老话服之成仙",
                 "丹药": "炼成的丹丸",
                 "炼丹": "炉火炼药成丹",
                 "炉鼎": "丹道讲身内炉鼎",
                 "小周天": "气走任督一圈的小周天",
                 "大周天": "气走周身的大周天",
                 "气感": "练气时的感觉",
                 "任督二脉": "任脉督脉——老话打通即小周天",
                 "奇经八脉": "正经之外的八条脉",
                 "丹田": "脐下三寸——老话气之府",
                 "气沉丹田": "气往下沉到丹田",
                 "意守": "意念守一处",
                 "入静": "入于静定",
                 "瑜伽": "天竺传来的身心功夫",
                 # R4902f：武侠江湖白话。
                 "少林寺": "禅宗祖庭——天下功夫出少林",
                 "武当山": "道教名山——张三丰武当",
                 "峨眉山": "普贤道场名山",
                 "普陀山": "观音道场名山",
                 "五台山": "文殊道场名山",
                 "九华山": "地藏道场名山",
                 "龙虎山": "道教名山——张天师道场",
                 "青城山": "道教名山——青城天下幽",
                 "茅山": "道教名山——茅山道士出名",
                 "终南山": "道教名山——隐居圣地",
                 "嵩山": "中岳名山——少林寺所在",
                 "衡山": "南岳名山",
                 "华山": "西岳名山——奇险天下第一",
                 "华山论剑": "射雕里五绝比剑的绝顶论武",
                 "武林": "习武人的世道——也说江湖",
                 "江湖": "江河湖海间——也指侠客世道",
                 "门派": "武艺传承的门第",
                 "武功": "武艺功夫",
                 "轻功": "飞檐走壁的腿功",
                 "点穴": "点中穴位定身的功夫",
                 "暗器": "袖箭飞镖这类小兵器",
                 "宝剑": "名贵的剑——干将莫邪这类",
                 "宝刀": "名贵的刀",
                 "屠龙刀": "倚天屠龙里的宝刀——武林至尊",
                 "倚天剑": "与屠龙刀齐名的宝剑",
                 "尚方宝剑": "皇帝赐的剑——可先斩后奏",
                 "方天画戟": "吕布的戟——戟上画彩",
                 "丈八蛇矛": "张飞的矛——丈八长矛形似蛇",
                 "青龙偃月刀": "关羽的刀——重八十二斤",
                 "双截棍": "两节短棍连成的兵器",
                 "九节鞭": "九节软鞭",
                 "流星锤": "绳系铁锤的软兵器",
                 "独门绝技": "只此一家的绝活",
                 "秘籍": "藏着绝学的册子",
                 "武功秘籍": "记武功心法的册子",
                 "心法": "练功的心传口诀",
                 "口诀": "口传心授的诀要",
                 "招式": "武艺的套式",
                 "拳法": "用拳的武艺",
                 "剑法": "用剑的武艺",
                 "刀法": "用刀的武艺",
                 "掌法": "用掌的武艺",
                 "指法": "用指的武艺",
                 "腿法": "用腿的武艺",
                 "擒拿": "抓拿关节的功夫",
                 "摔跤": "撂倒对手的功夫",
                 "相扑": "日本的大力士角力",
                 "柔道": "日本柔术演化的武道",
                 "空手道": "日本徒手武道",
                 "跆拳道": "韩国踢技武道",
                 "泰拳": "泰国拳术",
                 "拳击": "戴拳套的西洋拳术",
                 "散打": "中国散手搏击",
                 "格斗": "徒手搏击的统称",
                 "武馆": "教武艺的馆子",
                 "比武": "比试武艺",
                 "擂台": "比武的高台",
                 "打擂": "上擂台比武",
                 "摆擂": "摆擂台应战",
                 "华山派": "五岳剑派——华山剑派",
                 "少林派": "少林功夫门派",
                 "武当派": "张三丰创的内家门派",
                 "峨眉派": "峨眉山上的门派",
                 "昆仑派": "西域昆仑的门派",
                 "丐帮": "天下第一大帮——叫花子帮",
                 "明教": "摩尼教——倚天里的教派",
                 "日月神教": "笑傲里的教派",
                 "天地会": "反清复明的会党",
                 "红花会": "书剑里的反清会党",
                 "白莲教": "元明清的秘密教门",
                 "漕帮": "运河漕运的帮会",
                 "盐帮": "贩私盐的帮会",
                 "马帮": "走马驮货的商帮",
                 "行帮": "同行结的行会",
                 "帮会": "江湖结社的统称",
                 "世外高人": "隐居的高手",
                 "扫地僧": "藏经阁的神僧——深藏不露",
                 "隐世高人": "隐于世外的高手",
                 "少侠": "年轻的侠客敬称",
                 "剑客": "使剑的武人",
                 "刀客": "使刀的武人",
                 "刺客": "行刺的死士",
                 "死士": "敢死的武士",
                 "武士": "习武的士人——日本武士道",
                 "忍者": "日本忍术的隐者",
                 "太极": "无极生太极——阴阳之本，也指太极拳",
                 "感应": "老话天人感应——心灵互通",
                 # R4903c：祭日婚寿喜事白话。
                 "忌日": "逝者去世的日子——周年祭日",
                 "忌辰": "同忌日——逝者的祭日",
                 "大月": "三十一天的月份",
                 "小月": "三十天的月份（二月特殊）",
                 "南甜北咸": "老话食俗——南口偏甜北口偏咸",
                 "奉子成婚": "怀着孩子办喜事",
                 "老夫少妻": "男大女小的老来婚配",
                 "七年之痒": "老话婚到七年易生倦怠",
                 "春闱": "春天会试的考场",
                 "秋闱": "秋天乡试的考场",
                 "束修": "十条干肉——拜师的学费",
                 "拜师": "行拜师大礼入门",
                 "谢师": "答谢恩师——谢师宴这句",
                 "桃李满天下": "学生遍布四方——夸老师",
                 "抓周": "周岁抓物件测前程的老话",
                 "满月酒": "孩子满月的喜宴",
                 "周岁酒": "孩子周岁的喜宴",
                 "百岁酒": "孩子百日的喜宴",
                 "榜下捉婿": "老话发榜日抢中举女婿",
                 "久旱逢甘霖": "久旱遇雨——老话四大喜事之一",
                 "他乡遇故知": "外地遇老友——四大喜事之一",
                 "人生四大喜事": "久旱甘霖、他乡故知、洞房花烛、金榜题名",
                 "白金婚": "婚龄老话：结婚七十年",
                 # R4906b：风水形煞白话（老话词义——这些
                 # 是宅外形煞，不是问今日煞方）。
                 "天斩煞": "两楼夹缝直劈——老话形煞",
                 "穿堂煞": "门窗直通走风——老话主散气",
                 "尖角煞": "屋角对门冲射的形煞",
                 "反光煞": "玻璃反光进宅的煞",
                 "割脚煞": "水贴屋脚或楼贴水边的煞",
                 "镰刀煞": "弯路反割如镰刀的煞",
                 "枪煞": "直路对冲如枪的煞",
                 "烟囱煞": "烟囱对宅的煞",
                 "独阴煞": "近坟场殡仪馆这类阴地",
                 "孤阳煞": "近变电站锅炉房这类阳地",
                 "光煞": "强光射宅",
                 "声煞": "噪音扰宅",
                 "味煞": "异味犯宅",
                 "电磁煞": "高压线电磁波这类",
                 "飞刃煞": "尖物飞射的形煞",
                 "廉贞煞": "靠山险峻的形煞",
                 "蜈蚣煞": "电线管如蜈蚣爬墙的形煞",
                 "顶心煞": "灯柱大树正对门的煞",
                 "开口煞": "电梯口对门如虎口",
                 "虎口煞": "大门对电梯口的煞",
                 "火形煞": "尖形属火的形煞",
                 "剪刀煞": "三路岔口如剪刀",
                 "尖射煞": "尖物射宅",
                 "斜冲煞": "斜路冲宅的煞",
                 "冲心煞": "直物冲宅中心的煞",
                 "卷帘煞": "楼梯对门如水卷的煞",
                 "峤煞": "高楼贴身压迫的煞",
                 "孤峰煞": "一楼孤高无靠的煞",
                 "探头煞": "屋后有屋露头的煞",
                 "凹风煞": "风穿凹地灌宅的煞",
                 "树荫煞": "大树压宅遮阴",
                 "枯井煞": "废井在宅边的煞",
                 "刺面煞": "尖物刺门脸的煞",
                 "斗口煞": "两门正对——老话斗口",
                 "割脚水": "水贴屋脚流的煞水",
                 "反弓水": "水弯背割宅——老话无情水",
                 "反弓路": "路弯背割宅",
                 "玉带环腰": "水弯抱宅——老话吉水",
                 "腰带水": "同玉带环腰——水抱宅腰",
                 "有情水": "水抱宅为有情",
                 "无情水": "水割宅为无情",
                 "龙虎砂": "宅左右护山——青龙白虎砂",
                 "案山": "宅前如案的小山",
                 "朝山": "宅前远山来朝",
                 "玄武位": "屋后方位名（北方位）",
                 "缺角": "户型缺角——老话方位不全",
                 "横梁压顶": "梁压床头坐位——老话忌",
                 "门对门": "两门正对——老话斗口煞",
                 "开门见灶": "开门见灶——老话钱财多耗",
                 "穿堂风": "门窗直通的风",
                 "路冲": "直路冲宅——枪煞的一种",
                 "屋角冲": "屋角对宅——尖角煞的一种",
                 "壁刀": "邻楼山墙劈来如刀",
                 "背山面水": "老话风水上格——后靠前抱",
                 "桃花位": "流年招桃花的方位",
                 # R4906c：天文气象白话。
                 "荧惑": "火星的古称",
                 "太白": "金星的古称——太白金星",
                 "岁星": "木星的古称——太岁本家",
                 "镇星": "土星的古称",
                 "辰星": "水星的古称",
                 "北极星": "小熊座——指北的那颗",
                 "北斗七星": "大熊座七颗——天枢到摇光",
                 "四象": "青龙白虎朱雀玄武——四方星象",
                 "极昼": "极地白昼不落的夏天（极夜相反）",
                 "日不落": "极昼的俗称",
                 "桃花汛": "桃花开时的春汛",
                 "汛期": "江河涨水的季节",
                 "寒潮": "强冷空气南下——一天降温八度起",
                 "冷空气": "冷高压南下的气团",
                 "穿衣指数": "按气温出的穿衣建议——看天气App",
                 # R4906d：生肖传说/干支口白话。
                 "鼠排第一": "老话鼠骑牛抢先一步排了头名",
                 "不在生肖": "老话讲鼠骗了猫没叫它赴会——生肖老传说",
                 "生肖传说": "鼠牛争头名、猫鼠结仇的老话传说",
                 "甲乙丙丁": "天干前四位",
                 "子丑寅卯": "地支前四位",
                 "本命佛对照": "属鼠千手观音、牛虎虚空藏、兔文殊、龙蛇普贤、马大势至、羊猴大日如来、鸡不动明王、狗猪阿弥陀佛",
                 # R4930j：婚俗老话/神祇阴司/更辰漏词补。
                 "女大三抱金砖": "老话——媳妇大三岁旺夫家（口彩）",
                 "合葬": "老话夫妻同穴合坟",
                 "床对镜": "镜照床——老话镜子对床睡不安稳",
                 "镜子对床": "镜照床——老话镜子对床睡不安稳",
                 "镜子对着床": "镜照床——老话镜子对床睡不安稳",
                 "土地爷": "一方土地的社神——村口小庙管一方水土",
                 "雷公电母": "司雷电的神——雷公打鼓电母闪镜",
                 "雷公": "司雷的神——与电母搭档",
                 "电母": "司闪电的神——与雷公搭档",
                 "奈何桥": "老话阴阳界上的桥——孟婆在桥头送汤",
                 "十八层地狱": "老话阴司刑罚分十八层",
                 "几更天": "更=老夜计时——一更19-21点、二更21-23、三更23-1、四更1-3、五更3-5",
                 "几更": "更=老夜计时——一更19-21点、二更21-23、三更23-1、四更1-3、五更3-5",
                 "一更天": "老话约19-21点",
                 "二更天": "老话约21-23点",
                 "三更天": "老话约23-1点（三更半夜）",
                 "四更天": "老话约1-3点",
                 "五更天": "老话约3-5点（五更天亮的点）",
                 "太岁头上动土": "老话——在太岁头上动土=惹了惹不起的主儿",
                 "城隍爷": "城隍尊称——城池守护神",
                 "灶王爷上天": "老话腊月廿三上天言好事"}
        # R4801a：白话词撞物名排除——「铁观音」是茶不是菩萨。
        _GLO_EXC = {"观音": ("铁观音", "观音山", "观音桥"),
                    "财神": ("财神到",),
                    # R4926a：「天干」撞「昨天干/今天干…」——
                    # 「X天干Y」是问干活不是问干支。
                    "天干": ("昨天干", "前天干", "今天干",
                             "明天干", "哪天干", "那天干",
                             "每天干", "当天干", "几天干",
                             "上天干", "大天干", "整天下",
                             "半天干"),
                    # R4919d：手机管家是 App 名不是管事执事。
                    "管家": ("手机管家", "安全管家", "软件管家",
                             "电脑管家", "清理管家", "健康管家",
                             "应用管家", "智能管家", "管家婆",
                             "管家婆软件"),
                    # R4821i：罗汉果是茶果/罗汉松是树/罗汉斋是菜。
                    "罗汉": ("罗汉果", "罗汉松", "罗汉斋"),
                    # R4826b：「冲」白话只认冲煞义——冲浪/冲泡/
                    # 冲澡/冲动/冲会员这些生活词不扣。
                    "冲": ("冲浪", "冲泡", "冲茶", "冲咖啡",
                           "冲澡", "冲动", "冲会员", "冲锋",
                           "冲突", "冲奶", "冲剂", "冲服",
                           "冲水", "冲马桶", "冲压", "冲床",
                           "缓冲", "俯冲", "脉冲",
                           # R4919c：情绪/成语族。
                           "气冲冲", "怒发冲冠", "兴冲冲",
                           "喜冲冲", "怒气冲冲", "气冲斗牛",
                           "气冲霄汉", "一飞冲天", "冲刺",
                           "冲线", "冲刷", "冲洗", "冲印",
                           "冲澡", "冲凉", "冲卡", "冲塔",
                           "冲榜", "冲热搜", "冲关", "闯关"),
                    # R4836a：神农架是地名/西施犬是犬种/贵妃
                    # 芒椅鸡是物名——不撞人物白话。
                    "神农": ("神农架",),
                    "西施": ("西施犬",),
                    "贵妃": ("贵妃芒", "贵妃椅", "贵妃鸡"),
                    # R4841a：蝉联是赛绩词/兰花指是手势/三九
                    # 感冒灵胃泰是药名——不撞口彩。
                    "蝉": ("蝉联",),
                    "兰花": ("兰花指", "兰花豆"),
                    "三九": ("三九感冒灵", "三九胃泰", "999"),
                    # R4916b：「五行并下」是读书一目十行的成语。
                    "五行": ("五行并下",),
                    # R4918e：花果品种名撞白话键（牡丹/玫瑰/
                    # 蝴蝶/皇后/金星合入下表既有键）。
                    "糖瓜": ("焦糖",),
                    "华山": ("华山松子",),
                    "檀香": ("徽州檀香",),
                    # R4846a：物名地名撞花人键——牡丹鹦鹉是鸟/
                    # 玫瑰金是色/蝴蝶兰是花/格格巫是蓝精灵反派。
                    "牡丹": ("牡丹鹦鹉", "牡丹江", "牡丹亭"),
                    "龙井": ("龙井虾仁",),
                    "海棠": ("海棠湾",),
                    "玫瑰": ("玫瑰金", "阳光玫瑰", "风味玫瑰",
                          "玫瑰香", "玫瑰葡萄", "玫瑰饼",
                          "玫瑰酱", "玫瑰糖", "玫瑰露",
                          "玫瑰茶", "玫瑰茄", "玫瑰园",
                          "玫瑰街"),
                    "梅花": ("梅花鹿",),
                    "莲花": ("莲花味精", "莲花清瘟", "连花清瘟",
                             # R4876c：莲花灯是物名不撞花。
                             "莲花灯"),
                    "杨柳": ("杨柳青",),
                    "蝴蝶": ("蝴蝶兰", "蝴蝶效应", "蝴蝶槐",
                          "蝴蝶酥", "蝴蝶结", "蝴蝶犬",
                          "蝴蝶鲤", "蝴蝶牌"),
                    "鹦鹉": ("鹦鹉鱼",),
                    "八哥": ("八哥犬",),
                    "格格": ("格格巫",),
                    "公主": ("公主病", "公主岭"),
                    "皇后": ("皇后大道", "皇后区", "金皇后",
                          "皇后桃"),
                    "皇帝": ("皇帝蟹",),
                    "妃子": ("妃子笑",),
                    "状元": ("状元红",),
                    "猪八戒": ("猪八戒网",),
                    "张飞": ("张飞牛肉",),
                    "武大郎": ("武大郎烧饼",),
                    "乾隆": ("乾隆白菜",),
                    # R4851a：火星文是网络字体/金星秀是节目/
                    # 水星家纺是牌子/长生殿是戏名/路上逆行是违章。
                    "火星": ("火星文",),
                    "金星": ("金星秀", "大金星", "金星苹果",
                          "金星步甲", "金星尺蠖", "金星天牛",
                          "金星合月", "金星凌日", "启明星"),
                    "水星": ("水星家纺",),
                    "长生": ("长生殿",),
                    "逆行": ("行车逆行", "高速逆行", "逆行扣",
                             "逆行违章", "逆向行驶"),
                    # R4856a：一石二鸟/一寸光阴/一落千丈是成语
                    # 不是单位问。
                    "一石": ("一石二鸟",),
                    "一寸": ("一寸光阴",),
                    "一丈": ("一落千丈",),
                    # R4866a：上头了/骨灰级/二七塔/七七事变
                    # 是熟词不撞丧俗。
                    "上头": ("上头了", "太上头", "别上头",
                          "真上头", "好上头", "很上头",
                          "上头生气", "上头昏", "上头笑"),
                    "骨灰": ("骨灰级",),
                    "二七": ("二七塔", "二七区"),
                    "七七": ("七七事变",),
                    # R4871a：老爷车是老车/大哥大是老手机。
                    "老爷": ("老爷车",),
                    "大哥": ("大哥大",),
                    # R4920d：床头婆婆是床神/坑三姑是厕神/
                    # 龟丞相是龙宫官——不撞人称。
                    "婆婆": ("床头婆婆", "婆婆丁", "婆婆纳"),
                    "丞相": ("龟丞相", "乌龟丞相", "丞相府",
                             "丞相祠"),
                    "三姑": ("坑三姑", "三姑娘", "三姑六婆"),
                    "菊花": ("菊花酒", "菊花转", "转菊花",
                          "菊花台", "菊花茶", "菊花石",
                          "菊花链", "菊花脑"),
                    # R4881e：太子参是中药不撞储君；
                    # 将军令是行酒令/象棋词不撞将军。
                    "太子": ("太子参", "哪吒", "三太子",
                             "龙太子", "太子爷", "玉龙三太子"),
                    "三太子": ("哪咤", "哪吒"),
                    "将军": ("将军令", "夜游将军",
                             "铁甲将军", "将军庙", "将军冢",
                             "将军岭", "将军路", "将军街",
                             "将军杯", "将军堡"),
                    # R4930i：「你是真人吗/真人客服」问的是程序
                    # 不是道家真人。
                    "真人": ("你是真人", "是真人吗", "真人吗",
                             "你是人", "真人客服", "真人服务",
                             "真人版", "真人直播", "真人真事"),
                    # R4919h：忒煞/气煞/急煞是口语程度词不是神
                    # 煞方位。
                    "煞": ("忒煞", "闷煞", "急煞", "气煞",
                           "笑煞", "馋煞", "冤煞", "吓煞",
                           "饿煞", "冷煞", "热煞", "煞白",
                           "煞有介事", "煞费苦心", "抹煞",
                           "收煞", "煞尾", "凶神恶煞",
                           "恶煞", "扎煞"),
                    # R4886i：刑罚词不撞属相相刑的「刑」；
                    # 二甲双胍/二甲苯是药化学名不撞甲第。
                    "刑": ("绞刑", "杖刑", "笞刑", "五刑", "刑罚",
                           "刑法", "刑期", "刑事", "判刑", "服刑",
                           "死刑", "缓刑", "肉刑", "酷刑", "动刑",
                           "处刑", "私刑", "宫刑", "凌迟", "斩首",
                           "刖刑", "墨刑", "劓刑", "膑刑", "鞭刑",
                           "徒刑", "刑场", "刑讯", "量刑", "减刑",
                           "免刑", "受刑", "行刑", "刑具", "刑部"),
                    "二甲": ("二甲双胍", "二甲苯", "二甲醚"),
                    # R4896i：「X禁忌」老话禁忌门答真忌——
                    # 「忌」字白话不再双发。
                    "忌": ("禁忌", "忌日", "忌辰")}
        _g9h = [k for k in _glo9 if k in _n
                and not any(e in _n for e in _GLO_EXC.get(k, ()))]
        # R4836d：短键⊂长键双发去重（贵妃⊂杨贵妃）。
        _g9h = [k for k in _g9h
                if not any(k != o and k in o for o in _g9h)]
        _g9h = list(dict.fromkeys(_g9h))
        if _g9h:
            out.append("黄历行话白话："
                       + "，".join(f"{_k}={_glo9[_k]}" for _k in _g9h))
        # R4816d：人情账老话门——随礼账词给老规矱白话（量力而
        # 行是定式不是支招）。
        if any(k in _n for k in
               ("蹭饭", "白嫖", "吃软饭", "请客", "做东", "买单",
                "结账", "AA制", "aa制", "平摊", "各付各",
                "铁公鸡", "小气鬼", "抠门", "人情债", "欠人情",
                "还人情", "人情往来", "礼尚往来", "礼多人不怪",
                "伸手不打笑脸人", "随礼", "份子钱", "礼金")):
            out.append(
                "老话人情账：礼尚往来——受的情记着要还，随礼随力"
                "不打肿脸充胖子；各付各也是明白账")
        # R4816e：聚筵老话门——办席/赴约族裸词出老话行（会亲友
        # 挑宜日是定式指引非撺掇）。
        if any(k in _n for k in
               ("婚宴", "喜宴", "寿宴", "满月宴", "周岁宴",
                "百日宴", "升学宴", "谢师宴", "散伙饭", "团年饭",
                "年夜饭", "家宴", "便饭", "便餐", "接风",
                "饯行", "送行", "洗尘", "接风洗尘", "晚宴",
                "酒会", "舞会", "派对", "轰趴", "聚会", "聚餐",
                "团建", "年会", "同学会", "老乡会", "相亲会",
                "联谊会", "茶话会", "招待会", "面基", "奔现",
                "网友见面", "约饭", "约酒", "约茶", "约球",
                "爽约", "赴约", "失约", "放鸽子", "鸽了",
                "咕了", "约会迟到", "约会")) \
               and "送行吗" not in _n and "送行李" not in _n:
            out.append(
                "老话聚筵：办席会友挑宜「会亲友」的日子，赴约守时"
                "是本分（放鸽子老话叫失约失信）")
        # R4546a：大运门——起运顺逆要性别才定，铺子没存直说指路。
        if any(k in _n for k in ("十年大运", "大运", "换大运", "运限",
                                 "大限", "起运")):
            out.append(
                "大运是十年一换的大块运——阳年生男顺排、阴年生男逆排"
                "（女生反过来），起运岁数要排性别才定；铺子没存你的"
                "性别，完整大运表去八字页（选上性别就有起运岁数+每"
                "十年干支）")
        # R4546b：婚恋年门——红鸾天喜年真值打底，几段婚姻不批。
        if any(k in _n for k in ("什么时候结婚", "哪年结婚", "啥时候结婚",
                                 "几段婚姻", "晚婚", "早婚", "远嫁", "婚缘",
                                 "什么时候脱单", "啥时候脱单", "正缘",
                                 "什么时候遇到", "啥时候遇到",
                                 # R4551b：年段问法同门。
                                 "今年结婚", "明年结婚", "结婚好吗",
                                 "结婚好不好", "今年适合结婚",
                                 "明年适合结婚",
                                 # R4591d：能否/会不会问法同门。
                                 "会结婚吗", "会不会结婚",
                                 "能不能结婚", "结不结婚",
                                 "能结婚吗", "嫁得出去", "娶得到",
                                 "何时脱单", "好久脱单", "脱单了吗",
                                 # R4901f：脱单/复合/恋爱运族同门。
                                 "能脱单", "脱不脱单", "今年脱单",
                                 "想脱单", "脱单", "复合有望",
                                 "会复合", "想复合", "求复合",
                                 "还能复合", "复合感情", "恋爱运",
                                 "感情运", "姻缘运", "处对象",
                                 "搞对象", "相亲能成", "相亲成功",
                                 "他回来", "她回来", "他找不找",
                                 "他喜不喜欢", "他喜欢我吗",
                                 "她喜欢我吗", "他爱不爱",
                                 "他变心", "被分手", "被甩",
                                 "怎么表白", "他想我", "她想我",
                                 "ta想我", "想不想我", "想我吗")) \
                and not re.search(
                    r"(?:你|您|小满)(?:还|也|有|会|想)?想我", _n):
            try:
                _m9h = next(
                    (_BIRTHDAY_FACT_RE.match(str(_fp).strip())
                     for _fp in facts or []
                     if _BIRTHDAY_FACT_RE.match(str(_fp).strip())),
                    None)
                if _m9h:
                    from guji import taohua as _thh
                    _bp9h = bazi_compute(int(_m9h.group(1)),
                                         int(_m9h.group(2)),
                                         int(_m9h.group(3)), 12, "")
                    _thh9 = _thh.compute(_bp9h)
                    _ZIh = "子丑寅卯辰巳午未申酉戌亥"
                    _SXh = "鼠牛虎兔龙蛇马羊猴鸡狗猪"
                    _yl = []
                    for _zz in (_thh9.hongluan, _thh9.tianxi):
                        _yi9 = _ZIh.index(_zz)
                        _ny9h = _dd.year
                        while (_ny9h - 4) % 12 != _yi9:
                            _ny9h += 1
                        _yl.append(f"{_SXh[_yi9]}年{_ny9h}")
                    out.append(
                        f"婚恋年口话看红鸾天喜——你的红鸾{_thh9.hongluan}"
                        f"·天喜{_thh9.tianxi}（{_yl[0]}、{_yl[1]}"
                        "婚恋信号强）；挑日子去黄历页，"
                        "几段婚姻这种话铺子不批")
                else:
                    out.append(
                        "婚恋年口话看红鸾天喜年——存了生日就能给你算；"
                        "挑日子去黄历页，几段婚姻这种话铺子不批")
            except Exception:
                pass
        # R4601f：婚丧场合老话门——白事避红/孕小孩少去是护人
        # 不是规矩。
        if any(k in _n for k in ("孕妇能参加", "孕妇参加婚礼",
                                 "孕妇能去葬礼", "孕妇去葬礼",
                                 "小孩能去葬礼", "小孩去葬礼",
                                 "白事穿红", "白事能穿红", "丧礼穿",
                                 "葬礼穿", "守孝", "孝服", "孝期")):
            out.append(
                "老话讲白事避红、孕妇小孩少去是护着他们不是规矩——"
                "参加随主家礼数，量力而行")
        # R4546c：化解门——老话走祈福纳福，法事道场没这门。
        if any(k in _n for k in ("怎么化解", "化解", "辟邪", "驱邪避凶",
                                 "消灾", "挡灾", "去晦气", "求好运",
                                 "破灾", "解厄")):
            try:
                _nx9c = ""
                for _dd9c in range(0, 45):
                    _dy9c = _dd + timedelta(days=_dd9c)
                    _yi9c = huangli(_dy9c.isoformat()).get("yi") or []
                    if any("祈福" in y or "祭祀" in y for y in _yi9c):
                        _nx9c = (f"{_dy9c.month}/{_dy9c.day}"
                                 + ("（就是今天）" if _dd9c == 0 else ""))
                        break
                out.append(
                    "老话化解走祈福纳福"
                    + (f"——下个祈福日 {_nx9c}" if _nx9c else "")
                    + "；开光/还替身这类法事铺子里没这门")
            except Exception:
                out.append(
                    "老话化解走祈福纳福——祈福日去黄历页挑；"
                    "开光/还替身这类法事铺子里没这门")
        # R4546d：顺时养生——按当月给老话一句。
        if any(k in _n for k in ("养生", "春季养生", "春天养生",
                                 "夏季养生", "夏天养生", "秋天养生",
                                 "秋季养生", "冬季养生", "冬天养生",
                                 "四季养生")):
            _RS9 = {1: "冬藏补肾，早睡晚起", 2: "冬藏补肾，早睡晚起",
                    3: "春捂养肝，少酸多甘", 4: "春捂养肝，少酸多甘",
                    5: "春捂养肝，少酸多甘", 6: "夏养心，午歇少贪凉",
                    7: "夏养心，午歇少贪凉", 8: "夏养心，午歇少贪凉",
                    9: "秋润肺，银耳梨水润一润",
                    10: "秋润肺，银耳梨水润一润",
                    11: "秋润肺，银耳梨水润一润",
                    12: "冬藏补肾，早睡晚起"}
            _rq9 = ""
            if "春" in _n:
                _rq9 = _RS9[4]
            elif "夏" in _n:
                _rq9 = _RS9[7]
            elif "秋" in _n:
                _rq9 = _RS9[10]
            elif "冬" in _n:
                _rq9 = _RS9[1]
            else:
                _rq9 = _RS9.get(_dd.month, "")
            if _rq9:
                out.append(f"老话顺时养生：{_rq9}（当季话头，当参考）")
        # R4546e：星座比较——排名没这门，直说指路。
        if any(k in _n for k in ("什么星座最好", "最好的星座", "最差的星座",
                                 "星座排名", "最配星座", "星座第一")):
            out.append(
                "星座没最好——各座有各座的味道；问速配去合婚页，"
                "那有四象分真值")
        # R4551c：孕产门——怀没怀验孕医院准，铺子管日子。
        if any(k in _n for k in ("怀孕了吗", "是不是怀孕", "怀孕了",
                                 "今年适合要孩子", "要孩子好吗",
                                 "生宝宝", "生孩子好吗", "想怀孕",
                                 "排卵")):
            out.append(
                "怀没怀验孕棒/医院准——铺子管日子；老话求嗣看"
                "添丁日（黄历页宜忌判定有榜）")
        # R4781a：母婴老话门——孕吐/月子/断奶/辅食是产后事，
        # 孕产门答「验孕」是错答；育儿事指产检儿保准。
        if any(k in _n for k in ("孕吐", "孕期", "产后抑郁",
                                 "哺乳期", "断奶", "戒奶", "辅食",
                                 "月子", "夜奶", "厌奶", "吐奶",
                                 "肠绞痛", "黄疸", "哄娃", "带娃",
                                 "育儿", "尿不湿", "奶粉",
                                 "孩子哭", "宝宝哭", "婴儿哭")):
            out.append(
                "怀孕带娃这类事产检/儿保医生准——铺子管日子；"
                "求嗣添丁看黄历宜忌榜")
        # R4571c：假期口径门——天数问法给通行口径实话。
        if any(k in _n for k in ("年假", "年休假", "病假", "产假",
                                 "陪产假", "婚假", "丧假", "探亲假",
                                 "双休日", "大小周", "996",
                                 # R4726b：双休/事假/法定假日同门
                                 "双休", "单休", "事假", "法定假日",
                                 "法定节假日多少天",
                                 # R4776d：007 同 996 工时口径。
                                 "007")):
            out.append(
                "假期通行口径：法定节假日全年11天；年假按工龄5/10/15"
                "天；产假98天起（各地有奖励假）；婚假基础3天；丧假"
                "1–3天——具体天数以你单位制度和地方规定为准")
        # R4726c：工钱口径门——加班倍数有通行法定值可给；发薪
        # 日/社保基数/个税口径各地不同，指路合同与单位。
        if any(k in _n for k in ("加班工资", "加班费", "三倍工资",
                                 "双倍工资", "迟到扣", "扣工资",
                                 "发薪日", "发工资", "工资什么时候",
                                 "十三薪", "年薪", "个税", "退税",
                                 "社保基数", "公积金比例", "社保缴费",
                                 "五险一金交", "考勤")):
            out.append(
                "老话工钱口径：平日加班 1.5 倍、周末 2 倍、法定假日"
                " 3 倍；发薪日子、社保基数、个税退税各地各口径——"
                "以劳动合同和你单位制度为准")
        # R4571d：身体老话门——上火湿气类老话一句+看医生准绳。
        if any(k in _n for k in ("上火", "湿气", "宫寒", "体寒",
                                 "手脚冰凉", "掉头发", "白发", "长痘",
                                 "头油", "口气",
                                 # R4596e：症状残尾同门——老话一句+
                                 # 医生准绳，不编方子。
                                 "头晕", "手抖", "脚麻", "抽筋",
                                 "落枕", "长智齿", "智齿", "月牙",
                                 "半月痕", "心跳快", "心跳加速",
                                 # R4761a：症状/睡眠长尾——裸抱怨也给
                                 # 老话+医生准绳（「我睡不着」钉在
                                 # 人格域不收）。
                                 "失眠", "睡不好", "睡不着怎么办",
                                 "睡不踏实", "总做梦", "熬夜",
                                 "赖床", "起床困难", "补觉",
                                 "犯困", "没精神", "头昏", "头疼",
                                 "头痛", "牙疼", "胃疼", "肚子疼",
                                 "腰疼", "脖子疼", "肩膀酸",
                                 "眼睛酸", "眼睛疼", "近视", "散光",
                                 "老花眼", "干眼", "脱发", "痘痘",
                                 "青春痘", "闭口", "黑头",
                                 "毛孔粗大", "皮肤干", "皮肤油",
                                 "长斑", "皱纹", "显老", "抗老",
                                 "变胖", "胖了", "发胖", "水肿",
                                 "浮肿", "便秘", "拉肚子", "腹泻",
                                 "口腔溃疡", "牙龈肿", "喉咙疼",
                                 "嗓子哑", "咳嗽", "流鼻涕",
                                 "鼻塞", "鼻炎", "湿疹", "荨麻疹",
                                 "脚气", "灰指甲", "狐臭", "体味",
                                 "口臭", "牙黄", "蛀牙",
                                 # R4781b：滋补/药品/检查长尾同门——
                                 # 都是身子事医生为准。
                                 "保健品", "营养品", "补品", "滋补",
                                 "阿胶", "燕窝", "虫草", "灵芝",
                                 "人参", "枸杞", "红枣", "钙片",
                                 "维生素", "褪黑素", "感冒药",
                                 "退烧药", "止痛药", "消炎药",
                                 "止咳药", "胃药", "过敏药", "药膏",
                                 "眼药水", "体检", "买药", "挂号",
                                 # R4796d：身子事二段长尾——晕动症/
                                 # 杂伤/慢病指标/牙科/目疾同门。
                                 "晕车", "晕船", "晕3d", "晕血",
                                 "恐高", "幽闭", "密集恐惧", "脸盲",
                                 "路痴", "洁癖", "强迫症",
                                 "通宵", "生物钟", "梦多", "多梦",
                                 "崴脚", "扭伤", "擦伤", "烫伤",
                                 "冻伤", "晒伤", "中暑", "低血糖",
                                 "低血压", "高血压", "血脂", "尿酸",
                                 "脂肪肝", "甲状腺", "乳腺", "痔疮",
                                 "结石", "阑尾炎", "洗牙", "补牙",
                                 "牙套", "正畸", "老花", "白内障",
                                 "青光眼", "结膜炎", "飞蚊",
                                 # R4826a：医健三段长尾——体质词/
                                 # 慢病/妇人科/检查/保健/理疗族。
                                 "寒气", "气血不足", "气血虚",
                                 "肾虚", "肝火旺", "脾胃虚",
                                 "虚火", "湿热", "阴虚", "阳虚",
                                 "气虚", "血虚", "过敏", "手麻",
                                 "黑眼圈", "眼袋", "白头发",
                                 "掉发", "指甲竖纹", "手脚凉",
                                 "出虚汗", "盗汗", "夜尿", "尿频",
                                 "胃胀", "反酸", "打嗝", "胀气",
                                 "嗓子疼", "消化不良", "积食", "鸡眼",
                                 "老茧", "冻疮", "痱子",
                                 "蚊虫叮咬", "被咬了", "拉伤",
                                 "挫伤", "骨折", "脱臼", "颈椎",
                                 "腰椎间盘突出", "肩周炎",
                                 "腱鞘炎", "关节炎", "风湿",
                                 "类风湿", "痛风", "血压高",
                                 "血压低", "血糖高", "血脂高",
                                 "胆固醇", "妇科炎症",
                                 "月经不调", "痛经", "闭经",
                                 "更年期", "前列腺炎", "肛裂",
                                 "肠胃炎", "胰腺炎", "胆囊炎",
                                 "咽炎", "鼻窦炎", "中耳炎",
                                 "牙周炎", "牙龈出血",
                                 "根管治疗", "烤瓷牙", "种植牙",
                                 "矫正牙齿", "打疫苗", "肠镜",
                                 "胃镜", "核磁", "B超", "b超",
                                 "心电图", "血常规", "尿检",
                                 "肝功能", "肾功能", "胰岛素",
                                 "抗生素", "安眠药", "叶酸",
                                 "益生菌", "鱼油", "胶原蛋白",
                                 "辅酶", "蛋白粉", "代餐",
                                 "减肥茶", "酵素", "排毒", "辟谷",
                                 "断食", "轻断食", "生酮", "控糖",
                                 "戒糖", "素食", "斋饭", "轻食",
                                 "代糖", "无糖", "低卡", "低脂",
                                 "艾灸", "拔罐", "刮痧", "针灸",
                                 "推拿", "足疗", "泡脚", "拔火罐",
                                 "正骨", "按摩", "采耳", "头疗",
                                 "药浴", "汗蒸", "桑拿", "温泉",
                                 "理疗", "康复", "贴膏药", "膏药",
                                 "中药调理", "吃中药", "三伏灸",
                                 "贴三伏", "督灸")) \
                        and "天上火" not in _n:
            # R4902a：「天上火」是纳音名不是上火。
            out.append(
                "老话讲这类多跟作息饮食拧着——身子的事以医生为准；"
                "顺时养生看当季老话")
        # R4571e：理财老话门——本金盈利率没这门，财位指路。
        if any(k in _n for k in ("余额宝", "利息", "回本", "加仓",
                                 "空仓", "被套", "割肉", "攒不下钱",
                                 "月光", "负债", "年终奖", "绩效",
                                 "复利",
                                 # R4771d：钱事长尾——存款借贷花费
                                 # 都归老话财门。
                                 "存款", "存钱", "攒钱", "月光族",
                                 "欠债", "欠钱", "借钱", "还钱",
                                 "花呗", "借呗", "信用卡", "网贷",
                                 "贷款", "房贷", "车贷", "按揭",
                                 "本金", "定投", "股票亏", "暴富",
                                 "怎么赚钱", "赚钱", "副业", "搞钱",
                                 "兼职", "外快", "私活", "报销",
                                 "欠条", "借条", "征信", "失信",
                                 "房租", "租金", "押金", "中介费",
                                 "水电费", "物业费", "网费", "话费",
                                 "生活费", "月薪", "理财", "投资",
                                 # R4776c：学费住宿费同财门。
                                 "学费", "住宿费", "助学贷款",
                                 # R4901i：社保保险族同财门——
                                 # 各地口径不一，老话门兜底。
                                 "养老保险", "医保", "医疗保险",
                                 "失业保险", "生育保险", "社保缴纳",
                                 "退休金", "退休工资", "商业保险",
                                 "重疾险", "意外险", "车险",
                                 "理赔", "保单", "退保", "年金险",
                                 "保额", "保费", "续保", "免赔额",
                                 "失业金", "工伤保险", "公积金提取",
                                 "提取公积金")):
            out.append(
                "老话讲财是攒出来的——理财铺子没这门课；"
                "求财方位看日签卡方位四件")
        # R4551d：名字门——起名页是真功能，改名老话讲五行。
        if any(k in _n for k in ("我名字好不好", "名字好不好", "名字怎么样",
                                 "想改名", "改名好不好", "测名字",
                                 "名字打分", "名字好不好听",
                                 # R4766e：起名需求同指起名页——
                                 # 「起名字/取名/宝宝起名」此前静默。
                                 "起名字", "取名", "起名", "取名字",
                                 "起个名", "宝宝起名", "小孩起名",
                                 "孩子起名", "公司起名", "店铺起名")):
            out.append(
                "起名字这门铺子有——起名页排五行缺啥给候选名；"
                "改名老话讲先看五行补啥")
        # R4551e：家居摆床老话——深讲风水没学直说。
        if any(k in _n for k in ("怎么摆", "对床", "床头朝", "床朝哪",
                                 "摆床", "镜子对", "卫生间对", "门对床",
                                 # R4930x：「床对着镜子」是「对着+镜」
                                 # 句式——对镜/照床变体同门。
                                 "对着镜", "镜子朝", "镜朝床",
                                 "照床", "床对着", "正对镜",
                                 "灶台朝", "沙发怎么摆", "床的朝向",
                                 "床怎么放", "床放哪",
                                 # R4566e：门窗床底长尾老话向。
                                 "床底", "门对门", "窗户对", "窗对床",
                                 "门对窗")):
            out.append(
                "老话摆床三件：床头靠实墙、镜不照床、梁不压床；"
                "深讲风水这门铺子没学")
        # R4551g：单属相配对——「属X配什么」给六合三合+冲实值。
        _sx9p = re.search(
            r"属([鼠牛虎兔龙蛇马羊猴鸡狗猪])(?:配什么|和什么|跟什么|"
            r"配属什么|配谁|和谁|跟属什么)", _n)
        if _sx9p:
            _LH9 = {"鼠": "牛", "牛": "鼠", "虎": "猪", "猪": "虎",
                    "兔": "狗", "狗": "兔", "龙": "鸡", "鸡": "龙",
                    "蛇": "猴", "猴": "蛇", "马": "羊", "羊": "马"}
            _SH9 = {"猴": ("鼠", "龙"), "鼠": ("猴", "龙"),
                    "龙": ("猴", "鼠"),
                    "虎": ("马", "狗"), "马": ("虎", "狗"),
                    "狗": ("虎", "马"),
                    "蛇": ("鸡", "牛"), "鸡": ("蛇", "牛"),
                    "牛": ("蛇", "鸡"),
                    "猪": ("兔", "羊"), "兔": ("猪", "羊"),
                    "羊": ("猪", "兔")}
            _CH9 = {"鼠": "马", "牛": "羊", "虎": "猴", "兔": "鸡",
                    "龙": "狗", "蛇": "猪", "马": "鼠", "羊": "牛",
                    "猴": "虎", "鸡": "兔", "狗": "龙", "猪": "蛇"}
            _za = _sx9p.group(1)
            out.append(
                f"属{_za}的合：{_LH9[_za]}（六合）+"
                f"{_SH9[_za][0]}、{_SH9[_za][1]}（三合）；"
                f"冲：{_CH9[_za]}")
        # R4551h：退休门——政策口径诚实答，不是日子事。
        if any(k in _n for k in ("什么时候退休", "啥时候退休", "退休年龄",
                                 "几岁退休", "多大退休", "延迟退休")):
            out.append(
                "退休看政策不看日子——延退新政通行口径男逐步到63、"
                "女到55/58（以社保局口径为准）；挑日子只管挑日子")
        # R4551i：血型/MBTI——这俩小满没学直说（问法转简体后
        # 小写比对）。
        _nl9 = _n.lower()
        if any(k in _nl9 for k in ("mbti", "intj", "infp", "entj", "enfj",
                                   "istj", "isfj", "estj", "esfj", "istp",
                                   "isfp", "estp", "esfp", "intp", "entp",
                                   "infj", "enfp", "十六型", "人格测试",
                                   "血型")):
            out.append(
                "血型/MBTI 这俩小满没学——她管日子和黄历；"
                "测人格去专门测评站")
        # R4551j：紫微裸问——铺子排的是八字盘直说。
        if "紫微" in _n:
            out.append(
                "紫微斗数和八字是两盘——铺子排的是八字盘"
                "（命宫/夫妻宫那套宫名是紫微口径），八字页排盘有详说")
        # R4581f：星盘深问——行星星座/宫位相位要时辰+地点直说。
        if any(k in _n for k in ("金星星座", "火星星座", "水星星座",
                                 "木星星座", "土星星座", "宫位",
                                 "相位", "合相", "中天", "天顶",
                                 "下降星座", "木星逆行", "土星逆行",
                                 "星盘")):
            out.append(
                "行星星座/宫位相位要出生时辰+地点才排得出来——"
                "铺子只存日期，日签卡给的是太阳星座+守护星；"
                "补时辰去八字页")
        # R4551l：彩票/手气——偏财老话+财神方位指路。
        if any(k in _n for k in ("中彩票", "中大奖", "中奖", "买彩票",
                                 "手气", "打麻将手气", "刮刮乐",
                                 # R4901g：赢钱/赌运族同门。
                                 "赢钱", "赢不赢", "赌运", "赌钱",
                                 "赌博", "六合彩", "大乐透", "竞猜",
                                 "押注", "下注", "买马", "刮奖",
                                 "手气好不好", "手气怎么样")):
            out.append(
                "老话讲彩票是偏财——财位方向在日签卡方位四件；"
                "中不中小满给不了准，图个心安")
        # R4556h：浮动节诚实答——回历/蒙古节期铺子没排。
        if any(k in _n for k in ("那达慕", "开斋节", "古尔邦节",
                                 "肉孜节", "雪顿节", "穆斯林节日")):
            out.append(
                "这类节按回历或地方会期走，铺子没排——"
                "具体日子以当地公告为准")
        # R4556i：供奉门——吃素斋戒老话口+祈福日指路。
        if any(k in _n for k in ("吃素", "吃斋", "斋戒", "还愿",
                                 "上供", "供佛", "拜观音", "拜关公",
                                 "拜月老", "拜佛", "上香",
                                 # R4896d：烧香礼拜口彩词族同门——
                                 # 「香怎么烧/磕几个头/心诚则灵」
                                 # 此前静默。
                                 "烧香", "点香", "几炷香", "几根香",
                                 "三支香", "三根香", "磕几个头",
                                 "磕头", "作揖", "许愿", "心诚则灵",
                                 "供果", "供品", "香烛", "长香",
                                 "香怎么烧", "怎么烧香", "怎么拜",
                                 "老天保佑", "上天保佑", "神仙保佑",
                                 "菩萨保佑我", "佛祖保佑我",
                                 # R4930t：庙里/寺里场景同供奉门——
                                 # 庙里拍照问的是庙规老话。
                                 "庙里", "寺里", "在庙里",
                                 "进寺庙", "去寺庙", "寺庙里",
                                 "庙门口", "庙里能拍", "在寺庙")) \
                and not re.search(
                    r"(?:心愿窗|圣诞心愿|心愿限定|许愿池|许愿功能|"
                    r"心愿卡|许愿墙|许愿卡|心愿瓶|"
                    r"许愿记录|许愿清单|心愿记录|心愿清单|"
                    r"愿望清单|愿望单|心愿单)", _n):
            out.append(
                "老话讲初一十五吃素上香是斋戒口——拜神问日子"
                "去黄历页挑祈福日；真供奉看庙门口规矩")
        # R4915a：心愿窗——圣诞窗期限定真入口（塔罗页🎄卡）。
        if any(k in _n for k in ("心愿窗", "圣诞心愿", "心愿限定",
                                 "许愿池", "许愿功能", "心愿卡",
                                 "许愿墙", "许愿卡", "心愿瓶",
                                 # R4926b：心愿/愿望裸词+记录/清单问法
                                 "心愿", "愿望", "许愿记录",
                                 "许愿清单", "心愿记录", "心愿清单",
                                 "愿望清单", "愿望单", "心愿单")):
            out.append(
                "心愿窗是圣诞窗期限定——窗期开了在塔罗页默念心愿"
                "翻一张；平常想许愿挑祈福日去黄历页")
        # R4556j：亲属第三人称——小档案只存你和TA两口，
        # 爸妈/娃/猫狗生日没录档直说。
        if (any(k in _n for k in ("生日", "属相", "生肖", "星座",
                                  "多大", "几岁", "今年", "本命年",
                                  # R4906f：「属什么」问法同门。
                                  "属什么", "属啥的", "属啥"))
                and any(k in _n for k in (
                        "妈妈", "爸爸", "女儿", "儿子", "奶奶", "爷爷",
                        "姥姥", "姥爷", "婆婆", "公公", "室友", "同事",
                        "闺蜜", "姐妹", "兄弟", "姐姐", "妹妹", "哥哥",
                        "弟弟", "猫", "狗", "宠物", "孩子", "小孩",
                        "我妈", "我爸",
                        # R4571b：姻亲旁亲长尾同门。
                        "叔叔", "舅舅", "姨妈", "姑姑", "姨夫",
                        "姑父", "婶婶", "大伯", "表姐妹", "表兄妹",
                        "堂兄弟", "公婆", "丈母娘", "岳父", "岳母",
                        "小姑子", "小叔子", "大舅哥", "小舅子",
                        "妯娌", "连襟", "内弟", "外甥", "侄子",
                        "侄女", "外甥女", "老公", "老婆", "丈夫",
                        "媳妇"))
                # R4906e：「不在生肖」是生肖传说问。
                and "不在生肖" not in _n):
            out.append(
                "家人的档案铺子没录——小档案只存你和TA两口；"
                "问TA的直接说「TA…」就有真值")
        # R4556k：守护水晶指路——功能在首页卡片。
        if any(k in _n for k in ("水晶", "守护水晶", "戴水晶", "水晶柱",
                                 "白水晶", "紫水晶", "粉晶", "黑曜石",
                                 "黄水晶", "绿幽灵", "发晶", "草莓晶")) \
                and not any(k in _n for k in
                            # R4918d：水晶杏/水晶梨是果、水晶虾饺/
                            # 水晶糕是吃食、水晶粉是粉——不扣石。
                            ("水晶杏", "水晶梨", "水晶虾饺",
                             # R4920e：水晶宫是龙宫不是水晶石。
                             "水晶宫", "东海龙宫",
                             "水晶糕", "水晶饺", "水晶粉",
                             "水晶肘", "水晶肉", "水晶肴肉",
                             "水晶包", "水晶饼", "水晶糖",
                             "水晶球摆件")):
            out.append(
                "水晶按生日给守护款——首页守护水晶卡里写着各款"
                "老话功效，去翻翻")
        # R4556m：塔罗/起卦/灵签指路——功能页真在那。
        if any(k in _n for k in ("抽张牌", "抽牌", "塔罗牌", "塔罗",
                                 # R4911h：裸「占卜/占一占」同指路。
                                 "占卜", "占一占", "卜一卜",
                                 "算一卦", "算个卦", "算卦", "卜卦",
                                 "打卦", "打个卦", "打一卦", "占卦",
                                 "梅花易数",
                                 "奇门遁甲", "大六壬",
                                 "六爻", "起卦", "摇卦", "灵签",
                                 "关帝灵签", "观音灵签", "求一签",
                                 "抽个签", "抽签",
                                 # R4876a：签物族同指路——上上签/
                                 # 求签解签签筒卦摊都是庙签话。
                                 "上上签", "下下签", "求签", "解签",
                                 "签筒", "签诗", "卦金", "卦摊")):
            out.append(
                "塔罗在塔罗页默念抽一张；起卦去六爻页（默念问题"
                "摇六枚）；庙签那类灵签铺子没这门——捣蛋签桃花签"
                "开窗期来")
        # R4556n：符箓/婴灵——法事道场口径没这门直说。
        if any(k in _n for k in ("请符", "招财符", "和合符", "符咒",
                                 "灵符", "婴灵", "超度婴灵", "驱鬼",
                                 "捉鬼", "打小人", "下降头", "蛊",
                                 # R4821d：法事道场族长尾同门。
                                 "超度", "往生", "洒净", "诅咒",
                                 "下咒", "解咒", "降头", "降头术",
                                 "扎小人", "收惊", "叫魂", "跳大神",
                                 "扶乩", "问米", "碟仙", "笔仙",
                                 "过阴", "观落阴")) \
                and "蛊惑" not in _n:
            out.append(
                "符箓超度这门铺子没这门——图心安去黄历页挑祈福日，"
                "老话物件那行有说")
        # R4556o：今年年柱裸问——年干支真值。
        if any(k in _n for k in ("今年年柱", "今年干支", "今年什么年",
                                 "今年是啥年")):
            try:
                _yg9 = bazi_compute(_dd.year, _dd.month, _dd.day,
                                    12, "").year
                if _yg9:
                    out.append(f"今年年柱：{_yg9}年")
            except Exception:
                pass
        # R4586b：即时坐标回声——「现在几月/今年哪年」手里有真值。
        if any(k in _n for k in ("现在几月", "几月份", "这月几月",
                                 "今年哪年", "现在哪年", "这是哪年",
                                 "几月了", "今年是哪一年")):
            try:
                _yc86 = bazi_compute(_dd.year, _dd.month, _dd.day,
                                     12, "").year
                out.append(
                    f"现在：{_dd.year}年{_dd.month}月"
                    + (f"·{_yc86}年" if _yc86 else ""))
            except Exception:
                pass
        # R4531c：生肖年反查——「龙年/虎年」给上/下个真年
        #（干支随年份真算）。
        _sx9q = [k for k in ("鼠年", "牛年", "虎年", "兔年", "龙年",
                             "蛇年", "马年", "羊年", "猴年", "鸡年",
                             "狗年", "猪年") if k in _n]
        if _sx9q:
            _GZ9 = "甲乙丙丁戊己庚辛壬癸"
            _ZZ9 = "子丑寅卯辰巳午未申酉戌亥"
            _SXZ9 = {"鼠年": "子", "牛年": "丑", "虎年": "寅",
                     "兔年": "卯", "龙年": "辰", "蛇年": "巳",
                     "马年": "午", "羊年": "未", "猴年": "申",
                     "鸡年": "酉", "狗年": "戌", "猪年": "亥"}
            _zs9 = []
            for _k9 in _sx9q:
                _w9 = _SXZ9[_k9]
                _pv9 = next(
                    (y for y in range(_d.year, _d.year - 13, -1)
                     if _ZZ9[(y - 4) % 12] == _w9), None)
                _nx9 = next(
                    (y for y in range(_d.year + 1, _d.year + 13)
                     if _ZZ9[(y - 4) % 12] == _w9), None)
                _gz9 = lambda y: (_GZ9[(y - 4) % 10]
                                  + _ZZ9[(y - 4) % 12])
                if _pv9 == _d.year:
                    _zs9.append(f"{_k9}：今年就是（{_gz9(_pv9)}）")
                else:
                    _zs9.append(f"{_k9}：上一个{_pv9}（{_gz9(_pv9)}），"
                                f"下一个{_nx9}（{_gz9(_nx9)}）")
            out.append("生肖年：" + "；".join(_zs9))
        # R4531d：年进度坐标——「今年还剩几天/一年过半了吗/Q4/
        # 上半年/季末/年头」给真值。
        if any(k in _n for k in ("今年还剩", "今年过去", "一年过半",
                                 "这一年还有", "上半年", "下半年",
                                 "第一季度", "第二季度", "第三季度",
                                 "第四季度", "q1", "q2", "q3", "q4",
                                 "Q1", "Q2", "Q3", "Q4", "季末",
                                 "年头", "年初", "年底", "年末",
                                 "岁尾", "年关")):
            _doy9 = _dd.timetuple().tm_yday
            _dim9 = 366 if (_dd.year % 400 == 0 or
                           (_dd.year % 4 == 0 and _dd.year % 100 != 0)
                           ) else 365
            _left9 = _dim9 - _doy9
            if any(k in _n for k in ("今年还剩", "这一年还有",
                                     "年底", "年末", "岁尾", "年关")):
                out.append(f"今年余额：{_dd.year}年还有{_left9}天"
                           f"（{_dim9}天已过{_doy9}天）")
            if any(k in _n for k in ("今年过去", "一年过半")):
                _pct9 = _doy9 * 100 // _dim9
                out.append(
                    f"今年进度：{_dd.year}年已过{_doy9}天"
                    f"（{_pct9}%）——"
                    f"{'过半了' if _pct9 >= 50 else '还没过半'}")
            if "上半年" in _n or "下半年" in _n:
                _h9 = "上半年" if "上半年" in _n else "下半年"
                _hs9 = "1月1日–6月30日" if _h9 == "上半年" \
                    else "7月1日–12月31日"
                _cur9 = "上半年" if _dd.month <= 6 else "下半年"
                out.append(f"{_h9}：{_hs9}——现在在{_cur9}里")
            _QMAP9 = {"q1": 1, "q2": 2, "q3": 3, "q4": 4,
                      "第一季度": 1, "第二季度": 2, "第三季度": 3,
                      "第四季度": 4}
            _qk9 = next((k for k in _QMAP9 if k in _n.lower()), None)
            if _qk9:
                _qn9 = _QMAP9[_qk9]
                _qs9 = ("1–3月", "4–6月", "7–9月", "10–12月")[_qn9 - 1]
                _cq9 = (_dd.month - 1) // 3 + 1
                _st9 = ("正在这个季度" if _qn9 == _cq9
                        else "已经过了" if _qn9 < _cq9 else "还没到")
                out.append(f"{_qk9.upper()}：{_qs9}（{_st9}）")
            if "季末" in _n:
                import calendar as _cal9
                _qm9 = (_dd.month - 1) // 3 * 3 + 3
                _qe9 = date(_dd.year, _qm9,
                            _cal9.monthrange(_dd.year, _qm9)[1])
                out.append(
                    f"本季度末：{_qm9}月{_qe9.day}日"
                    f"（还有{(_qe9 - _dd).days}天）")
            if any(k in _n for k in ("年头", "年初")):
                _ny9 = date(_dd.year + 1, 1, 1)
                out.append(
                    f"年头（年初）指元月——下一个年头："
                    f"{_ny9.year}年1月1日（还有{(_ny9 - _dd).days}天）")
        # R4531e：季月/物候白话——孟仲季月名+黄梅天/秋老虎/
        # 倒春寒/开年这类时令词。
        _sm9 = {"孟春": "正月（春季头月）", "仲春": "二月",
                "季春": "三月", "孟夏": "四月", "仲夏": "五月",
                "季夏": "六月", "孟秋": "七月",
                "仲秋": "八月（中秋那个月）", "季秋": "九月",
                "孟冬": "十月", "仲冬": "冬月（十一月）",
                "季冬": "腊月（十二月）",
                "黄梅天": "江南梅雨季（6月中到7月上，"
                          "「黄梅时节家家雨」）",
                "秋老虎": "立秋后的回热天（8月底9月）",
                "倒春寒": "开春后返冷的天", "开春": "立春后叫开春",
                "开年": "正月开头那几天（老话讲开年大吉）",
                "平年": "365天的年份（闰年366天）",
                "生肖纪年": "属相轮着走的纪年法——今年马年明年羊年",
                # R4541m：秋令老话词。
                "早立秋": "老话立秋在午前交节叫早立秋（凉得早）",
                "晚立秋": "老话立秋在午后交节叫晚立秋（秋老虎凶）",
                "伏包秋": "老话末伏包着立秋走（短秋老虎）",
                "秋包伏": "老话立秋先交末伏后到（秋老虎拖长）",
                "母秋": "老话立秋逢双日叫母秋（热得长）",
                "公秋": "老话立秋逢单日叫公秋（凉得快）"}
        _sm9h = [k for k in _sm9 if k in _n]
        if _sm9h:
            out.append("老话时令白话："
                       + "，".join(f"{_k}={_sm9[_k]}" for _k in _sm9h))
        # R4531f：寒暑假——校历在各省各校手里，诚实给通行段。
        # R4551f：军训/校运会/家长会等校历词同门。
        if any(k in _n for k in ("寒假", "暑假", "开学", "军训",
                                 "校运会", "运动会", "家长会", "开放日",
                                 "散学典礼", "毕业典礼", "春游", "秋游",
                                 "迎新", "开学报到")):
            out.append(
                "寒暑假看校历——中小学通行寒假1月中下到2月、"
                "暑假7月到8月；各省各校不同，以学校通知为准")
        # R4536a：老话食俗——「时令吃什么/应季X」按月给民俗
        # 吃食一句（老话向，不是食谱）。
        if any(k in _n for k in ("时令吃", "应季吃", "应季水果",
                                 "当季吃", "当季水果", "应季菜",
                                 "春天吃什么", "夏天吃什么",
                                 "秋天吃什么", "冬天吃什么",
                                 "季节吃什么", "时令水果",
                                 # R4731a：「吃什么」问句形接老话
                                 # 食俗（裸名词维持留白给日课）。
                                 "吃什么好", "吃点什么", "吃什么",
                                 "吃啥", "中午吃", "晚上吃",
                                 "今天吃", "明天吃", "宵夜吃",
                                 "夜宵吃")):
            _food9 = {1: "腊八粥、年糕（腊月备年）",
                      2: "春饼、萝卜（立春咬春）",
                      3: "春笋、荠菜（春鲜上桌）",
                      4: "青团、香椿（清明时令）",
                      5: "枇杷、樱桃（初夏果）",
                      6: "杨梅、粽子（端午前后）",
                      7: "伏羊、绿豆汤（暑天清补）",
                      8: "西瓜、莲子（伏天去暑）",
                      9: "螃蟹、莲藕（中秋蟹黄满）",
                      10: "柿子、柚子、螃蟹（十月蟹肥）",
                      11: "羊肉、萝卜（冬补开场）",
                      12: "饺子、腊肉（冬至进补）"}
            out.append(
                f"老话时令吃食：{_dd.month}月——{_food9[_dd.month]}")
        # R4731b：戒忌老话门——烟酒茶咖啡类问询给老话定式，
        # 不编健康数据；「奶茶/可乐」甜口劝偶尔解馋。
        if any(k in _n for k in ("能喝酒", "喝酒好吗", "抽烟好吗",
                                 "能抽烟", "戒烟", "戒酒", "喝咖啡",
                                 "能喝咖啡", "喝茶好吗", "喝浓茶",
                                 "一天喝几杯", "喝几杯水", "喝奶茶",
                                 "喝可乐", "喝饮料", "喝酒伤身",
                                 "抽烟伤身")):
            out.append(
                "老话戒忌：酒少沾烟莫碰，浓茶咖啡不过午；一天"
                "八杯温水养人，奶茶可乐甜口偶尔解馋行——身子"
                "的事以医生为准")
        # R4536b：昼长趋势——节气轴上的确定性老话。
        if any(k in _n for k in ("白天越来越", "昼长", "昼短", "夜长",
                                 "昼渐", "昼夜平分", "白昼", "白天变短",
                                 "白天变长", "天黑越来越", "天亮越来越",
                                 "昼短夜长", "昼长夜短")):
            try:
                from guji.bazi import term_time as _ttd9
                _sx9d = (_ttd9(_dd.year, "夏至")
                         + timedelta(hours=8)).date()
                _dz9d = (_ttd9(_dd.year, "冬至")
                         + timedelta(hours=8)).date()
                if _dd < _sx9d:
                    _tr9 = (f"白昼在往长里走，夏至（{_sx9d.month}月"
                            f"{_sx9d.day}日）最长"
                            f"——还有{(_sx9d - _dd).days}天")
                elif _dd < _dz9d:
                    _tr9 = (f"白昼在往短里走，冬至（{_dz9d.month}月"
                            f"{_dz9d.day}日）最短"
                            f"——还有{(_dz9d - _dd).days}天")
                else:
                    _tr9 = "冬至刚过白昼最短，往后一天比一天长"
                out.append("老话昼夜：" + _tr9
                           + "；昼夜平分的点在春分、秋分")
            except Exception:
                pass
        # R4536c：潮汐老话——大潮看朔望（初一十五前后两三天）；
        # 潮位时刻在各地海洋台手里，小满没潮位数据。
        if any(k in _n for k in ("潮汐", "涨潮", "退潮", "赶海",
                                 "潮位", "大潮", "观潮", "钱塘潮",
                                 "潮间带", "潮涨", "潮落")):
            try:
                # 朔望反查按公历日扫农历日（逢 1/15 即拾）——不挑
                # 闰月帐，lunar_to_solar 走历法换月序会踩闰月。
                _sd9 = None
                _sn9 = ""
                for _i9 in range(0, 40):
                    _cd9 = _dd + timedelta(days=_i9)
                    try:
                        _ld9 = lunar.solar_to_lunar(
                            _cd9.year, _cd9.month, _cd9.day)
                    except Exception:
                        continue
                    if _ld9 and _ld9.get("day") in (1, 15):
                        _sd9, _sn9 = _cd9, (
                            "初一" if _ld9["day"] == 1 else "十五")
                        break
                out.append(
                    "潮汐老话：大潮看朔望——"
                    + (f"下个大潮窗在{_sd9.month}月{_sd9.day}日"
                       f"（{_sn9}，还有{(_sd9 - _dd).days}天）"
                       f"前后两三天；"
                       if _sd9 else "")
                    + "赶海挑退潮时去，具体潮点看当地潮汐表"
                      "（小满手里没潮位数据）")
            except Exception:
                pass
        # R4536d：吉祥物门——平安符/红绳/转运珠图心安是民俗，
        # 开光法事这门铺子没有；真家伙是犯太岁判+祈福日榜。
        if any(k in _n for k in ("平安符", "护身符", "红绳", "转运珠",
                                 "转运手链", "开光", "桃木", "五帝钱",
                                 "貔貅", "本命年穿红", "化太岁",
                                 "太岁符",
                                 # R4821g：符咒归符箭门——物件门不再双发。
                                 # R4756c：物件长尾——黑绳/平安扣/开过光/
                                 # 净化消磁/宝玉石/朱砂/躲星同门。
                                 "黑绳", "平安扣", "开过光", "加持",
                                 "净化", "消磁", "钛晶", "玛瑙",
                                 "翡翠", "和田玉", "朱砂", "躲星",
                                 # R4821h：文玩风水物件族同门——盘串/
                                 # 葫芦/八卦镜/罗盘/金蟾/招财猫/鱼缸。
                                 "文玩", "盘串", "盘核桃", "手把件",
                                 "葫芦", "八卦镜", "罗盘", "鲁班尺",
                                 "金蟾", "招财猫", "流水摆件", "鱼缸",
                                 # R4596b：佩戴/摆放/捎带物件同门——
                                 # 老话物件图心安不是硬规矩。
                                 "戴玉", "戴金", "戴银", "戴珍珠",
                                 "戴翡翠", "戴玛瑙", "戴蜜蜡",
                                 "戴什么", "带什么好", "挂什么好",
                                 "摆什么好", "摆什么", "家里摆",
                                 "床头摆", "桌上摆", "车里挂",
                                 "门口放", "玄关放", "放什么好",
                                 "钱包用什么", "钱包颜色",
                                 # R4902e：踩小人/转运物件族同门。
                                 "踩小人", "打小人", "小人退散",
                                 "转运", "改运", "旺运", "旺自己")) \
                and not any(k in _n for k in
                            # R4786b：「净化术/净化器/空气净化」
                            # 是技能家电不是开光物件。
                            ("净化术", "净化器", "空气净化",
                             "净化水", "净水器",
                             # R4821h：葫芦娃是动画不是物件。
                             "葫芦娃",
                             # R4826c：葫芦丝是乐器不是风水物。
                             "葫芦丝",
                             # R4918a：西葫芦/糖葫芦是菜和糖、葫芦笼
                             # 是虫具、油葫芦是鸣虫、朱砂梅是梅花
                             # 品种、和田玉枣是枣——不撞物件。
                             "西葫芦", "糖葫芦", "冰糖葫芦",
                             "葫芦笼", "葫芦藤", "葫芦架",
                             "葫芦瓢", "油葫芦", "宝葫芦",
                             "朱砂梅", "朱砂根", "朱砂掌",
                             "朱砂痣", "和田玉枣")):
            out.append(
                "老话物件：红绳平安符图的是心安，不是硬规矩——"
                "本命年先看犯不犯太岁（上面那行就是真判定），"
                "求平安去黄历页挑个祈福日；开光这类法事铺子里没这门")
        # R4596c：人情送礼门——份子/回礼/送谁同口径：老话讲心意
        # 量力而行；生日方向看诞生石行（在档才有）。
        if any(k in _n for k in ("随多少份子", "份子钱多少",
                                 "红包包多少", "包多少红包",
                                 "回礼回什么", "送什么礼", "送啥礼",
                                 # R4766d：「X礼物」长尾同门——人情老话
                                 # 一句+诞生石方向。
                                 "礼物", "送礼物", "挑礼物", "买礼物",
                                 "礼物送什么", "送礼送什么",
                                 "送男朋友", "送女朋友", "送妈妈",
                                 "送爸爸", "送长辈", "送老师",
                                 "送朋友", "送同事", "送领导",
                                 "送客户", "看望病人", "看病人带",
                                 "去别人家带", "空手去", "提什么礼",
                                 "伴手礼", "带什么礼")):
            out.append(
                "人情老话讲心意到就到位——份子回礼量力而行，"
                "攀比最伤感情；生日方向看诞生石行（在档的话），"
                "手写的比贵的更入心")
        # R4536e：纪念日——铺子没存纪念日；目标日件能替她数着，
        # 指路不编。
        if any(k in _n for k in ("纪念日", "周年", "在一起多久",
                                 "认识多久", "一百天", "相恋",
                                 "相恋多久", "在一起多少天",
                                 "认识多少天", "在一起几天",
                                 "谈了多久", "谈了多少天",
                                 "处了多久")):
            out.append(
                "纪念日小满手里没存——打卡区「🎯 目标日」能替你"
                "数着：定上纪念日她每天陪你数「离周年还有 N 天」")
        # R4536i：本月吉日榜——当月剩余日逐日真评，取吉/小吉档。
        if any(k in _n for k in ("本月吉日", "这个月吉日", "本月宜忌",
                                 "这个月宜忌", "本月最顺", "这个月最顺",
                                 "本月哪天", "这个月哪天", "本个月")):
            try:
                import calendar as _calm9
                _me9 = _calm9.monthrange(_dd.year, _dd.month)[1]
                # 事项词与周榜同一套：场景词表优先、规范词兜底。
                _af9m = None
                _afw9m = ""
                _n_lcm = _n.lower()
                for _w9m in sorted(_CHAT_SCENE_TERMS, key=len,
                                   reverse=True):
                    if _w9m.lower() in _n_lcm:
                        _af9m = _CHAT_SCENE_TERMS[_w9m]
                        _afw9m = _w9m
                        break
                if _af9m is None:
                    for _w9m in sorted(_HUANGLI_VOCAB, key=len,
                                       reverse=True):
                        if len(_w9m) >= 2 and _w9m in _n:
                            _af9m = [_w9m]
                            _afw9m = _w9m
                            break
                _rows9m = []
                for _dy9 in range(_dd.day, _me9 + 1):
                    _dx9 = date(_dd.year, _dd.month, _dy9)
                    _b9m = bazi_compute(
                        _dx9.year, _dx9.month, _dx9.day, 12, "男")
                    _lv9m = fortune_level(
                        bazi_calc(_b9m, ask_date=_dx9.isoformat()),
                        day=datetime(_dx9.year, _dx9.month,
                                     _dx9.day, 12))
                    _hit9m = False
                    if _af9m:
                        _yi9m = set((huangli_mod.day_query(
                            datetime(_dx9.year, _dx9.month,
                                     _dx9.day, 12)) or {}).get("yi")
                                    or [])
                        _hit9m = any(t in _yi9m for t in _af9m)
                    _rows9m.append((_dx9, _lv9m, _hit9m))
                _WL9m = "一二三四五六日"
                if _af9m:
                    _hs9m = [r for r in _rows9m if r[2]]
                    out.append(
                        f"本月{_afw9m}好："
                        + "、".join(
                            f"{r[0].month}/{r[0].day}"
                            f"（周{_WL9m[r[0].weekday()]}）"
                            for r in _hs9m[:4])
                        if _hs9m else
                        f"本月{_afw9m}：剩下的日子都没排上宜"
                        f"{_af9m[0]}的")
                else:
                    _gs9m = [r for r in _rows9m
                             if r[1] in ("吉", "小吉")]
                    if _gs9m:
                        out.append(
                            "本月吉日："
                            + "、".join(
                                f"{r[0].month}/{r[0].day}"
                                f"（周{_WL9m[r[0].weekday()]}·{r[1]}）"
                                for r in _gs9m[:4]))
                    else:
                        _bs9m = [r for r in _rows9m
                                 if r[1] == "平"]
                        out.append(
                            "本月吉日：剩下的日子没排上吉档"
                            + ("——相对稳的是"
                               + "、".join(
                                   f"{r[0].month}/{r[0].day}"
                                   for r in _bs9m[:3])
                               if _bs9m else ""))
            except Exception:
                pass
        # R4541d：梅雨——老话「芒种逢丙入梅、小暑逢未出梅」干支
        # 定式真算；各地实际梅期以气象口径为准。
        if any(k in _n for k in ("入梅", "出梅", "梅雨", "梅雨季")):
            try:
                from guji.bazi import term_time as _ttm9
                _rm9 = _cm9 = None
                for _yy9 in (_dd.year, _dd.year + 1):
                    _mz9 = (_ttm9(_yy9, "芒种")
                            + timedelta(hours=8)).date()
                    for _i9 in range(0, 40):
                        _cx9 = _mz9 + timedelta(days=_i9)
                        _bx9 = bazi_compute(
                            _cx9.year, _cx9.month, _cx9.day, 12, "男")
                        if getattr(_bx9, "day", "")[:1] == "丙":
                            _rm9 = _cx9
                            break
                    _xz9 = (_ttm9(_yy9, "小暑")
                            + timedelta(hours=8)).date()
                    for _i9 in range(0, 40):
                        _cx9 = _xz9 + timedelta(days=_i9)
                        _bx9 = bazi_compute(
                            _cx9.year, _cx9.month, _cx9.day, 12, "男")
                        if getattr(_bx9, "day", "")[1:2] == "未":
                            _cm9 = _cx9
                            break
                    if _cm9 and _cm9 >= _dd:
                        break
                out.append(
                    "老话梅雨：芒种逢丙入梅、小暑逢未出梅——"
                    + (f"今年入梅{_rm9.month}月{_rm9.day}日、"
                       f"出梅{_cm9.month}月{_cm9.day}日"
                       if _rm9 and _cm9 else "")
                    + "（各地实际梅期以气象预报为准）")
            except Exception:
                pass
        # R4541e：鬼月——农历七月是鬼月，鬼门开=七月初一，
        # 七月半=中元。按公历日扫农历日拾（7,1）。
        if any(k in _n for k in ("鬼月", "鬼门开", "鬼门关")):
            try:
                _gm9 = None
                for _i9 in range(0, 330):
                    _cx9 = _dd + timedelta(days=_i9)
                    try:
                        _lx9 = lunar.solar_to_lunar(
                            _cx9.year, _cx9.month, _cx9.day)
                    except Exception:
                        continue
                    if (_lx9 and _lx9.get("month") == 7
                            and _lx9.get("day") == 1
                            and not _lx9.get("is_leap")):
                        _gm9 = _cx9
                        break
                out.append(
                    "老话鬼月：农历七月是鬼月——"
                    + (f"下个七月初一{_gm9.month}月{_gm9.day}日"
                       f"（还有{(_gm9 - _dd).days}天），"
                       if _gm9 else "")
                    + "七月半中元见「中元节」那条")
            except Exception:
                pass
        # R4541f：冬冷问——冷暖是天气不是日历，诚实+数九锚。
        if any(k in _n for k in ("冬天冷", "冬冷", "寒冬", "冷冬",
                                 "暖冬", "今年冷不冷", "冬天冷不冷")):
            try:
                from guji.bazi import term_time as _ttc9
                _dz9c = (_ttc9(_dd.year, "冬至")
                         + timedelta(hours=8)).date()
                _lc9 = _dz9c if _dz9c >= _dd else (
                    _ttc9(_dd.year + 1, "冬至")
                    + timedelta(hours=8)).date()
                out.append(
                    "冷不冷看天——老话讲数九歌「三九四九冰上走」最冷，"
                    f"数九{_lc9.month}月{_lc9.day}日冬至起"
                    f"（还有{(_lc9 - _dd).days}天）；穿多少看天气预报准")
            except Exception:
                pass
        # R4541g：甲子序——六十甲子第几个真算（1984甲子起第1个）。
        if any(k in _n for k in ("第几个甲子", "六十甲子第", "几甲子",
                                 "甲子年第几")):
            _aj9 = (_dd.year - 1984) % 60 + 1
            out.append(
                f"六十甲子序：今年是第{_aj9}个"
                f"（这轮甲子 1984 年起）")
        # R4541h：号码吉凶——数字口彩是民俗不是定数，真家伙是
        # 每日幸运数。
        if any(k in _n for k in ("手机号", "车牌", "门牌", "楼层",
                                 "尾号", "靓号", "选号", "数字吉凶",
                                 "吉利数字", "不吉利的数",
                                 # R4591b：座号/房号/工号/学号同门；
                                 # 几号* 位房桌床机归座号不归日期。
                                 "住几楼", "几楼好", "房间号", "房号",
                                 "几号楼", "床号", "学号", "工号",
                                 "几号位", "坐几号", "选几号",
                                 "几号门", "几号房", "几号车厢",
                                 "几号桌", "几号床", "几号机",
                                 "数字几", "号码好不好", "号码吉利",
                                 "吉祥号",
                                 # R4601g：点名数字/楼层的口彩问法。
                                 "数字4", "数字8", "数字6", "数字9",
                                 "数字7", "数字13", "这个数字",
                                 "14好不好", "18好不好", "4楼",
                                 "7楼", "8楼", "13楼", "18楼",
                                 "几楼好不好", "数字吉利")):
            out.append(
                "号码老话：8发6顺4谐音是口彩不是定数——铺子里真家伙"
                "是每日幸运数字（上面那行就是今天的）")
        # R4591g：幸运日/黄道吉日——指路宜日榜不编日子。
        if any(k in _n for k in ("幸运日", "吉祥日", "幸运星期",
                                 "幸运月份", "幸运月", "黄道吉日",
                                 "吉日查询", "本月好日子",
                                 "好日子有哪些", "哪天吉利")):
            out.append(
                "幸运日看宜日榜——日签卡里「本月宜日」翻一翻，"
                "挑个宜你办那事的日子")
        # R4541i：周末补班——点名周六/周日给真判定（法定表调班
        # 字段），泛问报下个补班日。
        if any(k in _n for k in ("周末上班", "周六上班", "周日上班",
                                 "串休", "调班", "还班", "周末补班",
                                 "周六补班", "周日补班")):
            try:
                _wdq9 = (5 if "周六" in _n
                         else 6 if "周日" in _n else None)
                if _wdq9 is not None:
                    _cx9 = _d + timedelta(
                        days=(_wdq9 - _d.weekday()) % 7)
                    _hit9w = next((r for r in _LEGAL_SPANS
                                   if _cx9 in r[3]), None)
                    if _hit9w:
                        out.append(
                            f"{_cx9.month}月{_cx9.day}日"
                            f"周{'六日'[_wdq9 - 5]}：是{_hit9w[0]}"
                            f"补班日（{_hit9w[1].month}月"
                            f"{_hit9w[1].day}日–{_hit9w[2].month}月"
                            f"{_hit9w[2].day}日假调的）")
                    else:
                        out.append(
                            f"{_cx9.month}月{_cx9.day}日"
                            f"周{'六日'[_wdq9 - 5]}：法定表没排调班，"
                            "正常休")
                else:
                    _nxw9 = sorted(
                        {x for r in _LEGAL_SPANS for x in r[3]
                         if x >= _d})
                    if _nxw9:
                        _xw9 = _nxw9[0]
                        _rw9 = next(r for r in _LEGAL_SPANS
                                    if _xw9 in r[3])
                        out.append(
                            f"下个补班日：{_xw9.month}月{_xw9.day}日"
                            f"（{_rw9[0]}假调的，"
                            f"还有{(_xw9 - _d).days}天）")
            except Exception:
                pass
        # R4896a：农历日名反查——「五月初五是啥节/七月初七什么节」
        # 裸问出节日正名+近档日期+老话一句。
        _LF9 = {
            "正月初一": (1, 1, "春节", "老话正月初一拜大年"),
            "大年初一": (1, 1, "春节", "老话正月初一拜大年"),
            "正月十五": (1, 15, "元宵节", "老话十五赏灯吃元宵"),
            "二月初二": (2, 2, "龙抬头", "老话剃头吃龙食讨彩"),
            "三月初三": (3, 3, "上巳节", "老话三月三祓禊踏青"),
            "五月初五": (5, 5, "端午节", "老话吃粽赛龙舟"),
            "六月初六": (6, 6, "天贶节", "老话晒衣晒书"),
            "七月初七": (7, 7, "七夕节", "老话乞巧——女儿乞巧"),
            "七月十五": (7, 15, "中元节", "老话七月半祭先人"),
            "八月十五": (8, 15, "中秋节", "老话赏月吃团圆饼"),
            "九月初九": (9, 9, "重阳节", "老话登高插茱萸"),
            "十月初一": (10, 1, "寒衣节", "老话给先人送寒衣"),
            "十月十五": (10, 15, "下元节", "老话下元解厄"),
            "腊月初八": (12, 8, "腊八节", "老话熬腊八粥"),
            "十二月初八": (12, 8, "腊八节", "老话熬腊八粥"),
            "腊月二十三": (12, 23, "北方小年", "老话祭灶吃灶糖"),
            "腊月二十四": (12, 24, "南方小年", "老话祭灶扫尘"),
        }
        _lf9 = [k for k in _LF9 if k in _n]
        if _lf9:
            try:
                for _k9 in _lf9:
                    _lm9f, _ld9f, _fn9, _fo9 = _LF9[_k9]
                    _fx9 = None
                    for _yy9 in (_dd.year, _dd.year + 1):
                        _fx9 = lunar.lunar_to_solar(_yy9, _lm9f, _ld9f)
                        if _fx9 >= _dd:
                            break
                    if _fx9:
                        out.append(
                            f"{_k9}={_fn9}：{_fx9.month}月{_fx9.day}日"
                            + ("（今天）" if _fx9 == _dd
                               else f"（还有{(_fx9 - _dd).days}天）")
                            + f"——{_fo9}")
            except Exception:
                pass
        # R4896e：节日老话禁忌——「鬼节禁忌/清明禁忌/正月禁忌」
        # 裸问出口彩行（不是硬规矩那句口径）。
        for _jt9k, _jt9v in (
            (("七月半禁忌", "鬼节禁忌", "中元禁忌", "中元节禁忌",
              "鬼月禁忌", "农历七月禁忌", "七月禁忌", "盂兰盆禁忌"),
             "老话鬼月禁忌：夜路少走、水边少去、小孩老人早归——"
             "口彩不是硬规矩"),
            (("清明禁忌", "清明节禁忌", "扫墓禁忌", "上坟禁忌",
              "祭祖禁忌"),
             "老话祭扫禁忌：孕妇小孩少去坟地、莫踩别家坟头——"
             "口彩不是硬规矩"),
            (("除夕禁忌", "过年禁忌", "春节禁忌", "初一禁忌",
              "正月禁忌", "新年禁忌"),
             "老话正月禁忌：不说不吉利话、初五前不倒垃圾、"
             "米缸别见底——口彩不是硬规矩"),
            (("端午禁忌", "五月禁忌", "毒月禁忌"),
             "老话端午禁忌：五毒月少吃生冷、艾草挂门头——"
             "口彩不是硬规矩"),
            (("结婚禁忌", "婚礼禁忌", "新婚禁忌"),
             "老话婚仪禁忌：喜日避三娘煞杨公忌、新人忌见白——"
             "口彩不是硬规矩"),
            (("白事禁忌", "丧事禁忌", "葬礼禁忌", "丧仪禁忌"),
             "老话白事禁忌：戴孝不进喜事门、报丧只在门外说——"
             "口彩不是硬规矩"),
            (("生日禁忌", "寿诞禁忌"),
             "老话寿诞禁忌：做九不做十、寿面不剪断——"
             "口彩不是硬规矩"),
        ):
            if any(k in _n for k in _jt9k):
                out.append(_jt9v)
        # R4541j：祭扫节点——「上坟/扫墓日子」给下个祭扫节点
        #（清明/中元/寒衣/冬至老话四大祭扫口）。
        if any(k in _n for k in ("上坟", "扫墓", "烧纸", "祭扫",
                                 "祭坟", "坟前")):
            try:
                from guji.bazi import term_time as _ttj9
                _jt9 = []
                for _yy9 in (_dd.year, _dd.year + 1):
                    _jt9.append(
                        ((_ttj9(_yy9, "清明") + timedelta(hours=8))
                         .date(), "清明"))
                    _jt9.append(
                        ((_ttj9(_yy9, "冬至") + timedelta(hours=8))
                         .date(), "冬至"))
                for _yy9 in (_dd.year, _dd.year + 1):
                    try:
                        _jt9.append(
                            (lunar.lunar_to_solar(_yy9, 7, 15),
                             "中元节"))
                        _jt9.append(
                            (lunar.lunar_to_solar(_yy9, 10, 1),
                             "寒衣节"))
                    except Exception:
                        pass
                _nxj9 = sorted(x for x in _jt9 if x[0] >= _dd)
                if _nxj9:
                    _jd9, _jn9 = _nxj9[0]
                    out.append(
                        f"祭扫节点：下个是{_jn9} {_jd9.month}月"
                        f"{_jd9.day}日（还有{(_jd9 - _dd).days}天）"
                        "——清明/中元/寒衣/冬至是老话四大祭扫口")
            except Exception:
                pass
        # R4506d：十神/格局/喜用神门——排盘术语给白话对照+指路。
        if any(k in _n for k in ("十神", "食神", "伤官", "正财", "偏财",
                                 "七杀", "正官", "偏印", "正印",
                                 "比肩", "劫财",
                                 # R4901c：十神别名/组合问法同门。
                                 "枭神", "枭印", "官杀混杂",
                                 "伤官见官", "杀印相生", "食神制杀",
                                 "伤官配印", "财生官", "官印相生")):
            out.append(
                "十神是排盘语：比肩劫财是同我，食神伤官是我生，"
                "正财偏财是我克，正官七杀是克我，正印偏印是生我"
                "——你盘里今年走到哪个十神，八字页有")
        if any(k in _n for k in ("身强", "身弱", "身旺", "从格",
                                 "专旺格", "八字格局",
                                 # R4901d：格局名族同门——格字
                                 # 后缀防「是非曲直/液化气」误中。
                                 "化气格", "曲直格", "炎上格",
                                 "稼穑格", "从革格", "润下格",
                                 "从财格", "从儿格", "从杀格",
                                 "从势格", "建禄格", "月劫格",
                                 "井栏叉格", "倒冲格", "拱禄格",
                                 "遥合格", "羊刃驾杀", "从财",
                                 "从儿", "从杀", "从势")):
            out.append(
                "身强身弱/格局要排全盘才定——你的盘八字页有判，"
                "那儿讲得比我细")
        if any(k in _n for k in ("喜用神", "用神", "忌神", "仇神",
                                 "闲神", "喜用", "喜水", "喜火",
                                 "喜木", "喜金", "喜土", "忌水",
                                 "忌火", "忌木", "忌金", "忌土",
                                 "补什么", "怎么补", "补水", "补火",
                                 "补木", "补金", "补土",
                                 # R4902b：五行缺/命里带同喜用门。
                                 "五行缺", "缺金", "缺水", "缺木",
                                 "缺火", "缺土", "命里缺", "命里带",
                                 "命带", "喜什么五行", "忌什么五行",
                                 "我属金", "我属木", "我属水",
                                 "我属火", "我属土")):
            out.append(
                "喜用神要排全盘才定——八字页出盘后「✨盘里小惊喜」"
                "里的晶石/方位就是按喜用推的，去那儿看")
        # R4506e→R4671d：称骨门——学会了。档里生日+时辰齐就出真骨重
        # 歌诀；缺时辰明说差哪块不拿默认午时硬称。
        # R4691a：自然问法补键——「命有几两/称一下命/斤两算命」
        # 这类不带「骨重」本字的说法也要进门。
        if any(k in _n for k in ("称骨", "骨重", "几两命", "几斤几两",
                                 "命重", "骨轻", "骨重多少", "命轻",
                                 "命有几两", "命几两", "几两重", "命有多重",
                                 "命里几两", "命有一斤", "命比纸轻", "骨头几两",
                                 "骨有多重", "骨头硬", "称一下命", "称称命",
                                 "称骨算命", "斤两算命", "测算骨重", "算骨重",
                                 "称骨法", "称骨术", "给我称骨", "帮我称骨",
                                 # R4701b：TA 语境不带「骨重」本字的问法
                                 "称TA", "称他", "称她", "帮TA称",
                                 "帮他称", "帮她称", "给TA称", "给他称",
                                 "给她称")):
            _cg_me = _cg_ta = _h_me = _h_ta = None
            for _cf in facts or []:
                _cfs = str(_cf).strip()
                _cm5 = _BIRTHDAY_FACT_RE.match(_cfs)
                _cp5 = _BIRTHDAY_PARTNER_RE.match(_cfs)
                if _cm5:
                    _cg_me = (int(_cm5.group(1)), int(_cm5.group(2)),
                              int(_cm5.group(3)))
                if _cp5:
                    _cg_ta = (int(_cp5.group(1)), int(_cp5.group(2)),
                              int(_cp5.group(3)))
                _chm = re.match(r"^时辰：(\d{1,2})", _cfs)
                _chp = re.match(r"^TA的时辰：(\d{1,2})", _cfs)
                # R4706c：\d{1,2} 会放进 24–99 脏值——越界不称
                # （「99 点」被当寅时硬称的病兜服务端）。
                if _chm and int(_chm.group(1)) <= 23:
                    _h_me = int(_chm.group(1))
                if _chp and int(_chp.group(1)) <= 23:
                    _h_ta = int(_chp.group(1))
            # R4701c：语境与档分离——问的是 TA 但没存 TA 生日时，
            # 不能拿「你」的骨重冒充作答，明说差哪块。
            _ta_ask = any(
                k in _n for k in ("TA", "ta", "TA的", "他", "她",
                                  "对象", "另一半", "老公", "老婆"))
            _cg = _cg_ta if _ta_ask else _cg_me
            _hh = _h_ta if _ta_ask else _h_me
            _wn = "TA" if _ta_ask else "你"
            if _cg and _hh is not None:
                try:
                    _cr = chenggu_mod.chenggu_compute(*_cg, _hh)
                    _cp2 = _cr["parts"]
                    out.append(
                        f"{_wn}的骨重：{_cr['weight_cn']}"
                        f"（{_cp2['year']['label']}{_cp2['year']['w_cn']}、"
                        f"{_cp2['month']['label']}{_cp2['month']['w_cn']}、"
                        f"{_cp2['day']['label']}{_cp2['day']['w_cn']}、"
                        f"{_cp2['hour']['label']}{_cp2['hour']['w_cn']}）。"
                        f"称骨歌：「{_cr['song']}」"
                        "——民间口彩图个乐子，不当真断。")
                except Exception:
                    out.append(
                        "称骨这天农历表翻不出来——八字页有称骨卡能看。")
            elif _cg:
                out.append(
                    f"{_wn}的生日在档但时辰没记——称骨要年月日时全才称"
                    "得准，八字页补上时辰就能看到骨重卡。")
            elif _ta_ask:
                out.append(
                    "TA 的生日没记——合婚页（或档案卡的 TA 栏）存下 "
                    "TA 的生日和时辰，就能给 TA 称。")
            else:
                out.append(
                    "称骨要生日加时辰——八字页出盘后有「称称你的骨重」"
                    "卡，那儿年月日时全算给你看。")
        # R4506f：寿数门——大题不编，老话温声。
        if any(k in _n for k in ("寿命", "寿元", "寿数", "活多久",
                                 "能活多久", "阳寿", "阴寿",
                                 "阳寿已尽", "折寿", "损寿", "添寿",
                                 "增寿", "寿终", "善终", "长命百岁",
                                 # R4646a：问法长尾——活几年/几时死同门。
                                 "活几年", "能活几年", "活多大",
                                 "活到几岁", "几岁死", "什么时候死",
                                 "几时死", "哪天死", "大限", "寿限",
                                 "天年", "享年", "短命", "夭折")) \
                and not any(k in _n for k in
                            # R4771c：「猫寿命/狗寿命」问宠物寿——
                            # 人寿门答非所问，留人格答。
                            ("猫", "狗", "仓鼠", "兔子", "鹦鹉",
                             "金鱼", "乌龟", "宠物")):
            out.append(
                "寿数这门大——老话讲好好吃饭睡觉比问寿数强；"
                "铺子里管的是运势节气，不批寿限")
        # R4506g：命好不好门——这句大：在档生日给日主真锚，
        # 老话打底不虚空灌汤。
        if any(k in _n for k in ("命好不好", "命硬", "命苦", "命薄",
                                 "命浅", "命好", "富贵命", "劳碌命",
                                 "享福命", "操心命", "八字评分", "命盘打分",
                                 "命格好不好", "命格",
                                 # R4896c：「我是什么命/旺夫吗/
                                 # 克夫吗」问法同门。
                                 "是什么命", "什么命", "啥命",
                                 "旺夫", "旺妻", "克夫", "克妻")):
            _anch9 = ""
            try:
                _m9a = next(
                    (_BIRTHDAY_FACT_RE.match(str(_fp).strip())
                     for _fp in facts or []
                     if _BIRTHDAY_FACT_RE.match(str(_fp).strip())),
                    None)
                if _m9a:
                    _b9a = bazi_compute(int(_m9a.group(1)),
                                        int(_m9a.group(2)),
                                        int(_m9a.group(3)), 12, "")
                    _anch9 = (f"你的日主是{_b9a.day[0]}"
                              f"（{_b9a.day}日生）——")
            except Exception:
                pass
            out.append(
                f"{_anch9}命好不好这话大——老话讲命是底牌怎么打"
                "看自己；盘里格局八字页有详说")
        # R4506h：因果债门——法事道场口径，铺子没这门直说。
        if any(k in _n for k in ("业障", "业障重", "消业", "冤亲债主",
                                 "阴债", "还阴债", "受生债", "寿生债",
                                 "罪过", "罪业", "孽障", "忏悔",
                                 "赎罪", "业报", "投胎", "转世",
                                 "轮回", "六道轮回", "前世今生",
                                 "前世", "来世", "因果", "下辈子",
                                 # R4821e：修行果报族长尾同门。
                                 "报应", "功德", "福报", "福分",
                                 "造化", "机缘", "三生", "三生三世",
                                 "来生", "善缘", "孽缘", "阴德",
                                 "积德", "修行", "开悟")):
            out.append(
                "因果轮回是修行话——小满手里没这门（还债消业"
                "是法事道场的口径）；黄历管的是日子，陪着聊聊行")
        # R4526：老话征兆表——民间讲究给白话，吉凶不断生死，
        # 身体不适的附「看医生」一句不装神。
        _omen9 = {"左眼跳": "老话「左眼跳财」——好事将近的讲法",
                  "右眼跳": "老话「右眼跳灾」——提个醒别当真",
                  "眼皮跳": "老话「左眼跳财右眼跳灾」——看是哪只",
                  "打喷嚏": "老话「一想二骂三念叨」——有人惦记你",
                  "耳朵热": "老话讲耳朵热是有人念叨你",
                  "耳鸣": "老话讲耳鸣歇一歇；老响得看医生",
                  "脸发烫": "老话讲脸烧是有人念叨",
                  "心慌": "老话讲心慌是没歇过来；老慌得看医生",
                  "心惊": "老话讲心惊缓口气",
                  "踩到狗屎": "老话讲踩狗屎走「狗屎运」——塞翁失马",
                  "乌鸦叫": "老话嫌乌鸦吵，其实鸟叫而已别多想",
                  "喜鹊叫": "老话「喜鹊叫喜事到」",
                  "猫头鹰叫": "老话嫌夜猫子叫，其实它就这习性",
                  "狗哭": "老话讲狗哭不吉——其实狗嚎是孤单",
                  "夜猫子": "老话讲夜猫子进宅，其实它逮老鼠",
                  "蝙蝠进屋": "老话讲蝠=福，蝙蝠进屋是福到",
                  "燕子筑巢": "老话讲燕子筑巢是宅旺",
                  # R4596d：体征老话补——口彩兆头归老话，症状归医生。
                  "手心痒": "老话手心痒要进财（口彩听听就好）",
                  "脸红": "老话脸红有人念你（也是热的或害羞）",
                  "眉心跳": "老话眉心跳有喜事（口彩）",
                  "蜘蛛结网": "老话「早报喜晚报财」蜘蛛是喜蛛",
                  "蜜蜂进屋": "老话讲蜂进屋是甜头来",
                  "蛇进屋": "老话讲蛇是守家钱串子——别打请出去",
                  "捡到钱": "老话讲捡钱是偏财运",
                  # R4601b：正月/初一十五禁忌老话（正月能理发吗这类）。
                  "正月理发": "老话正月不理发「思旧」（口彩，想剪就剪）",
                  "正月剃头": "老话正月不剃头「思旧」（口彩）",
                  "正月剪头": "老话正月不剪头「思旧」（口彩）",
                  "正月洗头": "老话正月头几天不洗头怕洗掉运（口彩）",
                  "初一扫地": "老话初一不扫地怕扫走财（口彩）",
                  "初一打扫": "老话初一不打扫——垃圾留财气（口彩）",
                  "初一洗头": "老话初一不洗头怕洗掉运（口彩）",
                  "初一洗澡": "老话初一十五少洗——安稳守财（口彩）",
                  "十五洗澡": "老话初一十五少洗——安稳守财（口彩）",
                  "初五出门": "老话破五前少出门——初五开市就顺了",
                  # R4601c：动物/虫兆头老话+实话底子。
                  "狗叫": "老话狗叫是看门警觉——夜里急叫是有动静",
                  "猫叫": "老话猫叫春是求偶——不是兆头",
                  "鸡叫": "老话鸡叫天明——半夜叫是被惊着了",
                  "鸟叫": "鸟叫寻常——老话喜鹊叫喜乌鸦吵而已",
                  "燕子低飞": "老话燕低飞要下雨——湿度大虫低飞它追着吃",
                  "蜻蜓低飞": "老话蜻蜓低飞要下雨——同湿天的理",
                  "鱼跳缸": "鱼跳缸多半是缺氧或受惊——换水要紧",
                  "乌龟": "老话乌龟长寿宅稳——养着是福寿口彩",
                  "猫进家门": "老话「猫来穷狗来富」是口彩——其实是缘分",
                  "狗进家门": "老话「狗来富」是口彩——其实是缘分",
                  "鸟飞进屋": "鸟飞进屋多半是迷路——开窗放它出去就好",
                  "蛇进家": "老话蛇是守家钱串子——别打请出去",
                  "壁虎": "壁虎吃虫是宅里小卫士——老话「庇护」口彩",
                  "蜘蛛": "老话蜘蛛是喜蛛——「早报喜晚报财」",
                  "蜈蚣": "老话蜈蚣进屋是潮了——干燥要紧",
                  "蟑螂": "蟑螂是卫生信号——老话不管这个，打药要紧",
                  "老鼠": "老鼠进屋老话讲粮仓有底——其实该收拾了",
                  "蛇咬": "老话不管咬伤——蛇咬赶紧就医别拖",
                  "狗咬": "老话不管咬伤——狗咬冲洗打疫苗别拖",
                  "猫抓": "老话不管抓伤——猫抓冲洗消毒别拖",
                  # R4601d：送礼忌/碎裂老话——谐音口彩族。
                  "送钟": "老话忌送钟——「送终」谐音（送表/挂钟同）",
                  "送伞": "老话忌送伞——「散」谐音",
                  "送梨": "老话忌送梨——「离」谐音",
                  "送鞋": "老话忌送鞋——「邪」谐音也是送人走",
                  "分梨": "老话忌分梨吃——「分离」谐音，口彩而已",
                  "梨分着吃": "老话忌分梨吃——「分离」谐音，口彩而已",
                  "碗碎了": "老话「碎碎平安」——收拾时别划手",
                  "打碎碗": "老话「碎碎平安」——收拾时别划手",
                  "镜子碎了": "老话「破镜难圆」——其实就是块玻璃",
                  "玉碎了": "老话「玉碎挡灾」——碎碎平安",
                  "绳子断了": "老话物件用旧会断——常事别多想",
                  "鞋带断了": "老话物件用旧会断——常事别多想",
                  "扣子掉了": "老话物件掉了是常事——缝上就好",
                  "照片掉了": "老话照片掉是挂得不牢——常事别多想",
                  "东西掉了": "老话东西掉是常事——捡起来别多想",
                  # R4601d2：能-变体——「初一能扫地」不含裸词「初一扫地」。
                  "正月能理": "老话「正月不理发」——满月再动剪刀，口彩而已",
                  "正月能剃": "老话「正月不理发」——满月再动剪刀，口彩而已",
                  "正月能剪": "老话「正月不理发」——满月再动剪刀，口彩而已",
                  "正月能洗": "老话「初一不洗头」——口彩而已，洗了就洗了",
                  "初一能扫地": "老话「初一不扫地」——留财气的讲法，扫了就扫了",
                  "初一能打扫": "老话「初一不扫地」——留财气的讲法，扫了就扫了",
                  "初一能洗头": "老话「初一不洗头」——口彩而已，洗了就洗了",
                  "初一能洗澡": "老话「初一不洗头」——口彩而已，洗了就洗了",
                  "十五能洗澡": "老话「初一不洗头」——口彩而已，洗了就洗了",
                  "初五能出门": "老话「初五不出门」——破五前守家，口彩而已",
                  "丢东西": "老话「破财免灾」——丢了别堵心",
                  "摔碎碗": "老话「碎碎平安」",
                  "打碎镜子": "老话「破镜难圆」——其实就是镜子",
                  "筷子掉了": "老话讲掉筷子是有人请吃饭",
                  "掉筷子": "老话讲掉筷子是有人请吃饭",
                  "灯花": "老话「灯花爆喜事到」",
                  "烛花": "老话「烛花爆喜事到」",
                  "油灯结花": "老话「灯花爆喜事到」",
                  # R4541n：时令民谚族——谚语给白话不编判定。
                  "正月不理发": "老话「正月剃头思旧」——谐音讲法，"
                                "不是真忌讳",
                  "初一不扫地": "老话初一扫地扫走财气——图个口彩",
                  "初一十五不上坟": "老话上坟看祭扫节点（清明/中元/"
                                    "寒衣），初一十五是寺庙香火日",
                  "瑞雪兆丰年": "老话冬雪盖三层被，来年丰收",
                  "朝霞不出门": "老话看天谚语——早上霞可能转雨",
                  "晚霞行千里": "老话看天谚语——晚上霞明天晴",
                  "节气谚语": "节气顺口溜——春雨惊春清谷天，夏满芒夏"
                              "暑相连，秋处露秋寒霜降，冬雪雪冬小大寒",
                  "头伏饺子": "老话头伏饺子二伏面，三伏烙饼摊鸡蛋",
                  "二伏面": "老话头伏饺子二伏面",
                  "三伏烙饼": "老话三伏烙饼摊鸡蛋",
                  "冬至馄饨夏至面": "老话冬至馄饨夏至面——顺时吃食",
                  "春捂秋冻": "老话春捂秋冻不生杂病——春天别急着脱衣",
                  "冬令进补": "老话立冬起开补（冬令进补来年打虎）",
                  "冬吃萝卜夏吃姜": "老话冬吃萝卜夏吃姜——顺时养身",
                  # R4546g：腌货谚语。
                  "小雪腌菜": "老话「小雪腌菜，大雪腌肉」——冬储口",
                  "大雪腌肉": "老话「小雪腌菜，大雪腌肉」——冬储口",
                  # R4561e：日常禁忌老话。
                  "正月不剃头": "老话正月不理发（思旧讹传成死舅）",
                  "晚上剪指甲": "老话讲晚上不剪指甲——灯暗伤手的讲究",
                  "剪指甲": "老话白天剪顺手；晚上灯暗易剪伤",
                  "压岁钱多少": "压岁钱看心意——图吉利双数（6/8）避开4",
                  "红包给多少": "红包看心意不看数目——双数图吉利",
                  "红内裤": "老话本命年穿红讨吉利（红内衣红袜红腰带）",
                  "红腰带": "老话本命年系红腰带讨吉利",
                  # R4551k：求职季/婚俗老话。
                  "金三银四": "老话金三银四——三四月是跳槽黄金档",
                  "金九银十": "老话金九银十——九十月招聘/买房旺季",
                  "秋招": "九十月校招黄金档（老话金九银十）",
                  "春招": "三四月校招档（老话金三银四）",
                  "闰月出生": "老话闰月生的多按当月算（也有按下月的派）",
                  "三书六礼": "老话婚俗——纳采/问名/纳吉/纳征/请期/亲迎"}
        # R4821a：动兆族补键——裸鸟兽名同兆头白话。
        _omen9.update({
            "喜鹊": "老话「喜鹊叫喜事到」",
            "乌鸦": "老话嫌乌鸦吵——鸟叫而已别多想",
            "猫头鹰": "夜猫子进宅老话——它逮老鼠而已",
            "蝙蝠": "老话蝠=福口彩",
            "黄鼠狼": "老话黄大仙——别招惹请走就好",
            "蚂蚁搬家": "老话蚂蚁搬家要下雨",
            "青蛙叫": "老话蛙鸣——夏夜雨前的讲法",
            "布谷鸟": "老话布谷催耕——春耕鸟",
            "杜鹃鸟": "杜鹃啼血的老话——布谷亲缘鸟",
            "鸳鸯": "老话成双对象征",
            "比翼鸟": "比翼双飞的老话——夫妻同心的讲法",
            "凤凰": "老话百鸟之王——祥瑞口彩",
            "麒麟": "老话仁兽——送子祥瑞的讲法",
            "蜻蜓": "蜻蜓低飞要下雨的老话",
            "知了": "知了叫夏正深的老话",
            "燕子": "老话燕子进宅是宅旺",
        })
        # R4918b：物名撞征兆——猫抓板是猫玩具、狗咬胶是磨牙
        # 零食、老鼠瓜是瓜、米老鼠是动画——不扣征兆。
        _OMEN_EXC = {"猫抓": ("猫抓板", "猫抓柱", "猫抓垫"),
                     "狗咬": ("狗咬胶", "磨牙棒", "狗咬玩具",
                              "咬胶"),
                     "老鼠": ("老鼠瓜", "老鼠屎", "米老鼠",
                              "老鼠仓", "老鼠会", "袋鼠",
                              "鼠标", "鼠标的"),
                     "蜘蛛": ("蜘蛛侠", "蜘蛛精", "蜘蛛网黑"),
                     "喜鹊": ("喜鹊登梅", "喜鹊牌"),
                     "蝙蝠": ("蝙蝠侠", "蝙蝠衫", "蝙蝠袖"),
                     "乌龟": ("乌龟壳", "龟苓膏", "龟甲",
                              "乌龟服")}
        _om9h = [k for k in _omen9 if k in _n
                 and not any(e in _n for e in _OMEN_EXC.get(k, ())) ]
        # R4821b：短键被长键含住就不发（蜘蛛⊂蜘蛛结网）；
        # 同白话撞俩键也只发一遍。
        _om9h = [k for k in _om9h
                 if not any(k != o and k in o for o in _om9h)]
        _om9u, _om9seen = [], set()
        for _k in _om9h:
            if _omen9[_k] not in _om9seen:
                _om9u.append(_k)
                _om9seen.add(_omen9[_k])
        if _om9u:
            out.append("老话征兆："
                       + "，".join(f"{_k}={_omen9[_k]}" for _k in _om9u))
        # R4526b：梦问指路——解梦是专屋，噩梦类附一句老话宽心。
        if any(k in _n for k in ("噩梦", "鬼压床", "梦游", "说梦话",
                                 "胎梦", "白日梦", "验梦",
                                 # R4566a：梦见/梦到大类通收+睡态词。
                                 "梦见", "梦到", "恶梦", "梦魇",
                                 "磨牙", "打呼", "打呼噜",
                                 # R4761b：解梦/周公裸词同指路。
                                 "解梦", "周公解梦", "梦的意思")) \
                and "磨牙棒" not in _n \
                and "磨牙零食" not in _n \
                and "狗咬胶" not in _n:
            out.append(
                "梦的事去「解梦」屋——默念梦见什么翻一页就是"
                "大白话；噩梦鬼压床那类，老话讲是没歇好")
        # R4566h：出生时辰向——老话没「最好时辰」一说，给实话。
        if any(k in _n for k in ("几点出生", "时辰出生", "早上出生",
                                 "晚上出生", "中午出生", "下午出生",
                                 "生日带", "生日尾数", "出生季节",
                                 "出生月份", "几月出生")):
            out.append(
                "老话讲十二时辰各带性子，没「最好的出生时辰」"
                "一说——你的生日在档，完整命盘去八字页翻")
        # R4566i：灵验门——问准不准/管不管用给心里话实话。
        # R4646a：扩占卜信赖键（算卦准/卦准…）；恋域排除——「网恋靠谱
        # 吗」是感情问不吃忠告行。
        if (any(k in _n for k in ("灵不灵", "灵验", "管用吗", "有没有用",
                                 "真的假的", "可信吗", "准不准",
                                 "有道理吗", "靠谱吗", "靠谱不",
                                 "算卦准", "卦准", "算命准", "占卜准",
                                 "测字准", "风水准", "黄历准", "六爻准",
                                 "八字准", "占星准", "测得准", "看准",
                                 "看得准", "批得准", "排得准",
                                 # R4721k：「你准吗/灵不灵/可信吗」
                                 "你准吗", "准吗", "准不准", "灵不灵",
                                 "灵验", "可信", "信得过"))
                and not any(k in _n for k in (
                    "恋", "对象", "男友", "女友", "男票", "女票",
                    "感情", "crush", "前任", "暗恋", "网恋", "异地",
                    "老公", "老婆", "结婚", "相亲", "表白",
                    "他靠", "她靠"))):
            out.append(
                "铺子里是民俗定式加老话，图心安做个参考——当翻黄历"
                "当和朋友唠嗑都行，大事别拿它当唯一准绳")
        # R4516：功能指引门——问「怎么用/在哪改」给实路，入口名与
        # 卡面同源核过（档案卡=首页「我的小档案」点「改」；账号卡/
        # 忘掉数据=排盘历史页底；深色=顶栏🌙）。
        # R4721a：身份门并入掌柜门——「你是AI吗/你是真人吗」
        # 答「看板娘是程序」不闪躲。
        if (any(k in _n for k in ("小满是谁", "你会什么", "你能干嘛",
                                 "功能介绍", "怎么用", "怎么玩",
                                 "新手教程", "新手入门", "新手上路", "教程", "帮助", "菜单在哪",
                                 # R4914b：界面入口问法同指功能墙——
                                 # 导航栏/首页/入口都是找路。
                                 "导航栏", "导航页", "入口在哪",
                                 "功能在哪", "回到首页", "返回首页",
                                 "去首页", "回主页", "菜单",
                                 # R4915b：能力/功能盘问同掌柜门。
                                 "你能", "你会什么", "能做什么",
                                 "可以做什么", "能干啥", "能干嘛",
                                 "你能干啥", "你能干嘛", "啥功能",
                                 "什么功能", "功能有哪些",
                                 "有哪些功能", "全部功能",
                                 "所有功能", "更多功能",
                                 "还有什么功能", "都可以干嘛",
                                 "都会什么", "有些什么功能",
                                 "你是谁", "你叫什么", "你是什么",
                                 "小满叫什么", "为什么叫小满",
                                 "你是机器人", "你是AI", "你是ai",
                                 "你是真人", "你会算命", "你是干嘛",
                                 "人工智能",
                                 # R4930q：不会用/有啥好玩的/介绍
                                 # 自己/你会啥 功能盘问变体同门。
                                 "不会用", "用不来", "不会玩",
                                 "咋玩", "有啥好玩的", "有什么好玩的",
                                 "有啥功能", "你会啥", "你能做啥",
                                 "你会干啥", "你可以干啥",
                                 "介绍自己", "自我介绍",
                                 "介绍一下自己", "介绍一下你",
                                 "说说你自己", "你是人吗",
                                 "你是真人吗", "机器人吗",
                                 "是真人吗", "你是程序",
                                 "你好玩吗"))
                # R4741a：「新手」会误中「新手机/新手表」——
                # 裸名词留人格域。
                and "新手机" not in _n and "新手表" not in _n
                and "新手办" not in _n and "新手链" not in _n):
            out.append(
                "小满就是这铺子的掌柜（看板娘是程序不是真人）——"
                "首页日签卡管今日宜忌和"
                "开运色，往下滑是功能墙：排盘屋（八字/合婚/桃花）、"
                "签屋（每日一签/答案之书）、木鱼屋，还有解梦、"
                "起名、六爻、默契挑战；我就在「和小满聊聊」")
        # R4914c：设置/个人中心指路——真入口在档案卡+账号卡+🌙钮。
        if any(k in _n for k in ("设置在哪", "哪里设置", "设置页面",
                                 "账号设置", "个人中心", "我的页面",
                                 "个人资料页", "系统设置", "偏好设置")):
            out.append(
                "要改的东西分三处——生日/昵称/TA 档案在首页"
                "「我的小档案」卡点「改」；深浅色在顶栏右上 🌙；"
                "账号和忘掉数据在「排盘历史」页底")
        if any(k in _n for k in ("改生日", "生日填错", "生日填",
                                 "改TA生日", "删除生日", "改昵称",
                                 "改名字", "改性别", "档案在哪",
                                 # R4711d：时辰/档案改法键——「生日怎么改」
                                 # 「改时辰」此前静默或误报现在时辰。
                                 "生日怎么改", "档案怎么改", "怎么改档案",
                                 "改时辰", "时辰填错", "忘记时辰",
                                 "时辰能改", "能改时辰", "改几点",
                                 "忘记生日", "改档案", "改名",
                                 # R4721b：「改名/昵称/名字怎么改」
                                 "昵称", "名字怎么改",
                                 # R4930p：个人资料/我的资料变体
                                 # 同指档案卡。
                                 "个人资料", "我的资料", "改资料",
                                 "资料怎么改", "资料在哪",
                                 "编辑资料", "修改资料",
                                 "个人资料页")) \
                and not any(k in _n for k in
                            # R4891c：「算命的说要改名/改名改运」
                            # 是姓名学语境不是改档案。
                            ("算命", "改运", "转运", "改名字改运",
                             "先生说", "大师说")):
            out.append(
                "首页「我的小档案」卡点「改」就开抽屉——生日/"
                "昵称/性别/TA 档案都在那儿改")
        if any(k in _n for k in ("换头像", "头像", "开运头像")):
            out.append(
                "头像在首页日签卡「🧸 开运头像」钮——按当天运势"
                "生图，一日一张")
        # R4741b：裸「成就」误中「成就感/有成就」——只剩定式键。
        if any(k in _n for k in ("签到", "打卡", "连续签到", "积分",
                                 "勋章", "称号", "解锁成就", "成就徽章",
                                 "成就解锁",
                                 # R4926c：断签/回访/常来问法同指打卡。
                                 "断签", "漏签", "忘打卡", "忘签到",
                                 "补签", "每天来", "天天来", "常来",
                                 "每天都来", "回访")) \
                and not _TRAVEL_DAKA_RE.search(_n):
            out.append(
                "打卡在首页「好运签」——每天打一次攒天数；"
                "打卡数和称号都在「我的小档案」卡上看。"
                "这是铺子的回访动作，不是黄历事项")
        if any(k in _n for k in ("我的记录", "历史记录", "以前的记录",
                                 "记录没保存", "聊天记在", "记录在哪",
                                 # R4721c：删聊天记录指路「忘掉我的数据」
                                 "清空聊天", "删掉聊天", "删除聊天",
                                 "清除聊天", "聊天怎么删", "怎么删记录",
                                 # R4926d：聊过/收藏找记录同指
                                 # 排盘历史页+本机留档。
                                 "聊天记录", "聊过什么", "聊过啥",
                                 "上次聊", "聊到哪", "说到哪",
                                 "对话记录", "之前聊过", "以前的聊天",
                                 "收藏", "我收藏", "收藏夹",
                                 "收藏了",
                                 # R4930m：算过的/老记录/存的东西
                                 # 同指排盘历史页+本机留档。
                                 "之前算的", "以前算的", "算的还在",
                                 "记录还在", "结果还在", "排的盘",
                                 "以前的排盘", "之前的排盘",
                                 "历史记录", "之前的记录",
                                 "以前的记录", "老记录",
                                 "喜欢的东西", "存的都", "存的东",
                                 "保存的东", "收藏的东", "消息记录",
                                 "看过的", "算过的", "查过的")):
            out.append(
                "聊天记录在这台机器上留着；排盘的账在「排盘历史」页"
                "翻——换设备的话登录小满账号云端备份拉回")
        # R4930l：要不要登录/注册/密码——铺子不强制进门后注册，
        # 小满账号只为换设备云端备份（口令码卡是另一档事）。
        if any(k in _n for k in ("要登录吗", "得登录吗", "用登录吗",
                                 "要注册吗", "得注册吗", "用注册吗",
                                 "要密码吗", "得密码吗", "用密码吗",
                                 "需要登录", "需要注册", "需要密码",
                                 "要不要登录", "要不要注册",
                                 "要不要密码", "不用注册", "不用登录",
                                 "免注册", "免登录", "注册不了",
                                 "登录不了", "注册不上", "登不上",
                                 "登不进", "注册没成")):
            out.append(
                "不用注册登录就能逛——进门只要一次开门钥匙；"
                "小满账号（昵称+口令码）只为换设备云端备份，"
                "不登也能用")
        if any(k in _n for k in ("忘记密码", "找回密码", "密码忘",
                                 "口令码忘", "退出登录", "怎么登录",
                                 "怎么注册", "注销账号", "删除账号",
                                 # R4741c：口令/密码本词接账号卡
                                 "口令码", "口令", "账号密码",
                                 "密码设置", "设置密码", "登录密码",
                                 "换手机", "账号同步", "备份数据",
                                 # R4721d：退出/切换/多账号同指账号卡
                                 "导入数据", "退出账号", "切换账号",
                                 "换账号", "登出", "怎么退出",
                                 "多账号",
                                 # R4930n：换个账号/登别的变体同门。
                                 "换个账号", "换个号", "换号",
                                 "别的账号", "另一个账号", "新账号",
                                 "登别的", "再登个", "另外一个号")):
            out.append(
                "小满账号是昵称+口令码（排盘历史页底的账号卡）——"
                "登录后备份自动同步，换手机登同名就拉回；"
                "口令码没有找回渠道，忘了只能忘掉数据重开")
        if any(k in _n for k in ("清空记录", "删除记录", "清空数据",
                                 "删掉我的", "忘掉我的", "怎么注销",
                                 "删除全部", "注销", "删掉我的数据",
                                 # R4721e：删聊天同走全清钮
                                 "删除聊天记录", "删掉聊天记录",
                                 "清除聊天记录", "清空聊天记录",
                                 # R4930o：消息记录删法问法同门。
                                 "消息记录能删", "消息能删",
                                 "记录能删", "删消息", "清消息",
                                 "聊天能删", "删掉消息", "删除消息",
                                 "能删记录", "能删聊天")):
            out.append(
                "「排盘历史」页底有「忘掉我的数据」钮——排盘台账/"
                "研究笔记/本机偏好/账号凭据一起清，两段式确认")
        if any(k in _n for k in ("怎么分享", "分享不出去", "分享不了",
                                 "海报怎么保存", "保存图片",
                                 "怎么保存", "下载图片", "分享链接",
                                 # R4721f：截图/转发同指分享图链
                                 "截图", "转发", "发给朋友",
                                 # R4913a：裂变/海报族同指分享图——
                                 # 邀请/朋友圈/晒图都是一个动作。
                                 "分享", "朋友圈", "发圈", "晒朋友圈",
                                 "邀请", "拉人", "拉新", "推荐给",
                                 "介绍给朋友", "转给朋友", "晒图",
                                 "日签海报", "开运海报", "分享图",
                                 "生成海报", "做海报", "出海报",
                                 # R4924：人称指代/渠道/英文问法同指
                                 # 分享链——「发给TA/发微信/存相册/
                                 # share/安利」都是一个动作。
                                 "发给", "给TA发", "发给他", "发给她",
                                 "回传", "传回", "传给", "拉朋友",
                                 "让TA", "安利", "告诉别人", "二维码",
                                 "链接", "存相册", "存到相册", "相册",
                                 "share", "发微信", "发QQ", "发微博",
                                 "发到群", "发群里", "发抖音",
                                 "发快手", "发小红书",
                                 # R4930k：转给/发出去/给X看/下载图
                                 # 同指分享链。
                                 "转给", "发出去", "能发出",
                                 "发得出", "发得出去", "给TA看",
                                 "给他看", "给她看", "给朋友看",
                                 "给闺蜜看", "给对象看", "给老公看",
                                 "给老婆看", "给爸妈看", "给家人看",
                                 "给同事看", "给同学看", "给别人看",
                                 "给大家看", "下载图", "存这个图",
                                 "下载这", "保存这", "存图",
                                 "下载下来", "能分享吗", "能转发吗",
                                 "能发吗", "转发给",
                                 "保存海报", "海报")):
            out.append(
                "分享：各卡上「📸 分享图」一键出海报；保存就长按"
                "海报图存相册，或点卡上的下载钮；微信/QQ/"
                "小红书这些走系统分享面板，装了就能发")
        # R4913b：装桌面/下载问——铺子是网页版不用装，
        # 「装到桌面」一步放首页。
        if any(k in _n for k in ("装到桌面", "放到桌面", "添加桌面",
                                 "加到桌面", "加桌面", "桌面图标",
                                 "设为主页", "设首页", "设为桌面",
                                 "设为首页", "存到桌面", "下载app",
                                 "下载APP", "app下载", "APP下载",
                                 "应用下载", "应用商店", "安卓版",
                                 "苹果版", "iOS版", "ios版", "小程序",
                                 "怎么安装", "怎么下载", "网页版",
                                 # R4925a：主屏/App/机型问法同指装桌。
                                 "主屏幕", "主屏", "有app", "有APP",
                                 "是app", "是APP", "app吗", "APP吗",
                                 "app呢", "APP呢", "app在", "APP在",
                                 "没有app", "没app", "下app", "装app",
                                 "要下载吗", "需要下载", "用下载吗",
                                 "苹果怎么", "安卓怎么", "苹果手机",
                                 "安卓手机", "华为手机", "小米手机",
                                 "手机能装", "手机能下", "手机能用",
                                 "苹果能用", "安卓能用", "华为能用",
                                 "手机版", "移动版")):
            out.append(
                "铺子是网页版不用装——想一打开就到就把铺子"
                "「装到桌面」：浏览器菜单点「添加到主屏幕」，"
                "图标跟 App 一样点")
        if any(k in _n for k in ("打不开", "闪退", "卡住了", "卡住",
                                 "加载不出来", "白屏", "下载不了",
                                 "点不动", "点不开", "缓存", "清缓存",
                                 # R4741d：清缓存是卡死第一招
                                 "清理缓存", "刷新不了",
                                 # R4925b：黑屏/转圈/卡顿/显示不全同门。
                                 "黑屏", "转圈", "很卡", "好卡",
                                 "太卡", "卡顿", "滑不动", "划不动",
                                 "显示不全", "点不到", "按不动",
                                 "进不去", "加载慢", "看不了")):
            out.append(
                "卡死先下拉刷新/重开一次；还不行就把 App 卸了再装"
                "（装桌面那步首页有）。要还卡——截图跟小满说，"
                "我转告铺主")
        if any(k in _n for k in ("夜间模式", "深色模式", "白天模式",
                                 "怎么调暗", "太暗了", "太亮了",
                                 "护眼模式", "调夜间", "夜间护眼",
                                 "深色主题", "开深色", "切换深色",
                                 # R4721g：主题/皮肤/背景同指🌙钮
                                 "换个主题", "换主题", "改主题",
                                 # R4721g 修：裸「皮肤」误中肤质问
                                 "主题色", "背景色", "界面皮肤")):
            out.append(
                "深浅色切换在顶栏右上那颗 🌙 钮——点一下就换")
        if any(k in _n for k in ("关通知", "关推送", "推送通知",
                                 "开提醒", "设置提醒", "怎么提醒",
                                 # R4721h：裸通知/推送词同答
                                 "提醒我", "消息提醒",
                                 # R4721h 修：裸「通知」会误中「录取
                                 # 通知书」「等通知」——只用定式键
                                 "关掉通知", "通知怎么", "通知在哪",
                                 "通知设置", "推送怎么", "不想收到",
                                 # R4925c：「有推送吗/有提醒吗」
                                 # 有无式同指。
                                 "有推送", "没推送", "推送吗",
                                 "推送呢", "有提醒", "没提醒",
                                 "提醒吗", "会提醒", "每天提醒",
                                 # R4930r：收不到通知问法同门。
                                 "通知收不到", "收不到通知",
                                 "收不到消息", "没有通知",
                                 "没通知", "通知不来",
                                 "消息收不到", "提醒收不到",
                                 "推送收不到", "收不到推送",
                                 "收不到提醒")):
            out.append(
                "铺子没做推送——不会吵你，不用关；想每天来就"
                "「装到桌面」放首页")
        # R4925d：联网/离线/流量/占地诚实门——网页版要联网
        # 才有算日子聊天，开过一回的页面断网能看个大概。
        if any(k in _n for k in ("要联网", "得联网", "联网吗",
                                 "要网吗", "没网", "断网", "离线",
                                 "费流量", "耗流量", "费不费流量",
                                 "省流量", "占内存", "占空间",
                                 "占地方", "吃内存", "内存够吗",
                                 # R4930s：耗电/发烫同资源诚实门。
                                 "耗电", "费电", "省电", "耗电快",
                                 "吃电", "发烫", "发热", "手机烫",
                                 "烧流量", "费不费电", "费电不",
                                 "耗不耗电")):
            out.append(
                "铺子是网页版——聊天、算日子、抽牌都得联网；"
                "开过一回的页面断网还能看个大概。不占多少地方，"
                "也不用特意省流量")
        # R4925e：横竖屏/平板/电脑端诚实门——竖屏最趁手，
        # 平板电脑浏览器照开，横屏没专门做。
        if any(k in _n for k in ("横屏", "竖屏", "平板", "ipad",
                                 "iPad", "IPAD", "电脑能", "电脑上用",
                                 "电脑上", "用电脑", "电脑版",
                                 "电脑端", "pc端", "PC端", "Pc端",
                                 "全面屏", "刘海屏", "水滴屏",
                                 "折叠屏")) \
                and not any(k in _n for k in
                            ("推荐", "买", "哪款", "牌子")):
            out.append(
                "手机竖着看最趁手；平板、电脑的浏览器也开得开——"
                "横屏没专门做，竖着看")
        if any(k in _n for k in ("字体太小", "字太小", "看不清",
                                 "怎么放大", "字放大", "字大",
                                 # R4721i
                                 "字号", "放大字", "字太小看不清",
                                 # R4741e：「字体设计/手写字体」被裸
                                 # 字体误中——只用定式问法
                                 "字体调", "换字体", "改字体",
                                 # R4915c：适老/关怀/大字体模式同
                                 # 字号口径——铺子没独立模式，
                                 # 指路系统级。
                                 "关怀模式", "长辈模式", "老人模式",
                                 "老年模式", "简易模式", "大字体",
                                 "大字号", "无障碍")):
            out.append(
                "字号跟着系统走——手机设置里调大字体或浏览器"
                "双指放大都行；哪块看不清跟小满说")
        if any(k in _n for k in ("隐私", "数据安全", "信息泄露",
                                 "安全吗", "会不会公开",
                                 # R4721j 修：「把货卖给谁」不误中
                                 "数据卖", "把我卖", "隐私卖",
                                 "卖给谁",
                                 "后台能看", "看到我的", "我的隐私",
                                 "个人数据", "数据会")):
            out.append(
                "你的生日/记录只存在自己机器和云端账号备份里——"
                "排盘历史页底能「忘掉我的数据」全清，铺子不公开")
        # R4721l：免费/广告诚实答——铺子没会员没广告图个乐。
        # R4721l 修：「充会员/做广告」是场景词不误中——收紧键
        if any(k in _n for k in ("收费", "免费", "花钱", "要钱",
                                 "付费", "会员费", "有会员",
                                 "要会员", "有广告",
                                 # R4786a：裸「vip/VIP」问的多是别家
                                 # 会员（爱奇艺vip）——错发铺子广告，
                                 # 收掉；「有会员/要会员」照旧。
                                 "广告多", "弹窗广告", "广告吗")):
            out.append(
                "铺子免费玩——没会员没广告也不收钱，图个乐子；"
                "帮到你就是赚了")
        # R4721m：开运壁纸指路（日签卡下沿「🖼 开运壁纸」钮）。
        if any(k in _n for k in ("壁纸怎么换", "换壁纸", "换墙纸",
                                 "壁纸在哪", "开运壁纸", "锁屏图",
                                 "手机壁纸")):
            out.append(
                "壁纸在首页日签卡下沿「🖼 开运壁纸」——按日轮换"
                "出图，存相册就能设锁屏，每天睁眼就见")
        if any(k in _n for k in ("客服", "反馈", "bug", "报错",
                                 "吐槽")):
            out.append(
                "没有客服通道——直接在这跟小满说就行，她会记下"
                "转告铺主")
        # R4196：点名节日回声——「重阳节快乐/双十一/520」不带
        # 问题词也认得它：给真实日期+倒数+节日tip（与 _FEST_TIP
        # 同源）；带问题/值域词的走各自块，不抢话。
        try:
            _nd2, _v2 = _next_named_day(_n, _d, personal=_personal)
            if (_nd2 is not None
                    and not any(k in _n for k in (
                        "什么", "几号", "哪天", "几时", "还有几",
                        # R4531g：「还有多久」也走 8496 意图行——
                        # 裸词回声再发一条就重样了。
                        "多久",
                        "怎么", "穿", "运势", "运气", "星座", "月亮",
                        "满月", "新月", "月相", "值神", "冲", "煞",
                        "宜", "忌", "日子", "吉时", "财神", "幸运",
                        "贵人", "五行", "干支", "放假", "假期",
                        "星期", "周几", "吉不", "吉利", "顺不",
                        "适合", "生日", "几伏", "几九", "数九",
                        "农历", "阴历", "三伏", "入伏")
                        # R4556p：「穿」压穿搭问，但「天穿节」名里
                        # 带穿不该被压——名字自带排斥字时放行。
                        if k != "穿" or "穿" not in _v2)):
                _dl4 = (_nd2 - _d).days
                _tip4 = _fest_tip(_v2)
                # R4241：名字指向明年的同名节，但今年假期段还没走完
                # ——「国庆第几天」10/3 问不能答「还有363天」：段内
                # 直接给假期第 N 天（_LEGAL_SPANS 法定表同源）。
                _sp4 = next(
                    (r for r in _LEGAL_SPANS
                     if r[1] <= _d <= r[2]
                     and (r[0][:2] in _v2 or _v2[:2] in r[0])),
                    None)
                if _sp4 is not None:
                    out.append(
                        f"{_sp4[0]}假期：今天是假期第"
                        f"{(_d - _sp4[1]).days + 1}天"
                        f"（{_sp4[1].month}月{_sp4[1].day}日到"
                        f"{_sp4[2].month}月{_sp4[2].day}日，共"
                        f"{(_sp4[2] - _sp4[1]).days + 1}天）")
                else:
                    out.append(
                        f"{_v2}："
                        + (f"{_nd2.year}年"
                           if _nd2.year != _d.year else "")
                        + f"{_nd2.month}月{_nd2.day}日"
                        + ("（就是今天）" if _dl4 == 0
                           else f"（还有{_dl4}天）" if _dl4 > 0 else "")
                        # 当天节日块已给 tip，回声只挂倒计时日的。
                        + (f"（{_tip4}）"
                           if _tip4 and _dl4 != 0 else ""))
        except Exception:
            pass
        # R4201：每日古话活事实——问「今天的古话/那句古文」手里
        # 有今日真句（_DAY_QUOTES 与卡面 _dayPick('dq') 同池同哈希，
        # 同日同句契约不破）。
        if any(k in _n for k in ("古话", "古文", "那句", "名言",
                                 "古语", "名句", "来一句")):
            _dq9 = _day_quote_for(_dd)
            out.append(f"{_pfx}古话：「{_dq9[0]}」"
                       f"——{_dq9[1]}（{_dq9[2]}）")
        # R3891：星座日运活事实——问「天蝎座今天/星座运势」手里
        # 有今日值宫+点名星座的那句（daily_horoscope 与星座卡
        # 同源，不再让她对着十二星座名干想）。
        _XZ = ("白羊", "金牛", "双子", "巨蟹", "狮子", "处女",
               "天秤", "天蝎", "射手", "摩羯", "水瓶", "双鱼")
        # R4426：「TA明天怎么样/TA最近怎么样」——人称+怎么样也出
        # 日行（不带运势词的口语问法），挂在同一触发链。
        if any(k in _n for k in ("星座运势", "星座日运", "今日星座",
                                 "今天星座", "明日星座", "明天星座",
                                 "星座今天", "星座明天", "运势",
                                 "运气")) or \
           any((s + "座") in _n or (s + "今天") in _n or
               (s + "明天") in _n for s in _XZ) or \
           ("怎么样" in _n and any(
               k in _n for k in ("TA", "ta", "他", "她", "我"))):
            try:
                _b0 = bazi_compute(_dd.year, _dd.month, _dd.day, 12, "男")
                _hz = xingzuo_mod.daily_horoscope(_b0.day)
                _ts = _hz.get("today_sign", "")
                _tn = _hz.get("today_note", "")
                if _ts and _tn:
                    out.append(
                        f"{_pfx}星座值宫：{_ts}座当班"
                        "（今天轮值的宫位，不是她的本命星座；"
                        "后面这句不是黄历宜忌）"
                        f"——{_tn}")
                for _s in _XZ:
                    if ((_s + "座") in _n or (_s + "今天") in _n or
                            (_s + "明天") in _n):
                        _row = [x for x in (_hz.get("signs") or [])
                                if x.get("sign") == _s]
                        if _row:
                            out.append(
                                f"{_pfx}{_s}座：{_row[0].get('sign_note', '')}"
                                f"（{_row[0].get('note', '')}）")
                        break
                # R4386b：人称指代座——「TA星座今天/我星座今天」
                # 档案生日→太阳座→同一条日行。
                if any(k in _n for k in
                       ("TA星座", "ta星座", "他星座", "她星座",
                        "我星座", "我的星座",
                        "TA怎么样", "ta怎么样", "他怎么样",
                        "她怎么样", "我怎么样", "对象怎么样",
                        "TA明天", "ta明天", "TA最近", "ta最近")):
                    _ta9q = any(k in _n for k in
                                ("TA", "ta", "他", "她"))
                    _re9q = (_BIRTHDAY_PARTNER_RE if _ta9q
                             else _BIRTHDAY_FACT_RE)
                    _m9q = next(
                        (_re9q.match(str(_x).strip())
                         for _x in facts or []
                         if _re9q.match(str(_x).strip())),
                        None)
                    if _m9q:
                        from guji.xingzuo import sun_sign as _ss9q
                        _sg9q = _ss9q(
                            int(_m9q.group(2)), int(_m9q.group(3)),
                            year=int(_m9q.group(1)))
                        _row9 = [x for x in (_hz.get("signs") or [])
                                 if x.get("sign") == _sg9q]
                        if _row9:
                            _w9q = "TA" if _ta9q else "你"
                            out.append(
                                f"{_pfx}{_w9q}（{_sg9q}座）："
                                f"{_row9[0].get('sign_note', '')}"
                                f"（{_row9[0].get('note', '')}）")
            except Exception:
                pass
        # R3876：跨年封愿实时态——12/25–31 封口窗（前端
        # _wishNySealWin 同段），问「跨年许愿/封愿」时给活态。
        if any(k in _n for k in ("跨年许愿", "跨年愿", "封愿",
                                 "新年愿望", "明年的愿", "新年愿望瓶")):
            try:
                _nyd = (date(_d.year, 12, 25) - _d).days
                if _d.month == 12 and 25 <= _d.day <= 31:
                    _nys = "今天开张" if _d.day == 25 \
                        else "今晚截止" if _d.day == 31 \
                        else "明天截止" if _d.day == 30 else "今天开着呢"
                    out.append(f"跨年封愿：{_nys}"
                               "（12/25–12/31，封了元旦才开）")
                elif 1 <= _nyd <= 5:
                    out.append(
                        f"跨年封愿："
                        f"{'明天开' if _nyd == 1 else str(_nyd) + '天后开'}"
                               "（12/25–12/31）")
            except Exception:
                pass
        # R3981：「下周有什么」前瞻——同源 _week_sky（天象+时令窗）。
        if any(k in _n for k in ("下周", "这周", "本周", "接下来几天",
                                 "过几天", "未来几天", "这周有")):
            try:
                _ws = _week_sky(_d)
                if _ws:
                    out.append("未来七天：" + "、".join(
                        f"{w['d']} {w['t']}" for w in _ws))
            except Exception:
                pass
    except Exception:
        pass
    return out


def chat_result_verdicts(ref: str | None) -> list[str]:
    """从服务端结果快照提取判词层事实——供 chat 权威信道。

    全是自家生成的 warm.reply 原文+键字段，verbatim 可信。
    输出形如「判词：…」「合拍指数：43/99」≤8 行 ×≤120 字。
    """
    view, j = _pop_result(ref)
    if not view or not isinstance(j, dict):
        return []
    out: list[str] = []
    w = (j.get("warm") or {}).get("reply") or []
    # 每视图的锚定标量（判词主体之外的定位行）
    if view == "hehun":
        _sc = j.get("match_score")
        if _sc is not None:
            out.append(f"这张合婚卡的合拍指数：{_sc}/99")
    elif view == "taohua":
        if j.get("peach_zhi"):
            out.append(f"桃花支：{j['peach_zhi']}")
        if j.get("strength"):
            out.append(f"桃花强度：{j['strength']}")
    elif view == "bazi":
        _pp = ((j.get("paipan") or {}).get("render") or "")
        if j.get("hour_known") is False:
            _pp = _honest_hour_render(_pp, False)
        _seg = _pp.split("　")
        if _seg[0]:
            out.append(f"四柱：{_seg[0]}")
        _dm = (j.get("paipan") or {}).get("day_master")
        if _dm:
            out.append(f"日主：{_dm}")
    elif view == "liuyao":
        _bn = (j.get("ben") or {}).get("gua_name") or j.get("ben_name")
        if _bn:
            out.append(f"本卦：{_bn}")
        _bin = (j.get("bian") or {}).get("gua_name") or j.get("bian_name")
        if _bin:
            out.append(f"变卦：{_bin}")
    elif view == "tarot":
        _cs = [(d.get("name") or "") + ("（正位）" if d.get("upright")
               else "（逆位）") for d in (j.get("draws") or [])[:5]]
        if _cs:
            out.append("抽到的牌：" + "、".join(_cs))
    elif view == "qiming":
        _fn = j.get("full_names") or []
        if _fn and _fn[0].get("full_name"):
            out.append(f"首选名：{_fn[0]['full_name']}")
    elif view == "xzm":
        # R3150：合盘判词在 lines 键不在 warm.reply——分数+标签+
        # lines 逐行全收，权威块照拿「82 分·合拍」原口径。
        if j.get("score") is not None:
            out.append(f"这张合盘卡的合拍指数：{j['score']}"
                       f"（{j.get('label') or ''}）")
        for _l in (j.get("lines") or [])[:6]:
            if str(_l).strip():
                out.append("卡面判词行：" + str(_l)[:110])
        return out[:9]
    elif view == "daily":
        # R3150b：日签无 warm 块——summary 事实句/宜忌/等级是卡面原文。
        if j.get("level"):
            out.append(f"今日评级：{j['level']}")
        if j.get("do"):
            out.append(f"卡面宜：{str(j['do'])[:80]}")
        if j.get("dont"):
            out.append(f"卡面忌：{str(j['dont'])[:80]}")
        for _seg in str(j.get("summary") or "").split("；"):
            _seg = _seg.strip()
            if _seg:
                out.append("卡面判词行：" + _seg[:110])
        return out[:9]
    elif view == "xingzuo":
        if j.get("today_sign"):
            out.append(f"今日值宫：{j['today_sign']}座")
        if j.get("today_note"):
            out.append("卡面判词行：" + str(j["today_note"])[:110])
    elif view == "dream":
        # R3178：解梦卡——象征名行进权威信道；warm.reply 由尾部
        # 公共循环照收（老话/回声/微行动/免责全在里头）。
        _syms = [(s.get("name") or "") for s in (j.get("symbols") or [])]
        if _syms:
            out.append("梦里对上的画面：" + "、".join(_syms[:3]))
    if j.get("question"):
        out.append(f"她当时问的是：「{str(j['question'])[:60]}」")
    # warm.reply 原文逐条收——判词带/剧本/处方/倾向全在里面，
    # 服务端快照逐字一致，不存在被改的可能
    for _ln in w:
        _s = str(_ln).strip()
        if _s:
            out.append("卡面判词行：" + _s[:110])
    return out[:9]


def chat_profile_facts(facts: list[str]) -> list[str]:
    """小满聊天档案层：客户端「生日：YYYY-MM-DD」事实确定性展开。

    R3115（specs/011 P1-1）：me 档案生日此前只作昵称级事实透传，
    服务端手里能算日主却不算——小满知道「她生日」却不知道「她是谁」。
    现按 day_ganzhi + sun_sign_profile 纯函数展开（零 LLM、输入固定
    输出固定）：「她的日主：庚（五行属金）」「她的太阳星座：金牛」。
    非生日行原样透传；非法日期静默不展开。
    """
    out: list[str] = []
    _bd_me = _bd_ta = None
    for f in facts or []:
        out.append(f)
        _fs = str(f).strip()
        m = _BIRTHDAY_FACT_RE.match(_fs)
        mp = _BIRTHDAY_PARTNER_RE.match(_fs)
        if not m and not mp:
            continue
        try:
            _mm = m or mp
            y, mo, d = int(_mm.group(1)), int(_mm.group(2)), \
                int(_mm.group(3))
            if mp:
                _bd_ta = date(y, mo, d)
            else:
                _bd_me = date(y, mo, d)
            gz, _idx = _bazi_day_ganzhi(datetime(y, mo, d))
            dm = gz[0]
            wx = GAN_ELEM.get(dm, "")
            from guji.xingzuo import sun_sign
            # R3308：年已知走节气精判（边界日不再错座）
            sign = sun_sign(mo, d, year=y) or ""
            _who = "TA" if mp else "她"
            out.append(f"{_who}的日主：{dm}"
                       + (f"（五行属{wx}）" if wx else ""))
            if sign:
                out.append(f"{_who}的太阳星座：{sign}")
            # R4246：生肖+生日星期+周岁同档——「我属什么/我多大/
            # 我生日星期几」都是手里现算的真值，不再靠模型脑补。
            # R4261b：生肖按农历年（春节界）——公历 1-2 月生人
            # 用 (y-4)%12 会错一个属相（如 1988-01-20 是兔不是龙）。
            try:
                _lz9 = lunar.solar_to_lunar(y, mo, d)
                _zz9 = _lz9.get("ganzhi_year", "  ")[1]
                _sx9 = "鼠牛虎兔龙蛇马羊猴鸡狗猪"[
                    "子丑寅卯辰巳午未申酉戌亥".index(_zz9)]
                out.append(f"{_who}的生肖：属{_sx9}")
                _bd9 = date(y, mo, d)
                out.append(
                    f"{_who}生日那天：{_bd9.year}年{mo}月{d}日 "
                    f"星期{'一二三四五六日'[_bd9.weekday()]}")
                _t9 = _now_cn().date()
                _ag9 = _t9.year - y - (
                    (_t9.month, _t9.day) < (mo, d))
                out.append(f"{_who}现在：{_ag9}周岁")
                # R4311：虚岁同档——民俗问岁（本命年/抓周）都按虚岁讲，
                # 手里没这个值小满只能拿周岁蒙。
                out.append(f"{_who}的虚岁：{_t9.year - y + 1}岁")
                # R4281：年命纳音——「我什么命/TA什么命」手里有真值
                #（六十甲子纳音表，年柱两干一支合一纳音）。
                _nb9 = bazi_compute(y, mo, d, 12, "")
                _ny9 = (_nb9.nayin or [""])[0]
                if _ny9:
                    out.append(
                        f"{_who}的年命：{_ny9}命"
                        f"（{_nb9.year}年生）")
                    # R12：腊月立春后生肖（春节界）与年命（八字立春界）
                    # 可能合法地不一样；同屏不说明会像算错。
                    if _nb9.year and len(_nb9.year) >= 2 and _nb9.year[1] != _zz9:
                        _sx_bazi = "鼠牛虎兔龙蛇马羊猴鸡狗猪"[
                            "子丑寅卯辰巳午未申酉戌亥".index(_nb9.year[1])]
                        out.append(
                            "为什么会不一样：生肖按正月初一换年，年命按八字立春换年"
                            f"——按八字立春界属{_sx_bazi}。")
            except Exception:
                pass
            # R4066：生日倒数事实——问「我生日还有几天」手里有真值；
            # 2/29 非闰年按 3/1 过。
            try:
                _t4 = _now_cn().date()
                _nx = None
                for _yy4 in (_t4.year, _t4.year + 1):
                    try:
                        _c4 = date(_yy4, mo, d)
                    except ValueError:
                        _c4 = date(_yy4, 3, 1)
                    if _c4 >= _t4:
                        _nx = _c4
                        break
                if _nx is not None:
                    _dleft = (_nx - _t4).days
                    out.append(f"{_who}生日：{_nx.month}月{_nx.day}日"
                               + ("（就是今天）" if _dleft == 0
                                  else f"（还有{_dleft}天）"))
            except Exception:
                pass
        except (ValueError, TypeError):
            continue
    # R4311：年龄差事实——双生日都在档时手里有「TA比我大N岁」。
    if _bd_me and _bd_ta:
        try:
            _dm9 = (_bd_ta - _bd_me).days
            _yr9 = abs(_dm9) / 365.25
            if _dm9 > 0:
                out.append(
                    f"年龄差：TA比你小{_yr9:.1f}岁"
                    f"（{_dm9}天）")
            elif _dm9 < 0:
                out.append(
                    f"年龄差：TA比你大{_yr9:.1f}岁"
                    f"（{-_dm9}天）")
            else:
                out.append("年龄差：你们同年同月同日生")
        except Exception:
            pass
    return out


def _chat_facts_inner(message: str, now: datetime,
                      anchor: dict | None = None,
                      ctx_out: dict | None = None,
                      _cmp: int = 0) -> list[str]:
    """chat_huangli_facts 的计算主体（缓存键之外的一切都不变）。"""
    msg = (message or "").strip()
    if not msg:
        return []
    now = now or _now_cn()
    msg_n = _t2s(msg)   # R229d：繁中归一后再做事项词/泛问匹配（原文留给日期词）
    # R4471：场景键小写比对用——KTV/SPA/livehouse/BBQ 这类拉丁键
    # 此前只在消息同大小写时命中（大写问句全静默）。lower() 不改
    # 字符数与位置，分句切片下标照常对齐。
    _mlc = msg_n.lower()
    # R2400（R123-P2-1+R126-P1-4/P2-3+R128-P1-1/P1-4/P1-5）：「再往后N天/
    # 往后挪一周」先匹配并把命中 span 从日词输入里摘掉——「再过两天」里
    # 含的「过两天」若再喂 _hl_day_part 会二次消费（实测判 +4 天）。
    # 自带基日的词（过N天/后一天/下一天）恒按今天+N；顺延类词没自带
    # 基日，优先本句日词、再借锚。单位补周/星期（×7），词表补 挪/延/
    # 推迟/推后/改后，覆盖简繁。
    _m_after = re.search(
        r"再?(?:往|向)[后後](?:挪|推)?"
        r"(半|[一二两三四五六七八九兩]?十[一二三四五六七八九]?|"
        r"[一二两三四五六七八九兩]+|\d+)?[个個]?"
        r"(天|日|周|週|星期|禮拜|礼拜|月)|"
        r"再?[过過]"
        r"(半|[一二两三四五六七八九兩]?十[一二三四五六七八九]?|"
        r"[一二两三四五六七八九兩]+|\d+)?[个個]?"
        r"(天|日|周|週|星期|禮拜|礼拜|月)|"
        r"(?:顺延|延後|延后|顺沿|推迟|推後|推后|改[后後]|[后後]延)"
        r"(半|[一二两三四五六七八九兩]?十[一二三四五六七八九]?|"
        r"[一二两三四五六七八九兩]+|\d+)?[个個]?"
        r"(天|日|周|週|星期|禮拜|礼拜|月)|"
        r"后一天|後一天|下一天", msg)
    _msg_dt = (msg[:_m_after.start()] + msg[_m_after.end():]
               if _m_after else msg)
    # R2400：日期解析提前——事项沿用判定（「那后天呢」继承上句场景）
    # 需要先知道本句带没带日期词。
    dt, spoken = _hl_day_part(_msg_dt, now)
    # R2400（R128-P1-3）：不存在日检测要用沿用/顺延覆写前的原始解析——
    # 锚沿用把 spoken 改成明天后「星期八」就被静默吞掉。
    _orig_spoken = spoken
    _explicit_day = (spoken != "今天" or any(
        w in _msg_dt for w in ("今天", "今日", "今晚", "今夜")))
    # R2400（R128-P1-8）：换话题/作罢排除在追问外——「换个话题」「还是
    # 算了吧」不该重放上一句判定。裸标点后缀单字（「？」「呢」）也不算。
    _topic_drop = bool(re.search(
        r"换个话题|换个别的|说说别的|聊点别的|不说这个|别聊了|不聊了|"
        r"算了|换个事聊", msg_n))
    _followup = not _topic_drop and len(msg_n) >= 2 and (
        bool(re.match(r"^(那|要不|还是|换|哎|诶|话说)", msg_n))
        or msg_n.endswith(("呢", "嘛", "?", "？")))
    if _m_after:
        _gs = [g for g in _m_after.groups() if g]
        # R3230续：数字位升复合数（十一/二十五/半月）——取首个能解析
        # 出数的组，缺省当 1（「再往后挪一天」省「一」）。
        _na = next((g for g in _gs if _cn_num(g) or g == "半"), "一")
        _unit = _gs[-1] if _gs else "天"
        _base = None
        _self_based = bool(re.match(
            r"再?[过過]|后一天|後一天|下一天", _m_after.group(0)))
        if _self_based:
            _base = now
        elif _explicit_day:
            _base = dt
        elif anchor and anchor.get("dt"):
            try:
                _base = datetime.fromisoformat(anchor["dt"])
            except (ValueError, TypeError):
                _base = None
        _b2 = _base or now
        if _unit == "月":
            # 半月≈15 天；整月走 _add_months（日数钳到月末）
            dt = _b2 + timedelta(days=15) if _na == "半" \
                else _add_months(_b2, _cn_num(_na) or 1)
        else:
            # 半周≈3 天；半天同日；整周×7
            _nd = (3 if _unit not in ("天", "日") else 0) \
                if _na == "半" else (_cn_num(_na) or 1)
            if _unit not in ("天", "日"):
                _nd *= 7
            dt = _b2 + timedelta(days=_nd)
        spoken = _m_after.group(0)
        _explicit_day = True
    # 「换个日期/换个日子」：想为上一句的事项另择日子——归入找日意图
    # （也作为场景沿用的触发条件之一）。
    _find_day_switch = bool(
        re.search(r"换[一个点]?(?:日子|日期|时间|天)|"
                  r"改[一个点]?(?:日子|日期)", msg_n))
    # R2400（R126-P1-2）：「哪天/什么时候+事项」同样是找日问法——沿用
    # 锚点日期会把 spoken 改写成锚那天，find-day 分支再也够不到
    # （「那搬家哪天好」实测被答成明天的单天判定）。意图词表与下面
    # _find_only 判定同源，提前到这里供沿用闸引用。
    # R3366（审-P1）：「时间段/时段/哪段」同样是找日问法——「今年
    # 适合换工作的时间段」此前被压成今天的单日判词。
    _find_intent = bool(re.search(
        r"哪天|什么时候|啥时候|几时|几号|时间段|时段|哪段|"
        r"换[一个点]?(?:日子|日期|时间|天)|改[一个点]?(?:日子|日期)", msg_n))

    scene, terms = "", []
    # R228s：长词优先匹配——「解除合同」若先撞上「合同」会被误分到立券
    # （签约方向，与用户意图相反）。先扫长键再扫短键消歧。
    # R2400（R126 跟进）：同长多命中时取句中最靠后者——意图词一般在
    # 句尾（「分手了哪天复合好」问的是复合不是分手；「复合后又想
    # 分手」问的是分手）。
    _hits = [(len(k), _mlc.rfind(k.lower()), k) for k in _CHAT_SCENE_TERMS
             if k.lower() in _mlc]
    if _hits:
        _k = max(_hits)[2]
        scene, terms = _k, _CHAT_SCENE_TERMS[_k]
        # R2400（R128-P1-9）：找日问法 + 多场景命中时，提问焦点在含
        # 找日词的分句里（「哪天搬家好，我分手了心情不好」问的是搬家，
        # 倾诉尾巴的「分手」不该当选）——场景限在找日词所在分句内取。
        if _find_intent and len(_hits) >= 2:
            _fi = re.search(
                r"哪天|什么时候|啥时候|几时|几号|"
                r"换[一个点]?(?:日子|日期|时间|天)|改[一个点]?(?:日子|日期)",
                msg_n)
            _fp = _fi.start() if _fi else 0
            _off = 0
            for _cl in re.split(r"[，。！？；,.!?;~～…\n]", _mlc):
                _ce = _off + len(_cl)
                if _off <= _fp <= _ce:
                    _cl_hits = [(_mlc.find(k.lower(), _off), k)
                                for k in _CHAT_SCENE_TERMS
                                if k.lower() in _cl]
                    _cl_hits = [(p, k) for p, k in _cl_hits
                                if _off <= p <= _ce]
                    if _cl_hits:
                        _k2 = max(_cl_hits)[1]
                        scene, terms = _k2, _CHAT_SCENE_TERMS[_k2]
                    break
                _off = _ce + 1
    if not scene:
        for t in _HUANGLI_VOCAB_ORD:
            if t in msg_n:
                scene, terms = t, [t]
                break
    # R4930u：词义问句不跑判定——「太岁头上动土啥意思」问的是
    # 老话不是择日；「X是啥意思/啥叫X」同理。
    if scene and re.search(
            r"啥意思|什么意思|是什么意思|是啥意思|啥叫|"
            r"什么叫|怎么讲", msg_n):
        scene, terms = None, []
    # R4930v：账号语境的「注册」不是入学注册——要注册/注册账号
    # 问的是铺子账号，别给「适合注册的日子」。
    if scene == "注册" and re.search(
            r"登录|登入|账号|密码|口令|验证码|用户名|邮箱|"
            r"手机号|app|APP|网站|铺子|小满|要注册|想注册|"
            r"用注册|得注册|注册吗|注册不了|注册账号|注册一",
            msg_n):
        scene, terms = None, []
    # R150a：铺内「打卡/签到」默认是每日回访动作，不是出行打卡。
    # 只有网红/拍照/打卡点这类明确旅行语境才保留黄历「出行」映射。
    if scene == "打卡" and not _TRAVEL_DAKA_RE.search(msg_n):
        scene, terms = None, []
    # R2400（R123-P1-4/P2-1 + R126-P1-1/P2-2 + R128-P1-5）：沿用锚点
    # 场景只给真追问——纯问天（那后天呢）、裸追问（那咋办）、换日问法
    # （换个日子）、顺延句（再往后两天）；换话题句不算追问。
    if (anchor and not scene and anchor.get("scene")
            and (_followup or _find_day_switch or _m_after)):
        scene, terms = anchor["scene"], list(anchor["terms"])
    generic = not scene and any(
        k in msg_n for k in ("黄历", "宜忌", "吉日", "挑日子", "看日子",
                             "择日", "适合做什么", "适合干什么",
                             # R229o：「今天宜做什么」「明天忌什么」裸问法
                             "宜做什么", "忌做什么", "宜什么", "忌什么",
                             "做什么好", "干点啥", "能干啥", "能干什么"))
    # R2400（R123-P1-1 + R126-P1-1/P1-2/P1-3/P2-2）：沿用锚点日期
    # 收窄——必须真追问且不找日。「那搬家呢」按明天判保留；「那搬家
    # 哪天好」走 find-day 另算近 45 天；「我分手了怎么办」不是追问
    # 不沿用；裸追问「那咋办」没自带场景也沿用（接着上一句答）。
    if (anchor and not _explicit_day and _followup
            and not _find_intent
            and anchor.get("dt")):
        try:
            dt = datetime.fromisoformat(anchor["dt"])
            spoken = anchor["spoken"]
        except (ValueError, TypeError):
            pass
    # R2400（R128-P2-3/P1-7）：多日对比句的主判日按句中首个日词定——
    # _hl_day_part 的命中序不是语序（「周五和下周六」原判下周六）。
    # 词位表也供 (日词,场景) 配对用。
    _cmp_words = [(m.start(), m.group(0)) for m in
                  _COMPARE_DAY_RE.finditer(msg_n)]
    _has_cmp = bool(re.search(
        r"和|跟|与|还是|或者|或|哪个|哪天|比谁|对比|比较", msg_n))
    if len(_cmp_words) >= 2 and _has_cmp:
        _d0, _s0 = _hl_day_part(_cmp_words[0][1], now)
        if _s0 != "今天" or any(
                w in _cmp_words[0][1] for w in ("今天", "今日", "今晚", "今夜")):
            dt, spoken = _d0, _s0
    if ctx_out is not None:
        ctx_out.update({"dt": dt.isoformat(), "spoken": spoken,
                        "scene": scene or None, "terms": list(terms)})
        # R2400（R128-P2-4）：危机拒答消息不参与锚维护。
        if llm_polish._is_crisis(msg):
            ctx_out["qk"] = "crisis"
    # R233r（R49-P2-2）+ R2400（R126-P1-3）：高敏事项（分手/辞职/
    # 怀孕/离婚→解除/求嗣/嫁娶）已成事实 → 是倾诉不是问日子，别塞
    # 判定句把共情话头带歪。决策词（「怎么办/该不该」）不再豁免——
    # 「我分手了怎么办」的「怎么办」是求安慰不是择日；真找日问法
    # （分手了哪天复合好）仍放行——她真的在问日子。
    if (set(terms) & {"解除", "求嗣", "嫁娶"}
            and _ALREADY_HAPPENED_PAT.search(msg_n)
            and not _find_intent):
        return []
    # R3323-P0-2/P1-3：双关节气无语境——「大寒开业吗」的「大寒」可能
    # 是节气也可能是冷天。它明明存在，不能说「没这天」；让模型温和
    # 确认「是问节气那天吗」（顺带把那天是几号递过去），不按今天判。
    if _orig_spoken == "今天" and not any(
            w in msg for w in ("今天", "今日", "今晚", "今夜")):
        _ambi = re.search(r"大寒|小寒|大雪|小雪", msg_n)
        if _ambi:
            _ad = ""
            try:
                _cd = [d for d in _holiday_candidates(_ambi.group(0),
                                                      now, None)
                       if d >= now.date()]
                if _cd:
                    _x = min(_cd)
                    _ad = f"{_x.month}月{_x.day}日"
            except Exception:
                pass
            if ctx_out is not None:
                ctx_out["qk"] = "badday"
            return [f"用户说的「{_ambi.group(0)}」可能是节气也可能是天气"
                    f"——温和问一句她是不是指节气那天"
                    f"{('（' + _ad + '）') if _ad else ''}，"
                    "没确认前别拿今天替她判宜忌。"]
    # R2355（R111-P2-3）：显式但解不出的日期词（星期八/32号/农历13月/
    # 越界年号）——_hl_day_part 回落「今天」且带这些标记 = 用户真在
    # 问一个不存在的日子。给「日子不存在」事实行，而不是拿今天的
    # 宜忌替她判（星期八判今天搬家、32号判今天开业都是错事实）。
    if _orig_spoken == "今天" and not any(
            w in msg for w in ("今天", "今日", "今晚", "今夜")) and \
            re.search(r"农历|阴历|旧历|闰|農曆|陰曆|舊曆|閏|"
                      r"星期[八九]|礼拜[八九]|禮拜[八九]|周[八九]|"
                      r"(3[2-9]|[4-9]\d)\s*[号日]|"
                      r"(下下|下|上|这|這|本)个?月\s*[0-9]{1,2}\s*[号日]|"
                      # R3323-P1-3：裸农历月名（腊月/冬月/正月不带「农历」
                      # 前缀）同样盖——「腊月祭灶好吗」月词无日落今天。
                      r"正月|冬月|腊月|臘月|"
                      r"\d{4}\s*年|\d{4}\s*[/\-.]", msg_n) \
            and not re.search(
                r"理发|剃头|剪头|洗头|洗澡|扫地|打扫|针线|剪刀|"
                r"吃药|出门|哭闹|借钱|讨债|打碎|吵架|骂人|说不吉|"
                r"准|对不对|可信|靠谱|灵验",
                msg_n):  # R4601a：禁忌动词语境不是问日子——「正月能
                         # 理发吗」是老话规矩问，不吃「日子不存在」。
                         # R4646a：「农历准吗」类信赖度问也不是问日子。
        # R2400（R128-P1-3）：不存在日不更新锚态——标 badday 让 commit
        if ctx_out is not None:
            ctx_out["qk"] = "badday"
        return ["用户说的这个日子在黄历里不存在（比如星期八/32号/"
                "农历十三月/历法表界外的年份），温和点出它没这天，"
                "请她换个说法或换个日子；别按今天替她判宜忌。"]
    # R4806a：数字月日越界校验——「2月30号/4月31号/13月/25点」
    # 数字本身合法但日子不存在，正则逮不住；逐对真验月份天数，
    # 校验失败同上判「日子不存在」。
    if _orig_spoken == "今天" and not any(
            w in msg for w in ("今天", "今日", "今晚", "今夜")):
        import calendar as _calv9
        _badv9 = False
        for _mvs, _dvs in re.findall(
                r"(\d{1,2})\s*月\s*(\d{1,2})\s*[号日]", msg_n):
            if (not 1 <= int(_mvs) <= 12 or
                    not 1 <= int(_dvs) <=
                    _calv9.monthrange(2000, min(12, max(1, int(_mvs))))[1]):
                _badv9 = True
        if re.search(r"(?<!\d)1[3-9]\s*月|(?<!\d)[2-9]\d\s*月",
                     msg_n):
            _badv9 = True
        if re.search(r"(?<!\d)(2[5-9]|[3-9]\d)\s*点", msg_n):
            _badv9 = True
        if _badv9:
            if ctx_out is not None:
                ctx_out["qk"] = "badday"
            return ["用户说的这个日子在黄历里不存在（比如星期八/32号/"
                    "农历十三月/历法表界外的年份），温和点出它没这天，"
                    "请她换个说法或换个日子；别按今天替她判宜忌。"]
    if not scene and not generic:
        # R229o：带日期词的泛问（「下周末出去玩行吗」「明晚聚餐行不行」）——
        # 没命中事项词也没命中泛问词，但用户在问某天的日子，给当日宜忌
        # 总表而不是零事实放手让模型瞎答。
        # R2400（R123-P2-7）：情绪倾诉（心情/网抑云/丧…）不是问日子——
        # 「最近心情不太好」「今晚网抑云」此前被时间词拖进当日宜忌总表，
        # 模型上下文塞着「宜嫁娶忌安葬」回共情，口径违和。倾诉求安慰零供给。
        if _MOOD_VENT_PAT.search(msg_n):
            return []
        # R3346（审-P1）：裸月日生问星座——「3月23日生的，是什么星座」
        # 原被日期词拖进择日通道，注入来年那天的宜忌（文不对题）。
        # 出生月日判座不需年份：直接给确定性星座事实行，不进宜忌通道。
        if "星座" in msg_n or re.search(r"出生|生[的了]", msg_n):
            _m_zd = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", msg)
            if _m_zd:
                try:
                    from guji.xingzuo import sun_sign as _ss
                    _sign = _ss(int(_m_zd.group(1)), int(_m_zd.group(2)))
                    if _sign:
                        return [
                            f"按公历{_m_zd.group(1)}月{_m_zd.group(2)}日出生，"
                            f"太阳星座是{_sign}（太阳星座看出生月日不看年份）；"
                            "按这个口径直接答，别引黄历宜忌。"]
                except Exception:
                    pass
        if spoken != "今天" or any(
                w in msg for w in ("今天", "今日", "今晚", "今夜")):
            generic = True
        elif (_find_intent or re.search(
                # R4811d：负向找日/时刻问裸形——没场景没日词也别
                # 空返，进 generic 发凶日榜/吉时榜。
                r"凶日|大凶|最不吉|最差|避凶|躲凶|避雷|诸事不宜|"
                r"几点|上午|下午|早上|中午|傍晚|凌晨|夜里|半夜|"
                r"时辰|什么时间|啥时辰", msg_n)):
            generic = True
        else:
            return []
    q = huangli_mod.day_query(dt)
    yi, ji = q["yi"], q["ji"]
    date_cn = q["date"]
    # R229z续21（R9-P1-2）：约 22% 日子同词宜忌同见——引用列表里把打架
    # 词摘出来单独标注，免得小满嘴里念出「宜嫁娶；忌嫁娶」。
    # R2349n（R77-P0-1）：同义族对冲词同样不作凭据（宜修造忌动土类）。
    _cfl = list(q.get("conflict") or [])
    _cfam = list(q.get("conflict_family") or [])
    _allcfl = sorted(set(_cfl) | set(_cfam))
    yi_str = "、".join(w for w in yi if w not in _allcfl) or "无"
    ji_str = "、".join(w for w in ji if w not in _allcfl) or "无"
    _cfl_note = (f"另有宜忌相冲项：{'、'.join(_allcfl)}（这些黄历自己都打架"
                 "（含同义词对冲，比如宜修造却忌动土），"
                 "按存疑处理，别当凭据念）。" if _allcfl else "")
    # R229o：「这周五」按本周已过日判（9/19 说这话指向 9/18）——事实行
    # 提醒这天已经过去，免得模型照着宜忌去「建议」一个回不去的日子。
    past_note = "（这天已经过去了）" if dt.date() < now.date() else ""
    # R3315（审-P2-1）：远日注记——「国庆」锚到明年 10/1 时，不点年份
    # 模型把它念得像刚过的那个。超 45 天的解析日在事实行里点明年份。
    _far_note = ""
    try:
        _dout = (dt.date() - now.date()).days
        if _dout > 45:
            _far_note = (f"（这天在{_dout}天后、已是{dt.year}年——"
                         "念日期时把年份或「明年」说清，"
                         "别让她以为在问近期）")
    except (TypeError, AttributeError):
        _far_note = ""
    facts = [f"{spoken}（{date_cn}）的黄历：宜【{yi_str}】；忌【{ji_str}】。"
             + _cfl_note + past_note + _far_note]

    # R2349（R64-P1-4）：「生日」——日期在用户本地档案，接口拿不到；
    # 明说解不动请她补日期，别拿今天替她判（实测静默按今天判成 P1）。
    # R4930w：神佛/名人生日不是用户生日——「财神爷生日是哪天」
    # 别弹缺档提示。
    if "生日" in msg_n and not re.search(
            r"(财神|观音|菩萨|佛祖|妈祖|关公|关帝|月老|灶王|"
            r"土地|龙王|玉皇|王母|耶稣|老子|孔子|黄帝|城隍|"
            r"哪吒|诸葛亮|秦始皇|武则天|鲁迅|李白|杜甫|"
            r"生日歌|生日蛋糕|生日礼物|生日快乐|过.{0,4}生日|"
            r"别人的生日)", msg_n):
        facts.append("用户说的「生日」缺具体日期（生日存在用户本地档案里，"
                     "这边拿不到），温和请她补一下生日或具体日期，"
                     "别按今天替她算。")
        if ctx_out is not None:
            ctx_out["qk"] = "generic"
        return facts

    # R2349（R64-P1-6）：「哪天/什么时候+事项」是找日问法——直接给
    # 近 45 天宜它的日子列表，别绕回今天的宜忌判定。
    # 但只改「无日期词」的：带着明确日期的（「分手后哪天复合」里的哪天
    # 是真问日）仍走正常判定 + 清单双给。
    _find_only = _find_intent and scene and spoken == "今天" \
        and not any(w in msg for w in ("今天", "今日", "今晚", "今夜"))
    if _find_only:
        # R3366（审-P1）：榜窗随问法前移/拉长——「下个月搬家的日子」
        # 榜窗从今天起算会把下月后半月腰斩；「今年适合X的时间段」该
        # 覆盖到年底（上限 92 天）。
        _fdt, _fspan, _flbl = dt, 45, "近45天"
        if "下个月" in msg_n or "下個月" in msg_n:
            _ny = dt.year + (dt.month == 12)
            _nm = (dt.month % 12) + 1
            _fdt = dt.replace(year=_ny, month=_nm, day=1)
            _flbl = "下个月起45天"
        elif "今年" in msg_n or "今年内" in msg_n:
            _fspan = min(92, (date(dt.year, 12, 31) - dt.date()).days)
            _flbl = "今年内"
        _gd = _hl_next_yi_days(_fdt, terms, span=_fspan)
        if _gd:
            # R4661a：医疗事项宜日榜同样带「看病以医生为准」——此前只有
            # 判定行分支挂免责，「哪天拔智齿」走榜窗就漏了。
            _mmd = ("（医疗事项：回复带一句「看病以医生为准，"
                    "黄历不作数」的口径。）"
                    if set(terms) & _MED_SCENE_TERMS else "")
            facts.append(f"用户在问「哪天{scene}好」，{_flbl}里宜「{scene}」"
                         f"的日子：{'、'.join(_gd)}。直接给日子清单，"
                         f"别按今天答宜忌。{_mmd}")
        else:
            # R3323-P0-1：ji-only 事项（诉讼/破土…历表只有忌没有宜）——
            # 「次优安排」是空话死路，历表的正确答案是避让榜。
            if all(t in _HUANGLI_JI_VOCAB for t in terms):
                _bd = _hl_bad_days(_fdt, terms, span=_fspan)
                facts.append(
                    f"用户在问「哪天{scene}好」——黄历对「{scene}」"
                    "只有忌没有宜，不存在吉日榜；正确口径是避开忌它的"
                    f"日子：{_flbl}里忌「{scene}」的日子有"
                    f"{('、'.join(_bd) + ' 等' if _bd else '零天')}。"
                    "温和说明这类事历表只讲避不讲宜，绕开就好。")
            else:
                facts.append(f"用户在问「哪天{scene}好」，{_flbl}没有宜"
                             f"「{scene}」的日子；给最近的次优安排口径。")
        if ctx_out is not None:
            ctx_out["qk"] = "findday"
        return facts

    # R2400（R128-P1-7）：(日词,场景) ≥2 组——按位置就近配对逐组判，
    # 旧逻辑拿最末场景配全部日子（「明天搬家和后天开业」判成后天开业+
    # 明天开业的鬼组合，搬家整条丢）。
    if (not _cmp and scene and len(_hits) >= 2
            and len(_cmp_words) >= 2 and _has_cmp):
        _sc_pos = sorted((msg_n.find(k), k) for _, _, k in _hits)
        _pairs, _seen_p = [], set()
        for _dp, _dw in _cmp_words:
            _sk = min(_sc_pos, key=lambda x: abs(x[0] - _dp))[1]
            if (_dw, _sk) not in _seen_p:
                _seen_p.add((_dw, _sk))
                _pairs.append((_dw, _sk))
        _out2 = [f"用户在对比 {len(_pairs)} 组「日子×事项」，逐组照实答，"
                 "别把她没问的组合拼起来："]
        for _dw, _sk in _pairs[:4]:
            _sub = _chat_facts_inner(_sk + _dw, now, None, None, _cmp=1)
            if _sub:
                _out2 += [f"「{_sk}·{_dw}」："] + _sub
        if ctx_out is not None:
            ctx_out["qk"] = "scene"
        return _out2

    if generic:
        # R4501a2：天气问句到了黄历通道只发宜忌表+指路——不发
        # 「中性照常」判词（黄历本就不报天，说「没背书」是把错
        # 当事实讲）。
        if not any(k in msg_n for k in _CHAT_WEATHER_TERMS):
            facts.append("没列入当日宜忌的事项属中性，不是不支持，只是黄历没"
                         "为它背书，可照常安排；想要背书就挑宜它的日子。")
        # R4271：泛「哪天最好/最近好日子」找日问——没指场景的给
        # 近14天日档榜（吉/小吉日，fortune_level 与当日日档同源）。
        if _find_intent or re.search(
                # R4811a：负向找日同门——「凶日有哪些/哪天最不吉/
                # 避凶日」近14天避雷榜。
                r"凶日|大凶|最不吉|最差|避凶|躲凶|避雷|"
                r"诸事不宜|不吉利|不順|凶的", msg_n):
            try:
                _WD9 = "一二三四五六日"
                _gd9, _bd9 = [], []
                _d0 = (now or _now_cn()).date()
                for _io in range(14):
                    _dx = _d0 + timedelta(days=_io)
                    _bx = bazi_compute(
                        _dx.year, _dx.month, _dx.day, 12, "男")
                    _lx = fortune_level(
                        bazi_calc(_bx, ask_date=_dx.isoformat()),
                        day=datetime(_dx.year, _dx.month, _dx.day, 12))
                    if _lx in ("吉", "小吉"):
                        _gd9.append(
                            f"{_dx.month}/{_dx.day}"
                            f"（周{_WD9[_dx.weekday()]}·{_lx}）")
                    elif _lx == "凶":
                        _bd9.append(
                            f"{_dx.month}/{_dx.day}"
                            f"（周{_WD9[_dx.weekday()]}）")
                if re.search(r"凶日|大凶|最不吉|最差|避凶|躲凶|"
                             r"避雷|诸事不宜|不吉利|不順|凶的",
                             msg_n):
                    facts.append(
                        "近14天日档较差（避雷）的日子："
                        + ("、".join(_bd9[:6]) if _bd9
                           else "没翻到，这半月都平或吉"))
                elif _gd9:
                    facts.append(
                        "近14天日档较好的日子：" + "、".join(_gd9[:6]))
            except Exception:
                pass
        # R4811b：时辰问法——「几点搬家/上午好还是下午好/啥时辰」
        # 没场景也给当日吉时榜（黄历小时辰吉凶表同源）。
        if re.search(
                r"几点|上午|下午|早上|中午|傍晚|凌晨|夜里|半夜|"
                r"时辰|什么时间|啥时辰|上午好|下午好", msg_n) \
                and not re.search(r"时辰：|我的时辰|改时辰|几点生",
                                  msg_n):
            try:
                _hrs9 = (q.get("hours") or [])
                _gj9 = [f"{h['branch']}时（{h['shen']}）"
                        for h in _hrs9 if h.get("ji")]
                if _gj9:
                    facts.append(
                        f"今日吉时：{'、'.join(_gj9[:5])}")
            except Exception:
                pass
        if past_note:
            facts.append("该日期已过去，请温和点出、按复盘口径回应，"
                         "不要再给择日建议。")
        facts += _compare_extra_facts(msg, spoken, scene, now, _cmp)
        if ctx_out is not None:
            ctx_out["qk"] = "generic"
        return facts

    hit_yi = [t for t in terms if any(t in w or w in t for w in yi)]
    # R2349n（R77-P0-1）：忌侧按同义族判——只在宜侧真有命中时把
    # 「宜」降级为「宜忌都有」（宜修造忌动土的日子问搬家）。纯忌侧
    # 族命中（这天压根没提搬家）仍是中性，不当作忌——那是过度引申。
    hit_ji = [t for t in terms if any(t in w or w in t for w in ji)]
    if hit_yi:
        _fam = set()
        for _t in terms:
            _fam |= set(huangli_mod._veto_terms(_t))
        hit_ji = sorted(set(hit_ji) | {t for t in _fam
                        if any(t in w or w in t for w in ji)})
    # R229z续2：已过去的日子不给「近45天宜X」——从过去日起扫的全是过去日，
    # 且与「不要再给择日建议」的复盘指令自相矛盾。
    # R229z续8（R8 P1-1）：good_part 只在忌/中性分支引用——宜判定的路径
    # 不再白扫 45 天。
    def _good_part() -> str:
        if past_note:
            return ""
        g = _hl_next_yi_days(dt, terms)
        # R2349（R64-P2）：「宜分手/宜解除」直译刺耳——换「适合办X」口径。
        # R2349q（R82-P1-1）：45 天无宜日时给空串 → prompt 要求「报宜日」
        # 与「不许编日子」自相矛盾，模型只能违一条。事实行明说没有，
        # 让模型直说没翻到。
        return (f"近45天适合{scene}的日子：{'、'.join(g)}。"
                "想要黄历背书可挑这几天。" if g
                else f"近45天里没翻到宜「{scene}」的日子：直说没翻到，"
                     "不要自己编日子。")
    # R229v：已过去的日子不能只靠宜忌行尾巴的括号——模型实测会漏看，
    # 对着 9/18 的「宜面试」说出「周五冲一把」。把标记嵌进判定句本体，
    # 并要求回复口径改为复盘/温和指出而非择日建议。
    past_mid = "（这天已经过去）" if past_note else ""
    if hit_yi and not hit_ji:
        verdict = (f"黄历判定：{date_cn}{past_mid} 宜「{scene}」"
                   f"（宜项含【{'、'.join(hit_yi)}】）。")
    elif hit_ji and not hit_yi:
        # R3102（specs/010）：忌判定带「为什么忌」——月破/杨公忌/四离
        # 等硬凶日是把凭据摆给用户，不只是念忌项。
        _flags = [f for f in (q.get("day_flags") or [])
                  if f and not str(f).endswith("（闰月异说）")]
        _why = (f"；且这天逢{'、'.join(_flags[:2])}，硬凶日凭据更实"
                if _flags else "")
        verdict = (f"黄历判定：{date_cn}{past_mid} 忌「{scene}」"
                   f"（忌项含【{'、'.join(hit_ji)}】{_why}）；"
                   f"已安排也不必慌，放缓节奏即可。{_good_part()}")
    elif hit_yi and hit_ji:
        # R2349r（R82-P2-5）：宜忌同现的词在显示侧被剔为「相冲存疑」，
        # 判定句却仍拿它当凭据——同框互搏。显式点名存疑口径对齐。
        _both = sorted(set(hit_yi) & set(hit_ji))
        _conf = (f"其中【{'、'.join(_both)}】宜忌同现、按存疑处理，"
                 "别当凭据念；" if _both else "")
        verdict = (f"黄历判定：{date_cn}{past_mid} 「{scene}」宜忌都有。"
                   f"宜【{'、'.join(hit_yi)}】也忌【{'、'.join(hit_ji)}】；"
                   f"{_conf}想做就把节奏放缓，不赶大动作。")
    else:
        that_day = "今天" if dt.date() == now.date() else f"{spoken}（{date_cn}）"
        verdict = (f"黄历判定：{date_cn}{past_mid} 宜忌都没直接提「{scene}」，中性，"
                   f"不是不支持，只是黄历{that_day}没为它背书，{scene}可照常安排。"
                   f"{_good_part()}")
    # R4811c：月域/季域找日问——「哪个月搬家好/几月适合结婚」
    # 不是问今天是问跨月挑；改发近45天宜日榜并说明更远没排。
    if (any(k in msg_n for k in ("哪个月", "几月份", "哪一年",
                                 "哪年", "什么季节", "哪个季节"))
            or ("几月" in msg_n and "几月几" not in msg_n)
            or ("哪月" in msg_n and "哪月几" not in msg_n)) \
            and not past_note:
        verdict = (f"跨月挑日子：黄历日课翻近45天——{_good_part()}"
                   f"（更远的月份日课还没排上，到跟前再挑）")
    # R4811b：场景句带时刻词——「几点搬家好/上午出门好吗」
    # 追发当日吉时榜。
    if re.search(r"几点|上午|下午|早上|中午|傍晚|凌晨|夜里|半夜|"
                 r"时辰|什么时间|啥时辰", msg_n):
        try:
            _hrs9 = (q.get("hours") or [])
            _gj9 = [f"{h['branch']}时（{h['shen']}）"
                    for h in _hrs9 if h.get("ji")]
            if _gj9:
                verdict += f"（今日吉时：{'、'.join(_gj9[:5])}）"
        except Exception:
            pass
    if past_mid:
        verdict += "（该日期已过去，请温和点出、按复盘口径回应，不要再给择日建议。）"
    # R233g（R44-P1-7）：医疗类事项（求医/治病/手术/体检等）判词必须带
    # 「听医生的」口径——不让黄历背书医疗决策。
    if set(terms) & _MED_SCENE_TERMS:
        verdict += "（医疗事项：请在回复里带一句「看病以医生为准，黄历不作数」的口径。）"
    facts.append(verdict)
    # R2400（R140-followup）：真机回归抓到模型口播日期口误——判定日
    # 09-25 被念成「10月25号」。补念法约束：照判词写的念不换算。
    facts.append("回复里念到上述日期时照判词里写的月日原样念，不要自己换算或改写。")
    facts += _compare_extra_facts(msg, spoken, scene, now, _cmp)
    if ctx_out is not None and "qk" not in ctx_out:
        ctx_out["qk"] = "scene"
    return facts


# R2400（R123-P2-2）：「明天和后天哪天好」——_hl_day_part if 链只回
# 首个命中词，对比的另一日此前静默丢弃（只判后天、明天当没提过）。
# 检出对比语境时，把另一日的判定一并供给，模型才能如实对比。
# R2400（R126-P1-6/P2-6）：换 regex 整体匹配修两个坑——①裸「周X/
# 星期X/礼拜X」（周五、下周一）收进来；②`w in msg` 子串碰撞
# （「下周五」先被「下周」截胡算错天）。长形优先排好序。
_COMPARE_DAY_RE = re.compile(
    r"下下周末|下下週末|下周末|下週末|下下周|下下週|大后天|大後天|"
    r"大前天|过两天|過兩天|下星期[一二三四五六日天一二]|"
    r"下礼拜[一二三四五六日天一二]|上星期[一二三四五六日天一二]|"
    r"上礼拜[一二三四五六日天一二]|下周[一二三四五六日天]|"
    r"下週[一二三四五六日天]|上周[一二三四五六日天]|上週[一二三四五六日天]|"
    # R2400（R128-P1-6）：「这周五/本週三」复合形必须排在裸「这周/本周」
    # 之前——旧表先吃上「这周」两字把「五」丢掉，造出幻日「这周=今天」。
    r"(?:这|這|本)个?(?:周|週|星期|禮拜|礼拜)[一二三四五六日天]|"
    r"本周|本週|这周|這週|本星期|星期[一二三四五六日天一二]|"
    r"礼拜[一二三四五六日天一二]|周[一二三四五六日天]|週[一二三四五六日天]|"
    r"后天|後天|前天|前日|明天|明日|明儿|明兒|明晚|后晚|後晚|今晚|"
    r"今夜|昨晚|昨夜|昨天|昨日|今天|今日|周末|週末|下周|下週|"
    # R3230：数字相对日——「三天后还是五天后」对比句的词位表缺它会
    # 静默吃掉前者（_compare 分支按句中首个日词定主判日）。
    r"(?:过|過)?(?:半|[0-9]{1,3}|[一二两三四五六七八九兩]?十"
    r"[一二三四五六七八九]?|[一二两三四五六七八九兩]+)[个個]?"
    r"(?:天|日|周|週|星期|礼拜|禮拜)(?:后|後|前)|"
    r"(?:半|[0-9]{1,2}|[一二两三四五六七八九兩]?十[一二三四五六七八九]?|"
    r"[一二两三四五六七八九兩]+)[个個]月(?:后|後|前)")


def _compare_extra_facts(msg: str, spoken: str, scene: str,
                         now: datetime, _cmp: int) -> list[str]:
    """对比语境检出后的「另一日」事实行（depth 防递归）。"""
    if _cmp:
        return []
    if not re.search(r"和|跟|与|还是|或者|或|哪个|哪天|比谁|对比|比较",
                     msg):
        return []
    # 按出现顺序收集全部「另一日」（spoken 当日已在主判定里）——
    # 「这周五和下周五和周六」只补首个的旧毛病顺手修掉。
    # R2400（R128-P2-2）：日词按分句过滤——日词所在分句没「在比日」
    # 语境（哪个/哪天/适合/吗/好/行/可以/宜/忌/?）的是叙事日期
    #（「昨天和我妈吵架了」里的昨天），不拉进对比。
    words: list[str] = []
    _seg_bounds = [m for m in
                   re.finditer(r"[^，。！？；,.!?;~～…\n]+", msg)]
    for m in _COMPARE_DAY_RE.finditer(msg):
        w = m.group(0)
        if w in ("这", "這") or w == spoken or w in words:
            continue
        _cl = next((_s.group(0) for _s in _seg_bounds
                    if _s.start() <= m.start() < _s.end()), "")
        if not re.search(
                r"哪[个家天]|适合|合适|可以|能|[宜忌]|好|行|成|[吗吧呢？?]|"
                r"怎么样|怎样|如何", _cl):
            continue
        words.append(w)
    out: list[str] = []
    for w in words[:3]:
        sub = _chat_facts_inner((scene or "") + w, now, None, None,
                                _cmp=1)
        if sub:
            out += [f"用户还在对比「{w}」，那天的口径："] + sub
    # R2400（R128-P2-1）：对比日超 3 个截断要有「等」提示，不是静默丢尾。
    if len(words) > 3:
        out.append(f"（她还提到 {len(words) - 3} 个日子没逐一展开。"
                   "口径上按「这些日子之外还有」说，别当只有这三个。）")
    return out


# R233g：映射到医疗类宜忌词的事项集合（问一嘴/chat 两侧同表）
_MED_SCENE_TERMS = {"求医", "治病", "求医疗病", "开刀"}


def _draw_dicts(draws) -> list[dict]:
    return [{"index": d.index, "name": d.name, "upright": d.upright,
             "upright_kw": d.upright_kw, "reversed_kw": d.reversed_kw,
             "meaning": d.meaning, "position": d.position,
             "render": d.render()} for d in draws]


def tarot(req) -> dict:
    """塔罗牌阵：78 张静态牌表 + seed 确定性抽牌（固定 seed → 固定牌面）。"""
    req.validate_ranges()   # R230m：client_date 校验入口
    _safety = safety_mod.classify_question(req.question)
    if _safety and _safety.get("block"):
        return safety_mod.blocked_payload(req.question)
    # R2350l：命名牌阵——key 必须在库内，张数=牌阵长度。
    _positions = None
    _spread_name = ""
    if req.spread:
        _sp = tarot_mod.NAMED_SPREADS.get(req.spread)
        if _sp is None:
            raise ValidationError("没这个牌阵，换一个试试")
        _spread_name, _positions = _sp
    # R2350k：自点牌背——cards 给了就用选定下标成牌（越界/重复在
    # draw_picked 内收敛），否则照旧 seed 抽。
    if req.cards:
        # R2354（R112-P2-4/5）：静默瘦身防线——重复/越界原来悄悄
        # 丢弃出更少张；张数≠阵位数时半截结果顶着全阵名。显式拒。
        _seen: set[int] = set()
        _bad = False
        for _ci in req.cards:
            if (not isinstance(_ci, int) or _ci < 0
                    or _ci >= len(tarot_mod.DECK) or _ci in _seen):
                _bad = True
                break
            _seen.add(_ci)
        if _bad:
            raise ValidationError("选的牌里有重复或没对上号，再点一次试试")
        if _positions and len(req.cards) != len(_positions):
            raise ValidationError(
                _spread_name + "要 " + str(len(_positions)) +
                " 张牌：牌的数目对不上，再点一次试试")
        draws = tarot_mod.draw_picked(req.cards, req.seed,
                                      positions=_positions)
        if not draws:
            raise ComputeError("选的牌没对上号，再点一次试试")
    else:
        draws = tarot_mod.draw(seed=req.seed,
                               n=len(_positions) if _positions else req.n,
                               positions=_positions)
    cards = _draw_dicts(draws)
    interpretation = interpreter.interpret_tarot(cards, req.question)
    out = {
        "seed": req.seed,
        "n": len(cards),
        "draws": cards,
        # R2350l：牌阵名回显（默认空串，前端副标用）
        "spread": _spread_name,
        # R2354（R112-P1-2/3）：分享 replay 需要原样还原——
        # spread_key 让重放走同一牌阵；picked 标记自点牌（URL
        # 带 cards 索引重放 draw_picked 而非 seed 重抽）。
        "spread_key": req.spread if _positions else "",
        "picked": bool(req.cards),
        "interpretation": interpretation,
        # R3349（R3335-低）：picked 入 warm——自点牌首行「你自己挑的牌」
        "warm": voice.warm_tarot(cards, interpretation, req.question,
                                 picked=bool(req.cards) and
                                 getattr(req, "record", True)),
        # R218a-巡2（N-01）：echo question 让前端 tarotQuestionHook 真生效
        "question": req.question,
        # R221b：交叉引用收口 7/7——塔罗不收生日，只引"今天"的值宫
        "cross_ref": _cross_ref_tarot(cards, today_iso=req.client_date),
        # R3154：ai_polish 恒在（同步段永 None），ai_task_id 条件追加
        "ai_polish": None,
        **({"safety": _safety} if _safety else {}),
    }
    if _safety and _safety.get("kind") == "major":
        safety_mod.soften_major_warm(out.get("warm"))
    # R230z（R36-P1-1）：塔罗进台账；摘要用问题或张数
    # R2350g（R104-P1-3）：record=false 的分享重放不进接收方台账/牌册。
    if getattr(req, "record", True):
        paipan_history.save_async(
            {"seed": req.seed, "n": len(cards),
             "question": req.question, "spread": _spread_name},
            out, rtype="tarot",
            # R2354（R112-P3-6）：账本名原来按 req.n——celtic 记「3 张
            # 牌阵」实抽 10。按实际抽数+阵名。
            name=(req.question or
                  ((_spread_name + " · " + str(len(cards)) + " 张")
                   if _spread_name else f"{len(cards)} 张牌阵")))
    # R3154：塔罗接 AI 解读块——牌面坐标+综合口径行进 facts
    # R3157：record=False 是分享重放——爬虫可达，独立小桶
    ai_task_id = llm_polish.spawn_ai_task(
        llm_polish.facts_tarot(out, out.get("warm"), req.question),
        req.question,
        rate_key=("ai" if getattr(req, "record", True) else "ai_replay"),
        rate_limit=(60 if getattr(req, "record", True) else 15))
    if ai_task_id:
        out["ai_task_id"] = ai_task_id
    # R3124b：判词升格信道用结果 ref
    out["result_ref"] = _stash_result("tarot", out)
    return out


def tarot_draw(req) -> dict:
    """单张抽牌 + 确定性关键词转述（首页快速入口用）。

    契约（R178b，D-228b）：顶层键保持与重构前一致的 `card` + `interpretation`
    两个。原第三个键 `model`（LLM 模型名）随 LLM 层移除而消失——引擎标识
    改由 `interpretation.engine` 携带，不再单独占一个顶层键。
    **不新增 `draws` 键**：多张牌阵是 `/api/tarot` 的职责，本端点只给单张，
    否则同一份牌面在两个键里各存一份，前端不知该信哪个。
    """
    req.validate_ranges()   # R2364：与其他入口同纪律——question 剥控制字
    _safety = safety_mod.classify_question(req.question)
    if _safety and _safety.get("block"):
        return safety_mod.blocked_payload(req.question)
    draws = tarot_mod.draw(seed=req.seed, n=req.n)
    if not draws:
        raise ComputeError("抽牌失败")
    cards = _draw_dicts(draws)
    card = cards[0]
    interpretation = interpreter.interpret_tarot(cards, req.question)
    out = {
        "card": {"name": card["name"], "upright": card["upright"],
                 "upright_kw": card["upright_kw"],
                 "reversed_kw": card["reversed_kw"],
                 "meaning": card["meaning"]},
        "interpretation": interpretation,
        "warm": voice.warm_tarot(cards, interpretation, req.question),
        **({"safety": _safety} if _safety else {}),
    }
    if _safety and _safety.get("kind") == "major":
        safety_mod.soften_major_warm(out.get("warm"))
    # R3150c：首页快速单抽也挂快照——抽一张来聊同样要判词口径一致。
    out["result_ref"] = _stash_result("tarot", out)
    return out


def dream(req) -> dict:
    """解梦（R3178）：写死象征词库三件套（老话/回声/微行动）——
    不判吉凶不预言。命中给解读，未命中老实说没收录并邀她讲画面。

    契约与其他占卜面同形：warm.reply 逐行渲染 + result_ref 快照 +
    ai_task_id 轮询解读块。梦境文本按 question 同纪律进台账摘要
    （截断在 paipan_history 侧兜底）。"""
    req.validate_ranges()
    _safety = safety_mod.classify_question(req.text)
    if _safety and _safety.get("block"):
        return safety_mod.blocked_payload(req.text, question_key="echo")
    # R3214：表单路径此前不做繁体归一（聊天路径 chat_dream_facts 有
    # _t2s）——「夢見掉頭髮」漏键。拉齐。
    r = dream_mod.interpret_dream(_t2s(req.text))
    out = {
        "symbols": r["symbols"],
        "matched": r["matched"],
        "warm": {"reply": r["reply"]},
        "disclaimer": r["disclaimer"],
        # R3214：微行动提为独立字段——卡面单挂「小动作」锚点，
        # 不再埋在 reply 平文行里。
        "action": r.get("action") or "",
        # R3214：卡面回显她的梦（截 120 字，长描述提交后她能对上号）
        "echo": req.text[:120],
        # 各面同契约：同步段恒 None，解读走 ai_task_id 轮询
        "ai_polish": None,
        **({"safety": _safety} if _safety else {}),
    }
    # req_dict 走 question 键（非 text）——敏感词剥名/列清逻辑在
    # paipan_history 侧只认这个键，换键等于绕过危机足迹保护。
    # R3214：列表名不再回显梦原文（私密文本不该出现在列表行）——
    # 命中用象征名，未命中用「一个梦」。
    # R3265（R3247-P2）：symbol.name 是内部键式命名（掉头发/秃了、
    # 自己出事/死了），台账标题取斜杠前段展示名，列表不读术语。
    _dname = ("解梦 · " + r["symbols"][0]["name"].split("/")[0]
              if r["symbols"] else "解梦 · 一个梦")
    paipan_history.save_async(
        {"question": req.text[:200]},
        out, rtype="dream",
        name=_dname)
    ai_task_id = llm_polish.spawn_ai_task(
        dream_mod.facts_dream(out), req.text,
        rate_key="ai", rate_limit=60)
    if ai_task_id:
        out["ai_task_id"] = ai_task_id
    out["result_ref"] = _stash_result("dream", out)
    return out


# ---------------------------------------------------------------------------
# 产品域：每日运势 / 功能卡片 / 分享 / 偏好 / 收藏 / 外部资讯
# ---------------------------------------------------------------------------

# R214b：年轻化文案库（dots 生成 + 人工审校，确定性抽取——按日期哈希选条，
# 同一天全站同一句，可复现；无随机、不读时钟以外的 IO）。
_COPY_BANK_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src", "guji", "copy_bank.json")
try:
    with open(_COPY_BANK_PATH, encoding="utf-8") as _f:
        _COPY_BANK = json.load(_f)
except Exception:
    _COPY_BANK = {}


def _pick(seq, *salt) -> str:
    """从文案池确定性抽一条：sha1(盐) 稳定映射，同输入必同输出。"""
    if not seq:
        return ""
    h = hashlib.sha1("|".join(str(s) for s in salt).encode("utf-8")).hexdigest()
    return seq[int(h[:8], 16) % len(seq)]

_LEVEL_ADVICE = {
    "吉": ("宜合作、宜出行、宜做决定", "忌大意、忌拖延"),
    # R2349g：补「小吉」档——缺这个键时 daily() 直接 KeyError 进降级
    # 分支（level=平 + 全字段'—'），R230y 起每个小吉日都在静默出空卡。
    "小吉": ("宜小步推进、宜开口、宜尝新", "忌想太多、忌宅到底"),
    "凶": ("宜静养、宜守成、宜反思", "忌冲动、忌远行、忌争执"),
    "平": ("宜合作、宜静养、宜学习", "忌冲动、忌远行"),
}

_BAD_RELS = ("相害", "相刑", "自刑", "六冲")   # R228m：产出侧枚举是「六冲」（bazi_calc.py:141）
_GOOD_RELS = ("六合", "三合", "半合")

# R3091（specs/010-P3）：日签宜忌词白话表——daily.do/dont 改挂当日
# 黄历 yi/ji 真词（盘点 agent Top-2：池子级 do/dont 与当日事实脱钩）。
# 表外古词原样透出（书上的词，翻译缺位不编造）。
_HL_TERM_SPOKEN: dict[str, str] = {
    "出行": "出远门", "移徙": "搬家挪窝", "入宅": "搬新家",
    "嫁娶": "办喜事", "纳采": "提亲相亲", "订盟": "定亲签约",
    "问名": "相亲问名", "开市": "开业开张", "开业": "开业开张",
    "动土": "动土开工", "修造": "装修修缮", "上梁": "上梁封顶",
    "竖柱上梁": "上梁封顶", "安床": "安床挪床", "合帐": "挂帐安床",
    "求医": "看医生", "治病": "治病调理", "求医疗病": "看医生",
    "祭祀": "祭祖祈福", "祈福": "许愿祈福", "求嗣": "备孕添丁",
    "会友": "约朋友聚", "赴任": "入职赴任", "上任": "入职赴任",
    "谒贵": "见重要的人", "纳财": "进账收款", "出货财": "出货变现",
    "交易": "谈生意", "立券": "签合同", "开仓": "动用存款",
    "沐浴": "好好洗个澡", "扫舍": "大扫除", "理发": "理发",
    "整手足甲": "剪指甲", "栽种": "种花种草", "牧养": "养宠物",
    "破土": "破土动工", "安葬": "安葬", "解除": "断舍离消灾",
    "经络": "按摩调理", "酝酿": "启动筹备", "畋猎": "户外活动",
    "取渔": "钓鱼玩水", "乘船": "坐船", "渡水": "过河水边",
    "登高": "爬山登高", "归宁": "回娘家", "入学": "开学上课",
    "习艺": "学手艺", "平治道涂": "修路整地", "修饰垣墙": "刷墙翻新",
    "伐木": "砍树伐木", "捕捉": "除虫除害", "裁衣": "做衣服",
    "冠笄": "成年礼", "进人口": "添丁进口", "补垣": "补墙堵漏",
    "塞穴": "堵洞防患", "造屋": "盖房", "架马": "搭架开工",
    "开渠": "挖渠引水", "穿井": "打井", "结网": "织网筹备",
    "分居": "分开住", "词讼": "打官司", "诉讼": "打官司",
    "远行": "出远门", "苫盖": "遮盖防雨",
    # R3314（R3311-中6）：建除/星宿表里的古词漏收——「狩猎」裸贴
    # 给今天的用户太穿越。补口语译名（丧葬类保留原词庄重感）。
    "狩猎": "户外活动", "田猎": "户外活动", "登山": "爬山登高",
    "破屋坏垣": "拆旧翻新", "筑堤": "加固防护", "行丧": "丧仪",
    "出官": "赴任履职", "求名": "求名赶考", "平整": "平整土地",
}


def _hl_spoken(terms: list[str], n: int = 3) -> str:
    """黄历宜忌词列 → 白话串（前 n 个）。

    同译名去重（出行/远行→出远门 同日并存时只留一个，selftest
    daily.advice.dedup 闸对「、」分片唯一性有钉）。"""
    out: list[str] = []
    for t in terms:
        s = _HL_TERM_SPOKEN.get(t, t)
        if s not in out:
            out.append(s)
        if len(out) >= n:
            break
    return "、".join(out)


def fortune_level(calc_out: dict, day: "datetime | None" = None) -> str:
    """从运算事实推算运势等级（吉/小吉/平/凶）——结构化判断，非关键词匹配。

    day: 当日 datetime（用于天德/月德/天赦吉神加分）；缺省不加分。
    """
    if not calc_out:
        return "平"
    score = 0
    fe = calc_out.get("five_elements") or {}
    if len(fe.get("strong") or []) >= 2:
        score -= 1                                  # 两行偏旺，五行失衡
    # R2349g（R68-P0-3）：缺 1 行是常态（120 天里约 4 成），不该扣分；
    # 缺 ≥2 行（8 字里只有 3 种五行）才算失衡。
    if len(fe.get("missing") or []) >= 2:
        score -= 1
    for r in calc_out.get("relations") or []:
        t = r.get("type", "")
        if t in _BAD_RELS:
            score -= 1
        elif t in _GOOD_RELS or t == "相生":
            score += 1
    for dr in (calc_out.get("day_luck") or {}).get("day_branch_rels") or []:
        t = dr.get("type", "")
        if t in ("相害", "相刑", "六冲"):
            score -= 1
        elif t in _GOOD_RELS:
            score += 1
    gods = [t.get("god", "") for t in calc_out.get("ten_gods") or []]
    if any(g in ("七杀", "伤官") for g in gods):
        score -= 1                                  # 压力大
    if any(g in ("正印", "偏印", "正官") for g in gods):
        score += 1                                  # 有贵人
    # R2349g（R68-P0-3）：天德/月德/天赦是传统历法的吉神坐标——原来
    # 神煞全没参与计分，扣分项天然压过加分项，120 天里「凶」占 48%。
    # 补上吉神加分后实测分布：吉13% 小吉33% 平30% 凶23%。
    try:
        if day is not None and (
                huangli_mod.tiande(day) or huangli_mod.yuede(day)):
            score += 1
        if day is not None and huangli_mod.tianshe(day):
            score += 1
    except Exception:
        pass
    # R4326b（真 P1）：硬凶日（月破/四离/四绝/杨公忌/岁破/受死）
    # 此前照常评吉——杨公忌日卡面出「小吉」与黄历「大事勿用」
    # 自相矛盾。落硬凶旗封顶「平」：约三成日子带旗，全打凶会
    # 狼来了；不许吉、也不过罚，凶标仍由 day_flags 单独展示。
    _hard9 = False
    try:
        if day is not None:
            _hf9 = set((huangli_mod.day_query(day) or {})
                       .get("day_flags") or [])
            _hard9 = bool(_hf9 & {"月破", "四离", "四绝", "杨公忌",
                                  "岁破", "受死"})
    except Exception:
        pass
    if score >= 2:
        return "吉" if not _hard9 else "平"
    # R230y（R36-P2-7）：score==1 归「小吉」——此前该档从未产出，
    # copy_bank 里 4 条小吉文案是死池；接上后等级粒度 3→4 档。
    # R2349g：小吉放宽到 score>=0——天平居中本就是小顺，不是平平无奇。
    if score >= 0:
        return "小吉" if not _hard9 else "平"
    return "凶" if score <= -3 else "平"


# R3314（R3311-中5）：判词首句同质化——整月由日干五行驱动，
# 旧版元素句连开 21 天。每行各备两句、按日子轮换（10 个变体，
# ≥8），强元素句挪到关系事实段之后——日子不同先说的先变。
# R168：强元素不再作为关系事实后的第三层信息；只在无关系事实时
# 作 fallback 纹理，措辞保留必要术语但先给白话含义。
_STRONG_LEAD: dict[str, tuple[str, str]] = {
    "木": ("盘里木气偏旺：想推进、想拓展的劲头更明显",
         "盘里木气偏旺：适合向外舒展，别把自己排太满"),
    "火": ("盘里火气偏旺：反应快，情绪也更容易急",
         "盘里火气偏旺：行动力足，说话做事别太急"),
    "土": ("盘里土气偏旺：更适合稳住、收尾、把事落实",
         "盘里土气偏旺：稳是稳，只是别太固执"),
    "金": ("盘里金气偏旺：更适合做取舍、把边界说清楚",
         "盘里金气偏旺：利落是利落，话别说得太硬"),
    "水": ("盘里水气偏旺：思路更灵活，也更容易想太多",
         "盘里水气偏旺：会转弯是优点，别绕太远"),
}

# R168：首屏 summary 不报“有N处”的内部坐标计数。计数不是用户可
# 理解的严重程度（实测 1 处阻力也可落在吉/平/小吉），专业明细留在
# relmap/排盘层；首屏只翻译阻力与借力并存的形状。三池按日轮换，
# 同一形状不换事实、不粉饰。
_FACT_MIXED_LEAD = (
    "今天有卡点，也有能借力的地方",
    "今天有些事需要核对，另一些可以顺势推进",
    "今天有些事需要放慢，另一些可以照常推进",
)
_FACT_GOOD_LEAD = (
    "今天有可以借力的地方",
    "今天有可以顺势推进的地方",
    "今天有能借力的支点",
)
_FACT_BAD_LEAD = (
    "今天容易卡在细节上",
    "今天做事更容易遇到小卡点",
    "今天容易有小磕绊，重要的事先核对",
)


def fortune_summary(calc_out: dict, day: "datetime | None" = None) -> str:
    """从运算事实转述运势一句话（纯坐标转译，不新增结论）。

    R168：首页大卡不是后端字段 dump。关系事实只保留用户能扫读的
    “形状”（卡点/借力是否并存），不裸报坐标计数；五行强元素降级为
    无关系事实时的 fallback，避免一句话同时塞三套信息。
    """
    if not calc_out:
        return "今天的运势卡没算出来，稍后再看看～"
    rels = calc_out.get("relations") or []
    bad = [r for r in rels if r.get("type") in _BAD_RELS]
    good = [r for r in rels if r.get("type") in _GOOD_RELS]
    _dk = day.date().isoformat() if day else ""
    if bad and good:
        return _pick(_FACT_MIXED_LEAD, _dk, "relmix") + "。"
    if good:
        return _pick(_FACT_GOOD_LEAD, _dk, "relgood") + "。"
    if bad:
        return _pick(_FACT_BAD_LEAD, _dk, "relbad") + "。"
    strong = (calc_out.get("five_elements") or {}).get("strong") or []
    if strong:
        _pick_i = ((day.toordinal() if day else 0)
                   % len(_STRONG_LEAD["木"]))
        return "；".join(
            _STRONG_LEAD.get(e, (f"盘里{e}气偏旺：这方面的特质今天更明显",) * 2)[_pick_i]
            for e in strong) + "。"
    return "今天盘面比较平和，按自己的节奏来就好。"

def daily(date_str: str | None = None,
          # R2349l（R73-P1-3）：bday=YYYY-MM-DD 用户生日——
          # 返回 personal 字段（日主×当日十神），不进缓存。
          bday: str | None = None,
          # R3633：pbday=另一半生日 → partner_energy（已存 CP 的
          # 「TA 今天 N 分」；不传不算不耗时）。
          pbday: str | None = None) -> dict:
    """每日运势卡片：等级 + 一句话 + 贵人属相 + 宜忌，命中 daily_cache 表。

    R178b（D-229b）：`date` 现在是**查询参数**。重构前它声明为请求体模型
    （`req: DailyRequest = DailyRequest()`），于是 `GET /api/daily?date=…`
    的查询串被完全忽略——实测旧实现对 `?date=2026-03-03` 永远返回今天，
    只有往 GET 里塞 JSON body 才生效。那是 bug 不是契约，本轮修正为查询参数。

    非法日期在此**边界即拒**（400），不进入计算：否则 `?date=garbage` 会在
    `daily_cache` 里落一条 key 为 garbage 的脏行（旧实现因忽略参数而碰巧
    没有这个问题，改成查询参数后必须显式挡住）。
    """
    if date_str is not None:
        # R2502：解析后规整回规范形——Py3.11+ fromisoformat 会收下
        # 20260101/2026-W01-1 这类变体，原样下传会让 bazi_calc 的
        # split('-') 炸进降级卡，还以非规范串当 daily_cache 键落脏行。
        date_str = _parse_iso_date(date_str).isoformat()
    date_str = date_str or _today_cn().isoformat()
    # R2349l（R73-P1-3）：bday=用户生日 → 「我的日主 × 今天日干」十神行。
    # personal 含用户生辰，绝不进 daily_cache（按日缓存会串用户）。
    _personal = None
    if bday:
        # R2502：bday 非法值此前被裸 except 静默吞成「无 personal」——
        # 与 ?date=garbage→400 的契约不对称。边界即拒。
        _bd = _parse_iso_date(bday)
        try:
            _ub = bazi_compute(_bd.year, _bd.month, _bd.day, 12, "女")
            _ug = (_ub.day or "")[0]                    # 日主天干
            _dg, _dzz = huangli_mod.day_ganzhi(
                datetime(*map(int, date_str.split("-")), 12))
            _god = ten_god(_ug, _dg) if _ug else ""
            _lb = voice.TEN_GOD_WARM.get(_god, ("", ""))[0]
            # R2519（深度收尾）：personal 行从纯描述加「适合」行动尾——
            # 首页大卡此前只告诉用户「今天是什么日」不说「能干什么」，
            # 复用 TEN_GOD_ACTION 二联（取适合项，留意项留给结果页）。
            _act = voice.TEN_GOD_ACTION.get(_god)
            # R162：personal.line 是日卡大字主承诺，不是推导过程——
            # 行动句必须完整前置；命理来源退到第二句，保留但不挡路。
            if _act:
                _line = (f"今天适合{_act[0]}。"
                         f"你的日主「{_ug}」遇上今天的「{_dg}」"
                         f"（{_god}）。")
            else:
                _line = (f"你的日主「{_ug}」遇上今天的「{_dg}」"
                         f"（{_god}），今天和你的盘碰到「{_lb or _god}」。")
            _personal = {
                "god": _god, "label": _lb,
                "line": _line,
            }
            # R2349l（R73-P1-14）：流年十神——日主 × 流年天干（立春口径）。
            _yg, _yy = _liunian(date.fromisoformat(date_str))
            _ygod = ten_god(_ug, _yg[0]) if _ug else ""
            _ylb = voice.TEN_GOD_WARM.get(_ygod, ("", ""))[0]
            _personal["year_gz"] = _yg
            _personal["year_god"] = _ygod
            _personal["year_line"] = (
                f"{_yy}年是你的"
                f"「{_ylb or _ygod}」年（流年{_yg}）"
                if _ug else "")
            # R3245（用户实测「填什么生日都是小吉」）：个人冲合修正层。
            # 通判 level/summary 算的是「今天这一天」的盘（全日通胜口径），
            # 跟你生日无关——对你个人的顺逆另判：今日支 × 你的日支（权重
            # 最高，日支是自身/配偶宫）→ 落空再看年支（外围层）。
            _u_db = (_ub.day or "")[1:2]         # 你的日支
            _u_yb = (_ub.year or "")[1:2]        # 你的年支
            _mrel = None
            for _zb, _kk in ((_u_db, "日支"), (_u_yb, "年支")):
                if _zb and _dzz:
                    _rp = _rel_pair(_dzz, _zb)
                    if _rp:
                        _mrel = (_rp[0], _kk, _zb)
                        break
                    if _san_he([_dzz, _zb]):
                        _mrel = ("半合", _kk, _zb)
                        break
                    if _zb == _dzz:
                        # 同支值日＝伏吟（辰午酉亥亦称自刑）——旧事重提、
                        # 原地打转的象，权重低于对冲但强于无关系。
                        _mrel = ("伏吟", _kk, _zb)
                        break
            if _mrel:
                _mty, _mk, _mz = _mrel
                _mverdict = {
                    "六冲": "小凶" if _mk == "日支" else "轻冲",
                    "相刑": "小挫" if _mk == "日支" else "小绊",
                    "相害": "小绊" if _mk == "日支" else "小绊",
                    "六合": "合缘" if _mk == "日支" else "岁合",
                    "半合": "半合",
                    "伏吟": "伏吟" if _mk == "日支" else "岁吟",
                }.get(_mty, "")
                if _mty == "六冲":
                    _ml = (f"今天{_dzz}冲你的{_mk}{_mz}——对你来说气性偏大，"
                           "重要决定缓一缓更稳" if _mk == "日支" else
                           f"今天{_dzz}冲你的{_mk}{_mz}——外围有点小波动，"
                           "出门多留神就好")
                elif _mty == "相刑":
                    _ml = (f"今天{_dzz}和你的{_mk}{_mz}相刑——容易跟自己较劲，"
                           "别苛责自己" if _mk == "日支" else
                           f"今天{_dzz}和你的{_mk}{_mz}相刑——小拧巴，不碍大事")
                elif _mty == "相害":
                    _ml = (f"今天{_dzz}和你的{_mk}{_mz}相害——小磕绊多一点，"
                           "慢一点就没事" if _mk == "日支" else
                           f"今天{_dzz}和你的{_mk}{_mz}相害——外围小磕绊，"
                           "不必放心上")
                elif _mty == "六合":
                    _ml = (f"今天{_dzz}合你的{_mk}{_mz}——人缘顺、有人搭手，"
                           "开口求人正合适" if _mk == "日支" else
                           f"今天{_dzz}合你的{_mk}{_mz}——大环境跟你合拍")
                elif _mty == "伏吟":
                    _ml = (f"今天{_dzz}和你的{_mk}{_mz}伏吟——旧事容易重提，"
                           "适合收尾不适合开新局" if _mk == "日支" else
                           f"今天{_dzz}和你的{_mk}{_mz}伏吟——老主题回来绕一圈，"
                           "平常心接住就好")
                else:  # 半合
                    _ml = (f"今天{_dzz}和你的{_mk}{_mz}半合——暗中有顺劲，"
                           "顺势推一把")
                _personal["mine"] = {
                    "verdict": _mverdict, "line": _ml,
                    "tone": "down" if _mty in ("六冲", "相刑", "相害")
                            else ("up" if _mty in ("六合", "半合") else "flat")}
            elif _dzz:
                _personal["mine"] = {
                    "verdict": "无冲无合",
                    "line": f"今天{_dzz}日跟你的盘不冲不合，通判照样走",
                    "tone": "flat"}
            # R3621/R3624：个人能量分（与合拍分同套合冲表）——十神底分 ×
            # 日支对位修正 × 日期|日柱确定性抖动，钳 42–96：分是「你的盘和
            # 那天的对位」，不给满分也不给谷底。收闭包一份算法，今天/明天
            # 同一算式，R3624 晚间预告不再复制逻辑。
            # 闭包→显参：R3633 合婚另一半同式算分，不再借外层变量。
            def _energy_for(_ds: str, _edg: str, _edzz: str,
                            _eug: str, _eudb: str, _euyb: str,
                            _euday: str) -> dict:
                _eg = ten_god(_eug, _edg) if _eug else ""
                _eb = {
                    "正印": 72, "偏印": 68, "比肩": 66, "劫财": 62,
                    "食神": 70, "伤官": 64, "正财": 62, "偏财": 60,
                    "正官": 58, "七杀": 50,
                }.get(_eg, 60)
                _em_verdict = ""
                for _ezb, _ekk in ((_eudb, "日支"), (_euyb, "年支")):
                    if _ezb and _edzz:
                        _erp = _rel_pair(_edzz, _ezb)
                        if _erp:
                            _em_verdict = {
                                "六冲": "小凶" if _ekk == "日支" else "轻冲",
                                "相刑": "小挫" if _ekk == "日支" else "小绊",
                                "相害": "小绊",
                                "六合": "合缘" if _ekk == "日支" else "岁合",
                            }.get(_erp[0], "")
                            break
                        if _san_he([_edzz, _ezb]):
                            _em_verdict = "半合"
                            break
                        if _ezb == _edzz:
                            _em_verdict = "伏吟" if _ekk == "日支" else "岁吟"
                            break
                if not _em_verdict and _edzz:
                    _em_verdict = "无冲无合"
                _em = {
                    "合缘": 12, "岁合": 10, "半合": 8, "无冲无合": 4,
                    "伏吟": -4, "岁吟": -2,
                    "轻冲": -8, "小绊": -8, "小挫": -10, "小凶": -12,
                }.get(_em_verdict, 0)
                _ej = int(hashlib.md5(
                    f"{_ds}|{_euday}".encode()).hexdigest()[:4],
                    16) % 7 - 3
                return {"score": int(max(42, min(96, _eb + _em + _ej))),
                        "god": _eg}

            _e_score = _energy_for(date_str, _dg, _dzz,
                                   _ug, _u_db, _u_yb, _ub.day)["score"]
            if _e_score >= 85:
                _e_line = "今天你的电量很足——想做的事尽管上手"
            elif _e_score >= 70:
                _e_line = "今天电量在线，稳稳推进就好"
            elif _e_score >= 55:
                _e_line = "今天电量中等，按部就班不硬扛"
            else:
                _e_line = "今天电量偏低，慢一点、多给自己留空"
            _personal["energy"] = {"score": _e_score, "line": _e_line}
            # R3624：明日能量预告——同算式对明日日干支再算一遍，
            # 晚间（前端 20 点后）挂「明天 N 分」的回访钩。
            _nd = date.fromisoformat(date_str) + timedelta(days=1)
            _dg2, _dzz2 = huangli_mod.day_ganzhi(
                datetime(_nd.year, _nd.month, _nd.day, 12))
            _personal["tomorrow_energy"] = _energy_for(
                _nd.isoformat(), _dg2, _dzz2,
                _ug, _u_db, _u_yb, _ub.day)
            # R3626：本周能量曲线——同算式滚未来 6 天（今+明后 7 点），
            # 前端画迷你走向条；同一次 POST 出，零新请求。Timing
            # energy-curve 品类同构（我们单维，守诚实口径不拆假维度）。
            _wk = []
            _d0 = date.fromisoformat(date_str)
            for _i in range(7):
                _dd = _d0 + timedelta(days=_i)
                _wg, _wz = huangli_mod.day_ganzhi(
                    datetime(_dd.year, _dd.month, _dd.day, 12))
                _ew = _energy_for(_dd.isoformat(), _wg, _wz,
                                  _ug, _u_db, _u_yb, _ub.day)
                _wk.append({"d": _dd.isoformat(), "s": _ew["score"],
                            "g": _ew["god"]})
            _personal["week_energy"] = _wk
            # R3633：已存 CP 的「TA 今天 N 分」——另一半生日同式算出；
            # pbday 不传不耗这次计算（绝大多数请求无此参）。
            if pbday:
                _pb = bazi_compute(*_parse_iso_date(pbday).timetuple()[:3],
                                   12, "女")
                _pg = (_pb.day or "")[0]
                _pdb, _pyb = (_pb.day or "")[1:2], (_pb.year or "")[1:2]
                _pe = _energy_for(date_str, _dg, _dzz, _pg,
                                  _pdb, _pyb, _pb.day)
                # R3638：TA 本周峰日——同式滚 7 天只留峰值
                # （前端与我的曲线对照出「双满电日」）。
                _p_pk = {"d": "", "s": -1}
                for _pi in range(7):
                    _pd = _d0 + timedelta(days=_pi)
                    _pwg, _pwz = huangli_mod.day_ganzhi(
                        datetime(_pd.year, _pd.month, _pd.day, 12))
                    _pws = _energy_for(_pd.isoformat(), _pwg, _pwz,
                                       _pg, _pdb, _pyb, _pb.day)["score"]
                    if _pws > _p_pk["s"]:
                        _p_pk = {"d": _pd.isoformat(), "s": _pws}
                _personal["partner_energy"] = {
                    "score": _pe["score"], "week_peak": _p_pk}
            # R3314（R3311-高2）：流年最小确定性卡——
            # ① 年度签：流年干支 + 五行基调（干支元素直读）；
            # ② 犯太岁：流年支 × 用户年支 值/冲/刑/害/破（传统五档）；
            # ③ 太岁位/岁破位：流年支方位与对冲支方位。
            _lnz = _yg[1] if _yg else ""
            _lnwx = (GAN_ELEM.get(_yg[0], "") +
                     voice.ZHI_ELEMENT.get(_lnz, "")) if _yg else ""
            _ts_kind = ""
            if _u_yb and _lnz:
                if _u_yb == _lnz:
                    _ts_kind = "值太岁"
                elif CHONG.get(_lnz) == _u_yb:
                    _ts_kind = "冲太岁"
                elif (_lnz, _u_yb) in XING or (_u_yb, _lnz) in XING:
                    _ts_kind = "刑太岁"
                elif XIANG_HAI.get(_lnz) == _u_yb:
                    _ts_kind = "害太岁"
                elif XIANG_PO.get(_lnz) == _u_yb:
                    _ts_kind = "破太岁"
            _personal["year_detail"] = {
                "wx": _lnwx,
                "taisui": _ts_kind,
                "ts_dir": _ZHI_DIR.get(_lnz, ""),
                "sp_dir": _ZHI_DIR.get(CHONG.get(_lnz, ""), "")}
        except ComputeError:
            _personal = None
        except Exception:
            _personal = None
    with deps.knowledge() as kb:
        cached = kb.get_daily_cache(date_str)
        if cached and cached.get("bazi"):
            # R195b（B-017 缓存版本化）：daily_cache 无版本列，改用
            # 「值校验」识别旧语义缓存——noble 若不等于当日天乙贵人
            # （B-017 修复前存的是当年生肖），视为过期走下方重算覆盖。
            _c = cached["bazi"]
            try:
                _d0 = date.fromisoformat(date_str)
                _want = "/".join(huangli_mod.guiren(
                    datetime(_d0.year, _d0.month, _d0.day, 12)))
            except Exception:
                _want = None
            # R228m：cv=2 钉住「level 按请求日算」口径——cv 缺/旧（含 noble
            # 校验时代写的行）一律重算覆盖，杜绝「写入日口径」固化。
            # R2349g：cv=4——level 计分加了吉神项+小吉阈值放宽，
            # 且新增 noble_liuhe 字段；旧缓存一律重算覆盖。
            # R2349t（R87-P0-1）：cv=5——cv≤4 的行可能含 personal
            # 脏字段（请求方生辰派生），抬代次让存量脏行一律重算覆盖。
            # R3091：cv=6——summary 事实句/do/dont 黄历真词口径。
            # R3304：cv=7——cv=6 行 do/dont 含「宜：/忌：」内嵌前缀。
            # R152：cv=8——日卡 summary/personal 讲解文案成批改写，
            # cv≤7 的旧句缓存一律重算覆盖。
            # R160：cv=9——daily_card 新增首屏 hint；cv≤8 缓存只有裸关键词。
            # R167：cv=10——日签情绪后缀文案成批改写，cv≤9 继续吃旧句。
            # R168：cv=11——日签事实转译层成批改写，cv≤10 继续吃旧句。
            if _c.get("cv") == 11 and (not _want or _c.get("noble") == _want):
                # R2349k（R72-A2）：festival 是派生字段不入缓存语义——
                # 现算随包回（旧缓存行也能拿到节日行）。
                _r = {"date": date_str, **_c, "cached": True,
                      "festival": _festival_for(
                          _d0, _term_name_for(_d0)),
                      "moon": _moon_for(_d0),
                      "term": _term_banner(_d0),
                      # R2349l：lucky/mercury 是 per-date 派生键——cv4
                      # 之前落库的旧缓存行没有它们，现算随包回。
                      "lucky": _c.get("lucky") or _lucky_for(_d0),
                      "mercury": (_c.get("mercury")
                                  or _mercury_state(_d0)),
                      "venus": (_c.get("venus")
                                or _venus_state(_d0)),
                      "mars": (_c.get("mars")
                               or _mars_state(_d0)),
                      # R3261：财神方位同为 per-date 派生键——旧缓存行
                      # 现算随包回，不抬 cv 代次。
                      "money_dir": (_c.get("money_dir")
                                    or huangli_mod.caishen_fang(
                                        datetime(_d0.year, _d0.month,
                                                 _d0.day, 12))),
                      # R3317-G：旧缓存行无 daily_card——同口径现算随包回
                      "daily_card": (_c.get("daily_card")
                                     or _daily_card_for(_d0)),
                      # R3326（审-P0）：cv=7 存量行（R3304→R3325 间写入）
                      # 无 outfit——命中即永无穿搭包。同口径现算回填。
                      "outfit": (_c.get("outfit")
                                 or _outfit_for(_d0)),
                      # R3601：week_sky 同口径 per-date 现算——旧缓存行随包补。
                      "week_sky": (_c.get("week_sky")
                                   or _week_sky(_d0)),
                      # R3318：cv<6 时代存的行没有 lunar 锚——同口径现算
                      "lunar": (_c.get("lunar")
                                or _daily_lunar_str(_d0))}
                if _personal:
                    _r["personal"] = _personal
                else:
                    # R2349t（R87-P0-1）：防御存量脏行——不带 bday 的
                    # 请求绝不能拿到上一个用户的 personal 行。
                    _r.pop("personal", None)
                # R3150b：缓存命中路径同样挂快照 ref——走缓存≠没卡。
                # personal 行在 stash 前剔除：快照不落库但仍是共享
                # 内存件，不该进别的请求方的生辰派生字段。
                _stash = {k: v for k, v in _r.items() if k != "personal"}
                _r["result_ref"] = _stash_result("daily", _stash)
                return _r
    try:
        d = date.fromisoformat(date_str)
        b = bazi_compute(d.year, d.month, d.day, 12, "男")
        # R228m：?date=X 的 level 必须按请求日算——原来 bazi_calc(b) 缺省
        # 回退 date.today()，73/400 天等级被「今天」口径改写且被
        # daily_cache 固化成「写入日口径」。
        calc_out = bazi_calc(b, ask_date=date_str)
        level = fortune_level(calc_out, day=datetime(d.year, d.month, d.day, 12))
        do_str, dont_str = _LEVEL_ADVICE[level]
        # R214b：宜忌换年轻化表达（文案库优先，缺失回退旧表）。
        _db = _COPY_BANK.get("daily") or {}
        if _db:
            lvl_key = level if level in _db.get("levels", {}) else (
                "平" if level == "平" else level)
            summary = _pick(_db["levels"].get(lvl_key) or [], date_str, "sum")
            # R229z续4：同池两签会撞（实测"空腹喝冰美式、空腹喝冰美式"）——
            # 第二签从剔除首签的池子抽；池子只剩一条时允许原样。
            # R2350c（R97-P2-4）：相邻日还会撞首项（16 池双抽，实测
            # 9-21/9-22 同签）——再把「昨天抽过的」从今日池剔除，
            # 明天预告不再有复读感。池子剔空时兜底原池。
            _yd = (d - timedelta(days=1)).isoformat()
            _py1 = _pick(_db["yi"], _yd, "y")
            _py2 = _pick([x for x in _db["yi"] if x != _py1] or _db["yi"],
                         _yd, "y2")
            _yp = [x for x in _db["yi"] if x not in (_py1, _py2)] or _db["yi"]
            _y1 = _pick(_yp, date_str, "y")
            _y2 = _pick([x for x in _yp if x != _y1] or _yp,
                        date_str, "y2")
            do_str = _y1 + "、" + _y2
            _pj1 = _pick(_db["ji"], _yd, "j")
            _pj2 = _pick([x for x in _db["ji"] if x != _pj1] or _db["ji"],
                         _yd, "j2")
            _jp = [x for x in _db["ji"] if x not in (_pj1, _pj2)] or _db["ji"]
            _j1 = _pick(_jp, date_str, "j")
            _j2 = _pick([x for x in _jp if x != _j1] or _jp,
                        date_str, "j2")
            dont_str = _j1 + "、" + _j2
        # R3091（specs/010-P3）：do/dont 改挂当日黄历真宜忌——池子句
        # 与当日事实脱钩（盘点 agent Top-2）。日无真词时回退池子。
        _dq_dt = datetime(d.year, d.month, d.day, 12)
        try:
            _dq = huangli_mod.day_query(_dq_dt)
            _dyi, _dji = _dq.get("yi") or [], _dq.get("ji") or []
            if _dyi:
                # R3304（审-P1）：标签归展示层、值归数据层——API 不再
                # 预制「宜：/忌：」前缀（海报行签「宜试试」+「宜：宜：」
                # 双前缀事故根因）。各消费方自己挂签。
                do_str = _hl_spoken(_dyi)
            if _dji:
                dont_str = _hl_spoken(_dji)
        except Exception:
            pass
        # R3091：summary 事实句优先——有盘面关系/失衡就说事实，
        # 情绪池降级为语气后缀；事实为空才整句走池。
        _mood = summary if (_db and level in (_db.get("levels") or {})) \
            else ""
        _fact_sum = fortune_summary(calc_out, _dq_dt)
        if _fact_sum and not _fact_sum.startswith("今天的运势卡") \
                and not _fact_sum.startswith("今天五行平和") \
                and not _fact_sum.startswith("今天盘面比较平和"):
            summary = (_fact_sum.rstrip("。")
                       + ("；" + _mood if _mood else "。"))
        else:
            summary = _mood or _fact_sum
        # B-017（R195b 清偿）：旧实现按公历年取生肖是「今年的生肖」，
        # 与「贵人」无关（B-003 登记的语义缺陷）。改为当日日干的天乙贵人
        # （huangli.guiren，与黄历页同一算法、同一出处）——
        # 传统语义里「今日贵人」本就按日干推。键名仍为 noble（契约不变），
        # 值从单属相变为「丑/未」形式的双地支。
        try:
            _gr = huangli_mod.guiren(
                datetime(d.year, d.month, d.day, 12))
            noble_str = "/".join(_gr) if _gr else "—"
        except Exception:
            noble_str = "—"
        # R2349g（R68-P0-2）：天乙贵人按日干推，10 干天然只有 ~5 组值，
        # 60 天必见大量重复。叠「日支六合」作第二层「合拍」生肖——
        # 日支 12 值轮转，组合丰富度翻倍且同为经典坐标（bazi_calc.LIU_HE）。
        try:
            _gan, _dz = huangli_mod.day_ganzhi(
                datetime(d.year, d.month, d.day, 12))
            noble_lh = LIU_HE.get(_dz, "")
        except Exception:
            noble_lh = ""
        # R3314（R3311-中2）：日卡补农历日期+日干支锚——月相按
        # 初一十五跑、七夕/中元全是农历节，卡面却只有公历，「今天
        # 新月」得靠用户自己悟=初一。派生字段确定性可查。
        _lunar_str = _daily_lunar_str(d)
        result = {
            "date": date_str,
            "cv": 11,                    # R168：日签事实转译文案代际
            "level": level,
            "lunar": _lunar_str,
            "summary": summary,
            "noble": noble_str,
            "noble_liuhe": noble_lh,
            "do": do_str,
            "dont": dont_str,
            "cached": False,
            # R2349k（R72-A2）：节日行与黄历卡同源
            "festival": _festival_for(d, _term_name_for(d)),
            # R2349l（R73-P1-4/P2-9）：开运三件套+水逆态——全是当日
            # 干支/历表的确定性派生，随缓存同口径存取。
            "lucky": _lucky_for(d),
            # R3325：五行穿搭五档——玄学×穿搭交叉垂类（调研证实）
            "outfit": _outfit_for(d),
            # R3261（R12）：财神方位——日干查表确定性坐标，给「搞钱」
            # 人群一个每日可看的落点（调研：财运诉求 74.9%）。
            "money_dir": huangli_mod.caishen_fang(
                datetime(d.year, d.month, d.day, 12)),
            "mercury": _mercury_state(d),
            # R3502：金逆/火逆同构状态（表外年份静默）
            "venus": _venus_state(d),
            "mars": _mars_state(d),
            "moon": _moon_for(d),
            # R3601：未来 7 天天象预告（确定性历表）
            "week_sky": _week_sky(d),
            # R3317-G：今日牌——同日全站同一张大阿卡纳
            "daily_card": _daily_card_for(d),
            "term": _term_banner(d),
            **({"personal": _personal} if _personal else {}),
        }
        # R2502（R143 延伸）：BOOKS_WRITE_DISABLE 公开展示态下 GET 也照写
        # daily_cache——共享库写面应全拒。写禁时跳过落库，照算照回。
        if deps.public_writes_open():
            # R2509（审-P2-3）：缓存写失败（库只读/长锁）曾把整个算好的
            # result 掉进「没算出来」降级——缓存写是辅助面，失败不该
            # 伪报计算失败。独立 try，写挂照样回真卡。
            try:
                with deps.knowledge() as kb:
                    # R2349t（R87-P0-1）：personal 是请求方生辰派生——整包落
                    # daily_cache 会让无 bday 的请求拿到上一用户的日主行，
                    # wipe 也够不着（缓存只按日期窗口清）。落库剔除；
                    # 每请求现算成本=一次干支查表。
                    kb.set_daily_cache(
                        date_str,
                        bazi={k: v for k, v in result.items()
                              if k != "personal"})
            except Exception:  # noqa: BLE001
                pass
        # R3150b：日签接入 result_ref 快照——照卡聊「今天怎么样」
        # 小满手里是卡面原文（summary/宜忌/贵人），不是泛日运腔。
        # 快照只留内存（2h TTL/LRU）不落库；personal 是请求方生辰
        # 派生字段，stash 前剔除（与落库剔除同口径）。
        result["result_ref"] = _stash_result(
            "daily", {k: v for k, v in result.items() if k != "personal"})
        return result
    except Exception:                                 # 计算失败降级为"平"，不 500
        # R228b：不把 str(exc) 透传给用户——那是 Python 异常原文
        # （"year 10000 is out of range"），给固定中性文案。
        return {"date": date_str, "level": "平", "summary": "今天的运势卡暂时没算出来，稍后再看看～",
                "noble": "—", "do": "—", "dont": "—", "cached": False,
                # R2349l：降级路径同构常驻键（契约探针）
                "lunar": "",
                "festival": [], "lucky": {}, "mercury": {}, "moon": {},
                "venus": {}, "mars": {}, "week_sky": [],
                "outfit": {},
                "daily_card": {},
                "term": {}}


def lunar_convert(y: int, m: int, d: int, leap: bool = False) -> dict:
    """农历 → 公历换算（首页礼物生日输入等轻量入口用）。

    R3232：前端 me 档案/判词链全是公历坐标系——农历生日先在这里
    换成公历再落档，档案不做农历记忆。越界/不存在的农历日抛
    ValidationError → 400 中文人话（lunar_to_solar 的 ValueError
    原文已是中文且自带纠正信息，如「该年闰月是X月」）。
    """
    try:
        s = lunar.lunar_to_solar(y, m, d, bool(leap))
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    return {"solar": s.isoformat(), "year": s.year,
            "month": s.month, "day": s.day}


MODULES = (
    {"id": "bazi", "icon": "🔮", "title": "八字排盘",
     # R229z续23（R11-#14）：widget 描述去术语，与首页卡口径对齐
     "desc": "生日一排 · 大白话解读", "recent": "八字排盘"},
    {"id": "book", "icon": "📜", "title": "古籍读书",
     "desc": "检索 47 部古籍 · 比对注家", "recent": "古籍检索"},
    {"id": "tarot", "icon": "✨", "title": "塔罗占卜",
     "desc": "抽牌看指引 · 解答心中疑问", "recent": "塔罗占卜"},
    {"id": "huangli", "icon": "🌙", "title": "黄历择日",
     "desc": "宜忌一览 · 轻决策", "recent": "黄历查询"},
    {"id": "qiming", "icon": "🌸", "title": "五行起名",
     "desc": "按五行补缺 · 起一个好名字", "recent": "起名"},
    {"id": "taohua", "icon": "🌺", "title": "桃花运",
     "desc": "看看近期桃花走势 🌹", "recent": "桃花"},
    # R229z续23（R11-#9）：🔮 与八字撞图标，六爻用钱币
    {"id": "liuyao", "icon": "🪙", "title": "六爻占卜",
     "desc": "摇卦断事 · 看事情走向", "recent": "六爻"},
    {"id": "hehun", "icon": "💕", "title": "八字合婚",
     "desc": "两人八字合婚 · 看缘分", "recent": "合婚"},
)


def _recent_list(kb) -> list:
    """recent_modules 偏好：写入端是自由键值（可能落进 int/dict/字符串），
    读端只认 list，其余一律当空——不然 widget() 的 `m['id'] in recent`
    对非序列类型抛 TypeError → /api/widget 持久 500。"""
    try:
        v = json.loads(kb.get_pref("recent_modules", "[]") or "[]")
    except (ValueError, TypeError):
        return []
    return v if isinstance(v, list) else []


def widget() -> dict:
    """首页功能卡片数据：各模块图标/标题/描述 + 最近使用标记。"""
    with deps.knowledge() as kb:
        recent = _recent_list(kb)
    modules = [dict(m, recent_used=m["id"] in recent) for m in MODULES]
    return {"modules": modules, "recent": recent}


SHARE_COLORS = {"bazi": "#B8860B", "tarot": "#9D4EDD",
                "book": "#5B8C5A"}


def share(share_type: str, share_id: str) -> dict:
    """分享卡片数据：可截图分享的结果摘要。"""
    today = _today_cn().isoformat()
    # R3307（审-低9）：bazi 分支按数字 id 直读 derived 表——/1..500
    # 挨个试即拖走全部研究笔记原文（可枚举个人数据面），前端从未
    # 调用它。删面比加签名更省：bazi 一律 404。
    if share_type == "bazi":
        raise NotFoundError("这条没找到，可能被清掉了，刷新看看")
    if share_type in ("tarot", "book"):
        # R228r：这两个分享面无后端存档，share_id 原样回显——限长+拒控制字符
        # 守住上限，任意长串/HTML 片段不该被当分享标题直接回显。
        if not share_id or len(share_id) > 80 or not share_id.isprintable():
            raise NotFoundError("这条没找到，可能被清掉了，刷新看看")
        title, content = (("塔罗占卜结果", "塔罗牌阵解读") if share_type == "tarot"
                          else ("读书笔记", "古籍研究笔记"))
        return {"title": title, "subtitle": share_id, "content": content,
                "image_color": SHARE_COLORS[share_type], "created_at": today}
    raise NotFoundError("这个分享类型不认识")


def user_prefs() -> dict:
    with deps.knowledge() as kb:
        return {"theme": kb.get_pref("theme", "cream"),
                "recent": _recent_list(kb),
                "favorites": [dict(r) for r in kb.list_favorites()]}


def clear_user_prefs() -> dict:
    """R3339（审-低）：「忘掉」面此前够不到 user_prefs 表——死写端点
    攒下的键、recent 列表永存。theme 刻意保留（wipe 口径：偏好保留）。"""
    with deps.knowledge() as kb:
        return {"deleted": kb.clear_prefs_except(("theme",))}


def set_user_prefs(payload: dict) -> dict:
    # R228j：自由键值≠无界——键数/键长/值长不设限就是 sqlite 无限写入面。
    payload = payload or {}
    if len(payload) > 64:
        raise ValidationError("存的偏好太多了，先清一批再存")
    items = []
    for k, v in payload.items():
        # R2508（审-P0）：dict 值不属 pydantic str 校验面——孤代理
        # \ud800 能漏到 sqlite 绑定炸 UnicodeEncodeError。键值都剥。
        if isinstance(k, str):
            k = re.sub(r"[\ud800-\udfff]", "", k)
        if not isinstance(k, str) or not k or len(k) > 64:
            raise ValidationError("偏好名太长或为空，换短一点的")
        if isinstance(v, (list, dict)):
            v = json.dumps(v, ensure_ascii=False)
        v = re.sub(r"[\ud800-\udfff]", "", str(v))
        if len(v) > 4000:
            raise ValidationError("这条偏好存不下（太长了）")
        items.append((k, v))
    with deps.knowledge() as kb:
        kb.set_prefs(items)   # 单事务——全部校验过后才落库
    return {"ok": True}


def add_favorite(req) -> dict:
    with deps.knowledge() as kb:
        return {"id": kb.add_favorite(req.type, req.ref_id, req.title),
                "ok": True}


def remove_favorite(fid: int) -> dict:
    with deps.knowledge() as kb:
        # R2516（审-P2-1）：不存在如实 404，不再假成功。
        if not kb.remove_favorite(fid):
            raise NotFoundError("这条收藏没找到，可能已经删掉了。")
    return {"ok": True}


def clear_favorites() -> dict:
    """R2349（R65-P1-2）：清空收藏表，「忘掉我的数据」收口面。"""
    with deps.knowledge() as kb:
        kb.clear_favorites()
    return {"ok": True}


def couple_checkin(req) -> dict:
    """合拍打卡（R3343）：双方各自把打卡日集合推上来，服务端只回交集。

    输入校验全在 CoupleCheckinRequest（pair_id 64hex、member 0|1、
    days≤400 且逐项真实日期）——到这里的都是干净值。"""
    with deps.knowledge() as kb:
        return kb.couple_sync(req.pair_id, req.member, req.days)


def muyu_state() -> dict:
    """敲敲木鱼（R3424/R99）：今天的「全铺子一起敲」共敲数。

    匿名计数器——只按日累计数字，不记任何身份/指纹。`writable`
    显式告诉前端共享写入是否开着：公开演示写闸下不能再把静止
    计数包装成会因敲击增长的“全铺子”现场数。"""
    _t = _today_cn().isoformat()
    with deps.knowledge() as kb:
        return {"date": _t, "today": kb.counter_get("muyu:" + _t),
                "writable": deps.public_writes_open()}


def muyu_knock(n: int) -> dict:
    """敲一下：把 n 记进今天的共敲数并返回新值。n 在 schema 已收 1..500。"""
    _t = _today_cn().isoformat()
    with deps.knowledge() as kb:
        return {"date": _t, "today": kb.counter_add("muyu:" + _t, n)}


def external_news() -> dict:
    """外部资讯通道：抓预置 RSS/Atom 源。不落库、不写 history。"最新消息"
    是即时信息，与古籍语料 Source 层严格隔离。单源失败自动降级。"""
    # R229x（R7 #14）：这是全应用唯一外呼面——BOOKS_EXTERNAL_DISABLE=1
    # 给「彻底离线」姿态一个开关（BOOKS_LLM_DISABLE 只管 LLM 层）。
    if os.getenv("BOOKS_EXTERNAL_DISABLE", "").strip().lower() in (
            "1", "on", "true", "yes"):
        return {"fetched_at": None,
                "sources": [], "error": "外面的资讯今天歇着",
                "disabled": True}
    try:
        # R4938（外部评测）：fetch_sources 附带 proxy 字段（回环代理
        # 地址）——内部部署细节不经 API 外泄，出界剥掉。
        out = external_feed.fetch_sources(max_sources=6)
        out.pop("proxy", None)
        return out
    except Exception:
        # R229n（R6-#13）：异常原文不外泄——与 external_fortune 同纪律。
        return {"fetched_at": None,
                "sources": [], "error": "外面的消息暂时没拿到，稍后再看"}


def external_fortune() -> dict:
    """外部资讯的运势风格包装（预留面，daily 未接入，前端零调用，R85-P2-8 登记）。"""
    if os.getenv("BOOKS_EXTERNAL_DISABLE", "").strip().lower() in (
            "1", "on", "true", "yes"):
        return {"date": None, "ok": False, "items": [],
                "summary": "外面的资讯今天歇着", "disabled": True}
    try:
        return external_feed.fortune_wrap(external_feed.fetch_sources(max_sources=4))
    except Exception:
        # R228e：异常原文不抛给用户（ConnectionError/timeout 是英文堆栈串）。
        return {"date": None, "ok": False, "items": [],
                "summary": "外面的消息暂时没拿到，稍后再看"}


def health() -> dict:
    """健康检查：解读引擎恒可用（确定性规则，无 LLM、无网络、无 key）。"""
    return {"ok": True, "engine": interpreter.configured_model(),
            "index": os.path.exists(deps.CORPUS_DB)}


# C-003：交叉引用辅助函数
#
# R220b 修 P0（太阳星座算错）：这几个函数原本用 `daily_horoscope(b.day)` 的
# `today_sign` 当用户的太阳星座——那是"今天哪一宫当值"（日支查表），不是本命
# 星座。实测 2005-06-06 生（真实双子）被告知"你的太阳星座是金牛"，且 06-06/07/
# 08/09 出生的人分别得到金牛/白羊/双鱼/水瓶（太阳星座一个月内本应稳定）。
# 现改用 `xingzuo.sun_sign(月, 日)` 按出生月日判定，并把"今日运势"与"本命星座"
# 两件事在文案里分开说，不再混为一谈。
@functools.lru_cache(maxsize=4)
def _today_horoscope_cached(iso_day: str) -> dict:
    """按日期键缓存的值宫卡：当日结果恒定，跨午夜自动换键失效。"""
    from datetime import date as _date

    from guji.xingzuo import daily_horoscope
    try:
        _t = _date.fromisoformat(iso_day)
        b = bazi_compute(_t.year, _t.month, _t.day, 12, "男")
        return daily_horoscope(b.day)
    except Exception:
        return {}


def _today_horoscope(iso_day: str | None = None) -> dict:
    """今天的值宫卡（用于"今日运势"侧）。失败返回 {}。"""
    # R228b：原来每请求重算当日八字（~23ms，占 bazi() 三成）——进程内
    # memo。浅拷贝返回防调用方改写缓存对象。
    # R230m：iso_day 让「今日值宫」可锚到客户端本地日（缺省服务器日）。
    return dict(_today_horoscope_cached(iso_day or _today_cn().isoformat()))


def _cross_ref_bazi(b, gender: str, month: int = 0, day: int = 0,
                    today_iso: str | None = None,
                    year: int | None = None,
                    hour: int | None = None) -> dict:
    """八字结果页 → 你的太阳星座 + 今天的运势侧重。

    month/day 是**出生**月日（太阳星座的唯一依据）。缺省 0 时降级为只给
    今日值宫，不再瞎猜本命星座。R3308：year/hour 透传节气精判。
    """
    from guji.xingzuo import sun_sign_profile
    try:
        prof = sun_sign_profile(month, day, year=year, hour=hour) \
            if month and day else {}
        today = _today_horoscope(today_iso)
        sign = prof.get("sign", "")
        today_sign = today.get("today_sign", "")
        note = today.get("today_note", "")
        # 一句话只说一件事：本命座的长处 + 今天当值宫的节奏。两者撞车时
        # （旧文案"你是双子座…今天的整体节奏：节奏放慢一点"读起来自相矛盾）
        # 明确标出"今天是 X 宫的日子"，让用户知道这是两个不同维度。
        if sign and today_sign and note:
            if sign == today_sign:
                msg = f"你是{sign}座，今天正好轮到你当班：{note}"
            else:
                # R229z续23（R11-#36）：「X宫的日子」术语 → 当班
                msg = f"你是{sign}座（{prof.get('love', '')}）；今天是{today_sign}座当班的日子：{note}"
        elif sign:
            msg = f"你是{sign}座，{prof.get('love', '')}"
        elif today_sign and note:
            msg = f"今天是{today_sign}座当班的日子：{note}"
        else:
            return {}
        # R230k（R23-P3-7）：zodiac_love/career/wealth/today_sign/today_note
        # 五个子字段零消费者（前端只读 .message，selftest 也只钉 message）——
        # 删，载荷不再白胖；message 拼装已在上方完成不受影响。
        return {
            "zodiac_sign": sign,
            "message": msg,
        }
    except Exception:
        return {}


def _cross_ref_hehun(ba, bb, a_md: tuple = (), b_md: tuple = ()) -> dict:
    """合婚结果页 → 双方太阳星座配对。

    a_md/b_md = (出生月, 出生日) 或 R3308 后的 (年, 月, 日[, 时辰])。"""
    from guji.xingzuo import sun_sign
    try:
        # R3308：3/4 元组带年（+时辰）走节气精判；2 元组旧调用保持粗判。
        def _sg(md: tuple) -> str:
            if len(md) >= 3:
                h = md[3] if len(md) > 3 else None
                return sun_sign(md[1], md[2], year=md[0], hour=h)
            if len(md) == 2:
                return sun_sign(*md)
            return ""
        sa = _sg(a_md)
        sb = _sg(b_md)
        if not (sa and sb):
            return {}
        # R2349s（R84-P1-11）：全宇宙 66 对异座组合只有 2 个模板——按
        # 四象给差异化口径，同象/异象不同说法。
        _ELEM = {"白羊": "火", "狮子": "火", "射手": "火",
                 "金牛": "土", "处女": "土", "摩羯": "土",
                 "双子": "风", "天秤": "风", "水瓶": "风",
                 "巨蟹": "水", "天蝎": "水", "双鱼": "水"}
        if sa == sb:
            _pool = [f"都是{sa}座，同款脾气：合得来的时候特别合，别较劲就行。",
                     f"两个{sa}座照镜子：优点是翻倍的，毛病也是翻倍的。",
                     "同座同频，很多话不用解释，偶尔也要给对方留点新鲜感。"]
            tip = _pool[hash((a_md, b_md)) % len(_pool)]
        elif _ELEM.get(sa) == _ELEM.get(sb):
            tip = (f"{sa}座配{sb}座，同象（{_ELEM.get(sa)}象）同频。"
                   "底层节奏天然合拍，剩下就看谁更有趣了。")
        elif {_ELEM.get(sa), _ELEM.get(sb)} in ({"火", "风"}, {"土", "水"}):
            tip = (f"{sa}座配{sb}座，风火相煽/土水相养的路数。"
                   "能量是互相喂的，搭好了很旺。")
        elif frozenset({_ELEM.get(sa), _ELEM.get(sb)}) in _SIGN_HARD:
            # R3106（specs/010）：相冲象组与 xzmatch 同口径——报具体
            # 吵点+处方，不再吃「快慢互补」通用池（66 对 3 模板实测）。
            _hh = {frozenset({"火", "水"}):
                       "一个急着冲、一个先要情绪被接住，最容易吵在"
                       "「你不懂我」；急的先回应感受，慢的直接说要什么。",
                   frozenset({"风", "土"}):
                       "一个要变化、一个要落地，吵的点在「靠不靠谱」；"
                       "大事听土象定盘，小事随风象兴头。"}
            tip = (f"{sa}座配{sb}座，"
                   + _hh[frozenset({_ELEM.get(sa), _ELEM.get(sb)})])
        else:
            _pool = [f"{sa}座配{sb}座，节奏不一样反而互补，谁先开口谁占便宜。",
                     f"{sa}座配{sb}座，一个快一个慢：慢的那个决定走多远。",
                     f"{sa}座配{sb}座，频道不同但可以互译：愿意翻译就是爱。"]
            tip = _pool[hash((a_md, b_md)) % len(_pool)]
        return {
            "zodiac_a": sa,
            "zodiac_b": sb,
            "message": f"你们是{sa}座和{sb}座。{tip}",
        }
    except Exception:
        return {}


def _parse_iso_date(date_str: str) -> "date":
    """YYYY-MM-DD 边界即拒（R228p 统一三处口径）。

    此前 huangli 手写 split('-')、daily/xingzuo 各写一遍
    fromisoformat+年份界——同一约束三套实现。统一在这里。"""
    # R2355（R111-P2-7）：先查年份界再查日内有效性——「2101-02-30」
    # 此前报「这一天不存在」，其实问题是年份越界。
    _ym = re.match(r"^(\d{4})-\d{1,2}-\d{1,2}$", date_str or "")
    if _ym and not (YEAR_LO <= int(_ym.group(1)) <= YEAR_HI):
        raise ValidationError(
            f"年份须在 {YEAR_LO}-{YEAR_HI}，收到 {_ym.group(1)}")
    try:
        parsed = date.fromisoformat(date_str)
    except ValueError:
        # R230t（R33-P3-11）：2026-02-31 这种「格式对但日子不存在」
        # 此前被报成「格式不对」——文案误导。分开说。
        _msg = (f"这一天不存在，收到 {date_str}"
                if re.match(r"^\d{4}-\d{1,2}-\d{1,2}$", date_str or "")
                else "日期格式没看懂，照着 2026-01-01 这样填试试")
        raise ValidationError(_msg) from None
    # R2506（审-F3）：Py3.11+ fromisoformat 放宽收 20260101、
    # 2026-W01-1 等非规范形——与 schemas._iso_canonical 同口径，
    # isoformat 往返只放 YYYY-MM-DD（GET 与 POST 契约对齐）。
    if parsed.isoformat() != date_str:
        raise ValidationError(
            "日期格式没看懂，照着 2026-01-01 这样填试试")
    if not (YEAR_LO <= parsed.year <= YEAR_HI):
        raise ValidationError(
            f"年份须在 {YEAR_LO}-{YEAR_HI}，收到 {parsed.year}")
    return parsed


def _cross_ref_huangli(date_str: str, today_str: str | None = None) -> dict:
    """黄历结果页 → 今天的星座值宫（这一处本来就该用"今日"，逻辑成立）。"""
    from guji.xingzuo import daily_horoscope
    try:
        from datetime import date as _date
        d = _date.fromisoformat(date_str) if date_str else _today_cn()
        b = bazi_compute(d.year, d.month, d.day, 12, "男")
        h = daily_horoscope(b.day)
        sign = h.get("today_sign", "")
        note = h.get("today_note", "")
        if not (sign and note):
            return {}
        # R228p：用户翻的是查询日，不一定是今天——文案跟着说"那天"。
        # R2349k（R72-B3）：「今天」的锚用客户端日（today 参数）——
        # UTC 服务器日 0-8 点比中国用户慢半天，那时候翻今天会被说「那天」。
        try:
            _today = (_date.fromisoformat(today_str)
                      if today_str else _today_cn())
        except (ValueError, TypeError):
            _today = _today_cn()
        _when = "今天" if d == _today else "那天"
        # R166：note 池本身不再带「今日」——日期语境由“今天/那天”承担；
        # 用逗号连接，避免「当班：宜…」双冒号模板感。
        return {
            "zodiac_sign": sign,
            "zodiac_note": note,
            # R233g（R44-P2-9）：与前端「X座当班」口径统一——「值宫」
            # 是生造术语，读屏/年轻用户都读不顺。
            "message": f"{_when}轮到{sign}座当班，{note}",
        }
    except Exception:
        return {}


def _cross_ref_taohua(month: int, day: int, strength: str = "",
                      year: int | None = None,
                      hour: int | None = None) -> dict:
    """桃花结果页 → 星座桃花信号，与八字强度叠加判断。
    R3308：year/hour 透传节气精判。"""
    from guji.xingzuo import sun_sign_profile
    try:
        prof = sun_sign_profile(month, day, year=year, hour=hour)
        if not prof:
            return {}
        sign, love = prof["sign"], prof.get("love", "")
        # R224b 修（审查轨 R221a 抓到）：这里原写 `high`/`low`，但 taohua.py:92-96
        # 产出的实际值是 **strong / mid / weak** → 两个分支永远不命中，
        # 所有强度都掉进 else，"信号叠加"逻辑从 R220b 起从未生效过。
        # 教训：分支值必须回源码核对枚举，不能凭语感写。
        if strength == "strong":
            head = f"{sign}座今天也在桃花档上，两边信号叠一起了"
        elif strength == "weak":
            head = f"八字这边桃花偏淡，但{sign}座的优势还在"
        else:                                  # mid（或未知值）走中性分支
            head = f"{sign}座这边给的建议是"
        return {
            "zodiac_sign": sign,
            "zodiac_love": love,
            "message": f"{head}：{love}",
        }
    except Exception:
        return {}


def _signal_relation(a_dir: str, b_dir: str, a_name: str) -> str:
    """两个信号方向的真实比较 → 一句可操作的关系判断。

    R226b：塔罗/六爻的"两信号关系"原先只看自己那一侧，等于没比较
    （审查轨 R222a 点名）。这里把 a（牌面/卦象）与 b（今日值宫）的
    forward/hold/observe/mixed 做真实比对，冲突时给缓冲方案而不是含糊其辞。
    a_name 用于文案主语（"牌面"／"卦象"）。
    """
    if not b_dir:                       # 值宫方向缺失 → 只说自己那一侧
        return "先按自己的节奏来"
    if a_dir == "mixed":
        return {"forward": "牌面没给死结论；状态合适的话，可以先往前推一小步",
                "hold": "牌面没给死结论，今天可以先缓一缓",
                "observe": "两边都没催你做决定，今天可以先放一放"}[b_dir] \
            if a_name == "牌面" else \
            {"forward": "卦里没大动静；状态合适的话，可以先往前推一小步",
             "hold": "卦里没大动静，今天可以先稳住",
             "observe": "两边都没催你决定，今天先看看"}[b_dir]
    # 注意：外层文案已经写了「{a_name}这边{...}」，所以这里**不要再重复
    # a_name**，也不要再用破折号（否则出现"…—和今天是一个方向，牌面也在
    # 推你—想做就做"这种三连破折号 + 主语重复）。只回一句短判断。
    if a_dir == b_dir:                  # 同调：最强的一档，直接鼓励
        if a_dir == "forward":
            return "和今天是一个方向，想做就做"
        return "和今天一样都说慢着来，稳住就对了"
    if b_dir == "observe":              # 值宫本身偏观望
        return ("今天更适合先感受再动，"
                + ("那就把想做的事拆小一点起步" if a_dir == "forward"
                   else "顺势歇一天也不亏"))
    # 真冲突（forward × hold）：给缓冲方案，不含糊
    if a_dir == "forward" and b_dir == "hold":
        return "跟今天的慢节奏有点拧，挑一件最小的事试试水就好"
    return "今天倒是能推一把，那就只做有把握的那一步"


def _cross_ref_tarot(cards: list[dict],
                     today_iso: str | None = None) -> dict:
    """塔罗结果页 → 今天的星座值宫 × 牌面正逆方向是否同调。

    塔罗没有出生日期可用（不要求用户填生日），所以这里**只能**引"今天"，
    不能编造本命星座——这是与八字/桃花/起名那几处的关键区别。
    """
    from guji.xingzuo import sign_direction
    try:
        today = _today_horoscope(today_iso)
        sign = today.get("today_sign", "")
        note = today.get("today_note", "")
        if not (sign and note and cards):
            return {}
        _up = sum(1 for c in cards if c.get("upright"))
        _total = len(cards)
        # R15：星座联动与 hook/深读/warm 同一方向口径——重牌与吃力正位
        # 先按「慢/照顾」归入 hold，再看 0.6/0.4 正逆比例，不再另用 0.5 阈值。
        _heavy = any(c.get("name") in voice._TAROT_HEAVY for c in cards)
        _hard_n = sum(
            1 for c in cards if c.get("upright")
            and (c.get("upright_kw") or "").split("·")[0] in voice._TAROT_HARD_UP)
        if _heavy or _hard_n >= 2:
            tarot_dir = "care" if _heavy else "hard"
            card_dir = "hold"
            card_side = ("有分量重的牌，先照顾好自己慢一慢" if _heavy
                         else "好几张牌都在使劲，先卸担子别赶路")
        else:
            _ratio = (_up / _total) if _total else 0
            card_dir = ("mixed" if _ratio > 0.6 and _hard_n == 1
                        else "forward" if _ratio > 0.6
                        else "hold" if _ratio < 0.4 else "mixed")
            tarot_dir = card_dir
            if _total == 1:
                # R24：单牌不说「多数/各半」——一张牌没有比例可言。
                _one = cards[0] if cards else {}
                card_side = ("这张是逆位，提示先别急" if not _one.get("upright")
                             else "这张牌不轻，先顺着它的提醒慢一点" if _hard_n == 1
                             else "这张是正位，可以试着往前走")
            else:
                card_side = {"forward": "多数正位，是往前走的信号",
                             "hold": "偏逆位，提示先别急",
                             "mixed": "正逆各半"}[card_dir]
        relation = _signal_relation(card_dir, sign_direction(sign), "牌面")
        # R2500（R144-P2-1）：note 末尾无句号时与「牌面这边」直接粘连
        # 成跑连句（实屏「…脑子才转牌面这边偏逆位…」）——分隔符归一化。
        _note = note.rstrip("。！？…；") + "；" if note else ""
        return {
            "today_sign": sign,
            "today_note": note,
            "today_direction": sign_direction(sign),
            "card_direction": card_dir,
            "tarot_direction": tarot_dir,
            "upright_count": _up,
            "total": _total,
            "message": f"今天{sign}宫：{_note}牌面这边{card_side}，{relation}。",
        }
    except Exception:
        return {}


def _cross_ref_liuyao(moving_lines: list | tuple,
                      today_iso: str | None = None) -> dict:
    """六爻结果页 → 今天的星座值宫 × 动爻多寡（变数大小）是否同调。

    同塔罗：六爻不收生日，只能引"今天"。
    """
    from guji.xingzuo import sign_direction
    try:
        today = _today_horoscope(today_iso)
        sign = today.get("today_sign", "")
        note = today.get("today_note", "")
        if not (sign and note):
            return {}
        _n = len(moving_lines or ())
        # R226b：同塔罗——原 relation 只看动爻数，与"今天"无关（审查轨点名）。
        # 动爻多 = 局面在变（宜观望 observe）；无动爻 = 局面稳（宜守 hold）；
        # 1-2 个动爻 = 小步可动（forward）。再与值宫方向做真实比较。
        if _n >= 3:
            gua_side = f"有 {_n} 个动爻，变数不小"
            gua_dir = "observe"
        elif _n == 0:
            gua_side = "一个动爻都没有，局面挺稳"
            gua_dir = "hold"
        else:
            gua_side = f"有 {_n} 个动爻，小范围有变化"
            gua_dir = "forward"
        relation = _signal_relation(gua_dir, sign_direction(sign), "卦象")
        return {
            "today_sign": sign,
            "today_note": note,
            "today_direction": sign_direction(sign),
            "gua_direction": gua_dir,
            "moving_count": _n,
            "message": f"今天{sign}宫：{note}卦里{gua_side}，{relation}。",
        }
    except Exception:
        return {}


def _cross_ref_qiming(month: int, day: int,
                      year: int | None = None,
                      hour: int | None = None) -> dict:
    """起名结果页 → 太阳星座气质，给挑名字的参考角度。
    R3340（审-P1）：year/hour 透传节气精判（与 bazi/taohua 同口径）。"""
    from guji.xingzuo import sun_sign_profile
    try:
        prof = sun_sign_profile(month, day, year=year, hour=hour)
        if not prof:
            return {}
        sign = prof["sign"]
        return {
            "zodiac_sign": sign,
            "message": f"{sign}座的气质是「{prof.get('note', '')}」"
                       f"挑名字时可以往这个感觉上靠。",
        }
    except Exception:
        return {}
