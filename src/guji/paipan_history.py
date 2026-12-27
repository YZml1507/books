# -*- coding: utf-8 -*-
"""guji/paipan_history.py — 排盘历史台账（2026-08-28 新增，独立轻量库）。

背景：R219b 曾整体删除「我的解读」历史（用户裁决：不记录、费内存）。
本次按当前用户需求以**独立新库**重建排盘台账，与旧 history.db（遗留存档，
已停用）物理隔离，命名全部带 paipan_ 前缀，互不影响。

设计约束（.cluster/plan.md C1）：
  * 写入绝不影响 /api/bazi 主响应：后台线程 + 静默失败（log 即可）；
  * BOOKS_PAIPAN_HISTORY_DISABLE=1 时整体关闭（不写不查）；
  * 每操作短连接（sqlite3 默认线程隔离，免锁烦恼）；
  * 算法层零依赖：本模块只认识 dict / json 字符串。
"""
from __future__ import annotations

import contextlib
import contextvars
import glob
import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

def _honest_hour_render(render: str, hour_known) -> str:
    """时辰未知的快照摘要不外露占位午时；保留原排版的其余部分。"""
    # SQLite json_extract 把 JSON false 读成 0，不能只用 `is not False`。
    if hour_known not in (False, 0):
        return render or ""
    m = re.match(r"^(\S+\s+\S+\s+\S+\s+)\S+时(.*)$", render or "")
    return (m.group(1) + "时辰未知" + m.group(2)) if m else (render or "")


# PyInstaller frozen 兼容：与 web/deps.py 同口径——先查 exe 父目录有无
# data/index（data/ 在项目根的标准摆放），找不到才退 exe 同目录。
# R230n（R26-P3）：此前本模块只认 exe 同目录，和 deps 的父目录探测
# 分叉——同一 exe 会出现两套 data 根。
if getattr(__import__("sys"), "frozen", False):
    _exe_dir = os.path.dirname(__import__("sys").executable)
    _parent = os.path.dirname(_exe_dir)
    _ROOT = (_parent if os.path.isdir(os.path.join(_parent, "data", "index"))
             else _exe_dir)
else:
    _ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB_PATH = os.path.join(_ROOT, "data", "paipan_history.db")

_log_lock = threading.Lock()


def _log(msg: str) -> None:
    """轻量日志（复用 logs/ 目录，失败静默）。"""
    try:
        with _log_lock:
            log_path = os.path.join(_ROOT, "logs", "paipan_history.log")
            # R228j：原 makedirs 建的是 data/ 而 open 的是 logs/——fresh clone
            # 无 logs/ 时 open 抛错被吞，日志从未落盘（打包启动路径的
            # web_launcher.py 恰好先建了 logs/ 才掩盖此 bug）。
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
            # R229n（R6-#10）：追加写无轮转会长成无底洞——超 256KB 只留
            # 尾部 64KB（低频写路径，简单截断即可，不引 RotatingFileHandler）。
            try:
                if (os.path.exists(log_path)
                        and os.path.getsize(log_path) > 256 * 1024):
                    with open(log_path, "rb") as fr:
                        fr.seek(-64 * 1024, os.SEEK_END)
                        tail = fr.read()
                    with open(log_path, "wb") as fw:
                        fw.write(tail)
            except OSError:
                pass
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')} {msg}\n")
    except OSError:
        pass


def disabled() -> bool:
    # R2349w（R93-P1-1）：此前不带 strip().lower()——CI/Windows 环境
    # 变量框贴个 "TRUE"/" 1" 就静默不关，与 BOOKS_LLM_DISABLE 等其余
    # 开关的三套解析不一致。对齐统一口径。
    return os.getenv("BOOKS_PAIPAN_HISTORY_DISABLE", "").strip().lower() in         ("1", "on", "true", "yes")


_ddl_lock = threading.Lock()
_write_lock = threading.Lock()   # R228b：串行化写入，削并发写锁竞争
_WIPE_GEN = 0   # R2349q：clear_all 代次——wipe 前入队的异步写一律作废
KEEP_MAX = 500                   # R228j：排盘历史滚动上限
# R2509（审-P1-1）：在途写线程上限——超出即丢弃（台账 best-effort，
# 不为记历史拖垮排盘）。32 ≈ 正常点击永远碰不到、洪峰可吸收。
_SAVE_SLOTS = threading.BoundedSemaphore(32)


_DDL = """CREATE TABLE IF NOT EXISTS records(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    name TEXT,
    question TEXT,
    req_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'bazi',
    /* R26（用户裁决「登录哪个账户就应该显示哪个账户里面的排盘历史」）：
       台账此前无账号维度——所有登录用户看到同一份。加 owner 列，
       空串=账号体系上线前的存量行，不归属任何账户，按归属过滤后自然
       不可见（不删数据，只是不再冒名显示给别人）。 */
    owner TEXT NOT NULL DEFAULT '')"""


def _quarantine() -> None:
    """R228l：db 损坏自恢复——把坏文件挪到 .corrupt-<ts> 留档，
    下次连接开新库。功能降级为空历史，而不是永久 500。

    R230i（R21-P2-2）：时间戳带毫秒防同秒两次事件互相覆盖；留档
    只留最新 5 份，不无限攒。"""
    if not os.path.exists(DB_PATH):
        return
    qua = (DB_PATH + ".corrupt-" +
           datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d-%H%M%S-%f")[:21])
    # R230t（R31-P2-8）：exists 之后 replace 之前文件被别处挪走是真实
    # 竞态——FileNotFoundError 不该冒成 500，直接让第二轮开新库。
    try:
        os.replace(DB_PATH, qua)
    except FileNotFoundError:
        return
    _log("WARN paipan_history db 损坏，已挪至 %s" % qua)
    try:
        olds = sorted(glob.glob(DB_PATH + ".corrupt-*"))
        for f in olds[:-5]:
            os.remove(f)
    except Exception:
        pass


_OWNER = contextvars.ContextVar("books_paipan_owner", default="")


def _norm_owner(nick) -> str:
    "R26：归属标识归一——大小写不敏感、去空白、限长，防注入/脏值。"
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fa5_-]", "",
                  str(nick or ""))[:40].strip().lower()


def set_owner(nick) -> None:
    "R26：请求级归属——由 web/app.py 的中间件在每请求入口设入。"
    _OWNER.set(_norm_owner(nick))


def current_owner() -> str:
    return _OWNER.get()


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    for attempt in range(2):
        conn = None
        try:
            conn = sqlite3.connect(DB_PATH, timeout=5)
            conn.execute("PRAGMA busy_timeout=5000")  # R228b：写锁等待而非秒抛
            # R3262：删档后的空闲页自动回收，防止 .db 文件假性膨胀
            # （实测 0 行曾占 23 MB）。auto_vacuum 在 VACUUM 后生效。
            try:
                conn.execute("PRAGMA auto_vacuum = FULL")
            except sqlite3.DatabaseError:
                pass
            # R230t（R31-P2-7）：WAL——排盘页与历史页并发读写不再互斥；
            # 与 knowledge.db 同纪律。只读文件上写 PRAGMA 会抛——降级继续。
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
            # 轻量完整性探针：connect 成功不代表页可解析，真读一行才暴露损坏
            conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
            # R230i（R21-P1-5）：运行中被换成「合法但无 records 的库」
            # 时 _ddl_done .once 缓存让全端点永久 503——每次连接验表存在，
            # 缺表当场补建；也顺带吞掉「老库缺列」漂移（ensure 补列）。
            has = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='records'").fetchone()
            if not has:
                with _ddl_lock:
                    conn.execute(_DDL)
                    conn.commit()
            # R2525（审-DB-P3-9）：补列收进 _ddl_lock 且逐列容错——
            # 两个并发首连接同抢补同一列时，后者 duplicate-column
            # OperationalError 冒成一次性 503（下请求自愈，但不必挨）。
            with _ddl_lock:
                _ensure_columns(conn)
            return conn
        except sqlite3.OperationalError:
            # R230i（R21-P0-3）：「database is locked」/只读是
            # OperationalError 不是损坏——此前被 DatabaseError 粗粒度
            # 当成坏库把 917KB 真库挪成 .corrupt-*。锁冒成 503 就好，
            # 不许搬库。
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass
            raise
        except sqlite3.DatabaseError:
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass
            if attempt == 0:
                _quarantine()   # 损坏文件挪走，第二轮开新库
            else:
                raise
    raise AssertionError("unreachable")


# R230i（R21-P0-1 同款）：老库缺列自愈——pre-git 版本的 records 可能
# 缺后加的列；PRAGMA table_info 查缺失、ALTER TABLE ADD COLUMN 补上。
_RECORDS_COLS = {
    "ts": "TEXT NOT NULL DEFAULT ''",
    "name": "TEXT",
    "question": "TEXT",
    "req_json": "TEXT NOT NULL DEFAULT '{}'",
    "result_json": "TEXT NOT NULL DEFAULT '{}'",
    # R26：归属列——CREATE TABLE IF NOT EXISTS 不给存量表补列，
    # 走 _RECORDS_COLS 让 _ensure_columns 下次连接时 ALTER 上。
    "owner": "TEXT NOT NULL DEFAULT ''",
    # R230z（R36-P1-1）：品类列——历史台账不再只收八字。桃花/合婚/塔罗/
    # 六爻/起名同写一张表，老库经 _ensure_columns 补列（默认 'bazi'，存量
    # 行语义正确，无需回填）。
    "type": "TEXT NOT NULL DEFAULT 'bazi'",
}


def _ensure_columns(conn: sqlite3.Connection) -> None:
    have = {r[1] for r in conn.execute("PRAGMA table_info(records)")}
    for col, ddl in _RECORDS_COLS.items():
        if col not in have:
            try:
                conn.execute(
                    f"ALTER TABLE records ADD COLUMN {col} {ddl}")
            except sqlite3.DatabaseError:
                # R2525：竞态/漂移下补列失败吞掉——下一连接会重试
                #（_ddl_lock 已把常规竞态收窄，这里兜底层错误）。
                pass
    conn.commit()


# R3018（#17b）：敏感问题剥名后的中性回落标签——不含披露文本。
_RTYPE_LABEL = {"bazi": "八字排盘", "taohua": "桃花运势", "hehun": "合婚",
                "tarot": "塔罗抽牌", "liuyao": "六爻起卦", "qiming": "五行起名",
                "dream": "解梦"}


def _name_summary(req: dict) -> str:
    """人话摘要：「1990-05-15 午时 女」；农历输入标注「农历」。

    前端契约：hour 缺失/非法时显示「时辰未知」；农历带 (农历) 后缀，
    闰月再补「闰X月」。
    """
    try:
        hour = int(req.get("hour"))
        hour = hour if 0 <= hour <= 23 else None
    except (TypeError, ValueError):
        hour = None
    _SC = ("子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥")
    shichen = f"{_SC[(hour + 1) // 2 % 12]}时" if hour is not None else "时辰未知"
    cal = f"（农历{'闰' if req.get('lunar_leap') else ''}）" \
        if req.get("calendar_type") == "lunar" else ""
    _g = req.get("gender")
    gender = "男" if _g == "男" else ("女" if _g == "女" else "性别未填")
    return f"{req.get('year')}-{req.get('month'):02d}-{req.get('day'):02d} {shichen} {gender}{cal}"


def save_async(req_dict: dict, result_dict: dict, rtype: str = "bazi",
               owner: str | None = None,
               name: str | None = None) -> None:
    """排盘成功后异步落一条记录。永不抛错、永不阻塞调用方。

    R230z（R36-P1-1）：rtype 标记品类（bazi/taohua/hehun/tarot/liuyao/
    qiming），name 允许调用方覆盖摘要（合婚双人/塔罗张数等非生辰形）。"""
    if disabled():
        return
    # R2509（审-P1-2）：演示/公开模式（BOOKS_WRITE_DISABLE）下六个
    # 排盘端点照样把访客的生日/姓名/问题写进共享台账——操作者以为
    # 写面全关，实际 PII 持续落库且全员可枚举。台账属「用户私域
    # 数据」，公开模式下本就不该聚合。
    try:
        from web import deps as _deps
        if not _deps.public_writes_open():
            return
    except Exception:  # noqa: BLE001 — web 层缺席（CLI 直调）时放行
        pass
    # R2509（审-P1-1）：每成功响应裸 spawn 一条线程——无鉴权端点被刷
    # 时线程/内存（每条闭包钉住完整 result_dict）无界膨胀，耗尽后
    # Thread.start() 在 services 里炸成 500 风暴。上限信号量：慢者
    # 排队、溢者丢弃（台账本就 best-effort），写不崩响应。
    if not _SAVE_SLOTS.acquire(blocking=False):
        _log("save dropped: backlog full")
        return
    # R2349q（ui_smoke history.wipe 实测）：排盘响应已返回、台账写线程
    # R26：归属在入队时捕获——后台写线程不在请求上下文里，晚取会拿到
    # 空串把这条记录写成无主行。显式 owner 优先，否则取请求级。
    _own = _norm_owner(owner) if owner is not None else current_owner()
    # 仍在排队——wipe 的 DELETE 先落地、在途 INSERT 后落地 → 清空后
    # 鬼行复活。代次闸：wipe 抬 _WIPE_GEN，在代次切换前入队的写一律作废。
    _gen = _WIPE_GEN

    def _work():
        try:
            # R3018（真修#17b）：危机/敏感问题不落台账足迹——历史列表
            # 的 name/question 列会回显披露（同 R2997 问一嘴纪律）：
            # req_json 与 question 列里的原问题清掉；调用方把原问题
            # 拼进 name（六爻「六爻 · <问题>」/塔罗裸问题）时整串含
            # 敏感词——换 None 让 _name_summary 回落生辰摘要。
            _rq = dict(req_dict)
            _res = result_dict
            _nm = name
            try:
                from guji.llm_polish import _is_crisis, _is_sensitive
                _qv = _rq.get("question")
                if isinstance(_qv, str) and _qv and \
                        (_is_crisis(_qv) or _is_sensitive(_qv)):
                    _rq["question"] = None
                    if isinstance(_nm, str) and \
                            (_is_crisis(_nm) or _is_sensitive(_nm)):
                        _nm = None
                    # result 顶层 question 是纯回显冗余键（前端钩子用），
                    # 剥掉防导出备份带走披露；解释节「针对」标题属回放
                    # 工件本身，不剥（剥了存档失真）。
                    if isinstance(_res, dict) and "question" in _res:
                        _res = {k: v for k, v in _res.items()
                                if k != "question"}
                    # R3265（R3247-P1-2）：dream 结果的 echo 是同型回显
                    # 冗余键（=req.text[:120] 原文）——只剥 question 时它
                    # 照样进台账+导出备份带走敏感梦原文；同列剥除。
                    if isinstance(_res, dict) and "echo" in _res:
                        _res = {k: v for k, v in _res.items()
                                if k != "echo"}
                    # R3070（巡#487）：「针对「<q>」」节标题同样嵌原问题——
                    # 落库存档+导出备份照样带走披露（实测 export 仍含
                    # 「被父母打了」）。敏感问句的标题文本换中性代词，
                    # 工件结构不失真；深拷贝防污染已发的实时响应。
                    if isinstance(_res, dict):
                        _interp = _res.get("interpretation")
                        if isinstance(_interp, dict):
                            import copy as _cp
                            _it = _cp.deepcopy(_interp)
                            for _s in _it.get("sections") or []:
                                _t = _s.get("title")
                                if isinstance(_t, str) and _qv in _t:
                                    _s["title"] = _t.replace(
                                        _qv, "这个问题")
                            _res = {**_res, "interpretation": _it}
            except Exception:
                pass   # 安全判定缺席不挡台账主路
            # R3265（R3247-P2）：梦文本私密级天然最高——「梦见我死了」
            # 这类非敏感词的吓人/私密梦也不该躺历史列表的 question 列。
            # dream 型统一不落原文（列表行有 解梦·象征名 可读；危机/敏感
            # 判定在上面已先读过 _qv，不丢足迹保护）。
            # R3307（审-高1）：result_json.echo 同型回显——非敏感梦
            # 原文前 120 字此前照常落库→详情/导出/镜像全带走；dream
            # 型连 echo 也一律剥（与 req.question 同纪律）。
            if rtype == "dream":
                _rq["question"] = None
                if isinstance(_res, dict) and "echo" in _res:
                    _res = {k: v for k, v in _res.items()
                            if k != "echo"}
            row_req = json.dumps(_rq, ensure_ascii=False)
            row_res = json.dumps(_res, ensure_ascii=False)
            row_name = _nm
            if not row_name:
                try:
                    row_name = _name_summary(_rq)
                except Exception:
                    # 六爻/塔罗等无生辰 req 被剥名后——摘要拼不出，
                    # 给品类中性标签而不是丢行（台账不该因脱敏丢记录）。
                    row_name = _RTYPE_LABEL.get(rtype, "排盘记录")
            question = (_rq.get("question") or None)
            # R2349w（R93-P2-15）：与旧 history.py 的 UTC+8 口径对齐——
            # 此前裸服务器本地时，非 +8 部署下历史时间戳漂移。
            ts = datetime.now(timezone(timedelta(hours=8))).isoformat(
                timespec="seconds")
            # closing() 只负责关连接，无隐式 commit——写路径用 `with c:`
            # 保住原 `with _conn()` 的提交语义（R228b 重构注意点）。
            with _write_lock, contextlib.closing(_conn()) as c, c:
                if _gen != _WIPE_GEN:
                    return   # 入队后发生过 wipe——这条记录不再属于新台账
                c.execute(
                    "INSERT INTO records(ts,name,question,req_json,result_json,"
                    "type,owner) VALUES(?,?,?,?,?,?,?)",
                    (ts, row_name, question, row_req, row_res, rtype, _own))
                # R228j：滚动裁剪——单行 ~50KB，不裁剪用户每排一次盘就永久
                # +1 行（实测 31 次→3.7MB），列表/导出全量 fetchall 越滚越慢。
                c.execute(
                    "DELETE FROM records WHERE id NOT IN "
                    "(SELECT id FROM records ORDER BY id DESC LIMIT ?)",
                    (KEEP_MAX,))
        except Exception as exc:  # noqa: BLE001 — 台账绝不拖垮排盘
            _log(f"save failed: {type(exc).__name__}: {exc}")
        finally:
            _SAVE_SLOTS.release()

    try:
        threading.Thread(target=_work, daemon=True,
                         name="paipan-history-save").start()
    except Exception:
        # R2511（审-SV-P2）：start() 抛错（恰是本信号量要防的线程耗尽）
        # 时槽位永不释放——32 次后台账写永久静默停摆。
        _SAVE_SLOTS.release()
        _log("save dropped: thread start failed")


def list_records(limit: int = 20, offset: int = 0) -> dict:
    """分页列表（id 倒序=最新在前）。返回前端契约结构。"""
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    with contextlib.closing(_conn()) as c:
        total = c.execute("SELECT COUNT(*) FROM records WHERE owner=?",
                           (current_owner(),)).fetchone()[0]
        # R229z续10（R8 P2-5）：原实现为渲染摘要把整行 req_json+result_json
        # （~50KB/行）搬进 Python 再 json.loads——改 json_extract 在 SQLite
        # 内直取两个摘要字段；req 全字段前端列表零引用（复看走详情接口），
        # 不再回吐。
        # R230z：多类型共存后 result_summary 只对 bazi 有意义——非八字
        # 行 render 落空字符串，前端按 type 渲染徽标，摘要区展示 name。
        rows = c.execute(
            # R233x（R56-P0）：坏 result_json 行让 json_extract 抛
            # malformed JSON → 整列 503，且列表恰是找坏行的唯一入口。
            "SELECT id,ts,name,question,type,"
            " CASE WHEN json_valid(result_json) THEN"
            "   json_extract(result_json,'$.paipan.render') END,"
            " CASE WHEN json_valid(result_json) THEN"
            "   json_extract(result_json,'$.calc.five_elements.counts') END,"
            " CASE WHEN json_valid(result_json) THEN"
            "   json_extract(result_json,'$.render') END,"
            " CASE WHEN json_valid(result_json) THEN"
            "   json_extract(result_json,'$.hour_known') END"
            " FROM records WHERE owner=?"
            " ORDER BY id DESC LIMIT ? OFFSET ?",
            (current_owner(), limit, offset)).fetchall()
    items = []
    for rid, ts, name, question, rtype, render, counts, flat_render, hour_known in rows:
        try:
            counts = json.loads(counts) if counts else None
        except ValueError:
            counts = None
        items.append({
            "id": rid, "ts": ts, "name": name,
            "question": question,
            "type": rtype or "bazi",
            "result_summary": {
                "paipan_render": _honest_hour_render(
                    render or flat_render, hour_known),
                "five_elements": counts,
            },
        })
    return {"total": total, "items": items}


def get_record(rid: int) -> dict | None:
    """单条完整记录；不存在返回 None（路由层转 404）。"""
    with contextlib.closing(_conn()) as c:
        row = c.execute(
            "SELECT id,ts,name,question,req_json,result_json,type"
            " FROM records WHERE id=? AND owner=?",
            (int(rid), current_owner())).fetchone()
    if row is None:
        return None
    rid, ts, name, question, req_json, res_json, rtype = row
    try:
        req_obj = json.loads(req_json) if req_json else {}
    except ValueError:
        req_obj = {}                    # R228j：同 list_records 的护栏
    try:
        res_obj = json.loads(res_json) if res_json else {}
    except ValueError:
        res_obj = {}
    return {"id": rid, "ts": ts, "name": name, "question": question,
            "type": rtype or "bazi", "req": req_obj, "result": res_obj}


def delete_record(rid: int) -> bool:
    """删除单条；返回是否存在。"""
    # R2525（审-DB-P3-7）：补上 _write_lock——此前是全模块唯一绕过
    # 写串行纪律的写者（功能上单语句删除本安全，纪律一致性）。
    with _write_lock, contextlib.closing(_conn()) as c, c:
        cur = c.execute("DELETE FROM records WHERE id=? AND owner=?",
                        (int(rid), current_owner()))
        return cur.rowcount > 0


def tarot_collection() -> dict:
    """R2349l（R73-P1-12）：塔罗图鉴——扫台账 rtype=tarot 行聚合抽过的
    牌名 → {collected: [名], total: 78}。牌序由调用方给（DECK 在
    tarot.py，这里不反向 import 防环）。"""
    seen: set[str] = set()
    try:
        with contextlib.closing(_conn()) as c:
            rows = c.execute(
                "SELECT result_json FROM records WHERE type='tarot'"
                " AND owner=? ORDER BY id DESC LIMIT 500",
                (current_owner(),)).fetchall()
    except Exception:
        return {"collected": []}
    for (res_json,) in rows:
        try:
            obj = json.loads(res_json) or {}
        except ValueError:
            continue
        for dr in (obj.get("draws") or []):
            nm = (dr or {}).get("name")
            if nm:
                seen.add(str(nm))
    return {"collected": sorted(seen)}


def clear_all() -> int:
    """清空台账（R2345 / R63-P1-3：「忘掉我的数据」入口的服务端一半）。
    返回删除行数。先抬代次——wipe 前排盘的在途 save_async 一并作废。"""
    global _WIPE_GEN
    with _write_lock, contextlib.closing(_conn()) as c, c:
        _WIPE_GEN += 1
        cur = c.execute("DELETE FROM records WHERE owner=?",
                        (current_owner(),))
        return cur.rowcount


def export_rows() -> list[tuple]:
    """CSV 导出数据行：(id, ts, name, question, type, paipan_render)。"""
    with contextlib.closing(_conn()) as c:
        rows = c.execute(
            "SELECT id,ts,name,question,type,result_json FROM records"
            " WHERE owner=? ORDER BY id DESC",
            (current_owner(),)).fetchall()
    out = []
    for rid, ts, name, question, rtype, res_json in rows:
        try:
            _robj = json.loads(res_json) or {}
            render = (_robj.get("paipan") or {}).get("render") or \
                _robj.get("render") or ""
            render = _honest_hour_render(render, _robj.get("hour_known"))
        except ValueError:
            render = ""
        out.append((rid, ts, _csv_safe(name or ""),
                    _csv_safe(question or ""), _csv_safe(rtype or "bazi"),
                    _csv_safe(render)))
    return out


# R231a（R36-P3-3）：换设备数据迁移——导出全量行（含 req/result 供
# 复看回放）+ 导入落库。导入走独立函数而非 save_async：批量、同步返回
# 计数、跳过禁用闸（用户显式恢复动作——与 export 在禁用下仍可读的
# 既有口径一致）。
# R3307（审-低）：dream 缺失导致备份导入静默丢解梦记录——入白名单；
# 落库路径 echo/question 已在写入端剥净，回灌安全。
_VALID_TYPES = {"bazi", "taohua", "hehun", "tarot", "liuyao", "qiming",
                "dream"}


def export_all() -> list[dict]:
    """全量导出：每行含 req/result dict，前端打包成备份 JSON。"""
    with contextlib.closing(_conn()) as c:
        rows = c.execute(
            "SELECT ts,name,question,type,req_json,result_json FROM records"
            " WHERE owner=? ORDER BY id",
            (current_owner(),)).fetchall()
    out = []
    for ts, name, question, rtype, req_json, res_json in rows:
        try:
            req_obj = json.loads(req_json) if req_json else {}
        except ValueError:
            req_obj = {}
        try:
            res_obj = json.loads(res_json) if res_json else {}
        except ValueError:
            res_obj = {}
        out.append({"ts": ts, "name": name or "", "question": question or "",
                    "type": rtype or "bazi",
                    "req": req_obj, "result": res_obj})
    return out


def import_rows(rows: list[dict],
                owner: str | None = None) -> tuple[int, int, list[dict]]:
    """批量落库（追加式，去重靠 ts+name+type 三元组）。

    返回 (written, skipped, new_rows)：new_rows 是每条新写入行的
    {id,ts,name,type}——前端拿它把备份里的完整 req/result 按新 id
    回灌进本机镜像详情（R2400，R127-P2-5）。

    防线：条数 ≤ KEEP_MAX、单行序列化 ≤256KB、字段截断到列上限、
    type 白名单——备份文件是用户可控输入，按不可信数据验。"""
    _own_imp = _norm_owner(owner) if owner is not None else current_owner()
    if not isinstance(rows, list) or not rows:
        return 0, 0, []
    with _write_lock, contextlib.closing(_conn()) as c, c:
        written = 0
        skipped = 0
        new_rows = []
        for r in rows[:KEEP_MAX]:
            # R2349y（R95-P2-9/P3-5）：非 dict / 伪造 type（eviltype 曾被
            # 静默改名落库为 bazi）/ 缺 ts（重复导入去重失效）一律跳过
            # 并计数，不再改名换姓或捏造时间戳。
            if not isinstance(r, dict):
                skipped += 1
                continue
            if r.get("type") not in _VALID_TYPES:
                skipped += 1
                continue
            rtype = r["type"]
            try:
                req_s = json.dumps(r.get("req") or {}, ensure_ascii=False)
                res_s = json.dumps(r.get("result") or {}, ensure_ascii=False)
            except (TypeError, ValueError):
                skipped += 1
                continue
            # R2508（审-P0）：ensure_ascii=False 会把孤代理原样写进
            # JSON 文本（不做 \\udXXXX 转义）——下游 sqlite 绑定炸
            # UnicodeEncodeError。剥掉后存储，值内容与 name/question
            # 同纪律。JSON 语法字符不在剥离集，结构不受损。
            req_s = _CTRL_RE.sub("", req_s)
            res_s = _CTRL_RE.sub("", res_s)
            if len(req_s) > 262144 or len(res_s) > 262144:
                skipped += 1
                continue
            # R2500（R143-P1-1）：req/result 双空的「空壳记录」拒收——
            # 镜像兜底备份可能只带摘要行，落库成空壳后 (ts,name,type)
            # 去重键被占，之后带真内容的备份对该条永远 skip。
            if req_s == "{}" and res_s == "{}":
                skipped += 1
                continue
            if not r.get("ts"):
                skipped += 1
                continue
            # R2525（审-DB-P3-10）：ts 同剥控制字——它是 dedup 键+展示
            # 字段，控制字会同时毒化查重命中与列表渲染。
            ts = _CTRL_RE.sub("", str(r.get("ts")))[:32]
            # R2506（审-F2）：备份文件的 name/question 此前只截断不剥
            # 控制字——手工构造的备份能把 NUL/双向符写进台账标题。
            # R2508（审-P2-2）：只剥控制字不 strip——备份能埋前导
            # 空白（"  =cmd"），导出时绕过 _csv_safe 的首字符公式闸。
            # 对齐正常 API 路径（strip_zw 含 .strip()）。
            name = _CTRL_RE.sub("", str(r.get("name") or ""))[:200].strip()
            question = (_CTRL_RE.sub("", str(r.get("question") or ""))
                        [:200].strip() or None)
            # 同 (ts,name,type) 视为同一记录——重复导入不产生重复行
            dup = c.execute(
                "SELECT 1 FROM records WHERE ts=? AND name=? AND type=?"
                " AND owner=?",
                (ts, name, rtype, _own_imp)).fetchone()
            if dup:
                skipped += 1
                continue
            cur = c.execute(
                "INSERT INTO records(ts,name,question,req_json,result_json,"
                "type,owner) VALUES(?,?,?,?,?,?,?)",
                (ts, name, question, req_s, res_s, rtype, _own_imp))
            new_rows.append({"id": cur.lastrowid, "ts": ts,
                             "name": name, "type": rtype})
            written += 1
        c.execute(
            "DELETE FROM records WHERE id NOT IN "
            "(SELECT id FROM records ORDER BY id DESC LIMIT ?)",
            (KEEP_MAX,))
    return written, skipped, new_rows


def _csv_safe(v: str) -> str:
    """R229n（R6-#9）：CSV 单元格以 =+-@ / 制表符开头时 Excel/WPS 会按
    公式执行（question 是用户自由文本）——前置 ' 转义。"""
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


# R2506（审-F2）：备份回灌 name/question 的控制字/零宽/双向符剥离——
# 与 web/schemas.py strip_zw 同字符集（guji 层不反向依赖 web）。
_CTRL_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\u061c\ufeff"
    # R2508（审-P0）：孤代理同剥——备份埋的 \ud800 在 sqlite 绑定
    # /json.dumps 回响两个通道都会炸成 UnicodeEncodeError。
    r"\x00-\x1f\x7f-\x9f\ud800-\udfff]")
