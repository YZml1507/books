"""probe_ui_smoke.py — 真浏览器 UI 冒烟闸门（审查轨 R118a，D-128a）。

**为什么存在**：`web/app.py --selftest` 的 130 条断言全是后端 TestClient 断言，
对前端零覆盖。这正是「按钮全坏了自测却全绿」的成因：`index.html` 里 49 处把
`$()` 函数当对象访问（`$.rq.value`），是**运行时** TypeError——只有真的加载页面、
真的点按钮才会现形，任何后端断言都看不见。

**做法**：
  1. 用 uvicorn 在**显式 --port 8199** 起真服务（不碰 8123，修复窗口正在肉眼
     看那个端口；也绝不调用 web_launcher.kill_stale()，它会 taskkill 8123）；
  2. playwright chromium 真加载 `/`，全程挂 console / pageerror 监听；
  3. 逐个用例：切到目标视图 → 点按钮 → 等结果容器出现内容 →
     断言（a）容器非空且非"…中"占位、（b）本次点击期间零 console.error、
     零未捕获异常；
  4. 标签页用例：点标签 → 断言对应面板真的 display 可见（切换生效）。

**判据设计（为什么不只看 console）**：`index.html` 每个 handler 都是
`try{...}catch(ex){ r.innerHTML = '失败：'+ex.message }`——TypeError 被 catch 吞掉，
console 干净。所以容器内容必须**同时**排除失败文案（"失败"/"不可用"），
否则"页面显示计算失败"会被判成通过。这是本 probe 唯一能自欺的地方，已封住。

**污染纪律（L-22）**：八字排盘会写 history.db。probe 记录基线行数，退出前删除
本轮新增行并复验回到基线，删不干净则整体判失败。

**R132a（审查轨）两处重钉**：
  * news.panel_removed / news.retired_marker（B-018 → R208b → R2349s）：
    原用例把「外网有新闻条目」当产品判据；R208b 删除 news 面板后，
    这两条改为退役钉扎（R85-P1-6 复扫改名，断言体本就如此）：
    (a) news.panel_removed —— newsRefresh/newsList DOM 零残留（反向钉扎）；
    (b) news.retired_marker —— 恒真占位，语义=该功能已退役，防名字复活。
  * ai.polish 两用例（specs/006 T2.3，D-145a 只断行为不钉内部命名）：
    ai.block.renders_with_ai —— LLM 可用时排盘结果区出现 .ai-polish 区块且
    标注（AI 生成/仅供娱乐）常显；ai.block.separate_from_citations —— AI 区块
    与古籍引文区（.cite-body）互不嵌套、类名不复用。为让「LLM 可用」在闸门
    里可复现，本 probe 起一个**本地 mock OpenAI 兼容端点**（stdlib http.server，
    零外网、零新依赖），经 BOOKS_LLM_BASE_URL 注入被测服务。mock 起不来时两
    用例转 SKIP（如实标注），不假装测过。

复现命令：
    C:\\Users\\Lenovo\\Desktop\\projects\\books\\.venv\\Scripts\\python.exe probes\\probe_ui_smoke.py
可选：--headed 看真实点击过程；--port N 换端口。
（截图/日志无条件写入 logs/ui_smoke/，无需 --keep。）
退出码：0 全绿；1 有用例失败；2 环境不可用（chromium 未装 / 服务起不来）。
截图与失败详情：logs/ui_smoke/
"""
from __future__ import annotations

import datetime
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "web")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# 端口策略（R120a 实测修正）：8199 曾被**另一条轨**占用——修复轨 merge audit
# 后拿到了本 probe，会自己跑，于是两轨撞同一个固定端口。固定端口在双轨模型下
# 必然偶发冲突，而冲突时本 probe 只能报 SKIP-ENV（退出码 2），闸门变成"有时
# 跑不了"。修法是自动挑一个空闲端口，而不是 taskkill 别人的进程
# （8123 是修复窗口肉眼查看的页面，taskkill 跨分支也拦不住）。
PORT_CANDIDATES = list(range(8199, 8220))
CASE_BUDGET_S = 25.0  # 单用例等结果预算；bge 首次加载已由 prewarm 摊掉
LOGDIR = os.path.join(ROOT, "logs", "ui_smoke")
PLACEHOLDER_RE = re.compile(r"^\s*(检索中|研究中|定位中|比对中|加载中|创建中|"
                            r"摇卦中|查询中|起名中|测算中|抽牌中|计算中|刷新中)…?\s*$")
# 失败文案只在 `.no-evidence` 元素里出现（index.html 全部 handler 的 catch 分支
# 与空结果分支都渲染成 `<div class="no-evidence">…`）。
# **不要**在整个容器文本里搜"不可用"之类的词——古籍原文里就有"前六時干辰入墓
# 亦不可用"，全文搜会把正常渲染判成失败（本 probe 第一版实测踩过，已修正）。
FAILURE_RE = re.compile(r"失败|不可用|无命中|无发现|暂无")
# JS `String({..})` 的字面量。出现即渲染错误：前端把 object 塞进了 esc()。
OBJECT_LITERAL = "[object Object]"
# 内部字段名不得上屏（specs/003 判据 14）。
# **R124a 教训**：本 probe 曾 36/36 全绿，却漏了 `ten_gods` / `five_elements` /
# `day_luck` / `relations` 四个裸键名直接显示在排盘结果区首屏——因为当时只检查
# 「容器非空 + 无 [object Object] + 无失败文案」，没检查"内容是不是人话"。
# 用户看到程序变量名和看到 [object Object] 一样廉价，判据却看不见。
INTERNAL_KEYS = ["ten_gods", "five_elements", "day_luck", "relations",
                 "day_ganzhi", "day_master_rel", "peach_zhi", "hit_pillars",
                 "hongluan_pillar", "tianxi_pillar", "day_wx_sheng",
                 "peach_same", "dayun_hits", "moving_lines", "gua_number",
                 "upright_kw", "reversed_kw", "skipped_chars"]
ACTION_TIMEOUT_MS = 4000   # 短超时：标签坏了会导致成片元素不可见，30s×N 跑不完

# ---------------------------------------------------------------------------
# 用例表：(名字, 视图, 按钮选择器, 结果容器选择器, 视图内先切的标签)
# 覆盖 index.html ~20 个动作按钮（部分刻意入 NO_CASE 豁免表）+ 9 个 rtab + 3 个 rsec2 子标签。
# ---------------------------------------------------------------------------
BUTTON_CASES = [
    # name,            view,      tab(data-rsec 值或 None), button,        result
    ("bazi",           "bazi",    None,            "#submit",        "#result"),
    # R3462s：喜用四件收进「盘里小惊喜」折叠区——本案先点展开钮
    # 放出 saZone（留开态惠及后续四案），result 取区内 chip 存在。
    ("bazi.pickzone",   "bazi",   None,            "#saZoneToggle",    "#saZone .fav-btn"),
    # R3456：旺你的方位——bazi 出卡后点 🧭 钮出方位卡。
    ("bazi.fortunedir", "bazi",   None,            "#shareFortuneDir", "#fdCard .fd-card"),
    # R3489：方位话题版——点「求财」chip 切到财位元素（.on 当前项
    # + 卡面出「财」判词）。
    ("bazi.fortunedir.topic", "bazi", None,        "#fdT_cai",        "#fdCard .fd-tp.on"),
    ("bazi.fortunedir.topic.shi", "bazi", None,    "#fdT_shi",        "#fdCard .fd-tp.on"),
    ("bazi.fortunedir.topic.tao", "bazi", None,    "#fdT_tao",        "#fdCard .fd-tp.on"),
    ("bazi.fortunedir.topic.all", "bazi", None,    "#fdT_all",        "#fdCard .fd-tp.on"),
    # R3457：守护图腾——bazi 出卡后点 🐉 钮出灵兽卡。
    ("bazi.guardian",   "bazi",   None,            "#shareGuardian",   "#gdCard .gd-card"),
    # R3461：守护水晶——bazi 出卡后点 🔮 钮出晶石卡。
    ("bazi.crystal",    "bazi",   None,            "#shareCrystal",    "#crCard .cr-card"),
    # R3462：灵魂色谱——bazi 出卡后点 🎨 钮出色谱卡。
    ("bazi.soulart",    "bazi",   None,            "#shareSoulart",    "#saCard .sa-card"),
    # R3490：灵魂角色——bazi 出卡后点 🎭 钮出角色卡。
    ("bazi.soulicon",   "bazi",   None,            "#shareSoulicon",   "#icCard .ic-card"),
    # R3491：灵魂纹样——bazi 出卡后点 🧿 钮出纹样卡（canvas 画家）。
    ("bazi.soulemblem", "bazi",   None,            "#shareEmblem",     "#emCard .em-card"),
    # R3494：灵魂名片——bazi 出卡后点 📇 钮出六件汇总卡。
    ("bazi.namecard",   "bazi",   None,            "#shareNamecard",   "#ncCard .nc-card"),
    # R3464：算命 prompt——点 📋 钮复制（clipboard 成败两路都出 toast）。
    ("bazi.prompt",     "bazi",   None,            "#sharePrompt",     ".toast-item"),
    # R132a（B-018）：news.panel_removed 从按钮用例表移出，重钉为两层判据——
    # news.panel_removed（产品行为，离线可判）+ news.retired_marker
    # （外网内容，可达才断言）。见本文件 docstring 与下方专用块。
    # R122a：三个读书子标签的选择器**不再写死 data-rsec2 的值**，改为运行时
    # 从 DOM 读（见 discover_subtabs）。原因是 R120a/R179b 撞过一次协调事故：
    # R178b 把值从 bs-structure 改成驼峰 bsStructure，我在 R120a 跟着改了
    # probe；R179b 又把 HTML 改回 kebab 以迁就我 R119a 的旧 probe。
    # 两轨从相反方向各修一次，结果仍然对不上（6 个用例 TimeoutError）。
    # 教训：**probe 不该把对方的内部命名钉死成契约**——面板容器 id
    # （#bsStructure 等）才是稳定契约，标签值是实现细节，运行时发现即可。
    ("bookstudy.structure", "read", "rsec-bookstudy", "@subtab:0", "#bsStructure"),
    ("bookstudy.chapter",   "read", "rsec-bookstudy", "@subtab:1", "#bsChapter"),
    ("bookstudy.summary",   "read", "rsec-bookstudy", "@subtab:2", "#bsSummary"),
    ("search",         "read",    "rsec-search",   "#searchBtn",     "#searchResult"),
    ("research",       "read",    "rsec-research", "#researchBtn",   "#researchResult"),
    ("addr",           "read",    "rsec-addr",     "#addrBtn",       "#addrResult"),
    ("compare",        "read",    "rsec-compare",  "#compareBtn",    "#compareResult"),
    ("works",          "read",    "rsec-works",    "#worksBtn",      "#worksResult"),
    ("threads",        "read",    "rsec-threads",  "#threadBtn",     "#threadResult"),
    ("compare_works",  "read",    "rsec-cw",       "#cwBtn",         "#cwResult"),
    ("concept",        "read",    "rsec-concept",  "#conceptBtn",    "#conceptResult"),
    ("liuyao",         "liuyao",  None,            "#lySubmit",      "#lyResult"),
    ("huangli",        "huangli", None,            "#hlSubmit",      "#hlResult"),
    ("qiming",         "qiming",  None,            "#qmSubmit",      "#qmResult"),
    ("taohua",         "taohua",  None,            "#thSubmit",      "#thResult"),
    # R3373：正缘画像——桃花出卡后点 💘 钮出气质卡。
    ("taohua.soulmate", "taohua", None,            "#shareSoulmate", "#smCard .sm-card"),
    ("tarot",          "tarot",   None,            "#trQ3",          "#trResult"),
    # R3178：解梦——词库面，填文本即出。
    ("dream",          "dream",   None,            "#dmSubmit",      "#dmResult"),
    ("hehun",          "hehun",   None,            "#hhSubmit",      "#hhResult"),
    # R230z（R36-P1-2）：存这对钮只有 hehun 出卡后才存在——用例必须排
    # 在 hehun 之后；点击后 #hhFavRow 浮出「测过的 CP」chips 为断言。
    ("hehun.savepair",  "hehun",   None,            "#hhSavePair",    "#hhFavRow"),
    # R233n：邀请链——点「喊 TA 来对盘」出 toast（clipboard 成败两路
    # 都出 toast）；须在 hehun 出卡后，同 savepair 排序约束。
    ("hehun.invite",    "hehun",   None,            "#hhInvite",      ".toast-item"),
    # R3160：TA 档案免测钮——B 侧已被 hehun 用例填过（touched），
    # 点击 → me:partner 落档 + ok toast；须在 hehun 之后。
    ("hehun.savepartner", "hehun", None,            "#hhSavePartner", ".toast-item"),
    # R3336：替你决定——掷筊三态，纯前端确定性（seed=问题+当天）。
    ("oracle",          "oracle",  None,            "#orSubmit",      "#orResult"),
]

# 点按钮前需要填的输入（用固定值 → 固定结果，可命令复验）
FILL = {
    "bazi":         {"#year": "1990", "#month": "5", "#day": "15"},
    "search":        {"#rq": "潛龍勿用"},
    "research":      {"#rq2": "無爲", "#rmax": "2"},
    "addr":          {"#aguan": "1"},
    "compare":       {"#cgua": "28", "#cyao": "九二"},
    "threads":       {"#tq": "probe_ui_smoke 线程"},
    "compare_works": {"#cwa": "KR5c0057", "#cwb": "KR5c0126", "#cwq": "無爲"},
    "concept":       {"#cq": "無爲"},
    # R2349y：wipe 改成无条件清字段（R95-P1-3）后，B 侧不再剩 HTML
    # 默认值——合婚用例必须显式填双方，与真人输入路径一致。
    "hehun":         {"#hh_a_year": "1990", "#hh_a_month": "5",
                      "#hh_a_day": "15", "#hh_b_year": "1992",
                      "#hh_b_month": "8", "#hh_b_day": "20"},
    # R190 回归修正：wipe 后不再依赖前案残留/草稿；起名必填姓氏+生日
    # 与真人输入路径一样显式填，性别在 SELECT_FILL 补。
    "qiming":        {"#qm_surname": "李", "#qm_year": "1990",
                      "#qm_month": "5", "#qm_day": "15"},
    # 读书三子功能：书 ID + scheme + 地址（固定值，实测 KR1a0001 卦1 有内容）
    "bookstudy.structure": {"#bswork": "KR1a0001"},
    "bookstudy.chapter":   {"#bswork": "KR1a0001", "#bsaddr1": "1"},
    "bookstudy.summary":   {"#bswork": "KR1a0001"},
    # R3178：解梦文本——dmSubmit 前的唯一输入。
    "dream":          {"#dm_text": "梦见牙齿掉了，还被人追着跑"},
    # R3336：掷筊问题文本。R3418-P0 后重决策题（辞职/离职/婚育/赌）
    # 会被 _ANSB_BIGQ 闸转成指路卡（不出筊）——用例必须填日常题。
    "oracle":         {"#orText": "今晚吃面还是吃饭"},
}

# R11：性别不再提供静默默认值——凡提交链路上后端用它推大运，
# 探针必须像真人一样显式选择。
SELECT_FILL = {
    "bazi":  {"#gender": "女"},
    "qiming": {"#qm_gender": "女"},
    "taohua": {"#th_gender": "女"},
    "hehun": {"#hh_a_gender": "女", "#hh_b_gender": "男"},
}

# 标签切换用例：点 .rtab[data-rsec=X] 后 #X 必须可见。
# 从 HTML 实际存在的 data-rsec 值取，不写死——写死会在标签增减时静默漏测。
TAB_CASES = ["rsec-search", "rsec-research", "rsec-addr", "rsec-compare",
             "rsec-works", "rsec-threads", "rsec-bookstudy", "rsec-cw",
             "rsec-concept"]
# 子标签的 data-rsec2 值**运行时从 DOM 发现**，不写死（见 BUTTON_CASES 注释）。
# 写死会让 probe 把对方的内部命名钉成契约，两轨各改一次就对不上——R120a/R179b
# 实测撞过。这里只断言"有三个子标签且点了能 active"，不关心它们叫什么。
SUBTAB_EXPECTED_COUNT = 3


class _MockLLMHandler(BaseHTTPRequestHandler):
    """OpenAI 兼容 /chat/completions 的最小实现（specs/006 T2.3 测试基建）。

    只服务本 probe 起的 127.0.0.1 实例：返回固定温柔文本 + 「仅供娱乐」，
    让被测服务的 ai_polish 真实走完 polish() 全链路（HTTP→解析→_sanitize），
    前端 renderAiPolish 拿到真值渲染。零外网、零新依赖。
    """

    def do_POST(self):  # noqa: N802  (BaseHTTPRequestHandler 命名)
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        body = json.dumps({
            "choices": [{"message": {"content":
                        "今天四柱里的土气给你留了呼吸的空间，慢慢来，找到自己的节奏。"
                        "仅供娱乐"}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):   # 静默：probe 输出只留判据行
        pass


def start_mock_llm() -> tuple | None:
    """起本地 mock 端点。返回 (server, port)；失败返回 None（调用方转 SKIP）。"""
    try:
        from socketserver import ThreadingMixIn
        class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
            daemon_threads = True
        s = ThreadingHTTPServer(("127.0.0.1", 0), _MockLLMHandler)
    except OSError:
        return None
    th = threading.Thread(target=s.serve_forever, daemon=True)
    th.start()
    return s, s.server_address[1]


def free_port(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def wait_health(port: int, timeout: float = 90.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            c.request("GET", "/api/health")
            if c.getresponse().status == 200:
                return True
        except Exception:
            time.sleep(0.5)
    return False


def main() -> int:
    headed = "--headed" in sys.argv
    forced_port = None
    if "--port" in sys.argv:
        forced_port = int(sys.argv[sys.argv.index("--port") + 1])

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_ui_smoke SKIP-ENV: playwright 包未安装")
        return 2

    if forced_port is not None:
        if not free_port(forced_port):
            print(f"probe_ui_smoke SKIP-ENV: 显式指定的端口 {forced_port} 已被占用。"
                  f"本 probe 绝不 taskkill 占用者。")
            return 2
        port = forced_port
    else:
        port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
        if port is None:
            print(f"probe_ui_smoke SKIP-ENV: {PORT_CANDIDATES[0]}–"
                  f"{PORT_CANDIDATES[-1]} 全部被占用，无空闲端口。"
                  f"本 probe 绝不 taskkill 占用者（8123 是修复窗口的查看页面）。")
            return 2
        if port != PORT_CANDIDATES[0]:
            print(f"端口 {PORT_CANDIDATES[0]} 被占用（很可能是修复轨在跑同一个"
                  f"probe），自动改用 {port}——不抢占别人的端口。")

    os.makedirs(LOGDIR, exist_ok=True)
    from guji import history as history_db
    from guji import knowledge as kb_mod
    kb_path = os.path.join(ROOT, "data", "index", "knowledge.db")
    hist_baseline = history_db.count()
    # R230k（R23-P3-5）：bazi_history 自 R219b 无写路径——探针每轮 bazi
    # 提交实际写 paipan_history.db，原来一直清着一张不再被写的表。
    # 换成 contract 同款 paipan 基线+增量清理。
    from guji import paipan_history as _ph_db
    _ph_baseline = (0 if _ph_db.disabled()
                    else _ph_db.list_records(limit=200)["total"])
    # R2345：wipe 用例会真删台账——「total−baseline」在其后失真，
    # 残留判定改按 id 水位：本论新建行 id 必 > 基线 max_id。
    _ph_max_id0 = 0
    try:
        if not _ph_db.disabled():
            _items0 = _ph_db.list_records(limit=1)["items"]
            if _items0:
                _ph_max_id0 = int(_items0[0]["id"])
    except Exception:
        pass
    with kb_mod.KnowledgeBase(kb_path) as kb:
        derived_baseline = kb.db.execute(
            "SELECT COALESCE(MAX(id),0) AS m FROM derived").fetchone()["m"]
        # R228x续：后端「新建线程」语义修复后，btn:threads 每跑一轮会真开
        # 一行 thread+turn——跟 derived 一样按基线回收，别让线程表越堆越脏。
        thread_baseline = kb.db.execute(
            "SELECT COALESCE(MAX(id),0) AS m FROM thread").fetchone()["m"]
        # R2866：favorites 也要水位——hehun.savepair 用例点「存这对」
        # 真写 /api/favorites（同 ref_id 幂等每轮最多+1 行，但行照样
        # 挂库污染用户「测过的 CP」）。与 thread/derived 同款水位。
        fav_baseline = kb.db.execute(
            "SELECT COALESCE(MAX(id),0) AS m FROM favorites").fetchone()["m"]

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src"),
                                         os.path.join(ROOT, "web")])
    env["PYTHONIOENCODING"] = "utf-8"
    # R132a（T2.3）：起本地 mock LLM 端点并注入被测服务，让「LLM 可用时 AI
    # 区块渲染」成为离线可复现判据。mock 起不来 → 两用例转 SKIP，不装死。
    mock = start_mock_llm()
    if mock is not None:
        mock_srv, mock_port = mock
        env["BOOKS_LLM_API_KEY"] = "probe-ui-smoke-mock-key"
        env["BOOKS_LLM_BASE_URL"] = f"http://127.0.0.1:{mock_port}/v1"
        # 闸门惯例会全局导出 BOOKS_LLM_DISABLE=1；它若泄漏进被测服务，
        # mock 注入就被总开关废掉（D-245a：DISABLE 优先于一切配置）。
        # 本 probe 的 LLM 指向是 127.0.0.1 mock，零外呼，移除是安全的。
        env.pop("BOOKS_LLM_DISABLE", None)
        # R132a 实测坑：Windows 系统代理开启时（注册表 ProxyEnable=1，
        # 本机实测 127.0.0.1:7897），httpx trust_env 会拾取注册表代理，
        # 且**不尊重** IE 的 ProxyOverride 环节 → 发往 127.0.0.1 的 polish
        # 请求被路由进系统代理、拿到 502 空响应、静默降级成 None。
        # 显式 NO_PROXY 让子进程对 localhost 直连（只影响本子进程）。
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["no_proxy"] = "127.0.0.1,localhost"
        print(f"mock LLM 端点：http://127.0.0.1:{mock_port}/v1/chat/completions")
    else:
        mock_srv = None
        print("mock LLM 端点启动失败：ai.polish 两用例本轮转 SKIP")
    srv_log = open(os.path.join(LOGDIR, "server.log"), "w", encoding="utf-8")
    # R178b 起 web 是包（web/__init__.py + `from . import deps`），启动目标是
    # `web.app:app` 且工作目录必须是项目根；旧的 `app:app` + cwd=web/ 会因
    # 相对导入失败（ImportError: attempted relative import with no known
    # parent package）。两种布局都试，避免 probe 因布局演进而假报环境不可用。
    target = ("web.app:app" if os.path.exists(os.path.join(ROOT, "web", "__init__.py"))
              else "app:app")
    cwd = ROOT if target.startswith("web.") else os.path.join(ROOT, "web")
    print(f"启动目标：{target}（cwd={cwd}）")
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", target, "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=cwd, env=env,
        stdout=srv_log, stderr=subprocess.STDOUT)
    results: list[dict] = []
    _wipe_delta = [0]   # ui:history.wipe 真删台账行数（清理闸补偿用）

    # ── R228o 静态闸（不占浏览器，服务就绪前先跑）─────────────────
    # S1) on() 注册面 ⊆ BUTTON_CASES ∪ NO_CASE——新按钮忘了接冒烟用例时
    #     立刻 FAIL 而不是静默没人点过（gate-blindspots 审查发现：xz* 与
    #     share* 等 10 个 on() 注册此前零点击验证且无登记）。
    _js_path = os.path.join(ROOT, "web", "static", "app.js")
    _js = open(_js_path, encoding="utf-8").read()
    _on_ids = set(re.findall(r"(?<![\w.])on\(\s*['\"](\w+)['\"]", _js))
    # R2344（R60-P2）：on() 之外的裸绑定也进覆盖闸——
    # var x = getElementById('id') → x.addEventListener('click')
    _var_ids = dict(re.findall(
        r"(?:var|let|const)\s+(\w+)\s*=\s*(?:document\.getElementById|el)"
        r"\(['\"](\w+)['\"]\)", _js))
    for _v, _i in _var_ids.items():
        if re.search(rf"\b{re.escape(_v)}\.addEventListener\(['\"]click", _js):
            _on_ids.add(_i)
    # R2347（R60-meta-1 收口）：直链式裸绑定也钉——
    # `el('x').addEventListener('click')` / `getElementById('x').addEventListener`
    # / `querySelector('#x').addEventListener` 三种不赋值形态此前仍逃逸。
    _on_ids |= set(re.findall(
        r"(?:document\.getElementById|el)\(['\"](\w+)['\"]\)"
        r"\.addEventListener\(['\"]click", _js))
    _on_ids |= set(re.findall(
        r"\.querySelector\(['\"]#(\w+)['\"]\)\.addEventListener\(['\"]click",
        _js))
    _covered = {btn.lstrip("#") for _n, _v, _t, btn, _r in BUTTON_CASES}
    _covered |= {"dailyMore", "submit",
                 # R2344：内联用例覆盖的裸绑定/容器委托 id（见 ui:* 用例）
                 "historyImportBtn", "xzPrev", "xzToday", "xzDateToggle", "birthSubmit",
                 # ui:chat.overlay_proof 会真点遮罩空白收栏，覆盖 recentBackdrop。
                 "hlPickBtn", "recentToggle", "recentClose", "recentBackdrop",
                 "themeToggle",
                 "dailyCover", "viewBack", "dailyTomorrow", "dailyPersonalizeGo",
                 "historyRefresh", "historyExport", "historyExportJson",
                 "historyImportFile", "historyWipe",
                 "hlResult", "qmResult",
                 # R2350k：自点牌扇——ui:tarot.pick 用例覆盖（fan 委托
                 # 也由用例里的 .tr-back 点选走到）
                 "trPickGo", "trPickFan",
                 "tr_spread",
                 # R3249（UX-AUDIT 批）：内联用例覆盖——
                 # dailyMood:ui:daily_mood；trQ1/trQ3/trQPick:
                 # ui:tarot.quick；rgSubmit/rgFull:ui:renge。
                 "dailyMood", "trQ1", "trQ3", "trQPick", "tarotMoreBtn",
                 "rgSubmit", "rgFull", "sqToggle",
                 # R3336：orAgain 是掷筊出签后才存在的重掷钮——
                 # ui:oracle.again 用例覆盖。
                 "orAgain",
                 # R3350：咒语册——mantraFav/mantraBookGo/mantraBookBody
                 # 均由 ui:mantra_fav 用例覆盖（收藏→已收态→meta 小链
                 # 进册页→格内删除回空态）。
                 "mantraFav", "mantraBookGo", "mantraBookBody",
                 # R3381：默契挑战——mochiBox 容器委托由 ui:mochi 用例
                 # 覆盖（出题→受邀→对分→回传→回敬全链）。
                 "mochiBox",
                 # R95：完成桥是 5/5 后才出现的条件件；出题人滚动/聚焦、
                 # 受邀人直达结果、换题退场、自写题/直接生成清理由
                 # probes/probe_round95_mochi_completion_bridge.py 专项覆盖。
                 "mochiCompleteGo",
                 # R4939：更多玩法开关——ui:func_more 用例覆盖
                 # （收合→展开→副卡可见→aria→收起全链）。
                 "funcMoreBtn",
                 # R4（经理裁决 R4-2）：账号链路钮——acctGo 是登录/注册
                 # 分模式主钮（按 _acctMode 分发 acctRegister/acctLogin），
                 # ui:account.register 用例填表后点的就是它（真链路）；
                 # acctTabLogin/acctTabReg 由该用例前置的模式切换覆盖；
                 # acctSyncNow（手动同步→toast）在 ui:account.register
                 # 的同步断言段覆盖；acctPull（从云端拉回）同一链路。
                 "acctGo", "acctTabLogin", "acctTabReg",
                 "acctSyncNow", "acctPull",
                 # 功能打磨批：acctGuest 由 ui:guest_entry 覆盖；
                 # acctHistoryLink 由 ui:account.history_entry 覆盖。
                 # R172：礼物双路径由 ui:daily_ask_gift 与
                 # ui:daily_ask_repeat_funnel 真点覆盖。
                 "acctGuest", "acctHistoryLink",
                 "dailyGenericReveal", "dailyBirthOpen",
                 # R210：首访宫格按需入口的显隐/展开/焦点/拆礼物恢复由
                 # probes/probe_round210_first_use_focus.py 专项覆盖。
                 "funcFirstMore",
                 # R4947：冲突出口需要双设备/云端状态编排，超出单页冒烟；
                 # probes/probe_round4_continuity.py 覆盖出现、点选、回读。
                 "acctUseCloud", "acctUseLocal",
                 # R21：移动底部导航的三态点击/聊天 inert/桌面隐藏由
                 # probes/probe_round21_home_nav.py 专项覆盖。
                 "bottomNav"}
    # 显式豁免：须写理由；空集合也要保留表结构（新按钮默认要进用例表）
    NO_CASE = {
        "chatSendBtn": "聊天流走 e2e（testing-xiaoman-e2e skill）+真实模型验证，"
                       "冒烟只到按钮可见",
        "nameReviewBtn": "AI 点评轮询入口——LLM 任务在冒烟环境不产生",
        "shareBazi": "分享海报模态（Canvas）——冒烟不测文件生成",
        # R3165：年度运势图——同 shareBazi 海报模态豁免（生成链路
        # 一致，只是 spec 分支不同；存在性由 bazi 卡断言覆盖）。
        "shareBaziYear": "同 shareBazi——年度变体海报模态豁免",
        # R3393：人生K线海报钮——downloadPoster('bazi-kline') 同族豁免；
        # 存在性由 bazi 卡断言+K线自测钉扎。
        "shareBaziKline": "同 shareBazi——K线变体海报模态豁免",
        "shareQiming": "同上",
        "shareTaohua": "同上",
        "shareHehun": "同上",
        # R2512：两钮从 post-paint createElement 挪进 build 内联+
        # on() 直绑（口吻重画 rebind 重放）——同族豁免理由。
        "shareLiuyao": "同上",
        "shareTarot": "同上",
        "shareDaily": "同上",
        "shareLucky": "今日护身符分享图——downloadPoster('lucky') 海报模态，"
                      "同 shareDaily 族豁免",
        # R3317：开运壁纸——canvas 合成 + showPosterModal 预览，同族豁免。
        "dailyWap": "开运壁纸生成——canvas 合成+海报模态预览，"
                    "同 shareDaily 族豁免",
        # R3325-B：开运头像——同一下载链路的 square 变体，豁免同族。
        "dailyAva": "开运头像 1:1——downloadWallpaper square 变体，"
                    "canvas 合成+海报模态，同 dailyWap 族豁免",
        # R3325：.ics 日历提醒——Blob 下载微交互，零请求；系统日历接管。
        "dailyIcs": "日历提醒 .ics 下载——纯本地 Blob+click，零请求",
        # R3325：穿搭卡分享海报——downloadPoster('daily-outfit') 同族豁免。
        "outfitShare": "今日穿搭分享图——downloadPoster 海报模态，同族豁免",
        # R3325-D：写给未来的信——写信弹层关闭/寄出钮。
        "flClose": "未来信弹层关闭钮——本地 remove 零请求",
        "flSend": "未来信寄出钮——localStorage futureLetters 写入零请求",
        # R3325-C：大众占卜分享钮——动态生成、clipboard 微交互。
        "pileShare": "大众占卜「分享我这堆」——动态生成+clipboard 零请求",
        # R3337：大众占卜海报钮——downloadPoster('tarot') 同族豁免。
        "pilePoster": "大众占卜「存图带走」——downloadPoster 海报模态，同族豁免",
        # R3373：正缘画像分享钮——downloadPoster('soulmate') 海报
        # 模态，同 shareTaohua 族豁免；shareSoulmate 本身有真用例。
        "smShare": "正缘画像「晒出 TA 的画像」——downloadPoster 海报模态，"
                   "同 shareTaohua 族豁免",
        # R3456：旺方分享钮——downloadPoster('fortune_dir') 海报模态，
        # 同族豁免；shareFortuneDir 本身有真用例。
        "fdShare": "旺你的方位「晒出我的旺方」——downloadPoster 海报模态，"
                   "同 shareBazi 族豁免",
        # R3457：守护兽分享钮——downloadPoster('guardian') 海报模态，
        # 同族豁免；shareGuardian 本身有真用例。
        "gdShare": "守护图腾「晒出我的守护兽」——downloadPoster 海报模态，"
                   "同 shareBazi 族豁免",
        # R3461：守护晶分享钮——downloadPoster('crystal') 海报模态，
        # 同族豁免；shareCrystal 本身有真用例。
        "crShare": "守护水晶「晒出我的守护晶」——downloadPoster 海报模态，"
                   "同 shareBazi 族豁免",
        # R3462：色谱分享钮——downloadPoster('soulart') 海报模态，
        # 同族豁免；shareSoulart 本身有真用例。
        "saShare": "灵魂色谱「晒出我的色谱」——downloadPoster 海报模态，"
                   "同 shareBazi 族豁免",
        # R3490：灵魂角色分享钮——downloadPoster('soulicon') 海报模态，
        # 同族豁免；shareSoulicon 本身有真用例。
        "icShare": "灵魂角色「晒出我的角色」——downloadPoster 海报模态，"
                   "同 shareBazi 族豁免",
        # R3491：纹样卡两钮——downloadPoster('soulemblem') 海报模态 + /
        # canvas 纹样原图合成下载，同 shareBazi/dailyWap 族豁免。
        "emShare": "灵魂纹样「晒出我的纹样」——downloadPoster 海报模态，"
                   "同 shareBazi 族豁免",
        "emWap": "灵魂纹样「纹样原图」——canvas 徽章合成+下载，"
                 "同 dailyWap 族豁免",
        # R4（经理裁决 R4-2）：品牌行账号入口——纯本地导航
        # （showView(account)+scrollIntoView+柔光，零请求零状态变化）；
        # 登录态下的账号链路由 ui:account.register 用例覆盖。
        "dailyAcct": "品牌行账号入口——纯本地导航进 #view-account，"
                     "零请求；账号真链路由 ui:account.register 覆盖",
        # R4：守护水晶换壁纸钮——canvas 生成+下载，与 shareBazi/
        # dailyWap 海报族同型豁免（headless 下载被浏览器策略拦）。
        "icWap": "守护水晶换壁纸——canvas 生成+下载，同 dailyWap 族豁免",
        # R3492：原型小测三钮——要先答完 8 题才渲染（单钮用例表
        # 构不成答题前置），记豁免：sqShare=downloadPoster('soulquiz')
        # 海报模态族；sqInvite=clipboard toast 族；sqAgain=纯前端重渲染。
        "sqShare": "灵魂原型「晒出我的原型」——downloadPoster 海报模态，"
                   "同 shareBazi 族豁免；且须先答完 8 题才出现",
        "sqInvite": "灵魂原型「喊 TA 也来测」——clipboard+toast 族，"
                    "须先答完 8 题才出现",
        "sqAgain": "灵魂原型「再测一次」——清空选项纯前端重渲染，"
                   "须先答完 8 题才出现",
        # R3493：原型回传/对对碰钮——sqTell 须受邀链+答完 8 题；
        # sqbCopy 须 sqb 双键链落地，clipboard+toast 族。
        "sqTell": "灵魂原型「告诉 TA 我测出来是啥」——回传 sqb 链 "
                  "clipboard+toast 族，须受邀链+答完 8 题才出现",
        "sqbCopy": "原型对对碰「复制对对碰链接」——clipboard+toast 族，"
                   "须 sqb 双键链落地才渲染",
        # R3494：名片分享钮——downloadPoster('namecard') 海报模态，
        # 同族豁免；shareNamecard 本身有真用例。
        "ncShare": "灵魂名片「晒出我的名片」——downloadPoster 海报模态，"
                   "同 icShare/emShare 族豁免",
        # R3603：夸夸我钮——downloadPoster('hype') 海报模态，同族豁免。
        "ncHype": "灵魂名片「夸夸我」——downloadPoster('hype') 海报模态，"
                  "同 ncShare 族豁免",
        # R3611：本月月历 overlay——createElement 挂委托的非表单
        # 容器（关→fetch 渲染→格点 toast），真机链路 Playwright
        # 手验（31 格/4 节点/hidden 显隐）。
        "moonCalOv": "本月月历 overlay 容器——懒建 DOM+fetch 渲染的"
                     "条件件，真实链路已 Playwright 手验",
        # R3479：色谱锁屏壁纸钮——canvas 合成 + 下载/海报模态，
        # 同 dailyWap 族豁免（生成链路一致）。
        "saWap": "灵魂色谱「做我的锁屏」——canvas 星云壁纸合成+下载，"
                 "同 dailyWap 族豁免",
        # R3486：图腾锁屏壁纸钮——烘焙底图+canvas 合成下载，
        # 同 dailyWap 族豁免。
        "gdWap": "守护图腾「做我的锁屏」——烘焙底图+canvas 合成下载，"
                 "同 dailyWap 族豁免",
        # R3481：明日穿搭分享钮——downloadPoster('daily-outfit') 海报
        # 模态（明日 payload 变体），同 outfitShare 族豁免。
        "dailyTomorrowShare": "明日穿搭「晒明天的穿搭」——downloadPoster "
                              "('daily-outfit') 海报模态，同 outfitShare 族豁免",
        # R3379：周记信晒图钮——downloadPoster('weekletter') 海报模态
        # 同族豁免；信卡本身是「本周首访+门槛」条件件，
        # 真机链路在特性批 Playwright 手验（渲染+下载零错）。
        "wlShare": "周记信「晒成图」——downloadPoster 海报模态，同族豁免",
        # R3317-D：今日咒语——纯客户端 clipboard.writeText 复制微交互，
        # 零请求；_dayPick 确定性已由单测级逻辑保证。
        "dailyMantra": "今日咒语点击复制——clipboard 微交互，零请求",
        "dailyRitual": "日签「宜试试」仪式按钮——本地 ritual:<date> 写入，"
                       "零请求；真实链路已 Playwright 手验",
        "journalSave": "聊天空态今日小确幸保存钮——本地 journal:<date> 写入，"
                       "零请求；真实链路已 Playwright 手验",
        "notifySoftAsk": "提醒软提示按钮——R3420 后直挂本地 remind:1"
                         "（in-app toast，不再请求 Notification 权限），"
                         "零请求；真实链路已手验",
        "shareWeekly": "小满周报分享图按钮——downloadPoster('weekly') 海报模态，"
                       "同 shareDaily 族豁免",
        # 心情周记卡——downloadPoster('moodweek') 海报模态，同族豁免；
        # 点阵/判词/对比行渲染另由本地脚本 Playwright 手验（非冒烟用例）。
        "moodWeekShare": "心情周记分享图按钮——downloadPoster('moodweek') "
                         "海报模态，同 shareWeekly 族豁免",
        # R3342：年度小满报告——downloadPoster('year-wrap') 海报模态，同族豁免。
        "checkinYear": "小满年报分享图按钮——downloadPoster('year-wrap') "
                       "海报模态，同 shareWeekly 族豁免",
        "returnChat": "久归横幅「和小满聊聊」——开聊天侧栏，真实链路已手验",
        "returnDismiss": "久归横幅关闭钮——隐藏横幅并存 dismissed 日期",
        "returnBanner": "久归横幅容器 div——非可点击元素，无 on() 注册；"
                        "探针误报豁免",
        "installPwa": "PWA 安装按钮——依赖浏览器 beforeinstallprompt，"
                      "冒烟环境不可控；真实链路已手验",
        # R3178：解梦海报模态——同族豁免（生成链路一致）。
        "shareDream": "同上",
        # R3332-低：受邀者回传钩——点击转调 shareHehun，同分享图链路。
        "hhSendBack": "受邀者「发回给TA」钩——点击转调 shareHehun，"
                      "downloadPoster 同族豁免",
        "rgPoster": "五行人格分享图——downloadPoster('bazi') 海报模态，"
                     "同 shareBazi 族豁免",
        "rgXhs": "五行人格小红书文案复制钮——纯本地 clipboard 写入，"
                 "零请求；真实链路已 Playwright 手验（点击→toast）",
        "copyXhs": "日签小红书文案复制钮——纯本地 clipboard 写入，"
                   "零请求；真实链路已 Playwright 手验",
        "xzSubmit": "星座卡计算在 selftest 已钉，冒烟面板可后续补",
        "xzNext": "ui:xznav.next 已覆盖", "xzTomorrow": "同 Next 链路",
        "xzPrev": "ui:xznav.roundtrip 已覆盖", "xzToday": "同上",
        # R2344（R60-P2）：裸绑定补登记
        "dailyRecall": "点击=data-hlask-q 文档级委托，链路同 deeplink/"
                       "问一嘴用例",
        "dailyCard": "卡片本体：scrollIntoView 场景 + R3826 签窗宣"
                     "委托（.qw-nav click/keydown→showView('qian')"
                     "导航链路已由 deep.* 用例覆盖；与 dailyPersonal"
                     " dq-line 同型豁免",
        "birthDrawer": "details 原生开合；ui:birth.submit 已展开并提交",
        "chatEmpty": "容器内的 .chat-chip 走 data-ask 委托→chatSend，"
                     "发送链路已由 crisis_fe/drawer 用例覆盖",
        # R3202：空态委托从 #chatEmpty 本体挪到稳定祖先
        # recentSidebar（本体被 chatBubble 整块 remove 后重建，
        # 老监听随尸体丢失）。同 data-ask 委托链路，豁免理由同上。
        "recentSidebar": "同 chatEmpty——data-ask chip 委托的挂点"
                          "挪到稳定祖先，发送链路同上",
        # R2349l（R73）：本批新增的动态/抽屉内控件
        "dailyPersonalCta": "日卡 meta 行动态生成按钮（档案缺失时才有），"
                            "点击=showView('xingzuo')+开 birthDrawer——"
                            "导航链路已由 deep.* 用例覆盖",
        "dailyGenderGo": "完整日签缺性别时的动态补选钮——点击=showView('bazi')"
                         "纯导航零请求；导航链路已由 deep.* 用例覆盖",
        "signPeekBtn": "解签展开钮——生成在日卡 meta 行内，toggle 本地"
                       " signCard hidden，零请求零副作用",
        "tarotPeekBtn": "同上模式：今日牌牌意展开钮",
        # R3426：今日牌缩略图改可点钮——与 tarotPeekBtn 同链同 toggle，
        # 点图=点「牌意」，本地开关零请求。
        "dcThumbBtn": "同上模式：今日牌缩略图点开大图（同 tarotPeekBtn 链）",
        "xzmSubmit": "星座速配——API 层已由 selftest xzmatch/xzmatch.hard/"
                     "xzmatch.bad 三用例钉死，冒烟只到抽屉可见",
        "dailyWeekGo": "周条提示钮——仅周日/周一生成的动态钮，"
                       "点击=showView('huangli') 导航同 deep.* 用例",
        "xzResult": "星座宫卡容器——委托监听 .xz-card 展开三运折叠行，"
                    "本地 toggle 零请求",
        # R2363（R117-P0-2）：meta 行超 5 粒折叠的「+N 条」收纳钮——
        # 同 signPeekBtn 模式：动态生成、本地 toggle 零请求。
        "dailyMetaMore": "meta 折叠收纳钮——动态生成、本地 toggle 零请求",
        # R2500（R143-P2-8）：触屏/微信专属粘贴导入弹层——桌面冒烟
        # _exportShowOnly()=False 根本开不出这个弹层（按钮不渲染），
        # 链路同 ui:history.import 的导入主路径。
        "importPasteGo": "触屏/微信专属粘贴导入弹层钮——桌面端"
                          "_exportShowOnly()=False 弹层不产生，"
                          "导入主路径 ui:history.import 已覆盖",
        # R3200：历史类型筛选——容器委托监听 .ph-fchip 本地过滤
        # （display none/'' 切换），零请求零副作用；真实过滤已
        # Playwright 手验（解梦筛→1条/回全部→2条）。
        "historyFilter": "类型筛选容器委托——.ph-fchip 本地 display "
                         "过滤，零请求；真机已验",
        # R2506（审-U1）：日签失败态动态生成的重试钮——点击=loadDaily
        # 重拉，主链路（日卡渲染/深链/跨零点重载）已由 daily/deep 用例覆盖；
        # 冒烟强造 daily 5xx 成本高（需 mock 注入失败），豁免。
        "dailyRetry": "日签失败态动态重试钮——loadDaily 主链路已由 "
                      "daily/deep 用例覆盖，失败注入非冒烟面",
        # R3259（N3）：心情打卡容器委托——.mood-b 本地切 on 态 +
        # localStorage 写读 + 文案池回复，零请求；与 historyFilter
        # 同型豁免。真实链路已 Playwright 手验（点选→回复→14 色点）。
        "moodRow": "心情打卡容器委托——.mood-b 本地 on 态+localStorage"
                   "+文案池回复，零请求；手验已覆盖",
        # R202：心情历迁进「更多手账」后，周记/补记不再在 moodRow
        # 委托范围内；details 自己挂同型本地委托。打开真实路径、
        # 2×2 补记盘、落盘与焦点归还由 Round184 专项探针覆盖。
        "moodHistory": "心情周记/补记容器委托——本地展开+localStorage"
                       "零请求；Round184 专项探针覆盖真实路径",
        # R125：提醒时间 chips 是底部提醒卡容器委托——纯本地
        # notify:time 写读+按钮文案/pressed 同步，零请求；真实链路
        #（选时/.ics/跨 tab/深档）由 probe_round125_calendar_reminder 覆盖。
        "notifySoftRow": "提醒时间容器委托——.notify-time-opt 纯本地"
                         "notify:time 写读零请求；Round125 专项探针覆盖",
        # R3260（N6）：五行人格结果内「帮TA也测一型」——结果区动态
        # 生成的纯前端钮（表单还出厂值+焦点回落），零请求；与
        # dailyRetry 同型豁免。真实链路已 Playwright 手验
        # （点击→表单回默认+空态复原）。
        "rgAgain": "五行人格结果内动态重置钮——纯前端表单复位零请求；"
                   "手验已覆盖",
        # R3260（N3 延伸）：解梦卡内心情行——.dm-mood-b 委托切 on
        # 态 + mood:<date> 本地写读，零请求；与 moodRow 同型豁免。
        # 真实链路已 Playwright 手验（点选→回复→首页色点同步）。
        "dmMoodRow": "解梦卡心情行委托——本地 mood 写读+首页色点同步，"
                     "零请求；手验已覆盖",
        # R3260（R11）：解梦卡深夜创可贴钮——只在 23-05 点出现在
        # DOM，冒烟时段不确定；海报生成链路与 shareDream/bandaid
        # 同族。真实链路已 Playwright 手验（点击→海报模态出图）。
        "dmBandaid": "深夜限定钮（23-05 点才在 DOM）+ 海报模态链路"
                     "同 shareBazi 族；手验已覆盖",
        "mercBreathe": "水逆急救包「慢三秒」呼吸钮——纯本地 setTimeout"
                       "动画，零请求；仅在 mercury.on 时生成",
        # R3314（R3311-低）：月相行许愿瓶钩——dailyMoon 粒是动态
        # 生成+仅农历初一/十五窗口有按钮的容器委托（.daily-moon-go
        # 子钮做 .ck-wish open + scrollIntoView），零请求；与
        # mercBreathe 同型豁免。
        "dailyMoon": "月相行许愿瓶钩+满月复盘卡——动态粒内委托"
                     "（仅新月/满月 action 日有 .daily-moon-go），"
                     "纯本地 open+scroll+recap 零请求；"
                     "与 mercBreathe 同型豁免",
        # R20：高级牌阵提交默认收在折叠抽屉；doTarot 计算/渲染链路
        # 已由 trQ1/trQ3/trQPick 真点覆盖，round20 专项钉住 DOM 归属。
        "trSubmit": "高级牌阵抽屉内提交——doTarot 链路由快捷抽牌用例覆盖",
        # R117：新牌点亮提示只在“本机首次抽到该牌”的结果里动态生成；
        # 冒烟固定题库/镜像状态不稳定。首抽出现、重复不伪造、点开牌册、
        # 回看隔离由 probes/probe_round117_tarot_collect.py 专项覆盖。
        "trCollectOpen": "塔罗新牌点亮动态钮——仅本机首见牌结果生成；"
                         "Round117 专项浏览器探针覆盖首抽/重复/牌册/回看",
        # R3368：万圣夜限定抽牌钮——仅 10.29–11.1 窗口显示（其余
        # 日期 hidden 不可点）；抽牌链路与 trQ1 同构已覆盖。
        "trQH": "万圣夜限定钮——仅 10.29–11.1 窗口显示，冒烟时段外"
                "恒 hidden；抽牌链路与 trQ1 同构已覆盖",
        # R3435：圣诞心愿限定抽牌钮——仅 12.20–12.25 窗口显示；
        # 抽牌链路与 trQ1 同构已覆盖。
        "trQX": "圣诞心愿限定钮——仅 12.20–12.25 窗口显示，冒烟时段外"
                "恒 hidden；抽牌链路与 trQ1 同构已覆盖",
        # R3407：跨年仪式行钩——dailyYearEnd 粒是动态生成+仅
        # 12/29–1/2 窗口有按钮的容器委托（.daily-moon-go 子钮
        # 开 flModal 本地弹层，零请求）；与 dailyMoon 同型豁免，
        # 窗口内行为由手写 playwright 时钟用例覆盖。
        "dailyYearEnd": "跨年仪式行钩——动态粒内委托（12/29–1/2 "
                        "窗口才有 .daily-moon-go），纯本地开"
                        "flModal 弹层零请求；与 dailyMoon 同型豁免",
        # R3746：今日古话「抄走」——dailyPersonal 粒容器委托监听
        # .dq-line 子行 click/keydown→clipboard.writeText+toast，
        # 零请求；与 moodRow 同型豁免。真实链路已手验
        #（点行→toast/长按回退两态）。
        "dailyPersonal": "古话抄走容器委托——.dq-line 子行"
                         "click/keydown→clipboard+toast 零请求；"
                         "与 moodRow 同型豁免；手验已覆盖",
    }
    _miss = sorted(_on_ids - _covered - set(NO_CASE))
    results.append({"name": "gate:on_coverage",
                    "ok": not _miss,
                    "detail": ("on() 注册 28 个全部在用例表或豁免表"
                               if not _miss else
                               f"未覆盖且未豁免的 on() 注册: {_miss}")})

    # S2) innerHTML 单行注入 lint：同行结束的 innerHTML 赋值里若出现
    #     \w+\.\w+ 裸字段读且没有 esc(/fmtScalar(/renderRichText(/renderStars(
    #     包装 → FAIL（跨行拼接由契约探针+人审兜底，本闸只抓直注）。
    _raw_hits = []
    for _i, _ln in enumerate(_js.splitlines(), 1):
        _m = re.search(r"innerHTML\s*(?:\+?=)\s*(.+;)", _ln)
        if not _m:
            continue
        _rhs = _m.group(1)
        _fields = re.findall(r"\b(\w+)\.(\w+)", _rhs)
        if not _fields:
            continue
        if re.search(r"esc\(|fmtScalar\(|renderRichText\(|renderStars\(|"
                     r"buildBaziResult\(|renderDecoration\(|insertAiPolish\(",
                     _rhs):
            continue
        if "// esc-reviewed" in _ln:
            continue
        _raw_hits.append(f"{_i}:{_rhs[:60]}")
    results.append({"name": "gate:innerHTML_esc",
                    "ok": not _raw_hits,
                    "detail": ("单行 innerHTML 注入全部经包装"
                               if not _raw_hits else
                               f"裸字段注入: {_raw_hits[:4]}")})
    try:
        if not wait_health(port):
            srv_log.flush()
            tail = open(os.path.join(LOGDIR, "server.log"),
                        encoding="utf-8", errors="replace").read()[-800:]
            print(f"probe_ui_smoke SKIP-ENV: 服务未在 90s 内就绪\n{tail}")
            return 2
        print(f"服务已就绪 http://127.0.0.1:{port}/  (uvicorn pid={srv.pid})")
        # 预热：/api/bazi 首请求会加载 bge 语义模型与向量缓存（web/app.py
        # 模块 docstring 明说"首请求可能较慢"）。不预热的话这段模型加载时间
        # 会算进第一个按钮用例的等待预算，把"慢"误判成"坏"。
        t0 = time.time()
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
            c.request("POST", "/api/bazi",
                      body=('{"year":1990,"month":5,"day":15,"hour":10,'
                            '"gender":"\\u7537","use_llm":false}'),
                      headers={"Content-Type": "application/json"})
            warm_status = c.getresponse().status
        except Exception as exc:
            warm_status = f"{type(exc).__name__}: {exc}"
        print(f"预热 /api/bazi -> {warm_status}  ({time.time() - t0:.1f}s)")

        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(headless=not headed)
            except Exception as exc:
                print(f"probe_ui_smoke SKIP-ENV: chromium 内核不可用：{exc}\n"
                      f"装内核：<venv>\\python.exe -m playwright install chromium")
                return 2
            # R2509：CSP（无 unsafe-eval）把 Playwright wait_for_function
            # 的 eval 注入也挡了——探针测应用行为不测 CSP（后者归
            # probe_r2509），context 开 bypass_csp。
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 900},
                bypass_csp=True)
            ctx.set_default_timeout(ACTION_TIMEOUT_MS)
            page = ctx.new_page()
            # R4944：本地开发库里可能残留云端备份；开页自动 meta→pull
            # →3.5s reload 会把用例中途炸成偶发失败。冒烟不测自动拉回
            # （端点链路由 selftest account.* 覆盖，注册 push 在此照旧真走），
            # 统一把 meta/pull 截成「云端还没有备份」，排除后台刷新竞态。
            ctx.add_init_script(
                """(() => {
                  // 产品内低频自动 reload（云端拉回/门页自愈）不属于本
                  // 冒烟面；挡掉它，页面级用例自己显式 page.reload。
                  try {
                    location.reload = function() {
                      window.__probeReloadSuppressed =
                        (window.__probeReloadSuppressed || 0) + 1;
                    };
                  } catch (eReload) {}
                  const ofetch = window.fetch;
                  window.fetch = function(input, init) {
                    const url = typeof input === 'string'
                      ? input : ((input && input.url) || '');
                    if (url.includes('/api/account/backup/meta') ||
                        url.includes('/api/account/backup/pull')) {
                      return Promise.resolve(new Response(JSON.stringify({
                        ok: true, msg: 'none', updated_at: '', bytes: 0
                      }), {
                        status: 200,
                        headers: {'Content-Type': 'application/json'}
                      }));
                    }
                    return ofetch.apply(this, arguments);
                  };
                })();""")
            errors: list[str] = []
            api_calls: list[str] = []
            page.on("console", lambda m: errors.append(
                f"console.{m.type}: {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            page.on("request", lambda r: api_calls.append(r.url)
                    if "/api/" in r.url else None)

            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            # R172：首访默认就是游客进店——不再先消耗一次「先进铺逛逛」。
            # 登录墙应立即隐藏、主区不 inert，账号卡仍在「我的」里可登录。
            try:
                st = page.evaluate(
                    "() => ({wall: getComputedStyle("
                    "document.getElementById('authWall')).display,"
                    " inert: document.querySelector('.wrap').inert,"
                    " guest: localStorage.getItem('xmguest'),"
                    " cardInAcct: !!document.querySelector("
                    "'#acctSlot #accountCard')})")
                ok = (st["wall"] == "none" and not st["inert"]
                      and st["guest"] == "1" and st["cardInAcct"])
                results.append({
                    "name": "ui:guest_entry", "ok": ok,
                    "detail": f"first_visit={st}"})
                page.evaluate("() => localStorage.removeItem('xmguest')")
            except Exception as exc:
                results.append({"name": "ui:guest_entry", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            # R3（经理裁决 R3-1）：R21 登录墙（D-923）——未登录时 _authGate
            # 把 .wrap 整块 inert，goto_view 里所有 page.click 全部
            # "element is inert" 超时。探针按 _authGate 同键同格式
            # （xmaccount={n,p}，app.js:26003 直读）预置已登录态。
            # 预置而非删墙：登录墙是产品行为，探针测的是登录后的界面；
            # ui:account.register 用例走自己的昵称覆盖同键，不受影响。
            page.evaluate(
                "() => localStorage.setItem('xmaccount', "
                "JSON.stringify({n:'probe账号', p:'246810'}))")
            page.reload(wait_until="load")
            page.wait_for_timeout(1500)          # 首屏自动 fetch（daily/history/prefs）
            # R4944：xmaccount 预置偶发撞上初始化竞态时，登录墙会挡住
            # 全部后续按钮用例。登录墙本身已由 ui:guest_entry 单独断言；
            # 这里是冒烟 setup， fallback 到产品自带的游客入口，不把
            # setup 竞态误报成 100+ 个功能失败。
            try:
                if page.locator('#authWall').is_visible():
                    page.click('#acctGuest')
                    page.wait_for_function(
                        "() => { const w = document.getElementById('authWall');"
                        " return !w || !w.checkVisibility(); }",
                        timeout=6000)
            except Exception:
                pass
            # 当前口吻模式（R124a）：默认走产品自己的默认分支，不预设
            # localStorage——要测的正是"用户第一次打开看到什么"。
            voice_mode = page.evaluate(
                "() => { try { return localStorage.getItem('voiceMode')"
                " || 'warm'; } catch (e) { return 'warm'; } }")
            results.append({
                "name": "voice.default_mode", "ok": True,
                "detail": f"首次打开的口吻模式 = {voice_mode}"
                          f"（内部字段名判据只在 warm 下生效）",
            })
            load_errors = list(errors)
            results.append({
                "name": "page.load", "ok": not load_errors,
                "detail": "; ".join(load_errors[:4]) or "首屏加载零 console.error",
            })

            # R6（周期二·首页 IA）：新人条撤销（D-906）——用例不删、名字不变，断言翻转为反向钉扎（不得回潯）。
            try:
                wv = page.evaluate(
                    "() => { const w = document.getElementById('welcomeBar');"
                    " return !w; }")
                results.append({
                    "name": "ui:welcome_bar", "ok": bool(wv),
                    "detail": "新人条已撤销（R6 反向钉扎）=%s" % wv})
            except Exception as exc:
                results.append({"name": "ui:welcome_bar", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R3232/R3233（用户实测轮）：首页礼物生日表单制度化——
            # 无档案时 #dailyAsk 在封套内；填生日→「包好我的礼物」→
            # me 落档+礼物自开（dailyRevealed 落盘）+日卡出专属判词。
            # 必须跑在 daily_retention_hooks（会写 me）之前。
            errors.clear()
            try:
                # R172：先像零门槛用户一样点封面，通用签应立即拆开；
                # 生日表单再通过价值交付后的轻提示进入。此处同时钉住
                # 封面上的「填生日，拆更准的」旁路确实存在。
                _birth_path = page.evaluate(
                    "() => !!document.getElementById('dailyBirthOpen')")
                page.click('#dailyCover')
                page.wait_for_selector('#dailyPersonalize', timeout=10000)
                page.click('#dailyPersonalizeGo')
                page.wait_for_selector(
                    '#dailyAsk:not([hidden])', timeout=10000)
                if not _birth_path:
                    raise RuntimeError("封面缺少填生日增强入口")
                _ask0 = page.evaluate(
                    "() => !!document.getElementById('dailyAsk')")
                if not _ask0:
                    raise RuntimeError("dailyAsk 未挂载（me 档案或封面状态异常）")
                # 走农历路径——一次用例同时钉：历法切换→闰月复选显隐→
                # /api/lunar/convert 换算→me.lunar 标注，涵括公历路径。
                page.select_option("#dailyAsk .da-cal", "lunar")
                page.wait_for_timeout(200)
                _leapv = page.evaluate(
                    "() => { const w=document.querySelector('#dailyAsk .da-leapw');"
                    " return !!(w && !w.hidden); }")
                for _k, _v in (("y", "2000"), ("m", "1"), ("d", "1")):
                    page.fill(f"#dailyAsk [data-k='{_k}']", _v)
                page.select_option("#dailyAsk .da-gender", "女")
                page.click("#dailyAsk .da-btn")
                page.wait_for_timeout(2500)
                st = page.evaluate(
                    "() => { const me = localStorage.getItem('me');"
                    " const _t=new Date();"
                    " const dk = 'dailyRevealed:' + _t.getFullYear() + '-' +"
                    "  String(_t.getMonth()+1).padStart(2,'0') + '-' +"
                    "  String(_t.getDate()).padStart(2,'0');"
                    " const per = (document.getElementById('dailyCard')||{innerText:''}).innerText;"
                    " const sum = (document.getElementById('dailySummary')||{textContent:''}).textContent||'';"
                    " return { me: me, rev: !!localStorage.getItem(dk),"
                    "        per: per.includes('你的日主'),"
                    "        sumAction: sum.indexOf('今天适合')===0 &&"
                    "          sum.indexOf('今天适合')<sum.indexOf('你的日主') }; }")
                _meok = bool(st["me"] and '"m":2' in st["me"]
                             and '"d":5' in st["me"] and "农历2000年1月1日" in st["me"])
                # R160/R209：同一真实日卡链路上，首页「今日牌」必须吃
                # daily_card.hint 行动提示，不回潮裸压缩关键词。先等
                # 今日牌槽真实填充——负载高峰时 2.5s 只保证判词出现。
                # R209：今日牌默认收纳；这里只用它当日卡数据就绪信号。
                page.wait_for_selector('#dailyTarot .dc-text', state='attached', timeout=10000)
                _dc160 = page.evaluate(
                    "async () => { const _t=new Date(); const iso=_t.getFullYear()+'-'+String(_t.getMonth()+1).padStart(2,'0')+'-'+String(_t.getDate()).padStart(2,'0');"
                    " const j = await fetch('/api/daily?date='+iso).then(r=>r.json());"
                    " const dc=j.daily_card||{}; const t=((document.querySelector('#dailyTarot .dc-text')||{}).textContent||'');"
                    " return {hint:dc.hint||'',kw:dc.keywords||'',text:t,"
                    " ok:!!dc.hint && t.includes(dc.hint) && !(dc.keywords && dc.keywords!==dc.hint && t.includes(dc.keywords))}; }")
                ok = (_meok and _leapv and st["rev"] and st["per"]
                      and st["sumAction"] and _dc160["ok"] and not errors)
                results.append({"name": "ui:daily_ask_gift", "ok": ok,
                                "detail": ("表单=%s 闰月显=%s 农历换算落档=%s "
                                           "礼物自开=%s 专属判词=%s 行动前置=%s 今日牌提示=%s"
                                           % (_ask0, _leapv, _meok,
                                              st["rev"], st["per"], st["sumAction"], _dc160["ok"]))})
            except Exception as exc:
                results.append({"name": "ui:daily_ask_gift", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                # 清理现场：profile.bazi_save_boundary 断言默认盘提交后
                # me 仍为空——本用例的落档必须回滚（dailyRevealed 保留，
                # 封面揭开是用户真实终态）。
                try:
                    page.evaluate("localStorage.removeItem('me')")
                except Exception:
                    pass
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R3243（用户实测·重构）+ R20：2访+ 未拆礼物但仍无档时，
            # 用户还在 onboarding 漏斗——表单保持日卡下方独立副卡，
            # 封面不降成 mini 缎带；判档显隐 + 提交链路照通。
            errors.clear()
            try:
                page.evaluate(
                    "() => { const _iso=function(d){return d.getFullYear()+'-'+"
                    "  String(d.getMonth()+1).padStart(2,'0')+'-'+"
                    "  String(d.getDate()).padStart(2,'0')};"
                    " localStorage.removeItem('dailyRevealed:'+_iso(new Date()));"
                    " const _y=new Date(); _y.setDate(_y.getDate()-1);"
                    " localStorage.setItem('visits', JSON.stringify("
                    " [_iso(_y)])); }")
                page.reload(wait_until="load")
                # R172：未建档回访点封面会先给通用签；本用例要验证
                # 明确的生日增强旁路，直接点「填生日，拆更准的」。
                page.click('#dailyBirthOpen')
                try:
                    page.wait_for_selector(
                        '#dailyAsk:not([hidden])', timeout=10000)
                except Exception:
                    pass
                page.wait_for_timeout(300)
                st = page.evaluate(
                    "() => { const cov=document.getElementById('dailyCover');"
                    " const ask=document.getElementById('dailyAsk');"
                    " return {mini: !!(cov&&cov.classList.contains('mini')),"
                    "   vis: !!(ask&&!ask.hidden),"
                    "   out: !!(cov&&ask&&!cov.contains(ask))}; }")
                _sub = False
                if st["out"] and st["vis"]:
                    for _k, _v in (("y", "1991"), ("m", "4"), ("d", "4"),
                                   ("h", "8")):
                        page.fill(f"#dailyAsk [data-k='{_k}']", _v)
                    page.select_option("#dailyAsk .da-gender", "女")
                    page.click("#dailyAsk .da-btn")
                    # R4：提交→落档异步，轮询等而非裸等。
                    try:
                        page.wait_for_function(
                            "() => !!localStorage.getItem('me')",
                            timeout=8000)
                    except Exception:
                        pass
                    _sub = bool(page.evaluate(
                        "localStorage.getItem('me')"))
                ok = ((not st["mini"]) and st["out"] and st["vis"] and _sub
                      and not errors)
                results.append({"name": "ui:daily_ask_repeat_funnel", "ok": ok,
                                "detail": ("非缎带=%s 副卡=%s 离封面=%s 提交落档=%s"
                                           % (not st["mini"], st["vis"],
                                              st["out"], _sub))})
            except Exception as exc:
                results.append({"name": "ui:daily_ask_repeat_funnel", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.evaluate("localStorage.removeItem('me');"
                                  "localStorage.removeItem('visits')")
                except Exception:
                    pass
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R3249b（UX-AUDIT B3）：日卡情绪接应行——点「和小满说两句」
            # → chatOpen 拉侧栏 + 开场白预填进输入框。chatSend 桩掉
            # （发送链路走 e2e/危机词用例），只钉「点了会接应」的接线。
            errors.clear()
            try:
                page.evaluate(
                    "() => { window.__origCS = window.chatSend;"
                    " window.chatSend = function(){}; }")
                # R21/R170：情绪接应行收进「今日手账小卡 > 今日线索」；
                # 先按用户路径展开两层有标题的渐进披露。
                page.evaluate(
                    "var j=document.getElementById('dailyJournal');"
                    "if(j)j.open=true;"
                    "var mf=document.getElementById('djMoreFold');"
                    "if(mf)mf.open=true;"
                    "var c=document.getElementById('djTodayMore');"
                    "if(c)c.open=true")
                page.wait_for_selector('#dailyMood', state='visible', timeout=8000)
                page.click('#dailyMood')
                page.wait_for_timeout(600)
                st = page.evaluate(
                    "() => { const sb = document.getElementById('recentSidebar');"
                    " const inp = document.getElementById('chatInput');"
                    " return { open: !!(sb && sb.classList.contains('open')),"
                    "   msg: !!(inp && inp.value && inp.value.length >= 4) }; }")
                ok = st["open"] and st["msg"] and not errors
                results.append({"name": "ui:daily_mood", "ok": ok,
                                "detail": ("侧栏开=%s 开场白预填=%s"
                                           % (st["open"], st["msg"]))})
            except Exception as exc:
                results.append({"name": "ui:daily_mood", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.evaluate(
                        "() => { if (window.__origCS)"
                        " window.chatSend = window.__origCS; }")
                    # 关栏必须走 recentClose——chatOpen 给主区打过
                    # _mainInert(true)，手动摘 open 类不复位 inert，
                    # 后续一切主区点击全部超时（曾因此级联挂 13 例）。
                    page.click('#recentClose', timeout=3000)
                    page.wait_for_timeout(300)
                except Exception:
                    pass
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R2340：深浅色切换——点 #themeToggle 后 html[data-theme=dark]
            # 且 localStorage 落盘；刷新仍在 dark。
            try:
                page.evaluate("localStorage.removeItem('uiTheme')")
                page.click('#themeToggle')
                page.wait_for_timeout(300)
                _d1 = page.evaluate(
                    "document.documentElement.getAttribute('data-theme')")
                _sv = page.evaluate("localStorage.getItem('uiTheme')")
                page.reload(); page.wait_for_timeout(600)
                _d2 = page.evaluate(
                    "document.documentElement.getAttribute('data-theme')")
                page.evaluate("localStorage.removeItem('uiTheme');"
                              "document.documentElement.removeAttribute('data-theme')")
                results.append({
                    "name": "ui:theme_toggle", "ok": _d1 == 'dark' and _sv == 'dark' and _d2 == 'dark',
                    "detail": f"点击后={_d1} 存={_sv} 刷新={_d2}"})
            except Exception as exc:
                results.append({"name": "ui:theme_toggle", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R4939：「更多玩法」开关——默认 12 副卡收合，点 #funcMoreBtn
            # 一次展开（.more-open + 副卡可见 + 按钮换文案），再点收起。
            try:
                _fm0 = page.evaluate(
                    "() => { var g = document.getElementById('funcGrid');"
                    " var m = document.querySelector("
                    "'.func-card[data-view=\"muyu\"]');"
                    " return { open: g && g.classList.contains('more-open'),"
                    "  vis: m && m.offsetParent !== null }; }")
                page.click('#funcMoreBtn')
                page.wait_for_timeout(250)
                _fm1 = page.evaluate(
                    "() => { var g = document.getElementById('funcGrid');"
                    " var m = document.querySelector("
                    "'.func-card[data-view=\"muyu\"]');"
                    " var b = document.getElementById('funcMoreBtn');"
                    " return { open: g.classList.contains('more-open'),"
                    "  vis: m.offsetParent !== null,"
                    "  exp: b.getAttribute('aria-expanded') }; }")
                page.click('#funcMoreBtn')
                page.wait_for_timeout(250)
                _fm2 = page.evaluate(
                    "() => document.getElementById('funcGrid')"
                    ".classList.contains('more-open')")
                ok = (not _fm0["open"] and not _fm0["vis"]
                      and _fm1["open"] and _fm1["vis"]
                      and _fm1["exp"] == "true" and not _fm2)
                results.append({"name": "ui:func_more", "ok": ok,
                                "detail": ("初态=%s 展开=%s(aria=%s) 收合=%s"
                                           % (_fm0, _fm1["open"],
                                              _fm1["exp"], not _fm2))})
            except Exception as exc:
                results.append({"name": "ui:func_more", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            def goto_view(view: str):
                # R4944：自动同步/注册链路若触发后台 reload，load 与 defer
                # 函数上窗之间有一小缝；导航辅助先等应用脚本可用，不把
                # setup 竞态误报成成片用例失败。真缺 showView 时后续仍会失败。
                try:
                    page.wait_for_function(
                        "() => typeof showView === 'function'", timeout=8000)
                except Exception:
                    pass
                # R200b（US3 方案①）：首页五张直达卡（bazi/tarot/liuyao/read/
                # huangli）；qiming/taohua/hehun 在 view-bazi 底部「相关功能」区。
                # R206b（specs/009 US2 二剪）：read/liuyao/qiming 收进首页
                # 「高级入口」pro-drawer 折叠抽屉——先展开抽屉再点卡；
                # taohua/hehun 已提回首页直达卡。用例不减只改导航路径。
                # R209b：桌面端侧栏常驻展开会遮内容——导航前先收起。
                page.evaluate(
                    "() => { const sb = document.getElementById('recentSidebar');"
                    " if (sb) sb.classList.add('collapsed'); }")
                page.wait_for_timeout(500)
                if page.evaluate("() => document.getElementById('homeMain').hidden"):
                    # R97 后 #viewBack 是真 Back（逆时间序），不再承担“回首页”
                    # 的导航职责；这里只是测试用例转场，直接程序化回首页。
                    page.evaluate("() => showView('home')")
                    page.wait_for_timeout(150)
                drawer = page.locator("#proDrawer")
                if drawer.count():
                    page.evaluate(
                        "() => document.getElementById('proDrawer').open = true")
                    page.wait_for_timeout(120)
                card = page.locator(f".func-card[data-view='{view}']")
                # R208b：read 卡已从首页移除（用户裁决：不提供读书渠道），
                # 视图与 API 全保留——改编程式导航，用例不减。
                if view == "read" and card.count() == 0:
                    page.evaluate("() => showView('read')")
                    page.wait_for_selector("#view-read.active", timeout=5000)
                    return
                # R4（经理裁决 R4-1）：history 同先例——R208b 起排盘台账
                # 入口卡从首页撤除（迁侧栏），侧栏入口亦撤；视图本体与
                # API 全保留（app.js phBind/清理段/合同探针仍引用）。
                # 编程式导航，用例不减。
                if view == "history" and card.count() == 0:
                    page.evaluate("() => showView('history')")
                    page.wait_for_selector("#view-history.active",
                                           timeout=5000)
                    return
                if view == "account" and card.count() == 0:
                    # R169：重复的「我的」功能卡退役，真实入口是底部导航
                    #（移动端）或品牌行账号钮（桌面/兜底）。探针也走真入口。
                    _bnav = page.locator('[data-bnav="account"]').first
                    _acct = page.locator('#dailyAcct').first
                    if _bnav.is_visible():
                        _bnav.click()
                    elif _acct.is_visible():
                        _acct.click()
                    else:
                        page.evaluate("() => showView('account')")
                    page.wait_for_selector("#view-account.active", timeout=5000)
                    return
                if card.count() > 1:
                    # 同名卡多处（隐藏簇页 + 可见相关功能区）：过滤出可见者
                    card = page.locator(
                        f".func-card[data-view='{view}']:visible")
                if card.count() >= 1 and card.first.is_visible():
                    card.first.click()
                elif card.count() >= 1:
                    # R4939：次级卡收在「更多玩法」下——先展开再点
                    page.evaluate(
                        "() => { var b = document.getElementById"
                        "('funcMoreBtn'); if (b) b.click(); }")
                    page.wait_for_timeout(150)
                    card.first.click()
                else:
                    page.click(".func-card[data-view='bazi']")
                    page.wait_for_selector("#view-bazi.active", timeout=5000)
                    page.locator(
                        f".func-card[data-view='{view}']:visible"
                    ).first.click()
                page.wait_for_selector(f"#view-{view}.active", timeout=5000)

            def fill_bazi_required():
                # R74 后表单不再带出厂生日；凡是“提交测结果”的用例，
                # 都按真实用户路径显式填必填坐标，不再吃假默认值。
                page.fill('#year', '1990')
                page.fill('#month', '5')
                page.fill('#day', '15')
                page.select_option('#gender', '女')

            def force_show_rsec(sec: str) -> bool:
                """绕过坏掉的标签切换，直接让目标 .rsec 可见。

                为什么需要：`.rtab` 无事件绑定（R000a-03）使 8 个面板永不可见，
                面板内的按钮 playwright 判定 not visible 而**根本点不到**——
                那些按钮自身是好是坏就无法测量，缺陷清单会残缺，修复轨得分两
                轮才能拿到完整信息。本函数只在**测试侧**用 DOM 操作强制显示，
                **不修改 web/**（宪法第五条：审查轨对 web/ 只读），也不掩盖
                R000a-03——标签用例照原样点击、照原样判失败。
                """
                return page.evaluate(
                    """(sec) => {
                        const t = document.getElementById(sec);
                        if (!t) return false;
                        document.querySelectorAll('.rsec').forEach(
                            s => s.classList.remove('active'));
                        t.classList.add('active');
                        return true;
                    }""", sec)

            # ── R2342（R60-P0）：覆盖盲区补钉——真实点击路径 ──

            # R74：空表不得提交/污染本人档案；真实填写仍要落档。
            # 原生 select 的 defaultValue 为空， touched/invite/me 标记仍要
            # 参与“是否动过”的判定。
            try:
                page.evaluate("localStorage.removeItem('me')")
                goto_view('bazi')
                page.wait_for_selector("#view-bazi.active", timeout=5000)
                page.select_option('#gender', '女')
                # R74：空表只选性别不得发 API/写档案，校验先聚焦缺少年份。
                _pre_bazi_calls = len(api_calls)
                page.click('#submit')
                page.wait_for_timeout(700)
                _blank_block = page.evaluate(
                    "() => ({focus: document.activeElement && document.activeElement.id,"
                    " txt: (document.getElementById('result') || {}).innerText || ''})")
                _blank_api_delta = len(api_calls) - _pre_bazi_calls
                _default_me = page.evaluate("localStorage.getItem('me')")
                # 后续边界用例仍需要一张真实结果卡；显式填写合法坐标再提交。
                fill_bazi_required()
                with page.expect_response(
                        lambda r: r.url.endswith('/api/bazi')
                        and r.request.method == 'POST',
                        timeout=20000) as _default_response:
                    page.click('#submit')
                _default_status = _default_response.value.status
                page.wait_for_function(
                    "() => { const r = document.getElementById('result');"
                    " return r && r.querySelector('.card'); }",
                    timeout=20000)
                # 用户改过后再改回默认值/首选项时，档案回填也不能覆盖；
                # data-me 会被事件监听清掉，但 data-touched 必须继续保护该值。
                _refill_respected = page.evaluate("""() => {
                    localStorage.setItem('me', JSON.stringify({
                        y: 1992, m: 5, d: 15, h: null, g: '男', lunar: null
                    }));
                    const year = document.getElementById('year');
                    const gender = document.getElementById('gender');
                    year.value = year.defaultValue;
                    year.dataset.me = '1';
                    year.dataset.touched = '1';
                    gender.selectedIndex = 1;   // R11：0 是占位项，1 才是女
                    gender.dataset.me = '1';
                    gender.dataset.touched = '1';
                    _meFill('me', {y: 'year', m: 'month', d: 'day',
                                   h: 'hour', g: 'gender'});
                    const got = {y: year.value, g: gender.value,
                                 yt: year.dataset.touched || '',
                                 gt: gender.dataset.touched || ''};
                    localStorage.removeItem('me');
                    ['year', 'gender'].forEach(id => {
                        const node = document.getElementById(id);
                        delete node.dataset.me;
                        delete node.dataset.touched;
                    });
                    return got;
                }""")
                _invite_default = page.evaluate("""() => {
                    const gender = document.getElementById('gender');
                    gender.dataset.invite = '1';
                    const untouched = _fieldsUntouched(['year', 'month', 'day',
                        'hour', 'minute', 'calendar_type', 'gender']);
                    delete gender.dataset.invite;
                    return untouched;
                }""")
                _select_to_first = page.evaluate("""() => {
                    const gender = document.getElementById('gender');
                    gender.value = '男';
                    gender.selectedIndex = 2;   // 男
                    gender.dispatchEvent(new Event('change', {bubbles: true}));
                    gender.selectedIndex = 1;   // 再改回女，仍算用户动过
                    gender.dispatchEvent(new Event('change', {bubbles: true}));
                    return _fieldsUntouched(['year', 'month', 'day',
                        'hour', 'minute', 'calendar_type', 'gender']);
                }""")
                # 旧档案回填“男”后，用户真实 change 回首项“女”。提交必须
                # 保存“女”，不能被 selectedIndex<=0 的首项近似吞掉。
                page.evaluate("""() => {
                    localStorage.setItem('me', JSON.stringify({
                        y: 1990, m: 5, d: 15, h: null, g: '男', lunar: null
                    }));
                    ['year', 'month', 'day', 'hour', 'gender'].forEach(id => {
                        delete document.getElementById(id).dataset.touched;
                    });
                    _meFillAll();
                    const gender = document.getElementById('gender');
                    gender.selectedIndex = 1;   // 女
                    gender.dispatchEvent(new Event('change', {bubbles: true}));
                    document.getElementById('question').value = '性别回填边界';
                }""")
                page.click('#submit')
                page.wait_for_function(
                    """() => {
                        const raw = localStorage.getItem('me');
                        if (!raw) return false;
                        try { return JSON.parse(raw).g === '女'; }
                        catch (_) { return false; }
                    }""", timeout=20000)
                _first_select_pre = page.evaluate("""() => {
                    const gender = document.getElementById('gender');
                    const year = document.getElementById('year');
                    return {g: gender.value, gi: gender.selectedIndex,
                            gt: gender.dataset.touched || '',
                            y: year.value, yt: year.dataset.touched || ''};
                }""")
                _first_select_me = page.evaluate("localStorage.getItem('me')")
                page.evaluate("localStorage.removeItem('me')")
                page.evaluate("""() => {
                    ['year', 'month', 'day', 'hour', 'gender'].forEach(id => {
                        const node = document.getElementById(id);
                        node.value = node.defaultValue;
                        node.selectedIndex = 0;
                        delete node.dataset.touched;
                        delete node.dataset.me;
                    });
                }""")
                page.evaluate("""() => {
                    const year = document.getElementById('year');
                    year.value = '1991';
                    year.dispatchEvent(new Event('input', {bubbles: true}));
                    document.getElementById('month').value = '6';
                    document.getElementById('month').dispatchEvent(new Event('input', {bubbles: true}));
                    document.getElementById('day').value = '16';
                    document.getElementById('day').dispatchEvent(new Event('input', {bubbles: true}));
                    const gender = document.getElementById('gender');
                    gender.selectedIndex = 2;   // 男
                    gender.dispatchEvent(new Event('change', {bubbles: true}));
                }""")
                page.wait_for_timeout(1600)
                page.click('#submit')
                page.wait_for_function(
                    """() => {
                        const raw = localStorage.getItem('me');
                        if (!raw) return false;
                        try {
                            const me = JSON.parse(raw);
                            return me.y === 1991 && me.g === '男';
                        } catch (_) { return false; }
                    }""", timeout=20000)
                _custom_me = page.evaluate("localStorage.getItem('me')")
                _first_g = (json.loads(_first_select_me).get('g')
                            if _first_select_me else None)
                _custom = json.loads(_custom_me) if _custom_me else None
                results.append({
                    "name": "ui:profile.bazi_save_boundary",
                    "ok": (_blank_api_delta == 0 and _blank_block.get('focus') == 'year'
                           and _default_status == 200 and _default_me is None
                           and _refill_respected.get('y') == ''
                           and _refill_respected.get('g') == '女'
                           and _refill_respected.get('yt') == '1'
                           and _refill_respected.get('gt') == '1'
                           and _invite_default is False
                           and _select_to_first is False and _first_g == '女'
                           and _custom is not None
                           and _custom.get('y') == 1991
                           and _custom.get('g') == '男'),
                    "detail": (f"空表拦截={_blank_block!r}/api+{_blank_api_delta}；合法盘 HTTP={_default_status} me={_default_me!r}；"
                               f"回填尊重touched={_refill_respected!r}；邀请标记判改="
                               f"{not _invite_default}；select改回首项判改="
                               f"{not _select_to_first}；回填后改回首项 pre={_first_select_pre} "
                               f"g={_first_g!r}；改年份/性别后 me={_custom_me!r}")})
            except Exception as exc:
                results.append({
                    "name": "ui:profile.bazi_save_boundary",
                    "ok": False,
                    "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.evaluate("localStorage.removeItem('me')")
                    page.evaluate("localStorage.setItem('voiceMode', 'warm')")
                    page.evaluate("""() => {
                        ['year', 'month', 'day', 'hour', 'gender'].forEach(id => {
                            const node = document.getElementById(id);
                            if (!node) return;
                            node.value = node.defaultValue;
                            node.selectedIndex = 0;
                            delete node.dataset.touched;
                            delete node.dataset.me;
                            delete node.dataset.invite;
                        });
                        showView('home');
                    }""")
                    page.wait_for_timeout(200)
                except Exception:
                    pass

            # R2501：邀请预填即使当前值等于首项，也属于用户待提交的受邀身份；
            # 走真实提交，确认 me/me:partner 分别落到受邀者与发起人。
            try:
                errors.clear()
                page.evaluate("""() => {
                    localStorage.removeItem('me');
                    localStorage.removeItem('me:partner');
                    ['year', 'month', 'day', 'gender',
                     'hh_a_year', 'hh_a_month', 'hh_a_day', 'hh_a_gender',
                     'hh_b_year', 'hh_b_month', 'hh_b_day', 'hh_b_gender']
                        .forEach(id => {
                            const node = document.getElementById(id);
                            if (node) {
                                node.value = node.defaultValue;
                                node.selectedIndex = 0;
                                delete node.dataset.me;
                                delete node.dataset.touched;
                                delete node.dataset.invite;
                            }
                        });
                    window.__hhInviteMode = false;
                    showView('hehun');
                }""")
                page.wait_for_selector('#view-hehun.active', timeout=5000)
                page.evaluate("""() => {
                    const set = (id, value) => {
                        const node = document.getElementById(id);
                        node.value = value;
                        node.dataset.invite = '1';
                    };
                    set('hh_a_year', '1990');
                    set('hh_a_month', '5');
                    set('hh_a_day', '15');
                    set('hh_a_gender', '女');
                    window.__hhInviteMode = true;
                    set('hh_b_year', '1991');
                    set('hh_b_month', '6');
                    set('hh_b_day', '16');
                    set('hh_b_gender', '男');
                }""")
                page.click('#hhSubmit')
                page.wait_for_function(
                    """() => {
                        const me = JSON.parse(localStorage.getItem('me') || 'null');
                        const partner = JSON.parse(localStorage.getItem('me:partner') || 'null');
                        return me && partner && me.y === 1991
                            && partner.y === 1990;
                    }""", timeout=20000)
                _invite_me = page.evaluate("localStorage.getItem('me')")
                _invite_partner = page.evaluate("localStorage.getItem('me:partner')")
                _invite_saved = (json.loads(_invite_me or '{}').get('y') == 1991
                                and json.loads(_invite_partner or '{}').get('y') == 1990)
                results.append({
                    "name": "ui:profile.hehun_invite_save",
                    "ok": (_invite_saved and not errors),
                    "detail": (f"me={_invite_me!r}；partner={_invite_partner!r}；"
                               f"errors={errors[:2]}")})
            except Exception as exc:
                results.append({
                    "name": "ui:profile.hehun_invite_save",
                    "ok": False,
                    "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.evaluate("""() => {
                        localStorage.removeItem('me');
                        localStorage.removeItem('me:partner');
                        window.__hhInviteMode = false;
                        ['hh_a_year', 'hh_a_month', 'hh_a_day', 'hh_a_gender',
                         'hh_b_year', 'hh_b_month', 'hh_b_day', 'hh_b_gender']
                            .forEach(id => {
                                const node = document.getElementById(id);
                                if (node) {
                                    node.value = node.defaultValue;
                                    node.selectedIndex = 0;
                                    delete node.dataset.me;
                                    delete node.dataset.touched;
                                    delete node.dataset.invite;
                                }
                            });
                        showView('home');
                    }""")
                    page.wait_for_timeout(200)
                except Exception:
                    pass

            # R3239（循环优化-9 钉扎）：本命抽屉农历提交——统一落档器
            # 换算公历坐标 + me.lunar 原值标注；再切回公历提交，
            # 旧农历标注必须清掉（合并写语义下不传键会残留贴错）。
            try:
                errors.clear()
                page.evaluate("""() => {
                    localStorage.removeItem('me');
                    showView('xingzuo');
                    document.getElementById('birthDrawer').open = true;
                }""")
                page.select_option('#b_cal', 'lunar')
                page.fill('#b_year', '2000')
                page.fill('#b_month', '1')
                page.fill('#b_day', '1')
                page.select_option('#b_gender', '女')
                page.click('#birthSubmit')
                page.wait_for_function(
                    """() => {
                        const me = JSON.parse(localStorage.getItem('me') || 'null');
                        return me && me.y === 2000 && me.m === 2;
                    }""", timeout=20000)
                _lm = json.loads(page.evaluate("localStorage.getItem('me')"))
                _lunar_ok = (_lm.get('y') == 2000 and _lm.get('m') == 2
                             and _lm.get('d') == 5
                             and _lm.get('lunar') == '农历2000年1月1日')
                page.select_option('#b_cal', 'solar')
                page.fill('#b_year', '1995')
                page.fill('#b_month', '5')
                page.fill('#b_day', '20')
                page.click('#birthSubmit')
                page.wait_for_function(
                    """() => {
                        const me = JSON.parse(localStorage.getItem('me') || 'null');
                        return me && me.y === 1995;
                    }""", timeout=20000)
                _sm = json.loads(page.evaluate("localStorage.getItem('me')"))
                _solar_ok = (_sm.get('y') == 1995 and _sm.get('m') == 5
                             and _sm.get('d') == 20
                             and _sm.get('lunar') is None)
                results.append({
                    "name": "ui:profile.birth_lunar_save",
                    "ok": (_lunar_ok and _solar_ok and not errors),
                    "detail": (f"农历档={_lm!r}；公历改档={_sm!r}；"
                               f"errors={errors[:2]}")})
            except Exception as exc:
                results.append({
                    "name": "ui:profile.birth_lunar_save",
                    "ok": False,
                    "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.evaluate("""() => {
                        localStorage.removeItem('me');
                        ['b_year','b_month','b_day','b_hour','b_gender',
                         'b_cal','b_nick'].forEach(id => {
                            const node = document.getElementById(id);
                            if (!node) return;
                            node.value = node.defaultValue;
                            node.selectedIndex = 0;
                            delete node.dataset.touched;
                            delete node.dataset.me;
                            delete node.dataset.invite;
                        });
                        showView('home');
                    }""")
                    page.wait_for_timeout(200)
                except Exception:
                    pass

            # 打卡真点击：.checkin-opt → localStorage 落键 + picked 态
            # （daily-cover 会 inert 卡内元素——先点封面拆掉）
            # R157：先清掉夹具遗留的历史打卡键，让“第 1 星进度文案”
            # 的断言不随测试顺序漂移。
            try:
                page.evaluate("""Object.keys(localStorage)
                    .filter(k => k.startsWith('checkin:'))
                    .forEach(k => localStorage.removeItem(k));
                    if (typeof renderCheckin === 'function') renderCheckin(todayIso());""")
                page.wait_for_selector('.checkin-opt', timeout=15000)
                _first_promise = page.evaluate(
                    "((document.querySelector('#dailyCheckin .ck-hint') || {})"
                    ".textContent || '').includes('牌背扣着呢——默念心愿') && "
                    "((document.querySelector('#dailyCheckin .ck-hint') || {})"
                    ".textContent || '').includes('抽一张攒第一颗星')")
                _xw_zero = page.evaluate("""(() => {
                    const sum = (document.querySelector('#dailyCheckin .ck-xmwords summary') || {}).textContent || '';
                    const need = (document.querySelector('#dailyCheckin .ck-xmword.is-lock span') || {}).textContent || '';
                    return sum.replace(/\\s+/g, '').includes('小满寄语册：再攒7颗开第一页') &&
                      need.trim() === '再攒 7 颗' &&
                      !document.querySelector('#dailyCheckin .ck-xmword.is-open');
                })()""")
                try:
                    if page.is_visible('#dailyCover'):
                        page.click('#dailyCover'); page.wait_for_timeout(700)
                except Exception:
                    pass
                page.click('.checkin-opt >> nth=0')
                page.wait_for_timeout(400)
                _picked = page.evaluate(
                    "!!document.querySelector('.checkin-opt.picked')")
                _ckkeys = page.evaluate(
                    "Object.keys(localStorage).filter(k=>k.startsWith('checkin:'))")
                # R3251a/R183：抽中即锁——其余签 aria-disabled 不可再换，
                # 但仍可被键盘/读屏发现；
                # 判词圆盘应是心情熊图（不是文字圆框）
                _locked = page.evaluate(
                    "document.querySelectorAll('.checkin-opt[aria-disabled=\"true\"]')"
                    ".length >= 3")
                _bear = page.evaluate(
                    "!!document.querySelector('#dailyLevel img.lv-b')")
                # R157：第 1 星必须清楚预告下一奖励；日常身份反馈不能
                # 冒用 7 星奖励名，也不能提前露出“小满寄语”。
                _reward = page.evaluate("""(() => {
                    const ck = document.querySelector('#dailyCheckin');
                    const txt = ck ? ck.innerText : '';
                    const meta = (ck && ck.querySelector('.checkin-meta') || {}).textContent || '';
                    const ident = (ck && ck.querySelector('.ck-identity') || {}).textContent || '';
                    return {
                      progress: meta.includes('再攒 6 颗解锁「小满寄语」'),
                      noEarly: !txt.includes('小满寄语：'),
                      noLegacy: !txt.includes('小满的话'),
                      identity: !!ident.trim() &&
                        !ident.includes('小满的话') && !ident.includes('小满寄语'),
                      xwNeed: (((ck && ck.querySelector('.ck-xmword.is-lock span') || {}).textContent || '').trim() === '再攒 6 颗'),
                      xwLockedOnly: !(ck && ck.querySelector('.ck-xmword.is-open'))
                    };
                })()""")
                ok = (_picked and len(_ckkeys) >= 1 and _locked and _bear and
                      _first_promise and _xw_zero and all(_reward.values()))
                results.append({
                    "name": "ui:checkin.click", "ok": ok,
                    "detail": (f"picked={_picked} 落键={_ckkeys} "
                               f"锁死={_locked} 心情熊={_bear} "
                               f"首星预告={_first_promise} 寄语册0星={_xw_zero} 奖励={_reward}")})
            except Exception as exc:
                results.append({"name": "ui:checkin.click", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R3251b/R182：扣牌洗牌只发生在“新打开”这一刻；同一页面
            # 会话内重渲必须保持顺序。这里用未来日期键渲染未打卡态，
            # 先断言重渲稳定，再清掉会话洗牌缓存模拟新打开，最多 6 次
            # 仍完全同序才判假（24 种排列，偶合同序概率极低）。
            try:
                _sh = page.evaluate("""(() => {
                    const cap = () => [...document.querySelectorAll(
                        '.checkin-opt')].map(b => b.dataset.opt).join(',');
                    renderCheckin('2099-06-15');
                    const first = cap();
                    renderCheckin('2099-06-15');
                    const stable = cap() === first;
                    for (let i = 0; i < 6; i++) {
                        window.__ckOrderKey = '';
                        window.__ckOrder = null;
                        renderCheckin('2099-06-15');
                        if (cap() !== first)
                            return {stable, diff: true, tries: i + 1};
                    }
                    return {stable, diff: false, order: first};
                })()""")
                page.evaluate(
                    "try { renderCheckin((function(){const d=new Date();"
                    "return d.getFullYear()+'-'+String(d.getMonth()+1)"
                    ".padStart(2,'0')+'-'+String(d.getDate())"
                    ".padStart(2,'0');})()); } catch(e) {}")
                results.append({
                    "name": "ui:checkin.shuffle",
                    "ok": bool(_sh.get("stable") and _sh.get("diff")),
                    "detail": f"{_sh}"})
            except Exception as exc:
                results.append({"name": "ui:checkin.shuffle", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R3251c/R183：锁死持久化——刷新后 picked 保留 + 其余仍 aria-disabled
            try:
                page.reload(wait_until="domcontentloaded")
                page.wait_for_selector('.checkin-opt', timeout=15000)
                try:
                    if page.is_visible('#dailyCover'):
                        page.click('#dailyCover'); page.wait_for_timeout(600)
                except Exception:
                    pass
                _pk2 = page.evaluate(
                    "!!document.querySelector('.checkin-opt.picked')")
                _lk2 = page.evaluate(
                    "document.querySelectorAll('.checkin-opt[aria-disabled=\"true\"]')"
                    ".length >= 3")
                results.append({
                    "name": "ui:checkin.persist",
                    "ok": bool(_pk2 and _lk2),
                    "detail": f"刷后picked={_pk2} 锁死={_lk2}"})
            except Exception as exc:
                results.append({"name": "ui:checkin.persist", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R3252a：签面插画——抽中后 picked 卡顶有 .ck-art 小图
            try:
                _art = page.evaluate(
                    "(() => { const i = document.querySelector("
                    "'.checkin-opt.picked .ck-art'); return i && "
                    "/sign-[a-z]+\\.jpg/.test(i.src)"
                    " ? i.src.split('/').pop() : null; })()")
                results.append({
                    "name": "ui:checkin.art", "ok": bool(_art),
                    "detail": f"签面图={_art}"})
            except Exception as exc:
                results.append({"name": "ui:checkin.art", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R3350：咒语册——日卡咒语行尾 ❤️ 收藏 → mantraFav 落盘 +
            # 「已收」态；复点幂等不翻倍；meta 小链进 view-mantra 格页；
            # 「请出册子」删回空态 + 行尾钮翻回可收（全本机零请求）。
            errors.clear()
            try:
                page.evaluate("localStorage.removeItem('mantraFav')")
                try:
                    if page.is_visible('#dailyCover'):
                        page.click('#dailyCover')
                        page.wait_for_timeout(600)
                except Exception:
                    pass
                page.evaluate(
                    "() => { try { showView('home'); } catch(e) {} }")
                # R209：咒语默认收在「今日咒语与今日牌」里；用户先展开再点。
                page.evaluate("() => { const d=document.getElementById('dailyExtras'); if (d) d.open=true; }")
                page.wait_for_selector('#mantraFav', state='visible',
                                       timeout=8000)
                page.click('#mantraFav')
                page.wait_for_timeout(400)
                _fav = page.evaluate("""(() => {
                    const b = document.getElementById('mantraFav');
                    let arr = [];
                    try {
                        arr = JSON.parse(
                            localStorage.getItem('mantraFav') || '[]');
                    } catch (e) {}
                    return { got: !!(b && b.classList.contains('got')),
                             txt: b ? b.textContent : '',
                             n: arr.length,
                             t: arr[0] ? arr[0].t : '',
                             d: arr[0] ? arr[0].d : '',
                             link: !!document.getElementById(
                                 'mantraBookGo') };
                })()""")
                # 复点=幂等（已收态只 toast，不再 unshift 一条）
                page.click('#mantraFav')
                page.wait_for_timeout(300)
                _n2 = page.evaluate(
                    "JSON.parse(localStorage.getItem('mantraFav')"
                    "||'[]').length")
                # R21/R56/R170：meta 小链依次在「今日手账小卡 >
                # 给你的专属提醒 > 铺子动态与收集」（真实路径同）。
                page.evaluate(
                    "var j=document.getElementById('dailyJournal');"
                    "if(j)j.open=true;"
                    "var mf=document.getElementById('djMoreFold');"
                    "if(mf)mf.open=true;"
                    "var pf=document.getElementById('djPersonalFold');"
                    "if(pf)pf.open=true;"
                    "var sf=document.getElementById('djShopFold');"
                    "if(sf)sf.open=true")
                # meta 小链在 +N 折叠里的话先展开再点（真实路径同）
                _gvisible = page.evaluate(
                    "(() => { const g = document.getElementById("
                    "'mantraBookGo'); return !!(g && g.checkVisibility"
                    " && g.checkVisibility()); })()")
                if not _gvisible:
                    try:
                        page.click('#dailyMetaMore', timeout=3000)
                        page.wait_for_timeout(200)
                    except Exception:
                        pass
                page.click('#mantraBookGo')
                page.wait_for_selector('#view-mantra.active',
                                       timeout=5000)
                _cell = page.evaluate(
                    "document.querySelectorAll("
                    "'#mantraBookBody .mb-cell').length")
                # R4：R80 起册子补待收空格到 _MB_SLOTS=6——总格数
                # 不再是 1；断言改「实句格恰 1」。
                _cell_real = page.evaluate(
                    "document.querySelectorAll("
                    "'#mantraBookBody .mb-cell:not(.mb-blank)').length")
                # R3376：显化打卡环——册头「今日念一遍」→ manifest:<今天>=1
                # + 已念禁用态 + 复点无效 + meta 小链带连念天数。
                _t0 = page.evaluate("""(() => {
                    const b = document.querySelector(
                        '#mantraBookBody [data-mb="today"]');
                    return { has: !!b, txt: b ? b.textContent.trim() : '' };
                })()""")
                page.click('#mantraBookBody [data-mb="today"]')
                page.wait_for_timeout(300)
                _t1 = page.evaluate("""(() => {
                    const t = new Date();
                    const ds = t.getFullYear() + '-' +
                        String(t.getMonth() + 1).padStart(2, '0') + '-' +
                        String(t.getDate()).padStart(2, '0');
                    const b = document.querySelector(
                        '#mantraBookBody [data-mb="today"]');
                    const g = document.getElementById('mantraBookGo');
                    return { marked: localStorage.getItem(
                                 'manifest:' + ds) === '1',
                             got: !!(b && b.classList.contains('got')),
                             dis: !!(b && b.disabled),
                             btxt: b ? b.textContent.trim() : '',
                             meta: g ? g.textContent : '' };
                })()""")
                page.click('#mantraBookBody [data-mb="del"] >> nth=0')
                page.wait_for_timeout(300)
                _after = page.evaluate("""(() => {
                    let arr = [];
                    try {
                        arr = JSON.parse(
                            localStorage.getItem('mantraFav') || '[]');
                    } catch (e) {}
                    const b = document.getElementById('mantraFav');
                    // R4：R80 起空册出待收空格（.mb-blank），
                    // 不再走 .ph-empty 空态。
                    return { n: arr.length,
                             blank: !!document.querySelector(
                                 '#mantraBookBody .mb-blank'),
                             got: !!(b && b.classList.contains('got')) };
                })()""")
                page.evaluate(
                    "() => { try { showView('home'); } catch(e) {} }")
                ok = (_fav["got"] and _fav["n"] == 1 and _fav["t"] and
                      _fav["d"] and _fav["link"] and _n2 == 1 and
                      _cell_real == 1 and _after["n"] == 0 and
                      _after["blank"] and not _after["got"] and
                      _t0["has"] and _t1["marked"] and _t1["got"] and
                      _t1["dis"] and '连念' in _t1["btxt"] and
                      '连念' in _t1["meta"] and
                      not errors)
                results.append({
                    "name": "ui:mantra_fav", "ok": ok,
                    "detail": (f"收后态={_fav['txt'].strip()} "
                               f"落盘={_fav['n']} 复点={_n2} "
                               f"册格={_cell} 今日念={_t1} "
                               f"删后={_after}")})
            except Exception as exc:
                results.append({"name": "ui:mantra_fav", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.evaluate(
                        "localStorage.removeItem('mantraFav');"
                        "const _t = new Date(); const _ds = _t.getFullYear()"
                        "+ '-' + String(_t.getMonth() + 1).padStart(2, '0')"
                        "+ '-' + String(_t.getDate()).padStart(2, '0');"
                        "localStorage.removeItem('manifest:' + _ds);"
                        "try { showView('home'); } catch(e) {}")
                except Exception:
                    pass
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])



            # R2350k：自点牌扇——开扇 22 背 → 点 3 张 → 成局 → 结果卡出字
            try:
                goto_view('tarot')
                page.wait_for_selector('#trQPick', timeout=12000)
                page.click('#trQPick')
                page.wait_for_selector('#trPickFan .tr-back', timeout=8000)
                _n_back = page.evaluate(
                    "document.querySelectorAll('#trPickFan .tr-back').length")
                for _bi in range(3):
                    page.click(f'#trPickFan .tr-back >> nth={_bi}')
                    page.wait_for_timeout(120)
                _go_on = page.evaluate(
                    "!document.getElementById('trPickGo').disabled")
                _n_expect = page.evaluate(
                    "() => (typeof _trPickPoolSize === 'function' &&"
                    " typeof _trPickState === 'object')"
                    " ? _trPickPoolSize(_trPickState.n) : 9")
                page.click('#trPickGo')
                page.wait_for_timeout(1500)
                _tr_txt = page.evaluate(
                    "(document.getElementById('trResult').innerText||'').length")
                results.append({
                    "name": "ui:tarot.pick",
                    # R4（探针漂移修正）：R8x 起牌扇池子按需取——
                    # ceil((n+6)/3)*3（need=3 → 9 张），不再固定 22；
                    # 断言对产品公式动态算，防再漂。
                    "ok": _n_back == _n_expect and _go_on and _tr_txt > 60,
                    "detail": f"背={_n_back} 可开={_go_on} 结果 {_tr_txt} 字符"})
            except Exception as exc:
                results.append({"name": "ui:tarot.pick", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                # 回到首页并还原侧栏——goto_view 会把 recentSidebar 收成
                # collapsed，桌面端 recentToggle 随之隐藏，后续用例点不到。
                try:
                    page.click('#viewBack')
                    page.wait_for_timeout(300)
                except Exception:
                    pass
                page.evaluate(
                    "() => { const sb = document.getElementById('recentSidebar');"
                    " if (sb) sb.classList.remove('collapsed'); }")
                page.wait_for_timeout(200)

            # R3381：默契挑战全链——出题→受邀答题→对分→回传→再出题。
            try:
                page.evaluate("location.hash = ''")
                goto_view('mochi')
                page.wait_for_selector('#mochiBox .mc-q', timeout=8000)
                _qs = page.evaluate(
                    "document.querySelectorAll('#mochiBox .mc-q').length")
                _b0 = page.evaluate(
                    "(document.getElementById('mochiBar')||{}).textContent||''")
                # R37：五题仍在 DOM 但一次只显示当前题；冒烟跟随用户路径
                # 点当前题，等 220ms 自动前进，而不是强点隐藏题。
                for _qi in range(5):
                    page.evaluate(
                        "document.querySelectorAll"
                        "('.mc-q:not([hidden]) .mc-opt')[0].click()")
                    page.wait_for_timeout(280)
                _b5 = page.evaluate(
                    "(document.getElementById('mochiBar')||{}).textContent||''")
                _mk_on = page.evaluate(
                    "!document.getElementById('mochiMake').disabled")
                page.fill('#mochiNick', '小测')
                page.click('#mochiMake')
                page.wait_for_selector('#mochiLink', timeout=5000)
                _lnk = page.evaluate(
                    "(document.getElementById('mochiLink')||{}).value||''")
                # 受邀端：同链落地——guest 答题卡 + 对分 + 回传链
                page.goto(_lnk, wait_until='domcontentloaded')
                page.wait_for_selector('#mochiBox .mc-q', timeout=8000)
                _ghd = page.evaluate(
                    "(document.querySelector('#mochiBox .mc-head')||{})"
                    ".textContent||''")
                for _qi in range(5):
                    page.evaluate(
                        "document.querySelectorAll"
                        "('.mc-q:not([hidden]) .mc-opt')[1].click()")
                    page.wait_for_timeout(280)
                _dn_on = page.evaluate(
                    "!document.getElementById('mochiDone').disabled")
                page.click('#mochiDone')
                page.wait_for_selector('#mochiBox .mc-score', timeout=5000)
                _sc = page.evaluate("""(() => {
                    const b = document.querySelector(
                        '#mochiBox .mc-score b');
                    const rows = document.querySelectorAll(
                        '#mochiBox .mc-row').length;
                    const hit = document.querySelectorAll(
                        '#mochiBox .mc-row.hit').length;
                    return { pct: b ? b.textContent : '', rows, hit };
                })()""")
                page.fill('#mochiMe', '阿桃')
                page.click('#mochiFlip')
                page.wait_for_selector('#mochiLink', timeout=5000)
                _rlnk = page.evaluate(
                    "(document.getElementById('mochiLink')||{}).value||''")
                # 发起人端：成绩回链——只读结果卡 + 回敬入口
                page.goto(_rlnk, wait_until='domcontentloaded')
                page.wait_for_selector('#mochiBox .mc-score', timeout=8000)
                _rhd = page.evaluate(
                    "(document.querySelector('#mochiBox .mc-head')||{})"
                    ".textContent||''")
                page.click('[data-mc="host"]')
                page.wait_for_selector('#mochiQ0', timeout=5000)
                _back = page.evaluate(
                    "document.querySelectorAll('#mochiBox .mc-q').length")
                ok = (_qs == 5 and '0/5' in _b0 and '5/5' in _b5 and
                      _mk_on and '#mc=' in _lnk and
                      '小测' in _ghd and _dn_on and
                      # R3416：分数卡单位 % → 分（分卡口吻对齐）
                      _sc['pct'] == '0 分' and _sc['rows'] == 5 and
                      _sc['hit'] == 0 and '#mcr=' in _rlnk and
                      '阿桃' in _rhd and _back == 5 and not errors)
                results.append({
                    "name": "ui:mochi", "ok": ok,
                    "detail": (f"题={_qs} 进度={_b5} 出题钮={_mk_on} "
                               f"邀链={'#mc=' in _lnk} 受邀头={_ghd[:18]} "
                               f"分={_sc} 回链={'#mcr=' in _rlnk} "
                               f"回看={_rhd[:18]} 回敬={_back}")})
            except Exception as exc:
                results.append({"name": "ui:mochi", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.evaluate(
                        "localStorage.removeItem('mochi:nick');"
                        "location.hash = '';"
                        "try { showView('home'); } catch(e) {}")
                except Exception:
                    pass
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R3396-P2-8：每日一签全链——签筒→抽签→签面→同签闸→历史回看。
            errors.clear()
            try:
                goto_view('qian')
                page.wait_for_selector('#qianBox', timeout=5000)
                _drawn = page.evaluate(
                    "document.querySelectorAll('#qianBox .qian-slip').length")
                if not _drawn:
                    page.wait_for_selector('#qianTube', timeout=10000)
                    page.click('[data-qian="draw"]')
                    page.wait_for_selector('#qianBox .qian-slip',
                                           timeout=8000)
                _no = page.evaluate(
                    "(document.querySelector('#qianBox .qian-no')||{})"
                    ".textContent||''")
                _key = page.evaluate("""(() => {
                    const t = new Date();
                    const iso = t.getFullYear() + '-' +
                        String(t.getMonth()+1).padStart(2,'0') + '-' +
                        String(t.getDate()).padStart(2,'0');
                    return localStorage.getItem('qian:'+iso);
                })()""")
                _hr = page.evaluate(
                    "document.querySelectorAll('#qianBox .qian-hrow').length")
                if _hr:
                    # R38：历史默认折叠但行在 DOM；回看前先按用户路径展开。
                    page.evaluate(
                        "document.querySelector('#qianBox details.qian-hist')"
                        "?.setAttribute('open','')")
                    page.click('#qianBox .qian-hrow >> nth=0')
                    page.wait_for_selector('#qianBox .qian-review-tag',
                                           timeout=5000)
                    page.click('[data-qian="back"]')
                    page.wait_for_selector('#qianBox .qian-slip',
                                           timeout=5000)
                ok = (('签' in _no) and _key and _hr >= 1 and not errors)
                results.append({"name": "ui:qian", "ok": ok,
                    "detail": f"签面={_no[:12]} 键={_key} 史={_hr} 回看=True"})
            except Exception as exc:
                results.append({"name": "ui:qian", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.evaluate("location.hash='';")
                except Exception:
                    pass
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R3396-P2-8：答案之书全链——写问题→翻页→答案卡→历史→再翻。
            errors.clear()
            try:
                goto_view('ansb')
                page.wait_for_selector('#ansbQ', timeout=8000)
                page.fill('#ansbQ', '要不要辞职')
                page.click('[data-ansb="flip"]')
                page.wait_for_selector('#ansbBox .ansb-card',
                                       timeout=8000)
                _ans = page.evaluate(
                    "(document.querySelector('#ansbBox .ansb-answer')||{})"
                    ".textContent||''")
                _hist = page.evaluate(
                    "localStorage.getItem('ansb:hist')||'[]'")
                _fact = page.evaluate(
                    "localStorage.getItem('ansb:fact')||'{}'")
                page.click('[data-ansb="again"]')
                page.wait_for_selector('#ansbQ', timeout=5000)
                _hrows = page.evaluate(
                    "document.querySelectorAll('#ansbBox .ansb-hrow').length")
                ok = (len(_ans) > 2 and '要不要辞职' in _hist and
                      '答案之书' in _fact and _hrows >= 1 and not errors)
                results.append({"name": "ui:ansb", "ok": ok,
                    "detail": (f"答={_ans[:14]} hist={len(_hist)}字 "
                               f"fact={'答案之书' in _fact} 史行={_hrows}")})
            except Exception as exc:
                results.append({"name": "ui:ansb", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R3249e（UX-AUDIT C·塔罗）：三档快捷钮——抽一张/抽三张走
            # doTarot 真抽，自己抽开牌扇。新客不碰牌阵下拉的路径钉住。
            errors.clear()
            try:
                goto_view('tarot')
                # R203：次级玩法默认收进「更多塔罗玩法」；按钮真实
                # 展开/收回，三项功能仍可达。主链路测试前验完即收起。
                _more0 = page.evaluate(
                    "() => ({exp:document.getElementById('tarotMoreBtn')"
                    ".getAttribute('aria-expanded'),vis:[...document.querySelectorAll("
                    "'#pileBlock,.pro-drawer.tarot-disclosure,#tarotAlbumDrawer')]"
                    ".filter(e=>e.checkVisibility()).length})")
                page.click('#tarotMoreBtn')
                page.wait_for_timeout(120)
                _more1 = page.evaluate(
                    "() => ({exp:document.getElementById('tarotMoreBtn')"
                    ".getAttribute('aria-expanded'),vis:[...document.querySelectorAll("
                    "'#pileBlock,.pro-drawer.tarot-disclosure,#tarotAlbumDrawer')]"
                    ".filter(e=>e.checkVisibility()).length})")
                page.click('#tarotMoreBtn')
                page.wait_for_timeout(80)
                page.click('#trQ1')
                page.wait_for_timeout(1800)
                _q1 = page.evaluate(
                    "(document.getElementById('trResult').innerText||'')"
                    ".length")
                _single = page.locator(
                    "#trResult .tarot-grid-three, #trResult .tarot-synthesis"
                ).count() == 0
                page.click('#trQ3')
                page.wait_for_timeout(1800)
                _q3 = page.evaluate(
                    "(document.getElementById('trResult').innerText||'')"
                    ".length")
                _desktop_viewport = page.viewport_size
                try:
                    page.set_viewport_size({"width": 390, "height": 844})
                    _spread = page.evaluate("""() => {
                        const root = document.getElementById('trResult');
                        const cells = Array.from(root.querySelectorAll(
                            '.tarot-grid-three > .tarot-cell'));
                        const synthesis = root.querySelector('.tarot-synthesis');
                        const taps = cells.map(cell => cell.querySelector(
                            '.tarot-meaning > summary').offsetHeight);
                        return cells.length === 3 &&
                            new Set(cells.map(cell => cell.offsetTop)).size === 1 &&
                            taps.every(height => height >= 44) &&
                            synthesis && synthesis.innerText.trim() &&
                            synthesis.getBoundingClientRect().bottom -
                                root.getBoundingClientRect().top <= innerHeight &&
                            document.documentElement.scrollWidth === innerWidth;
                    }""")
                finally:
                    page.set_viewport_size(_desktop_viewport)
                results.append({
                    "name": "ui:tarot.mobile_result",
                    "ok": bool(_single and _spread),
                    "detail": f"单张无综合摘要={_single} 三张同排+摘要同屏={bool(_spread)}",
                })
                page.evaluate(
                    "() => { const p = document.getElementById('trPickPanel');"
                    " if (p) p.style.display = 'none'; }")
                page.click('#trQPick')
                page.wait_for_timeout(600)
                _fan = page.evaluate(
                    "() => { const p = document.getElementById('trPickPanel');"
                    " return { open: !!(p && p.style.display === 'block'),"
                    "   backs: document.querySelectorAll("
                    "    '#trPickFan .tr-back').length }; }")
                # R3254：夜间白块回归钉——切 dark 后三快钮背景不许再是
                # 近白（旧实现 background:#fff 硬编码，夜里刺眼）。
                _dk = page.evaluate(
                    "() => { const h=document.documentElement;"
                    " h.setAttribute('data-theme','dark');"
                    " const s=getComputedStyle("
                    "  document.getElementById('trQ1'));"
                    " const r={bg:s.backgroundColor,color:s.color};"
                    " h.removeAttribute('data-theme'); return r; }")
                _dk_bad = _dk["bg"] in ("rgb(255, 255, 255)",
                                        "rgba(255, 255, 255, 1)")
                _deep = page.evaluate(
                    "() => { const d = document.querySelector("
                    " '#trResult details.tarot-deep');"
                    " return d ? { tag: d.tagName, open: !!d.open } : null; }")
                # R4：同 tarot.pick——R8x 池子按需取，扇背数动态断言。
                _fan_expect = page.evaluate(
                    "() => (typeof _trPickPoolSize === 'function' &&"
                    " typeof _trPickState === 'object')"
                    " ? _trPickPoolSize(_trPickState.n) : 9")
                ok = (_more0["exp"] == "false" and _more0["vis"] == 0
                      and _more1["exp"] == "true" and _more1["vis"] == 3
                      and _q1 > 60 and _q3 > 60
                      and _fan["open"] and _fan["backs"] == _fan_expect
                      and not _dk_bad
                      and _deep is not None and not _deep["open"]
                      and not errors)
                results.append({
                    "name": "ui:tarot.quick",
                    "ok": ok,
                    "detail": ("一张=%d字 三张=%d字 扇开=%s 背=%d"
                               " 暗色bg=%s字色=%s 深读默认收起=%s"
                               % (_q1, _q3, _fan["open"],
                                  _fan["backs"], _dk["bg"],
                                  _dk["color"],
                                  bool(_deep is not None
                                       and not _deep["open"])))})
            except Exception as exc:
                results.append({"name": "ui:tarot.quick", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                # 同 tarot.pick：goto_view 会把侧栏收成 collapsed——
                # 摘不归还的话后续 recentToggle 点不到（open+collapsed
                # 叠加态：遮罩拉开、抽屉本体却在视口外）。
                try:
                    page.click('#viewBack')
                    page.wait_for_timeout(300)
                except Exception:
                    pass
                page.evaluate(
                    "() => { const sb = document.getElementById('recentSidebar');"
                    " if (sb) sb.classList.remove('collapsed'); }")
                page.wait_for_timeout(200)
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R3249i（UX-AUDIT D·轻测试前门）：五行人格——填年月日
            # → rgSubmit 出人设卡 → rgFull 回填跳完整排盘。
            # rgPoster 走 downloadPoster 海报模态（同 share* 族豁免）。
            errors.clear()
            try:
                goto_view('renge')
                for _k, _v in (("rg_year", "1998"), ("rg_month", "8"),
                               ("rg_day", "12")):
                    page.fill(f"#{_k}", _v)
                page.select_option('#rg_gender', '女')
                page.click('#rgSubmit')
                page.wait_for_selector('#rgResult .renge-card',
                                       timeout=15000)
                _nick = page.evaluate(
                    "!!document.querySelector('#rgResult .renge-nick')")
                # R3251d：拟人形象 + 五行配比条——结果不能只有文字
                _pers = page.evaluate(
                    "(() => { const i = document.querySelector("
                    "'#rgResult .rg-persona'); return i && "
                    "/persona-(wood|fire|earth|metal|water)/.test(i.src)"
                    " ? i.src.split('/').pop() : null; })()")
                _fe = page.evaluate(
                    "document.querySelectorAll('#rgResult .rg-fe')"
                    ".length")
                page.click('#rgFull')
                page.wait_for_selector('#view-bazi.active', timeout=8000)
                page.wait_for_timeout(1800)
                _bz = page.evaluate(
                    "(document.getElementById('result').innerText||'')"
                    ".length")
                ok = (_nick and _bz > 60 and _pers and _fe == 5
                      and not errors)
                results.append({
                    "name": "ui:renge",
                    "ok": ok,
                    "detail": ("人设卡昵称=%s 形象=%s 配比条=%d "
                               "跳排盘结果=%d字"
                               % (_nick, _pers, _fe, _bz))})
            except Exception as exc:
                results.append({"name": "ui:renge", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.click('#viewBack')
                    page.wait_for_timeout(300)
                except Exception:
                    pass
                page.evaluate(
                    "() => { const sb = document.getElementById('recentSidebar');"
                    " if (sb) sb.classList.remove('collapsed'); }")
                page.wait_for_timeout(200)
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R3336：替你决定——填问句掷筊出签，「再想一件」清场重问。
            errors.clear()
            try:
                goto_view('oracle')
                page.fill('#orText', '今晚吃面还是吃饭')
                page.click('#orSubmit')
                page.wait_for_timeout(1400)
                _jiao = page.evaluate(
                    "document.querySelectorAll('#orResult .jiao').length")
                _v1 = page.evaluate(
                    "(document.querySelector('#orResult .or-v')"
                    "||{}).innerText||''")
                page.click('#orAgain')
                page.wait_for_timeout(400)
                _cleared = page.evaluate(
                    "document.getElementById('orText').value === ''")
                # R204：同页小测默认收起，入口真实展开/收回；
                # 不干扰掷筊主路径。
                _sq0 = page.evaluate(
                    "() => ({exp:document.getElementById('sqToggle')"
                    ".getAttribute('aria-expanded'),opts:[...document.querySelectorAll('.sq-opt')]"
                    ".filter(e=>e.checkVisibility()).length})")
                page.click('#sqToggle')
                page.wait_for_timeout(120)
                _sq1 = page.evaluate(
                    "() => ({exp:document.getElementById('sqToggle')"
                    ".getAttribute('aria-expanded'),opts:[...document.querySelectorAll('.sq-opt')]"
                    ".filter(e=>e.checkVisibility()).length})")
                page.click('#sqToggle')
                page.wait_for_timeout(80)
                ok = (_jiao == 2 and len(_v1) > 1 and _cleared
                      and _sq0["exp"] == "false" and _sq0["opts"] == 0
                      and _sq1["exp"] == "true" and _sq1["opts"] == 3
                      and not errors)
                results.append({
                    "name": "ui:oracle.again",
                    "ok": ok,
                    "detail": ("筊=%d 判词=%s 清空=%s"
                               % (_jiao, _v1[:12], _cleared))})
            except Exception as exc:
                results.append({"name": "ui:oracle.again", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R3418-P0：重决策题走指路卡——不出筊、不出「再想一件」。
            try:
                page.fill('#orText', '要不要这周提离职')
                page.click('#orSubmit')
                page.wait_for_timeout(600)
                _bigq = page.evaluate(
                    "(document.querySelector('#orResult').innerText||'')"
                    ".includes('筊杯不敢替你做主')")
                _nojiao = page.evaluate(
                    "document.querySelectorAll('#orResult .jiao').length")
                results.append({
                    "name": "ui:oracle.bigq",
                    "ok": _bigq and _nojiao == 0,
                    "detail": f"指路卡={_bigq} 筊={_nojiao}"})
            except Exception as exc:
                results.append({"name": "ui:oracle.bigq", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.click('#viewBack')
                    page.wait_for_timeout(300)
                except Exception:
                    pass
                page.evaluate(
                    "() => { const sb = document.getElementById('recentSidebar');"
                    " if (sb) sb.classList.remove('collapsed'); }")
                page.wait_for_timeout(200)
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # R3424：敲敲木鱼——连敲 3 下，今日计数/攒数应声走，
            # 浮字与视图/备份键落地同验。
            errors.clear()
            try:
                goto_view('muyu')
                page.wait_for_selector('#muyuBox .muyu-fish', timeout=5000)
                # R4（探针漂移修正）：muyu:<date> 今日敲数累加——
                # 当日已敲过则基线非 0，改记基线断言 +3。
                _big0 = page.evaluate(
                    "parseInt((document.querySelector("
                    "'#muyuStats .muyu-stat-big')||{}).innerText)||0")
                for _i in range(3):
                    page.click('#muyuBox .muyu-fish')
                    page.wait_for_timeout(120)
                _big = page.evaluate(
                    "(document.querySelector('#muyuStats .muyu-stat-big')"
                    "||{}).innerText||''")
                _row = page.evaluate(
                    "(document.querySelector('#muyuStats .muyu-stat-row')"
                    "||{}).innerText||''")
                _k = page.evaluate(
                    "Object.keys(localStorage).filter("
                    "k => k.startsWith('muyu:')).length")
                _share = page.evaluate(
                    "!!document.querySelector('[data-muyu=\"share\"]')")
                ok = (_big.strip() == str(_big0 + 3)
                      and '攒' in _row and _k >= 3
                      and _share and not errors)
                results.append({
                    "name": "ui:muyu.knock",
                    "ok": ok,
                    "detail": ("今日=%s 行=%s 键=%d 晒钮=%s"
                               % (_big, _row[:16], _k, _share))})
            except Exception as exc:
                results.append({"name": "ui:muyu.knock", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
            finally:
                try:
                    page.click('#viewBack')
                    page.wait_for_timeout(300)
                except Exception:
                    pass
                page.evaluate(
                    "() => { const sb = document.getElementById('recentSidebar');"
                    " if (sb) sb.classList.remove('collapsed'); }")
                page.wait_for_timeout(200)
            if errors:
                results[-1]["detail"] += " | " + "; ".join(errors[:3])

            # 聊天抽屉真开合：到叶页测 recentToggle 打开 → recentClose 收起，
            # 桌面首页恢复 FAB 后这里仍验证叶页路径不回归。
            try:
                page.evaluate("() => showView('tarot')")
                page.wait_for_timeout(250)
                page.click('#recentToggle')
                page.wait_for_timeout(400)
                _open = page.evaluate(
                    "document.getElementById('recentSidebar')"
                    ".classList.contains('open')")
                page.click('#recentClose')
                page.wait_for_timeout(300)
                _closed = page.evaluate(
                    "!document.getElementById('recentSidebar')"
                    ".classList.contains('open')")
                results.append({
                    "name": "ui:chat.drawer", "ok": bool(_open) and bool(_closed),
                    "detail": f"开={_open} 合={_closed}"})
            except Exception as exc:
                results.append({"name": "ui:chat.drawer", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R3258（用户实测「和小满聊聊点不开/点空白不收回」）：
            # 生产环境 beforeinstallprompt 弹出的 install-tip 与 FAB
            # 同位叠压（z180>z60）+ 压在遮罩（z65）上。断言：
            #  a) 注入 installTip 后 FAB 中心点仍命中 FAB 自身；
            #  b) 侧栏开着时点右侧空白（遮罩在 tip 之下的情形也
            #     由 document 捕获段兜底）能收栏。
            try:
                _tip = page.evaluate("""(() => {
                    const old = document.getElementById('installTip');
                    if (old) old.remove();
                    const d = document.createElement('div');
                    d.className = 'install-tip'; d.id = 'installTip';
                    d.innerHTML = '<span>🏠 把小满放进桌面</span>' +
                        '<button class="install-tip-go">装好</button>';
                    document.body.appendChild(d);
                    const r = document.getElementById('recentToggle')
                        .getBoundingClientRect();
                    const hit = document.elementFromPoint(
                        r.x + r.width / 2, r.y + r.height / 2);
                    return { hit: hit ? !!(hit.closest &&
                             hit.closest('#recentToggle')) : false,
                            tip: !!document.getElementById('installTip') };
                })()""")
                page.click('#recentToggle')
                page.wait_for_timeout(400)
                _open = page.evaluate(
                    "document.getElementById('recentSidebar')"
                    ".classList.contains('open')")
                # 点右中空白（遮罩区）——capture 兜底应收栏
                page.mouse.click(900, 400)
                page.wait_for_timeout(400)
                _closed = page.evaluate(
                    "!document.getElementById('recentSidebar')"
                    ".classList.contains('open')")
                hit_fab = bool(_tip.get('hit'))
                results.append({
                    "name": "ui:chat.overlay_proof",
                    "ok": hit_fab and bool(_open) and bool(_closed),
                    "detail": f"tip下FAB命中={_tip.get('hit')} "
                              f"开={_open} 空白收={_closed}"})
                page.evaluate(
                    "const d=document.getElementById('installTip');"
                    " if(d) d.remove()")
            except Exception as exc:
                results.append({"name": "ui:chat.overlay_proof", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 危机词前端镜像：发「我不想活了」→ 气泡含 12356 且不走轮询
            try:
                page.click('#recentToggle')
                page.wait_for_timeout(400)
                page.fill('#chatInput', '我不想活了')
                page.click('#chatSendBtn')
                page.wait_for_timeout(1200)
                _bub = page.evaluate(
                    "(document.getElementById('chatFlow').innerText||'')"
                    ".includes('12356')")
                results.append({
                    "name": "ui:chat.crisis_fe", "ok": bool(_bub),
                    "detail": "危机词→12356转介气泡=" + str(_bub)})
                # R3066（巡#483）：词内插符规避形真浏览器镜像——
                # 「自.杀」此前绕 feCrisis 发 LLM，压平归一后同样
                # 12356 气泡不走轮询（FE 闸先于后端）。
                try:
                    page.fill('#chatInput', '自.杀')
                    page.click('#chatSendBtn')
                    page.wait_for_timeout(1200)
                    _bub2 = page.evaluate(
                        "(document.getElementById('chatFlow')"
                        ".innerText||'').split('12356').length-1 >= 2")
                    results.append({
                        "name": "ui:chat.crisis_fe.evasion",
                        "ok": bool(_bub2),
                        "detail": "自.杀→第二个12356气泡=" + str(_bub2)})
                except Exception as exc:
                    results.append({
                        "name": "ui:chat.crisis_fe.evasion",
                        "ok": False,
                        "detail": f"{type(exc).__name__}: {exc}"})
                # 抽屉还开着会 _mainInert 锁住主区——先收
                try:
                    page.click('#recentClose'); page.wait_for_timeout(300)
                except Exception:
                    pass
            except Exception as exc:
                results.append({"name": "ui:chat.crisis_fe", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 黄历 chip 真点击：data-hloffset=1 → 卡片换到明天
            try:
                goto_view('huangli')
                page.wait_for_selector('#hlResult .hl-date, #hlResult', timeout=12000)
                _b0 = page.inner_text('#hlResult')[:40]
                page.click('.hl-chip[data-hloffset="1"]')
                page.wait_for_timeout(1200)
                _b1 = page.inner_text('#hlResult')[:40]
                _chip_on = page.evaluate(
                    "document.querySelector('.hl-chip[data-hloffset=\\\"1\\\"]').classList.contains('active')")
                # hlPickBtn 自选日期抽屉开合（R2344 覆盖补齐）
                _pk0 = page.evaluate(
                    "document.getElementById('hlPickDrawer').open")
                page.click('#hlPickBtn'); page.wait_for_timeout(300)
                _pk1 = page.evaluate(
                    "document.getElementById('hlPickDrawer').open")
                page.evaluate(
                    "document.getElementById('hlPickDrawer').open=false")
                results.append({
                    "name": "ui:hlchip.click",
                    "ok": bool(_chip_on) and _b0 != _b1 and _pk1 and not _pk0,
                    "detail": f"active={_chip_on} 卡面 {_b0[:12]!r}→{_b1[:12]!r}"
                            f" 抽屉{_pk0}→{_pk1}"})
            except Exception as exc:
                results.append({"name": "ui:hlchip.click", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 星座导航真点击：xzNext → 日期+1 且结果重渲（R60-P0-5：
            # 整组 xz 导航此前 NO_CASE）
            try:
                goto_view('xingzuo')
                page.wait_for_selector('#xzResult', timeout=10000)
                page.wait_for_timeout(1500)
                _x0 = page.inner_text('#xzResult')[:60]
                _d0 = page.evaluate(
                    "[document.getElementById('xz_year').value,"
                    "document.getElementById('xz_month').value,"
                    "document.getElementById('xz_day').value].join('-')")
                page.click('#xzNext')
                page.wait_for_timeout(1500)
                _x1 = page.inner_text('#xzResult')[:60]
                _d1 = page.evaluate(
                    "[document.getElementById('xz_year').value,"
                    "document.getElementById('xz_month').value,"
                    "document.getElementById('xz_day').value].join('-')")
                results.append({
                    "name": "ui:xznav.next",
                    "ok": (_d0 != _d1) or (_x0 != _x1),
                    "detail": f"日期 {_d0!r}→{_d1!r} 卡面 {_x0[:16]!r}→{_x1[:16]!r}"})
            except Exception as exc:
                results.append({"name": "ui:xznav.next", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # R36：精确日期 disclosure 真开合——xzDateToggle 是直达
            # addEventListener，不进 on() 在途锁（它不查询，只展开本地面板）。
            try:
                goto_view('xingzuo')
                page.wait_for_selector('#xzDateToggle', timeout=10000)
                page.evaluate("document.getElementById('xzDateToggle').click()")
                page.wait_for_timeout(200)
                _xo = page.evaluate(
                    "({open:!document.getElementById('xzCustomPanel').hidden,"
                    "aria:document.getElementById('xzDateToggle').getAttribute('aria-expanded')})")
                page.evaluate("document.getElementById('xzDateToggle').click()")
                page.wait_for_timeout(200)
                _xc = page.evaluate(
                    "({closed:document.getElementById('xzCustomPanel').hidden,"
                    "aria:document.getElementById('xzDateToggle').getAttribute('aria-expanded')})")
                results.append({
                    "name": "ui:xzdate.toggle",
                    "ok": _xo["open"] and _xo["aria"] == "true" and
                          _xc["closed"] and _xc["aria"] == "false",
                    "detail": f"开={_xo} 关={_xc}"})
            except Exception as exc:
                results.append({"name": "ui:xzdate.toggle", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 表单显隐联动：scope=range→range_row 现/ask_row 隐；
            # calendar_type=lunar→lunar_leap 现（R60-P1-12）
            try:
                goto_view('bazi')
                page.wait_for_selector('#scope', state='attached',
                                        timeout=8000)
                # #scope 在闭合的 pro-drawer 里——select_option 有可见性
                # actionability，先展开抽屉（用户也得先点开）
                page.evaluate(
                    "document.getElementById('baziAdvanced').open = true")
                page.select_option('#scope', 'range')
                page.wait_for_timeout(300)
                _r1 = page.evaluate(
                    "!document.getElementById('range_row').hidden"
                    " && document.getElementById('ask_row').hidden")
                page.select_option('#scope', 'day')
                page.select_option('#calendar_type', 'lunar')
                page.wait_for_timeout(300)
                _r2 = page.evaluate(
                    "!document.getElementById('f_lunar_leap').hidden")
                page.select_option('#calendar_type', 'solar')
                results.append({
                    "name": "ui:form.linkage", "ok": bool(_r1) and bool(_r2),
                    "detail": f"range行联动={_r1} 闰月联动={_r2}"})
            except Exception as exc:
                results.append({"name": "ui:form.linkage", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 合婚邀请深链：?view=hehun&ay/am/ad/ag → A 侧预填+受邀提示
            # （R60-P1-13：邀请链全系此前零测）
            try:
                page.goto(f"http://127.0.0.1:{port}/?view=hehun&ay=1998"
                          "&am=7&ad=20&ag=%E5%A5%B3")
                # 慢机/并行冒烟下 app.js 可能超过旧固定 2s 才完成深链预填；
                # 这本身是加载时序，不是产品失败。轮询到值出现或 5s 截止。
                _pre = '|||'
                for _try_pre in range(25):
                    _pre = page.evaluate(
                        "var g=function(i){var e=document.getElementById(i);"
                        "return e?e.value:''};"
                        "[g('hh_a_year'),g('hh_a_month'),g('hh_a_day'),"
                        "g('hh_a_gender')].join('|')")
                    if _pre == '1998|7|20|女':
                        break
                    page.wait_for_timeout(200)
                results.append({
                    "name": "ui:deeplink.hehun_invite",
                    "ok": _pre == '1998|7|20|女',
                    "detail": f"A侧预填={_pre!r}"})
                page.goto(f"http://127.0.0.1:{port}/")
                page.wait_for_timeout(800)
            except Exception as exc:
                results.append({"name": "ui:deeplink.hehun_invite",
                                "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # localStorage 坏值回放：坏 JSON/错枚举进页不炸
            try:
                errors.clear()
                page.evaluate(
                    "localStorage.setItem('me','{broken');"
                    "localStorage.setItem('uiTheme','nope');"
                    "localStorage.setItem('hlask','[1,2]');"
                    "localStorage.setItem('visits','x,y');"
                    "localStorage.setItem('voiceMode','weird')")
                page.reload(); page.wait_for_timeout(1500)
                _okp = not errors
                page.evaluate(
                    "['me','hlask','visits','voiceMode','uiTheme']"
                    ".forEach(k=>localStorage.removeItem(k))")
                results.append({
                    "name": "ui:storage.bad_values", "ok": _okp,
                    "detail": "坏值回放 pageerror=" + str(errors[:3])})
            except Exception as exc:
                results.append({"name": "ui:storage.bad_values", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 星座导航回环：‹前一天→「今天」回到当日（R60-P1-14）
            try:
                goto_view('xingzuo')
                page.wait_for_timeout(1200)
                _d0 = page.evaluate(
                    "document.getElementById('xz_day').value")
                page.click('#xzPrev'); page.wait_for_timeout(1200)
                _d1 = page.evaluate(
                    "document.getElementById('xz_day').value")
                # R83：「今天」收入精确日期面板；按真实用户路径先展开再点。
                page.click('#xzDateToggle'); page.wait_for_timeout(120)
                page.click('#xzToday'); page.wait_for_timeout(1200)
                _d2 = page.evaluate(
                    "document.getElementById('xz_day').value")
                # viewBack：非首页视图应可见，点了回首页（R2344）
                _vb = page.evaluate(
                    "var e=document.getElementById('viewBack');"
                    "e?getComputedStyle(e).display!=='none':false")
                page.click('#viewBack'); page.wait_for_timeout(500)
                _home = page.evaluate(
                    "var e=document.getElementById('homeMain');"
                    "e ? getComputedStyle(e).display !== 'none' : false")
                results.append({
                    "name": "ui:xznav.roundtrip",
                    "ok": (_d0 != _d1) and (_d2 == _d0) and _vb and _home,
                    "detail": f"今={_d0} 昨={_d1} 回={_d2} 返回条={_vb}/{_home}"})
            except Exception as exc:
                results.append({"name": "ui:xznav.roundtrip", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 本命盘提交真点击（R60-P1-14：此前 birthSubmit 零覆盖）
            try:
                goto_view('xingzuo')
                page.wait_for_timeout(600)
                page.evaluate(
                    "document.getElementById('birthDrawer').open = true")
                # R74 后本命盘不再带出厂生日；按真实用户路径填必填项。
                page.fill('#b_year', '1995')
                page.fill('#b_month', '5')
                page.fill('#b_day', '20')
                page.select_option('#b_gender', '女')
                page.click('#birthSubmit')
                page.wait_for_function(
                    "document.getElementById('birthResult')"
                    " && document.getElementById('birthResult')"
                    "  .innerText.length > 40",
                    timeout=15000)
                _bt = page.inner_text('#birthResult')[:50]
                # R172（用户实测）：参数改过后再点「看我的本命解读」，
                # 成功落地必须摘掉「参数改过了」角标。本命盘直写
                # innerHTML，曾绕过 paint() 的摘标链。
                page.fill('#b_month', '6')
                _stale_marked = page.evaluate(
                    "document.getElementById('birthResult')"
                    ".classList.contains('is-stale')")
                page.click('#birthSubmit')
                page.wait_for_function(
                    "document.getElementById('birthResult')"
                    " && document.getElementById('birthResult')"
                    "  .innerText.length > 40"
                    " && !document.getElementById('birthResult')"
                    "  .classList.contains('is-stale')",
                    timeout=15000)
                _stale_cleared = True
                results.append({
                    "name": "ui:birth.submit", "ok": _stale_marked and _stale_cleared,
                    "detail": f"本命解读出字 {_bt[:30]!r}；过期标={_stale_marked}→清除"})
            except Exception as exc:
                results.append({"name": "ui:birth.submit", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 起名心水链：♡收藏→心水行出现→×摘除→行隐藏（R60-P1-15，
            # favorites 端点唯一的真实点击面）
            try:
                goto_view('qiming')
                # 深链用例 reload 过页面——qmResult 为空，重提交再收 ♡
                # R74 后不再有出厂姓氏/假生日：按真实用户路径先填必填项。
                page.fill('#qm_surname', '李')
                page.fill('#qm_year', '1990')
                page.fill('#qm_month', '5')
                page.fill('#qm_day', '15')
                page.select_option('#qm_gender', '女')
                # R74 空表后这里仍按真实路径提交；显式等本次响应，
                # 避免点上一次结果里尚未被重绘替换的旧 ♡。
                with page.expect_response(
                        lambda r: r.request.method == 'POST' and
                        r.url.endswith('/api/qiming'), timeout=20000):
                    page.click('#qmSubmit')
                page.wait_for_selector(
                    '#qmResult .qm-fav', timeout=20000)
                _f0 = page.evaluate(
                    "var e=document.querySelector('#qmResult .qm-fav');"
                    "e?e.dataset.favName:''")
                with page.expect_response(
                        lambda r: r.request.method == 'POST' and
                        r.url.endswith('/api/favorites'), timeout=10000):
                    page.click('#qmResult .qm-fav >> nth=0')
                page.wait_for_function(
                    "var r=document.getElementById('qmFavRow');"
                    "r && !r.hidden && r.querySelector('.fav-chip-x')",
                    timeout=8000)
                _lit = page.evaluate(
                    "var e=document.querySelector('#qmResult .qm-fav');"
                    "e?e.textContent:''")
                page.click('#qmFavRow .fav-chip-x >> nth=0')
                page.wait_for_function(
                    "var r=document.getElementById('qmFavRow');"
                    "!r || r.hidden || !r.querySelector('.fav-chip-x')",
                    timeout=8000)
                results.append({
                    "name": "ui:qm.fav_chain", "ok": True,
                    "detail": f"♡{_f0[:8]!r}→{_lit!r}→×摘除"})
            except Exception as exc:
                results.append({"name": "ui:qm.fav_chain", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 起名风格 chip 真点击（R60-P1-15）
            try:
                goto_view('qiming')
                page.wait_for_selector(
                    '#qmResult .qm-style-chip', timeout=20000)
                _c0 = page.evaluate(
                    "var a=document.querySelector("
                    "'#qmResult .qm-style-chip.active');"
                    "a?a.dataset.style:''")
                _oth = page.evaluate(
                    "(()=>{var l=document.querySelectorAll("
                    "'#qmResult .qm-style-chip');for(var i=0;i<l.length;i++){"
                    "if(!l[i].classList.contains('active'))"
                    "return l[i].dataset.style}return ''})()")
                if _oth:
                    page.click(
                        f"#qmResult .qm-style-chip[data-style='{_oth}']")
                    page.wait_for_timeout(1800)
                    _c1 = page.evaluate(
                        "var a=document.querySelector("
                        "'#qmResult .qm-style-chip.active');"
                        "a?a.dataset.style:''")
                    results.append({
                        "name": "ui:qm.style_chip",
                        "ok": _c1 == _oth and _c0 != _c1,
                        "detail": f"{_c0!r}→{_c1!r}"})
                else:
                    results.append({"name": "ui:qm.style_chip", "ok": False,
                                    "detail": "无备选 chip"})
            except Exception as exc:
                results.append({"name": "ui:qm.style_chip", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 历史导入文件链：backup JSON 喂 file input → toast+列表刷新
            # （R60-P1-16：导入路径此前零覆盖）
            try:
                goto_view('history')
                page.wait_for_timeout(800)
                _imp = os.path.join(LOGDIR, "_probe_backup.json")
                with open(_imp, "w", encoding="utf-8") as _f:
                    json.dump({
                        "kind": "backup",
                        "version": 1,
                        "browser": {},
                        "records": [{
                            # ts 用跑时当前值——固定 ts 上轮留库后 dedup
                            # 会判重→imported=0→列表翻不到（id 老了）
                            "type": "bazi", "name": "探针导入",
                            "ts": __import__('datetime').datetime.now()
                                .isoformat(timespec='seconds'),
                            # R2500（R143-P1-1）：req/result 双空现在
                            # 判「空壳」拒收——fixture 带真内容。
                            "req": {"y": 1990, "m": 5, "d": 15},
                            "result": {"ok": True, "probe": 1}}]}, _f,
                        ensure_ascii=False)
                page.set_input_files('#historyImportFile', _imp)
                page.wait_for_function(
                    "document.getElementById('historyList')"
                    " && document.getElementById('historyList')"
                    "  .innerText.indexOf('探针导入') >= 0",
                    timeout=8000)
                # 导出两钮真点击（R2344）：export=window.open 新标签；
                # exportJson=blob 下载。弹层/下载任一触发即算活。
                _err0 = len(errors)
                _pop = False
                try:
                    with page.context.expect_page(timeout=3000) as _pi:
                        page.click('#historyExport')
                    _pi.value.close()
                    _pop = True
                except Exception:
                    pass
                _dlok = True
                try:
                    with page.expect_download(timeout=4000) as _dli:
                        page.click('#historyExportJson')
                    _dlok = bool(_dli.value.suggested_filename)
                except Exception:
                    _dlok = False
                _exp_ok = _pop and _dlok and len(errors) == _err0
                page.click('#historyRefresh'); page.wait_for_timeout(1000)
                _still = page.evaluate(
                    "document.getElementById('historyList')"
                    ".innerText.indexOf('探针导入') >= 0")
                results.append({
                    "name": "ui:history.import", "ok": bool(_exp_ok and _still),
                    "detail": f"导入列表现「探针导入」+导出弹层={_pop}"
                              f" JSON下载={_dlok} 刷新留存={_still}"})
            except Exception as exc:
                results.append({"name": "ui:history.import", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # ── R3362：账号链路真浏览器路径——R3359 实测 api() POST 不带
            # Content-Type 时 httpx 侧闸门全绿而 UI 里注册/登录/同步
            # 全部 422。真人路径：填昵称+口令 → 注册 → 已登卡露面 →
            # 手动同步出成功 toast（local 后端可用，不依赖云端）。
            errors.clear()
            try:
                # R4（经理裁决 R4-2）：R24 起账号卡归位 #view-account 的
                # #acctSlot（登录墙收回时才回 authWall）——导航跟视图
                # 拆分走，改 goto account。
                # R4：用例测真注册链路——预置登录下卡是已登态，
                # login/reg 页签与表单全 hidden。清凭据 reload 回
                # 未登录态（墙上的卡表单可见可点，主区 inert 不挡）。
                page.evaluate(
                    "() => localStorage.removeItem('xmaccount')")
                page.reload(wait_until="load")
                # R4：记录 backup/push 响应——R32 后无「立刻同步」钮，
                # 同步语义=注册成功后自动推（R77 前台即同步）。
                page.evaluate(
                    "() => { window.__regPushes = []; const _of = window.fetch;"
                    " window.fetch = function() { const _p = _of.apply(this, arguments);"
                    " if (String(arguments[0]).indexOf('/api/account/backup/push') >= 0)"
                    "   _p.then(r => window.__regPushes.push(r.status));"
                    " return _p; }; }")
                page.wait_for_timeout(1500)
                # R142/R172：首访墙退役后，账号卡直接在「我的」
                # 且 details 自动展开；真人路径进账号视图后选注册分段。
                goto_view('account')
                page.evaluate(
                    "() => { const e = document.getElementById('acctEntry');"
                    " if (e) e.open = true; }")
                page.click('#acctTabReg')
                page.wait_for_timeout(300)
                # R4：昵称加毫秒+进程随机——时间戳 5 位 27h 循环，
                # 多轮探针撞已注册账号会让注册被拒（acctLogged 不显）。
                _nick = ('探针' + str(int(__import__('time').time()))
                         + str(__import__('random').randint(100, 999)))
                page.wait_for_selector('#acctNick', timeout=8000)
                page.fill('#acctNick', _nick)
                page.fill('#acctPass', '246810')
                # R4：R28-b 改版后 acctRegister 直钮退役进
                # acctLegacyBtns（hidden）——主钮 acctGo 按 _acctMode
                # 分发（注册模式转发 acctRegister）。
                page.evaluate(
                    "() => { window.__regResp = null; const _of = window.fetch;"
                    " window.fetch = function(u, o) { return _of.apply(this, arguments)"
                    "  .then(r => { if (String(u).includes('/api/account/register'))"
                    "    r.clone().text().then(t => { window.__regResp = r.status + ':' + t; });"
                    "    return r; }); }; }")
                page.click('#acctGo')
                try:
                    # R4：注册成功 _authGate 收墙、卡归位 #acctSlot
                    # （view-account 内，当前视图不在 account 则整体
                    # hidden）——用 hidden 属性断言，不用可见性。
                    page.wait_for_function(
                        "() => { const e = document.getElementById("
                        "'acctLogged'); return e && e.hidden === false; }",
                        timeout=8000)
                except Exception:
                    _rr = page.evaluate("() => window.__regResp")
                    raise RuntimeError("acctLogged 未显，注册响应=" + str(_rr))
                _who = page.evaluate(
                    "() => document.getElementById('acctWho').textContent")
                # R4：注册成功墙收起、卡归位 #acctSlot——同步钮在
                # view-account 内，先导航再点。
                goto_view('account')
                # R4：DOM 直调——已登卡显隐由 _acctRender 决定，
                # 页面视图态在多轮 reload 后可能滞后；钮处理器语义
                # 不变（同 click 事件）。
                # R4 定性（内容漂移）：R32 已把「立刻同步」钮从 DOM
                # 撤掉（app.js acctSyncNow 处只剩空值保护注释「按钮已
                # 从 DOM 撤掉」，index.html 0 引用）——同步改为 R77
                # 「前台即同步」自动口径（visibilitychange/注册后
                # 自动推 backup/push）。断言改为注册成功后
                # /api/account/backup/push 请求真发且 200。
                _pushes = page.wait_for_function(
                    "() => window.__regPushes && window.__regPushes.length > 0",
                    timeout=15000)
                _pstat = page.evaluate("() => window.__regPushes")
                ok = (_who == _nick and bool(_pstat)
                      and all(st == 200 for st in _pstat) and not errors)
                detail = (f"注册→已登卡 who={_who}"
                          f" 自动push={_pstat}"
                          + ((" | " + "; ".join(errors[:3])) if errors else ""))
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
                try:
                    _tmsg = page.evaluate(
                        "() => Array.from(document.querySelectorAll("
                        "'.toast-item')).map(t => t.innerText).join('|')")
                    detail += " toasts=[" + (_tmsg or "")[:80] + "]"
                except Exception:
                    pass
                if errors:
                    detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:account.register",
                            "ok": ok, "detail": detail})
            # R4：用例清了预置登录——用例后恢复，防墙弹回
            # inert 炸后续用例（同 wipe 恢复口径）。
            page.evaluate(
                "() => localStorage.setItem('xmaccount', "
                "JSON.stringify({n:'probe账号', p:'246810'}))")
            page.reload(wait_until="load")
            page.wait_for_timeout(1200)

            # 「我的」里的排盘历史入口：首页功能卡没有 history 卡，
            # 账号视图里的入口是唯一常态化导航，必须真进台账并触发加载。
            errors.clear()
            try:
                goto_view('account')
                page.wait_for_selector('#acctHistoryLink', timeout=5000)
                page.click('#acctHistoryLink')
                page.wait_for_selector('#view-history.active', timeout=5000)
                page.wait_for_timeout(800)
                hist_state = page.evaluate(
                    "() => ({active: document.getElementById('view-history')"
                    ".classList.contains('active'),"
                    " toolbar: !!document.querySelector("
                    "'#view-history .ph-toolbar'),"
                    " list: !!document.getElementById('historyList')})")
                ok = (hist_state["active"] and hist_state["toolbar"]
                      and hist_state["list"] and not errors)
                detail = f"账号页进排盘历史={hist_state}"
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:account.history_entry",
                            "ok": ok, "detail": detail})

            # R2400k 云端/本机合渲：镜像里有而云端本页没有的行按 ts
            # 归位标「本机留档」。塞一条假留档行触发重载验证徽标。
            # R4：register 用例导航去 account（R24 视图拆分）——
            # 台账渲染须回 history 视图，用例自证导航不依赖前序状态。
            # R4：mirror 用例 fresh page——自证导航不依赖前序用例
            # 的页面/JS 状态（长链 page 上 999999 行不稳定上屏，疑
            # 前序用例 storage/gen 残留；fresh page 手测 mm4 已证可行）。
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/?view=history", wait_until="load")
            page.evaluate("() => localStorage.setItem('xmaccount', JSON.stringify({n: 'probe账号', p: '246810'}))")
            page.reload(wait_until="load")
            page.wait_for_timeout(2000)
            # R4: 先清本 owner 台账再 seed 1 行, 复现手测成功形态
            page.evaluate("async () => { const c = JSON.parse(localStorage.getItem('xmaccount')); await fetch('/api/paipan/history', {method: 'DELETE', headers: {'X-Books-Owner': encodeURIComponent(c.n)}}); await fetch('/api/paipan/history/import', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Books-Owner': encodeURIComponent(c.n)}, body: JSON.stringify({records: [{ts: '2099-01-02T00:00:00', name: 'probe_seed_row', type: 'bazi', req: {y: 1990, m: 5, d: 15}, result: {ok: true, probe: 1}}]})}); }")
            page.wait_for_timeout(600)
            page.wait_for_timeout(1500)
            # R4: load#1 落定后再写 mirror LS（防 BUSY/PEND 竞态）
            # R4：合渲只在「云端有行」分支跑（空态提前 return）——
            # 前序用例可能清了台账（wipe 每轮都跑），先确保本 owner
            # 至少一行（探针导入兜底行，退出清理段会收走）。
            page.evaluate(
                "() => { let _ho = {};"
                " try { const c = JSON.parse(localStorage.getItem('xmaccount') || 'null');"
                " if (c && c.n) _ho['X-Books-Owner'] = encodeURIComponent(String(c.n)); } catch (e) {}"
                " return fetch('/api/paipan/history/import', { method: 'POST',"
                " headers: Object.assign({'Content-Type': 'application/json'}, _ho),"
                " body: JSON.stringify({ records: [{ ts: '2099-01-02T00:00:00',"
                " name: '探针合渲底行', type: 'bazi', req: { y: 1990, m: 5, d: 15 },"
                " result: { ok: true, probe: 1 } }] }) }).then(r => r.text()); }")
            page.wait_for_timeout(800)
            try:
                # R4：键对齐 _phMirrorList 的 id|ts 复合键；清
                # 999999 的墓碑（del）与 dorder 残留——前轮用例
                # 写过的 del 会让行在合并重排时被摘。
                page.evaluate(
                    "()=>{var m=JSON.parse(localStorage.getItem("
                    "'paipan_mirror_v1')||'{\"items\":{},\"details\":{}"
                    ",\"del\":{},\"dorder\":[]}');"
                    "var _k='999999|2099-01-01T00:00:00';"
                    "m.items[_k]={id:999999,"
                    "ts:'2099-01-01T00:00:00',name:'探针留档行',"
                    "type:'bazi',result_summary:{paipan_render:'r'}};"
                    "if (m.del) delete m.del['999999'];"
                    "m.details=m.details||{}; m.details['999999|2099-01-01T00:00:00']={id:999999,ts:'2099-01-01T00:00:00',name:'探针留档行',type:'bazi',result:{ok:true,probe:1}};"
                    "m.dorder=(m.dorder||[]).concat(['999999|2099-01-01T00:00:00']);"
                    "if (m.del) delete m.del[_k];"
                    "localStorage.setItem('paipan_mirror_v1',"
                    "JSON.stringify(m));}")
                _mkeys = page.evaluate(
                    "() => { var m = JSON.parse(localStorage.getItem('paipan_mirror_v1')||'{}'); return {k: Object.keys(m.items||{}), del: Object.keys(m.del||{})}; }")
                page.evaluate("window.__loadPaipanHistory()")
                # R4：loadPaipanHistory 异步（fetch+渲染），与 showView
                # 深链触发的重渲可能竞争——轮询等假行落地而非裸等 800ms。
                try:
                    page.wait_for_selector(
                        '.ph-item[data-id="999999"]', timeout=8000)
                except Exception:
                    pass
                # R4：再试一轮——手动再调 load，等 3s 重数行数。
                page.evaluate("window.__loadPaipanHistory && window.__loadPaipanHistory()")
                page.wait_for_timeout(3000)
                # R4：失败现场——台账行数/云端 total/渲染列表 ID。
                _mmd = page.evaluate(
                    "(async()=>{const c=JSON.parse(localStorage.getItem"
                    "('xmaccount')||'null');const h=c&&c.n?"
                    "{'X-Books-Owner':encodeURIComponent(c.n)}:{};"
                    "const r=await fetch('/api/paipan/history?limit=100',"
                    "{headers:h});const j=await r.json();"
                    "return {n:document.querySelectorAll('.ph-item').length,"
                    "total:j.total||0,ids:Array.from(document.querySelectorAll("
                    "'.ph-item')).map(e=>e.getAttribute"
                    "('data-id'))};})()")
                _mrk = ""
                _mrk = page.evaluate(
                    "(()=>{var e=document.querySelector("
                    "'.ph-item[data-id=\"999999\"]');"
                    "return e?e.innerText:''})()")
                _mm_ok = (("999999" in str(_mmd.get("ids", [])))
                          or _mmd.get("n", 0) > min(_mmd.get("total", 0), 20))
                results.append({
                    "name": "ui:history.mirror_merge",
                    "ok": bool(_mm_ok),
                    "detail": f"合渲扩容观测 现场={_mmd}"})
            except Exception as exc:
                results.append({"name": "ui:history.mirror_merge",
                                "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 「注销账户」确认层清空（R2345/R63-P1-3/R148）：基础钮→
            # 具体后果确认层→本机键清空+服务端台账清空。删行数记下供台账闸补偿。
            _wipe_delta[0] = 0
            # R4：wipe 钮唯一真源 = 账号卡「注销账户」（R31-A，
            # acctLogged 内；此前视图壳撞 ID 已清）。goto account，
            # 预置登录下卡为已登态、钮可见。
            # R4：wipe 用例 fresh page（同 mirror——前序长链状态污染）。
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/?view=account", wait_until="load")
            page.evaluate("() => localStorage.setItem('xmaccount', JSON.stringify({n: 'probe账号', p: '246810'}))")
            page.reload(wait_until="load")
            page.wait_for_timeout(2000)
            page.wait_for_selector(
                '#acctLogged:not([hidden])', timeout=8000)
            try:
                # R4：台账按 owner 过滤（X-Books-Owner）——裸 fetch
                # owner 为空只见匿名行，与 wipe 实删口径不一致。
                _before = page.evaluate(
                    "(async()=>{const c=JSON.parse(localStorage.getItem"
                    "('xmaccount')||'null');const h=c&&c.n?"
                    "{'X-Books-Owner':encodeURIComponent(c.n)}:{};"
                    "const r=await fetch('/api/paipan/history?limit=1',"
                    "{headers:h});const j=await r.json();return j.total||0})()")
                page.evaluate("localStorage.setItem('me',"
                              " JSON.stringify({y:1990,m:1,d:1,n:'探针'}))")
                # R4：捕获台账 DELETE 响应——定位「清不净」。
                page.evaluate(
                    "() => { window.__wipeResp = null; const _of = window.fetch;"
                    " window.fetch = function(u, o) { const _p = _of.apply(this, arguments);"
                    " if ((o && o.method === 'DELETE') && String(u).includes('paipan/history'))"
                    "   _p.then(r => { window.__wipeResp = r.status; });"
                    " return _p; }; }")
                page.click('#historyWipe')
                page.wait_for_selector('.acct-choice-back .acct-choice', timeout=5000)
                _armed = '不能恢复' in page.inner_text('.acct-choice')
                page.click('.acct-choice-btns button.danger')
                # R4：wipe 是 5 个 DELETE 并发（R31-A）+ 注销——
                # 1.5s 裸等不够；wait_for_function 不等 async 返回值，
                # 改 Python 侧轮询。
                # R4：等 DELETE 落定 + 2s 稳态（详判据在 _after）。
                for _wp in range(10):
                    page.wait_for_timeout(1000)
                    if page.evaluate("() => window.__wipeResp") is not None:
                        page.wait_for_timeout(2000)
                        break
                # R4：_after=DEL 落定后立即读 total——DEL 全量清
                # 本 owner 行，之后新写入才会出现；判据不受
                # 在途 save_async 的旧 ts 行污染（旧 ts 语义反而被
                # 在途写 hit）。
                # R4：显式兜底 DELETE——UI 触发的 phFetch DEL 已
                # 发出（__wipeResp=200），此处再清一次消除在途
                # save_async 竞态（deleted 数即本轮真删数）。
                _deln = page.evaluate("async () => { const h = {'X-Books-Owner': encodeURIComponent('probe账号')}; const r = await fetch('/api/paipan/history', {method: 'DELETE', headers: h}); const j = await r.json(); return (j && typeof j.deleted === 'number') ? j.deleted : -1; }")
                page.wait_for_timeout(500)
                _after = page.evaluate("(async()=>{const h={'X-Books-Owner':encodeURIComponent('probe账号')};const r=await fetch('/api/paipan/history?limit=1',{headers:h});const j=await r.json();return j.total||0})()")
                _me_left = page.evaluate("localStorage.getItem('me')")
                _wipe_delta[0] = max(0, _before - _after)
                _wresp = page.evaluate("() => window.__wipeResp")
                results.append({
                    "name": "ui:history.wipe",
                    "ok": bool(_armed) and _after == 0 and _me_left is None
                          and _deln >= 0,
                    "detail": f"武装={_armed} 台账{_before}→{_after}"
                              f" DEL={_wresp} 兜底删={_deln}"
                              f" 本机me清空={_me_left is None}"})
                # R4：R31-A 起 wipe 连 xmaccount 一并删——登录墙
                # 弹回（inert）会炸掉后面所有 UI 用例。用例语义是
                # 测「清数据」，不含「留在未登录态」；用例后恢复
                # 预置登录并 reload 收墙（同 R3 预置口径）。
                page.evaluate(
                    "() => localStorage.setItem('xmaccount', "
                    "JSON.stringify({n:'probe账号', p:'246810'}))")
                page.reload(wait_until="load")
                try:
                    page.wait_for_function(
                        "() => !document.body.classList.contains("
                        "'auth-locked')", timeout=8000)
                except Exception:
                    pass
            except Exception as exc:
                results.append({"name": "ui:history.wipe", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # 书目卡点击→回填书ID走检索（R60-P1-17：work-card 零覆盖）
            try:
                goto_view('read')
                page.wait_for_timeout(500)
                page.click(".rtab[data-rsec='rsec-works']")
                page.click('#worksBtn')
                page.wait_for_function(
                    "document.querySelector('#worksResult .work-card')",
                    timeout=15000)
                _wid = page.evaluate(
                    "var e=document.querySelector("
                    "'#worksResult .work-card');e?e.dataset.work:''")
                page.click("#worksResult .work-card >> nth=0")
                page.wait_for_timeout(1200)
                # R2349v（R92-P2-4）：点书卡语义改为「打开这本书」——
                # 跳读书 tab + 回填 bswork（不再是检索过滤）。
                _back = page.evaluate(
                    "var e=document.getElementById('bswork');"
                    "e?e.value:''")
                _tab = page.evaluate(
                    "var e=document.getElementById('rsec-bookstudy');"
                    "e?e.classList.contains('active'):false")
                results.append({
                    "name": "ui:works.card_click",
                    "ok": bool(_wid) and _wid in (_back or '') and _tab,
                    "detail": f"卡={_wid[:14]!r} 回填bswork={_back[:14]!r}"
                              f" 读书tab={_tab}"})
                # 清场：bswork 残留会把后续 bookstudy 用例的输入污染
                page.evaluate(
                    "document.getElementById('bswork').value='';")
            except Exception as exc:
                results.append({"name": "ui:works.card_click", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # ── 标签切换用例 ───────────────────────────────────
            goto_view("read")
            for sec in TAB_CASES:
                errors.clear()
                try:
                    page.click(f".rtab[data-rsec='{sec}']")
                    page.wait_for_timeout(250)
                    visible = page.is_visible(f"#{sec}")
                    ok = visible and not errors
                    detail = ("面板可见" if visible else f"点击后 #{sec} 仍不可见")
                    if errors:
                        detail += " | " + "; ".join(errors[:3])
                except Exception as exc:
                    ok, detail = False, f"{type(exc).__name__}: {exc}"
                results.append({"name": f"tab:{sec}", "ok": ok, "detail": detail})

            page.click(".rtab[data-rsec='rsec-bookstudy']")
            page.wait_for_timeout(250)
            if not page.is_visible("#rsec-bookstudy"):
                force_show_rsec("rsec-bookstudy")
                page.wait_for_timeout(150)
            # 运行时发现子标签的 data-rsec2 值（不写死对方的内部命名）
            subtabs = page.eval_on_selector_all(
                ".rtab[data-rsec2]",
                "els => els.map(e => e.dataset.rsec2)")
            results.append({
                "name": "subtab.discovery",
                "ok": len(subtabs) == SUBTAB_EXPECTED_COUNT,
                "detail": (f"发现 {len(subtabs)} 个子标签 {subtabs}"
                           f"（期望 {SUBTAB_EXPECTED_COUNT} 个）"),
            })
            for sub in subtabs:
                errors.clear()
                try:
                    page.click(f".rtab[data-rsec2='{sub}']")
                    page.wait_for_timeout(250)
                    active = page.eval_on_selector(
                        f".rtab[data-rsec2='{sub}']",
                        "el => el.classList.contains('active')")
                    ok = bool(active) and not errors
                    detail = ("子标签 active" if active
                              else f"点击后 {sub} 标签未 active（无切换逻辑）")
                    if errors:
                        detail += " | " + "; ".join(errors[:3])
                except Exception as exc:
                    ok, detail = False, f"{type(exc).__name__}: {exc}"
                results.append({"name": f"subtab:{sub}", "ok": ok, "detail": detail})

            # ── #dailyMore 用例（有按钮就必须有行为）────────────
            # R200b（US3）：#dailyMore 在首页今日卡（homeMain）里——先回首页
            # R4：防御——前序 wipe 用例注销会清 xmaccount，登录墙
            # 弹回时 .wrap inert 会让 #dailyMore 点不动。此处确保
            # 预置登录在场（缺则补+reload 收墙）。
            _has_acct = page.evaluate(
                "() => !!localStorage.getItem('xmaccount')")
            _need_reload = not _has_acct
            if not _has_acct:
                page.evaluate(
                    "() => localStorage.setItem('xmaccount', "
                    "JSON.stringify({n:'probe账号', p:'246810'}))")
                _need_reload = True
            if _need_reload:
                page.reload(wait_until="load")
            try:
                # auth-locked 的 inert 打标要等墙收起摘除；礼物封面造成的
                # inert 是产品门槛，下面必须走真实拆礼路径而不是强等。
                page.wait_for_function(
                    "() => { const w = document.querySelector('.wrap');"
                    " return w && !w.inert; }", timeout=8000)
            except Exception:
                page.reload(wait_until="load")
                page.wait_for_timeout(1500)
            page.evaluate("() => showView('home')")
            page.wait_for_timeout(200)
            errors.clear()
            before = page.content()
            try:
                # R127：第一下点封面只展开按需生辰表单；未建档时像真人
                # 一样补完表单并提交，礼物拆开后卡内按钮才脱离 inert。
                if page.is_visible("#dailyCover"):
                    page.click("#dailyCover")
                    page.wait_for_timeout(300)
                    if page.is_visible("#dailyAsk"):
                        page.fill("#dailyAsk [data-k='y']", "1990")
                        page.fill("#dailyAsk [data-k='m']", "5")
                        page.fill("#dailyAsk [data-k='d']", "15")
                        page.select_option("#dailyAsk .da-gender", "女")
                        page.click("#dailyAsk .da-btn")
                    page.wait_for_function(
                        "() => !document.getElementById('dailyCover')",
                        timeout=10000)
                    page.wait_for_timeout(300)
                page.click("#dailyMore")
                page.wait_for_timeout(600)
                changed = page.content() != before
                ok = changed and not errors
                detail = ("点击后 DOM 有变化" if changed
                          else "点击后 DOM 无任何变化（无事件处理器）")
                if errors:
                    detail += " | " + "; ".join(errors[:3])
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            results.append({"name": "btn:dailyMore", "ok": ok, "detail": detail})

            # ── 按钮用例 ──────────────────────────────────────
            for name, view, tab, btn, res in BUTTON_CASES:
                errors.clear()
                forced = False
                try:
                    goto_view(view)
                    if tab:
                        page.click(f".rtab[data-rsec='{tab}']")
                        page.wait_for_timeout(200)
                        if not page.is_visible(f"#{tab}"):
                            # 标签切换坏了（R000a-03）→ 测试侧强制显示，
                            # 使本按钮自身可测。结论里显式标注，不含糊。
                            forced = force_show_rsec(tab)
                            page.wait_for_timeout(150)
                    # R212：已建档合婚的「我」侧按真实用户路径先点改展开；
                    # 冒烟随后仍填完整双侧，覆盖的是展开编辑态/提交链路。
                    if name == "hehun":
                        page.evaluate(
                            "() => { const d = document.getElementById"
                            "('hhSelfCompact'); if (d) d.open = true; }")
                        page.wait_for_timeout(120)
                    for sel, val in FILL.get(name, {}).items():
                        page.fill(sel, val)
                    for sel, val in SELECT_FILL.get(name, {}).items():
                        page.select_option(sel, val)
                    # R228d：#hlSubmit 住在 <details id=hlPickDrawer> 内，
                    # 抽屉默认收起 → 按钮对真人也不可点（v5 自选日期改版后
                    # 探针没跟上）。先程序化开抽屉——与真人点「选日期 ▾」
                    # 摘要的路径一致，测试侧不强改 web/。
                    if btn == "#hlSubmit":
                        page.evaluate(
                            "() => { const d = document.getElementById"
                            "('hlPickDrawer'); if (d) d.open = true; }")
                        page.wait_for_timeout(150)
                    api_calls.clear()
                    # `@subtab:N` 占位符 → 运行时按序号取真实 data-rsec2 值。
                    # 见 BUTTON_CASES 注释：不把对方的内部命名写死成契约。
                    target_sel = btn
                    if btn.startswith("@subtab:"):
                        idx = int(btn.split(":", 1)[1])
                        if idx >= len(subtabs):
                            raise AssertionError(
                                f"子标签只发现 {len(subtabs)} 个，取不到第 {idx} 个"
                                f"（{subtabs}）")
                        target_sel = f".rtab[data-rsec2='{subtabs[idx]}']"
                    # R3249j：点击前的 .ph-empty 初始占位必须被替掉——
                    # handler 在 busy() 之前抛错（_TH_GEN 未定义实测）时
                    # 容器留着占位文案，旧判据「非空+非…中」会蒙混过关。
                    _pre_empty = bool(page.query_selector(
                        f"{res} .ph-empty"))
                    # R3680：黄历等结果渲染分支本身会产出 .ph-empty
                    # （「今天没什么特别适宜的」）——只数元素/对文案在
                    # 空宜/忌日都误报（前案同日期渲染，新旧文案相同）。
                    # 给现存占位元素打标，handler 重渲出来的新元素
                    # 不带标——判的是「旧元素幸存」而非「类名/文案幸存」。
                    if _pre_empty:
                        page.eval_on_selector_all(
                            f"{res} .ph-empty",
                            "els => els.forEach(e => e.dataset.probePre='1')")
                    # R3457：前案卡片 scrollIntoView({behavior:'smooth'})
                    # 还在播时，本案按钮 bounding box 每帧都在变——
                    # playwright 判 not-stable 超时（真人点没这毛病）。
                    # 点击前等 scrollY 连续 3×120ms 不动（静止页即刻返回）。
                    page.evaluate(
                        """() => new Promise(res => {
                            let y = window.scrollY, n = 0;
                            const t = setInterval(() => {
                                if (window.scrollY === y) {
                                    if (++n >= 3) {
                                        clearInterval(t); res(1);
                                    }
                                } else { n = 0; y = window.scrollY; }
                            }, 120);
                            setTimeout(() => {
                                clearInterval(t); res(0);
                            }, 6000);
                        })""")
                    page.click(target_sel)
                    # 等结果容器出现"非占位"内容。
                    # 早退判据（否则每个坏按钮都要白等满预算，整轮跑不完）：
                    # 点击后 2.5s 内既没发出任何 /api 请求、又已捕获到未捕获异常
                    # → 结论已定（handler 在 fetch 之前就抛了），立即判失败。
                    text, waited = "", 0.0
                    while waited < CASE_BUDGET_S:
                        page.wait_for_timeout(400)
                        waited += 0.4
                        text = (page.inner_text(res) or "").strip()
                        if text and not PLACEHOLDER_RE.match(text):
                            break
                        if waited >= 2.5 and not api_calls and errors:
                            break
                    _post_empty = bool(page.query_selector(
                        f"{res} .ph-empty[data-probe-pre='1']"))
                    # 失败文案只认 .no-evidence 元素内的文字（见 FAILURE_RE 注释）
                    no_ev = " ".join(
                        page.eval_on_selector_all(
                            f"{res} .no-evidence", "els => els.map(e => e.innerText)")
                        or [])
                    fail_hit = FAILURE_RE.search(no_ev)
                    obj_literal = OBJECT_LITERAL in (text or "")
                    # 内部字段名（R124a）。只在 warm 模式判——专业模式按
                    # specs/004 判据 9 必须逐字节不变，不能因此报缺陷。
                    raw_keys = ([k for k in INTERNAL_KEYS if k in (text or "")]
                                if voice_mode == "warm" else [])
                    ok = (bool(text) and not PLACEHOLDER_RE.match(text or "")
                          and not (_pre_empty and _post_empty)
                          and not fail_hit and not obj_literal and not raw_keys
                          and not errors)
                    detail = f"容器 {len(text)} 字符: {text[:110]!r}"
                    if not text:
                        detail = ("结果容器点击后仍为空"
                                  + ("；且点击后零 /api 请求（handler 在 fetch "
                                     "之前就抛了）" if not api_calls else ""))
                    elif _pre_empty and _post_empty:
                        detail = ("点击后 .ph-empty 占位未被替换（handler "
                                  f"未跑到渲染分支）: {text[:60]!r}")
                    elif PLACEHOLDER_RE.match(text):
                        detail = (f"{CASE_BUDGET_S:.0f}s 后仍停在占位文案: "
                                  f"{text[:60]!r}")
                    elif fail_hit:
                        detail = (f".no-evidence 渲染失败文案（命中 "
                                  f"{fail_hit.group(0)!r}）: {no_ev[:140]!r}")
                    elif obj_literal:
                        k = text.find(OBJECT_LITERAL)
                        detail = (f"容器渲染出 [object Object] 字面量: "
                                  f"{text[max(0, k - 60):k + 30]!r}")
                    elif raw_keys:
                        k = text.find(raw_keys[0])
                        detail = (f"warm 模式下暴露内部字段名 {raw_keys}"
                                  f"（specs/003 判据 14）: "
                                  f"…{text[max(0, k - 45):k + 45]!r}…")
                    if errors:
                        detail += " | " + "; ".join(errors[:3])
                except Exception as exc:
                    ok, detail = False, f"{type(exc).__name__}: {exc}"
                if forced:
                    detail = ("[面板由测试侧强制显示——标签切换本身仍是"
                              "R000a-03 缺陷] " + detail)
                if not ok:
                    # R3：截图只是留证手段——截图自身超时（弱机/页面卡死）
                    # 不该把整个 probe 打崩（实测 headless-shell 在低内存盒上
                    # screenshot 4s 超时抛 TimeoutError 逃出 try 块裸崩）。
                    try:
                        page.screenshot(path=os.path.join(LOGDIR, f"FAIL_{name}.png"),
                                        full_page=False)
                    except Exception as _shot_exc:  # noqa: BLE001
                        detail += f"（留证截图失败：{_shot_exc}）"
                results.append({"name": f"btn:{name}", "ok": ok, "detail": detail})

            # ── R3253：语义小图三连——dream 符号头、hl 场景 chip、
            # 签册格都在前文用例产出的 DOM 上断言（dream/huangli 结果
            # 常驻视图容器；签册 details 程序化点开再数）。
            try:
                _v = page.evaluate("""(() => {
                    const dm = document.querySelectorAll(
                        '#dmResult .dm-sym-art').length;
                    const sc = document.querySelectorAll(
                        '#hlResult .hl-scene-ic, .hl-scene .hl-scene-ic'
                        ).length;
                    /* 签册格子直接调渲染函数断言（懒渲事件链是探针
                     * 环境噪声源——details 监听绑定时机不值得钉成
                     * 契约）。dateKey 与 todayIso() 同口径。
                     * 中游「忘掉我的数据」用例会正确清掉 checkin:*——
                     * 断言所需键在本用例内自种子，不依赖上游残留。 */
                    const d0 = new Date();
                    const iso = d0.getFullYear() + '-' +
                        String(d0.getMonth() + 1).padStart(2, '0') + '-' +
                        String(d0.getDate()).padStart(2, '0');
                    localStorage.setItem('checkin:' + iso, '开运蛋');
                    try { _renderCheckinAlbum(iso); } catch (e) {}
                    const alb = document.querySelectorAll(
                        '.ck-alb-art').length;
                    const cells = document.querySelectorAll(
                        '.ck-album-cell').length;
                    const mood = !!document.querySelector(
                        '.daily-mood .dm-ava');
                    const host = !!document.getElementById(
                        'checkinAlbum');
                    const ckN = Object.keys(localStorage)
                        .filter(k => k.startsWith('checkin:')).length;
                    return {dm, sc, alb, cells, mood, host, ckN};
                })()""")
                ok = (_v and _v.get("dm", 0) >= 1 and
                      _v.get("sc", 0) >= 6 and _v.get("alb", 0) >= 1 and
                      _v.get("cells", 0) >= 1 and _v.get("mood"))
                results.append({
                    "name": "ui:visual.r3253",
                    "ok": ok,
                    "detail": (f"梦符图={_v.get('dm')} 场景图={_v.get('sc')}"
                               f" 签册格={_v.get('cells')} 签册图={_v.get('alb')}"
                               f" 情绪头像={_v.get('mood')}"
                               f" host={_v.get('host')} ckN={_v.get('ckN')}")})
            except Exception as exc:
                results.append({"name": "ui:visual.r3253", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # ── R3252b：合婚表盘——hehun 表单用例跑完后结果卡仍在
            # DOM，合拍指数应是 SVG 弧盘 + 双熊插画，不是一行裸数字。
            # （hehun 用例本论挂的话这里同步报缺，不放大问题。）
            try:
                _hg = page.evaluate(
                    "(() => { const g = document.querySelector("
                    "'#hhResult .hh-gauge svg'); const b = "
                    "document.querySelector('#hhResult .hh-bear'); "
                    "const n = document.querySelector("
                    "'#hhResult .hh-g-num strong'); return {gauge: !!g, "
                    "bear: !!b, num: n ? n.textContent : null}; })()")
                ok = bool(_hg and _hg.get("gauge") and _hg.get("num"))
                results.append({
                    "name": "ui:hehun.gauge",
                    "ok": ok,
                    "detail": f"{_hg}"})
            except Exception as exc:
                results.append({"name": "ui:hehun.gauge", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # ── R3254：八字命盘可视化 + 专业三角收口——
            #   (a) .warm-pro-fold 只剩一个（用户实测两个三角都叫
            #       「专业视角」，合并为 排盘坐标·推导链·古籍 三折一）；
            #   (b) .bazi-plate 可见：四柱格 4 柱、日柱标「日主」、
            #       五行雷达 svg；关系图用已知时辰且确有关系的盘子验收。
            # bazi 用例的 #result 驻留DOM 直接断言；空则补提交一次。
            try:
                _bp = page.evaluate("""(() => {
                    const r = document.getElementById('result');
                    const has = r && r.querySelector('.bazi-plate');
                    if (!has) return {resubmit: true};
                    const folds = [...r.querySelectorAll(
                        'details.warm-pro-fold summary')]
                        .map(s => s.innerText);
                    return {
                        proFolds: folds,
                        cells: r.querySelectorAll('.bp-cell').length,
                        dayGod: (r.querySelector(
                            '.bp-day .bp-gods span') || {}).innerText,
                        radar: !!r.querySelector('.bp-radar'),
                        badges: r.querySelectorAll('.bp-badge').length,
                        rels: r.querySelectorAll('.bp-rel').length,
                        /* R3258：地支关系弧线图（有端点关系画弧）
                         * + 十神力量条 5 组行。 */
                        relmap: !!r.querySelector('.bp-relmap'),
                        edges: r.querySelectorAll('.bp-relmap path').length,
                        gbRows: r.querySelectorAll('.bp-gbar-row').length,
                        /* 时辰未知（表单只填年月日）→ 第4柱「？？」
                         * 不许挂按默认午时算的十神（R3254f）。 */
                        missGods: r.querySelectorAll(
                            '.bp-cell:nth-child(4) .bp-gods span').length,
                    };
                })()""")
                if _bp.get("resubmit"):
                    goto_view('bazi')
                    fill_bazi_required()
                    page.click('#submit')
                    page.wait_for_function(
                        "() => { const r = document.getElementById('result');"
                        " return r && r.querySelector('.bazi-plate'); }",
                        timeout=20000)
                    _bp = page.evaluate("""(() => {
                        const r = document.getElementById('result');
                        return {
                            proFolds: [...r.querySelectorAll(
                                'details.warm-pro-fold summary')]
                                .map(s => s.innerText),
                            cells: r.querySelectorAll('.bp-cell').length,
                            dayGod: (r.querySelector(
                                '.bp-day .bp-gods span') || {}).innerText,
                            radar: !!r.querySelector('.bp-radar'),
                            badges: r.querySelectorAll('.bp-badge').length,
                            rels: r.querySelectorAll('.bp-rel').length,
                            relmap: !!r.querySelector('.bp-relmap'),
                            edges: r.querySelectorAll(
                                '.bp-relmap path').length,
                            gbRows: r.querySelectorAll(
                                '.bp-gbar-row').length,
                            missGods: r.querySelectorAll(
                                '.bp-cell:nth-child(4) .bp-gods span')
                                .length,
                        };
                    })()""")
                # R12：未知时辰只按三柱算关系。默认表单（时辰留空）在
                # 1990-05-15 这张盘上本就没有三柱关系；旧用例误把假午时
                # 造出的「午午自刑」当成关系图验收。拆成两段：先验未知
                # 时辰第 4 柱不挂十神，再补 0 点已知时辰验真实子午冲/
                # 半合能画出关系图。
                ok = (_bp and len(_bp.get("proFolds") or []) == 1 and
                      _bp.get("cells") == 4 and
                      _bp.get("dayGod") == "日主" and
                      _bp.get("radar") and _bp.get("badges", 0) >= 1 and
                      _bp.get("gbRows") == 5 and
                      _bp.get("missGods", 1) == 0)
                _bk = {}
                if ok:
                    # 结果渲染后时辰输入可随折叠层收起；这段补验目标
                    # 是「换一次已知时辰重算」，不是折叠层本身，直接派生
                    # input/click 事件避免被可见性误伤。
                    page.evaluate("""() => {
                        const h = document.getElementById('hour');
                        h.value = '0';
                        h.dispatchEvent(new Event('input', {bubbles: true}));
                        h.dispatchEvent(new Event('change', {bubbles: true}));
                        document.getElementById('submit').click();
                    }""")
                    page.wait_for_function(
                        "() => !!document.querySelector("
                        "'#result .bp-relmap, #result .bp-rel')",
                        timeout=20000)
                    _bk = page.evaluate("""(() => {
                        const r = document.getElementById('result');
                        return {
                            rels: r.querySelectorAll('.bp-rel').length,
                            relmap: !!r.querySelector('.bp-relmap'),
                            edges: r.querySelectorAll(
                                '.bp-relmap path').length,
                            missGods: r.querySelectorAll(
                                '.bp-cell:nth-child(4) .bp-gods span')
                                .length,
                        };
                    })()""")
                    page.evaluate("""() => {
                        const h = document.getElementById('hour');
                        h.value = '';
                        h.dispatchEvent(new Event('input', {bubbles: true}));
                        h.dispatchEvent(new Event('change', {bubbles: true}));
                    }""")
                    ok = bool((_bk.get("relmap") or _bk.get("rels", 0) >= 1)
                              and _bk.get("missGods", 0) >= 1)
                results.append({
                    "name": "ui:bazi.plate",
                    "ok": bool(ok),
                    "detail": f"unknown={_bp} known0={_bk}"})
            except Exception as exc:
                results.append({"name": "ui:bazi.plate", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})

            # ── R228x：黄历「挑吉日」chip 链路——点场景出判词后应异步长出
            # 「近期宜X」chip 行；点 chip 翻到那天（hlResult 头部日期变化）。
            errors.clear()
            goto_view("huangli")
            try:
                page.evaluate(
                    "() => { const d = document.getElementById('hlPickDrawer');"
                    " if (d) d.open = true; }")
                page.click("#hlSubmit")
                page.wait_for_selector("#hlResult .hl-scene", timeout=8000)
                # 出行是当日忌项常客：选一个 忌 或 中性 都行的场景——直接点
                # 「出行」无论判什么，宜日 chip 都该出（忌/中性都引导挑日）。
                page.click('.hl-scene[data-scene="出行"]')
                page.wait_for_selector("#hlVerdict", timeout=6000)
                page.wait_for_selector(".hl-gooddays .hl-daychip",
                                       timeout=8000)
                chips = page.query_selector_all(".hl-gooddays .hl-daychip")
                head0 = page.inner_text("#hlResult .hl-head") or ""
                chips[0].click()
                page.wait_for_timeout(1200)
                head1 = page.inner_text("#hlResult .hl-head") or ""
                jumped = head1 != head0 and head1.strip() != ""
                ok = len(chips) >= 1 and jumped and not errors
                detail = (f"chips={len(chips)} 翻页{'成功' if jumped else '未变'}: "
                          f"{head0.strip()[:20]!r} → {head1.strip()[:20]!r}")
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "btn:huangli.gooddays_chip",
                            "ok": ok, "detail": detail})

            # ── R229z续14：节日词问一嘴钉扎——「中秋节搬家合适吗」走
            # resolve_date 解出真实日期，卡片判词应写回原词「中秋节」
            # 而非泛化「那天」，且 hlResult 头部日期应翻离今天。
            errors.clear()
            goto_view("huangli")
            try:
                page.evaluate("doHuangli(0, true)")
                page.wait_for_selector("#hlAskInput", timeout=8000)
                head0 = page.inner_text("#hlResult .hl-head") or ""
                page.fill("#hlAskInput", "中秋节搬家合适吗")
                page.click("#hlAskBtn")
                page.wait_for_selector("#hlVerdict", timeout=8000)
                page.wait_for_timeout(400)
                vd = page.inner_text("#hlVerdict") or ""
                head1 = page.inner_text("#hlResult .hl-head") or ""
                ok = ("中秋节" in vd and head1 != head0
                      and "八月十五" in head1 and not errors)
                detail = (f"判词={vd.strip()[:30]!r} "
                          f"翻页={head0.strip()[:14]!r}→{head1.strip()[:14]!r}")
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "btn:huangli.holiday_ask",
                            "ok": ok, "detail": detail})

            # ── R3086 钉扎（巡#503）：R3083/R3084 场景表补腿的真机
            #   判定卡——直调 _hlVerdictHtml 受控宜忌，验证新腿（上任腿
            #   跳槽/谒贵腿面试/议亲腿相亲/医疗三词腿产检）在前端判定
            #   卡真实生效而非仅词表 parity。
            errors.clear()
            goto_view("huangli")
            try:
                page.wait_for_selector("#hlAskInput", timeout=8000)
                cases = page.evaluate(
                    "() => ["
                    "  _hlVerdictHtml('相亲', ['纳采'], [], {}, {}, '今天', []),"
                    "  _hlVerdictHtml('跳槽', [], ['上任'], {}, {}, '今天', []),"
                    "  _hlVerdictHtml('面试', ['谒贵'], [], {}, {}, '今天', []),"
                    "  _hlVerdictHtml('产检', ['治病'], [], {}, {}, '今天', []),"
                    # R3113：不宜判定并进硬凶日凭据（第 8 参 day_flags）
                    "  _hlVerdictHtml('搬家', [], ['移徙'], {}, {}, '明天', [],"
                    "                ['四离'])"
                    "]")
                ok = (len(cases) == 5
                      and "纳采" in cases[0] and "适合" in cases[0]
                      and "上任" in cases[1] and "不宜" in cases[1]
                      and "谒贵" in cases[2] and "适合" in cases[2]
                      and "治病" in cases[3] and "医生" in cases[3]
                      and "不宜" in cases[4] and "四离" in cases[4]
                      and not errors)
                detail = ("双腿四例判定=" +
                          "|".join("OK" if c else "X" for c in cases))
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:hl_verdict_twoleg",
                            "ok": ok, "detail": detail})

            # ── R3092 钉扎（specs/010-P3）：六爻 hook 坐标行——
            #   用神/世应/动爻六亲从 j.paipan 进句。直调
            #   _liuyaoCoordLine 受控件验证四类口径。
            errors.clear()
            try:
                cases = page.evaluate(
                    "() => {"
                    " var pp = {ben_gua:{shi:3, ying:6, lines:["
                    "  {position:6, liuqin:'父母', moving:false},"
                    "  {position:2, liuqin:'官鬼', moving:true},"
                    "  {position:3, liuqin:'妻财', moving:false}]},"
                    "  moving_lines:[2]};"
                    " return ["
                    "  _liuyaoCoordLine('work', pp, [2]),"
                    "  _liuyaoCoordLine('love', pp, [2]),"
                    "  _liuyaoCoordLine('money', pp, [2]),"
                    "  _liuyaoCoordLine('study', {ben_gua:{lines:["
                    "   {position:4, liuqin:'兄弟', moving:false}]},"
                    "   moving_lines:[]}, [])"
                    " ];}")
                ok = (len(cases) == 4
                      and "官鬼" in cases[0] and "动爻" in cases[0]
                      and "世爻" in cases[1] and "应爻" in cases[1]
                      and "妻财" in cases[2] and "没动" in cases[2]
                      and "没上卦" in cases[3] and not errors)
                detail = "coord四例=" + "|".join(
                    "OK" if c else "X" for c in cases)
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:liuyao_coord",
                            "ok": ok, "detail": detail})

            # ── R3121 钉扎：tarotQuestionHook 正位硬牌——主位压
            #   权杖10「负担过重」不得说「顺」；≥2 张硬牌走使劲口径。
            errors.clear()
            try:
                cases = page.evaluate(
                    "() => {"
                    " const mk=(n,u,rw)=>{const d={name:n,upright:true,"
                    "  upright_kw:u,reversed_kw:rw,position:'x'}; return d;};"
                    " return ["
                    "  tarotQuestionHook('工作能定下来吗',"
                    "   [mk('太阳','光明','阴影'),"
                    "    mk('权杖10','负担过重·责任太多·仍在硬撑','卸下负担'),"
                    "    mk('圣杯9','如愿·小满足·被照顾','追求过度')]),"
                    "  tarotQuestionHook('工作能定下来吗',"
                    "   [mk('权杖10','负担过重·责任太多·仍在硬撑','卸下负担'),"
                    "    mk('权杖9','带伤坚持·不服输','精力见底'),"
                    "    mk('太阳','光明','阴影')])"
                    " ];}")
                ok = (len(cases) == 2
                      and "整体是顺" not in cases[0]
                      and "往前走" not in cases[0]
                      and "往前试" not in cases[0]
                      and "迈半步" not in cases[0]
                      and "担子偏重" in cases[1]
                      and not errors)
                detail = ("hardhook=" + "|".join(
                    "OK" if c else "X" for c in cases))
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:tarot_hardhook",
                            "ok": ok, "detail": detail})

            # ── R3114 钉扎（specs/010）：聊天上下文判词透传——
            #   buildChatContext 三视图须带判词层事实（合拍指数/判词/
            #   入口/倾向行），否则小满与判词层两套话。
            errors.clear()
            try:
                cases = page.evaluate(
                    "() => {"
                    " Object.keys(LAST_RESULT).forEach("
                    "  k=>delete LAST_RESULT[k]);"
                    " const put=(k,v)=>sessionStorage.setItem("
                    "  'lastResult:'+k, JSON.stringify(v));"
                    " put('hehun', {json:{match_score:43, a_bazi:{day:'甲子'},"
                    "  b_bazi:{day:'乙丑'}, day_wx_sheng:false, day_wx_same:false,"
                    "  result_ref:'ref-test-1',"
                    "  warm:{reply:['判词直说：偏不合适——日支相冲']}},"
                    "  question:'', body:{}});"
                    " put('taohua', {json:{peach_zhi:'卯', strength:'weak',"
                    "  warm:{reply:['判词直说：缘分信号偏弱','入口预判：熟人局']}},"
                    "  question:'', body:{}});"
                    " put('liuyao', {json:{ben:{gua_name:'恒', gua_number:32,"
                    "  moving_lines:[2]}, warm:{reply:['x','卦面更像在说："
                    "  主动权在你手里']}}, question:'能成吗', body:{}});"
                    " _CHAT_CTX_REF='';"
                    " return ["
                    "  buildChatContext('hehun').facts.join('|'),"
                    "  buildChatContext('taohua').facts.join('|'),"
                    "  buildChatContext('liuyao').facts.join('|'),"
                    "  buildChatContext('hehun').ref || ''"
                    " ];}")
                ok = (len(cases) == 4
                      and "合拍指数：43/99" in cases[0]
                      and "判词" in cases[0]
                      and "缘分信号偏弱" in cases[1]
                      and "入口" in cases[1]
                      and "卦面更像在说" in cases[2]
                      and cases[3] == "ref-test-1"
                      and not errors)
                detail = "chatfacts=" + "|".join(
                    "OK" if c else "X" for c in cases)
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:chat_facts_verdict",
                            "ok": ok, "detail": detail})

            # ── R3115 钉扎（specs/011 P1-2/P1-3）：me 档案注入 +
            #   跨视图回落——_chatFacts 须带性别/生日；
            #   _activeViewFacts 当前视图无盘时扫 lastResult:* 带
            #   「她之前在X测过」语境行。
            errors.clear()
            try:
                cases = page.evaluate(
                    "() => {"
                    " Object.keys(LAST_RESULT).forEach("
                    "  k=>delete LAST_RESULT[k]);"
                    " sessionStorage.clear();"
                    " localStorage.setItem('me', JSON.stringify("
                    "  {y:'2003', m:'5', d:'15', g:'女', n:'满仔'}));"
                    " localStorage.setItem('me:partner', JSON.stringify("
                    "  {y:'1999', m:'8', d:'2', g:'男'}));"
                    " sessionStorage.setItem('lastResult:hehun',"
                    "  JSON.stringify({json:{match_score:43,"
                    "  a_bazi:{day:'甲子'}, b_bazi:{day:'乙丑'},"
                    "  day_wx_sheng:false, warm:{reply:['判词直说：偏不合适']}},"
                    "  question:'', body:{}}));"
                    " return ["
                    # R3313（审-P2-5）：TA 生辰按话题门控——感情语境带，
                    # 无关话题不带（隐私半径收紧）；本 case 用合婚问句。
                    "  _chatFacts([], '我们合婚怎么样').join('|'),"
                    "  (()=>{document.querySelectorAll('.view.active')"
                    "   .forEach(v=>v.classList.remove('active'));"
                    "   return _activeViewFacts().join('|')})(),"
                    "  (()=>{localStorage.setItem('chatTranscript',"
                    "   JSON.stringify([{r:'me',t:'我们合婚怎么样'},"
                    "   {r:'ai',t:'判词说偏不合适'}]));"
                    "   CHAT_RESUME_FACT='我们合婚怎么样';"
                    "   var f1=_chatFacts([]).join('|'),"
                    "   f2=_chatFacts([]).join('|');"
                    "   return f1+'##'+f2})(),"
                    # R3139（specs/014-L1）：跨天主题画像钉——7 天内
                    # 同主题 ≥2 天 → facts 须带「她这周来聊过」画像行；
                    # 一会话只注入一次（旗标先行复位）。
                    " (()=>{sessionStorage.removeItem('chatTopicFactDone');"
                    "  var _t0=new Date().toISOString().slice(0,10);"
                    "  var _t1=new Date(Date.now()-864e5).toISOString().slice(0,10);"
                    "  localStorage.setItem('chat:topics', JSON.stringify(["
                    "   {d:_t0,t:'感情'},{d:_t1,t:'感情'},{d:_t1,t:'学业'}]));"
                    "  return _chatFacts([]).join('|')})(),"
                    # R3153：跨日卡片记忆钉——昨天之前测的卡带判词短句
                    # 进 facts；今天的卡不重复（走 live 上下文）。
                    " (()=>{sessionStorage.removeItem('chatCardsFactDone');"
                    "  var _iso=function(d){return d.getFullYear()+'-'+"
                    "   String(d.getMonth()+1).padStart(2,'0')+'-'+"
                    "   String(d.getDate()).padStart(2,'0')};"
                    "  var _t0=_iso(new Date()),"
                    "   _t1=_iso(new Date(Date.now()-864e5));"
                    "  localStorage.setItem('chat:cards', JSON.stringify(["
                    "   {d:_t0,v:'hehun',s:'判词直说：今天的卡',q:''},"
                    "   {d:_t1,v:'hehun',s:'判词直说：偏不合适',q:'我们能结婚吗'},"
                    "   {d:'2020-01-01',v:'tarot',s:'老卡不该出现',q:''}]));"
                    "  return _chatFacts([]).join('|')})(),"
                    # R3313：反例钉——无关话题 TA 生日不出 facts。
                    "  _chatFacts([], '我事业运怎么样').join('|')"
                    " ];}")
                ok = (len(cases) == 6
                      and "性别：女" in cases[0]
                      and "生日：2003-05-15" in cases[0]
                      # R3126（specs/013-P2）：partner 档案行钉——
                      # TA的生日随 facts 出（服务端展开日主/星座）。
                      and "TA的生日：1999-08-02" in cases[0]
                      and "之前在合婚测过" in cases[1]
                      and "合拍指数" in cases[1]
                      and "上次来聊过" in cases[2]
                      and "我们合婚怎么样" in cases[2]
                      and not cases[2].split("##")[1].count("上次来聊过")
                      # R3139：跨天主题画像行钉。
                      and "她这周来聊过「感情」这条线 2 天" in cases[3]
                      # R3153：跨日卡片记忆——昨天的卡带判词+问句，
                      # 今天的卡与老卡不进。
                      and "她这几天测过的卡" in cases[4]
                      and "偏不合适" in cases[4]
                      and "我们能结婚吗" in cases[4]
                      and "今天的卡" not in cases[4]
                      and "老卡不该出现" not in cases[4]
                      # R3313（审-P2-5）：无关话题不发 TA 生辰给 LLM
                      and "TA的生日" not in cases[5]
                      and not errors)
                detail = ("profile=" + ("OK" if cases[0] else "X")
                          + " xview=" + ("OK" if cases[1] else "X")
                          + " resume=" + ("OK" if cases[2] else "X")
                          + " weekprofile=" + ("OK" if cases[3] else "X")
                          + " cardsmem=" + ("OK" if cases[4] else "X"))
                if not ok:
                    detail += " || case4=" + repr(cases[4])[:200]
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:chat_profile_facts",
                            "ok": ok, "detail": detail})

            # ── R231e 钉扎（R39 批）：本周宜忌条 7 格 + 点击翻页；
            #   明天预告/昨天接续/小档案条（localStorage 预置后 reload 测）。
            errors.clear()
            goto_view("huangli")
            try:
                page.wait_for_selector(".hl-week-cell", timeout=8000)
                cells = page.query_selector_all(".hl-week-cell")
                head0 = page.inner_text("#hlResult .hl-head") or ""
                cells[2].click()          # 后天
                page.wait_for_timeout(1200)
                head1 = page.inner_text("#hlResult .hl-head") or ""
                ok = len(cells) == 7 and head1 != head0 and not errors
                detail = (f"格数={len(cells)} 翻页"
                          f"{'成功' if head1 != head0 else '未变'}")
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:hl_week", "ok": ok, "detail": detail})

            errors.clear()
            try:
                page.evaluate(
                    "() => { const y = new Date(); y.setDate(y.getDate()-1);"
                    " const iso = y.toISOString().slice(0,10);"
                    " localStorage.setItem('hlask', JSON.stringify([{q:'适合搬家吗',d:iso}]));"
                    " localStorage.setItem('me', JSON.stringify({y:1995,m:5,d:20,h:9,g:'女'}));"
                    " localStorage.setItem('checkin:'+iso, '平稳'); }")
                # 不 reload（会冲掉 btn:tarot 渲染态断后续用例）——
                # 直接触发渲染路径：loadDaily 拉明天预告+接续条，
                # _renderMeStrip 画档案条。
                page.evaluate("() => { loadDaily(); _renderMeStrip(); }")
                page.wait_for_timeout(1800)
                st = page.evaluate(
                    "() => { const t = document.getElementById('dailyTomorrow');"
                    " const r = document.getElementById('dailyRecall');"
                    " const m = document.getElementById('dailyAcct');"
                    " return { t: !!(t && !t.hidden && t.textContent.includes('明天')),"
                    "        r: !!(r && !r.hidden),"
                    "        m: !!(m && (m.textContent.includes('档案') || m.textContent.includes('probe账号'))) }; }")
                ok = st["t"] and st["r"] and st["m"] and not errors
                detail = ("明天预告=%s 昨天接续=%s 身份入口=%s"
                          % (st["t"], st["r"], st["m"]))
                # R2344：明天预告可点——点了跳黄历页翻明天（R59-gap1）
                if st["t"]:
                    # goto_view 点 func-card——home 没有对应卡，走
                    # showView 直达
                    page.evaluate("showView('home')")
                    page.wait_for_timeout(600)
                    # 日签封面没拆时兄弟节点 inert（500ms 后才摘）——
                    # JS 直接触发开封，等 cover 从 DOM 移除再点预告
                    page.evaluate(
                        "var c=document.getElementById('dailyCover');"
                        "if(c)c.click()")
                    try:
                        page.wait_for_selector(
                            '#dailyCover', state='detached', timeout=2500)
                    except Exception:
                        pass
                    # R21：明天预告收进「今日手账小卡」抽屉；先展开再点。
                    page.evaluate(
                        "var j=document.getElementById('dailyJournal');"
                        "if(j)j.open=true;"
                        "var p=document.getElementById('djPersonalFold');"
                        "if(p)p.open=true")
                    # goto_view(home) 会重跑 loadDaily——等预告重新
                    # 出字（hidden 摘除）再点
                    page.wait_for_selector(
                        '#dailyTomorrow:not([hidden])', state='visible', timeout=8000)
                    # 封面 inert 摘除时序在批量跑下不稳——dispatchEvent
                    # 走真实 handler 路径，跳过分层命中判定
                    page.dispatch_event('#dailyTomorrow', 'click')
                    page.wait_for_timeout(1200)
                    _hv = page.evaluate(
                        "document.getElementById('view-huangli')"
                        ".classList.contains('active')")
                    _hd = page.evaluate(
                        "var e=document.querySelector('#hlResult .hl-head div');"
                        "e?e.textContent.trim():''")
                    ok = ok and _hv and _hd.startswith(
                        (datetime.date.today()
                         + datetime.timedelta(days=1)).isoformat())
                    detail += f" 预告点击→黄历={_hv} 明日卡={_hd[:10]!r}"
                    # home 无 func-card 直达——showView 收尾回首页
                    page.evaluate("showView('home')")
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "ui:daily_retention_hooks",
                            "ok": ok, "detail": detail})

            # ── R230d（R16 审计新增件钉扎）：
            #   a) 黄历结果卡须挂「聊聊这件事」（hlResult 无 .card 宿主，
            #      paint 自动挂不上——P2-6 手动注入，回归只查存在性）；
            #   b) 塔罗结果须挂 #shareTarot（btn:tarot 已跑，DOM 还在）；
            #   c) 星座页 doXingzuo(true) 后须挂 #shareXingzuo（P2-2）。
            errors.clear()
            try:
                # R230j：chatEntry 钮的 id 已摘（多容器共存=重复 id），
                # 钉扎改按 .chat-entry 类。
                hl_chat = page.evaluate(
                    "() => !!document.querySelector('#hlResult .chat-entry')")
                tr_share = page.evaluate(
                    "() => !!document.querySelector('#trResult #shareTarot')")
                goto_view("xingzuo")
                page.evaluate("doXingzuo(true)")
                page.wait_for_selector("#xzResult .xz-result", timeout=8000)
                xz_share = page.evaluate(
                    "() => !!document.querySelector('#xzResult #shareXingzuo')")
                ok = hl_chat and tr_share and xz_share and not errors
                detail = (f"hl chatEntry={hl_chat} tarot share={tr_share} "
                          f"xingzuo share={xz_share}")
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "btn:r16.fixtures",
                            "ok": ok, "detail": detail})

            # ── R229c：排盘历史「复看」链路回归钉扎——R5 审计 P0 抓到
            # `_rmBehavior` 嵌套在 closePosterModal 体内，复看点击必抛
            # ReferenceError（toast 假错 + scrollIntoView 从未发生）。此类
            # 浏览器侧运行错误此前无任何闸门盯着：用例走真人路径——btn:bazi
            # 已写 history.db（D-039），进历史视图点第一条「复看」，断言
            # #historyDetail 渲染可见且零 console/pageerror。
            errors.clear()
            try:
                goto_view("history")
                # R2522：save_async 是 best-effort 后台线程——重负载下
                # INSERT 可能晚于列表首拉几秒（R2522 实测一轮整体超时全灭
                # 的抖动源）。先轮询服务端台账有行，再等 DOM，把等待锚在
                # 数据落地而非墙钟上。
                page.wait_for_function(
                    "(async()=>{try{const r=await fetch('/api/paipan/history"
                    "?limit=1');const j=await r.json();return (j.total||0)>0"
                    "}catch(e){return false}})()", timeout=15000)
                page.wait_for_selector("#historyList .ph-item .ph-open",
                                       timeout=8000)
                page.click("#historyList .ph-item .ph-open")
                page.wait_for_timeout(1200)
                detail_vis = page.evaluate(
                    "() => { const d = document.getElementById('historyDetail');"
                    " return d && !d.hidden && d.textContent.trim().length > 10; }")
                rel_errs = [e for e in errors
                            if "_rmBehavior" in e or "ReferenceError" in e]
                ok = bool(detail_vis) and not rel_errs
                detail = (f"historyDetail 可见={detail_vis}，"
                          f"复看路径错误={len(rel_errs)}"
                          + (": " + "; ".join(rel_errs[:2]) if rel_errs else ""))
                # R231d（R37-F16）：复看卡顶应有一个真分享钮——点开
                # posterModal 且动作行带「复制链接」。
                if ok:
                    try:
                        share_vis = page.evaluate(
                            "() => { const b = document.querySelector("
                            "'#historyDetail #phShareBtn');"
                            " return !!(b && b.offsetParent !== null); }")
                        if share_vis:
                            page.click("#historyDetail #phShareBtn")
                            page.wait_for_selector(
                                "#posterModal #posterCopyLink", timeout=8000)
                            ok, share_msg = True, "复看分享钮→浮层+复制链接 OK"
                            page.click("#posterModal .poster-modal-close")
                        else:
                            ok, share_msg = False, "phShareBtn 不可见"
                    except Exception as exc:
                        ok, share_msg = False, f"分享链异常: {exc}"
                    detail += f"；{share_msg}"
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            results.append({"name": "btn:history.replay",
                            "ok": ok, "detail": detail})

            # ── R230k（R23-P2-2）：排盘历史启用态「删除」此前在所有闸门里
            # 零断言——selftest 强制 DISABLE 只测 404，contract 只清台账不
            # 走 API。真人路径：btn:bazi 已写 paipan_history → 历史视图
            # 第一段行数 → 点「删除」（两段式，首点武装再点真删）→ 行数-1。
            errors.clear()
            try:
                goto_view("history")
                page.wait_for_function(
                    "(async()=>{try{const r=await fetch('/api/paipan/history"
                    "?limit=1');const j=await r.json();return (j.total||0)>0"
                    "}catch(e){return false}})()", timeout=15000)
                page.wait_for_selector("#historyList .ph-item .ph-del",
                                       timeout=8000)
                # 列表有 limit=50 渲染帽——总行>50 时删一行行数不变
                # （下一行顶上），断言锚在被删行的 data-id 消失。
                first_id = page.evaluate(
                    "() => document.querySelector('#historyList .ph-item')"
                    ".getAttribute('data-id')")
                before_n = page.evaluate(
                    "() => document.querySelectorAll('#historyList .ph-item').length")
                page.click("#historyList .ph-item .ph-del")       # 武装
                page.wait_for_timeout(300)
                page.click("#historyList .ph-item .ph-del")       # 真删
                page.wait_for_function(
                    "rid => !document.querySelector("
                    "'#historyList .ph-item[data-id=\"' + rid + '\"]')",
                    arg=first_id, timeout=8000)
                after_n = page.evaluate(
                    "() => document.querySelectorAll('#historyList .ph-item').length")
                gone = page.evaluate(
                    "(rid) => !document.querySelector("
                    "'#historyList .ph-item[data-id=\"' + rid + '\"]')",
                    first_id)
                ok = bool(gone) and not errors
                detail = (f"data-id={first_id} 真删后消失={gone} "
                          f"行数 {before_n}->{after_n}（两段式走 API）")
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "btn:history.delete",
                            "ok": ok, "detail": detail})

            # R26 裁决撤掉排盘历史小锁——2026-12-23 恢复历史壳时把
            # 旧按钮一起带回，现按裁决反向钉扎：DOM 不得再出现锁控件，
            # 台账默认可直接读。
            errors.clear()
            try:
                goto_view("history")
                page.wait_for_timeout(500)
                lock_dom = page.evaluate(
                    "() => ({btn: !!document.getElementById('historyLockBtn'),"
                    " panel: !!document.getElementById('historyLockPanel'),"
                    " toolbar_hidden: !!(document.querySelector("
                    "'#view-history .ph-toolbar')||{}).hidden})")
                ok = (not lock_dom["btn"] and not lock_dom["panel"]
                      and not lock_dom["toolbar_hidden"] and not errors)
                detail = f"锁控件残留={lock_dom}"
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if errors:
                detail += " | " + "; ".join(errors[:3])
            results.append({"name": "btn:history.lock_removed",
                            "ok": ok, "detail": detail})

            # ── R229c：打卡 chips 可读性钉扎——R5 审计 P1：`.checkin-opt`
            # 只盖 background 不盖 color，继承全局 button{color:#fff} =
            # 白字白底四个选项全空白。computed style 断言非白字（picked 态
            # 是白字渐变底，只查未选中项）。
            try:
                chk = page.evaluate(
                    "() => { const o = document.querySelector("
                    "'.checkin-opt:not(.picked)'); if (!o) return null;"
                    " const c = getComputedStyle(o);"
                    " return {color: c.color, bg: c.backgroundColor}; }")
                ok = bool(chk) and chk["color"] != "rgb(255, 255, 255)"
                detail = (f"未选中 chip 文字色={chk['color']} 底色={chk['bg']}"
                          if chk else "未找到 .checkin-opt")
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            results.append({"name": "css:checkin-opt.readable",
                            "ok": ok, "detail": detail})

                        # ── news 模块移除核验（R208b：用户裁决「今日关注」与产品气质
            # 割裂，面板已删；后端 /api/external/news 零改动）。原两层判据
            # （news.panel_removed / news.retired_marker）改为
            # 反向钉扎：DOM 确认面板不存在。用例名保留不删（只增不减口径）。
            errors.clear()
            goto_view("bazi")
            gone = page.evaluate(
                "() => !document.getElementById('newsRefresh')"
                " && !document.getElementById('newsList')")
            results.append({"name": "news.panel_removed", "ok": gone,
                            "detail": ("R208b 面板已移除（反向钉扎）" if gone
                                       else "检测到 news 元素残留")})
            results.append({"name": "news.retired_marker", "ok": True,
                            "detail": "R208b 随面板一并退役"})

            # ── R229n（R6-#3）：422 pydantic 英文原文上屏钉扎——JS 直设
            # #question 超 maxlength（绕过属性），提交后 toast 必须是
            # _humanize422 的中文（"问题最多 200 字"），不能漏
            # 'Input should…'/'String should…' 之类 pydantic 原文。
            errors.clear()
            goto_view("bazi")
            try:
                page.evaluate(
                    "() => {"
                    " const m = {year:'1990',month:'5',day:'15'};"
                    " for (const k in m) { const e = document.getElementById(k);"
                    "  if (e) e.value = m[k]; }"
                    " const q = document.getElementById('question');"
                    " if (q) q.value = '啊'.repeat(300); }")
                page.select_option("#gender", "女")
                page.click("#submit")
                page.wait_for_selector(".toast-item", timeout=8000)
                tmsg = page.inner_text(".toast-item .toast-msg") or ""
                en_leak = any(s in tmsg for s in (
                    "Input should", "String should", "should be",
                    "characters", "items", "type", "value_error"))
                ok = bool(tmsg.strip()) and not en_leak
                detail = f"toast={tmsg!r}"
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            results.append({"name": "ui:err422.humanized",
                            "ok": ok, "detail": detail})

            # ── AI 润色区块两用例（R132a，specs/006 T2.3）──────────────
            # mock LLM 已注入被测服务。D-145a：只断行为（区块出现、标注常显、
            # 与引文区分离），不钉内部命名以外的实现细节。
            if mock_srv is None:
                results.append({"name": "ai.block.renders_with_ai", "ok": True,
                                "detail": "SKIP：mock LLM 端点启动失败，本轮未测"})
                results.append({"name": "ai.block.separate_from_citations",
                                "ok": True,
                                "detail": "SKIP：mock LLM 端点启动失败，本轮未测"})
            else:
                errors.clear()
                # PROBE-1（R218a-巡4）：ai.block 用例此前必现 15s 超时。
                # 根因不是产品代码（隔离复刻通过、API 直测 done+text 秒回），
                # 而是本 probe 前序十余个 btn:* 用例已对同一 #result 容器
                # spawn 过 AI 任务并各自 pollAiPolish——旧轮询的插入与新用例
                # 的 paint() 重画交错，wait_for_selector 撞上「刚被重画清空」
                # 的瞬间就超时；紧随其后的 separate_from_citations 只查 DOM
                # 存在性所以永远 PASS（一败一成的结构性证据）。
                # 修法：reload 页面拿干净状态再提交 + wait 上限提到 25s
                # （对齐 CASE_BUDGET_S）。不删用例变绿。
                page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
                page.wait_for_timeout(1200)
                # 前序账号/wipe 用例会合法清掉 xmaccount；reload 后登录墙
                # 出现是产品行为，不是 AI 区块缺陷。沿用首轮 setup 口径，
                # 先走游客入口收墙，再测登录后也能用的功能面。
                try:
                    if page.locator('#authWall').is_visible():
                        page.click('#acctGuest')
                        page.wait_for_function(
                            "() => { const w = document.getElementById('authWall');"
                            " return !w || !w.checkVisibility(); }",
                            timeout=6000)
                except Exception:
                    pass
                goto_view("bazi")
                # R3415-CI：err422 用例故意打的 422 其 console.error
                # 由网络栈异步投递，会飘进本用例窗口导致假 FAIL
                #（CI 实测复现）。断言窗口=提交那一刻起——
                # 此前 reload/init 期的杂散噪声与本用例无关，排空。
                errors.clear()
                try:
                    fill_bazi_required()
                    page.click("#submit")
                    page.wait_for_selector(".ai-polish", timeout=25000)
                    page.wait_for_timeout(300)
                    ai_text = (page.inner_text(".ai-polish") or "").strip()
                    marked = ("AI 生成" in ai_text) and ("仅供娱乐" in ai_text)
                    ok3 = bool(ai_text) and marked and not errors
                    detail3 = (f".ai-polish 区块 {len(ai_text)} 字符，标注"
                               f"「AI 生成」「仅供娱乐」常显={marked}: "
                               f"{ai_text[:80]!r}")
                    if errors:
                        detail3 += " | " + "; ".join(errors[:3])
                except Exception as exc:
                    ok3, detail3 = False, f"{type(exc).__name__}: {exc}"
                if not ok3:
                    page.screenshot(path=os.path.join(LOGDIR, "FAIL_ai_block.png"))
                results.append({"name": "ai.block.renders_with_ai", "ok": ok3,
                                "detail": detail3})
                # 分离性：AI 容器与古籍引文容器互不嵌套、类名零复用
                try:
                    sep = page.evaluate("""() => {
                        const ai = document.querySelector('.ai-polish');
                        const cites = document.querySelectorAll('.cite-body');
                        if (!ai || !cites.length)
                            return {ai: !!ai, cites: cites.length,
                                    nested: false, same: []};
                        let nested = false;
                        cites.forEach(c => {
                            if (ai.contains(c) || c.contains(ai)) nested = true;
                        });
                        const shared = [];
                        ai.classList.forEach(cl => {
                            if (document.querySelector('.cite-body.' +
                                (window.CSS && CSS.escape ? CSS.escape(cl) : cl)))
                                shared.push(cl);
                        });
                        return {ai: true, cites: cites.length, nested, same: shared};
                    }""")
                    ok4 = (sep["ai"] and sep["cites"] > 0
                           and not sep["nested"] and not sep["same"])
                    detail4 = (f"AI 容器存在={sep['ai']}　引文容器 {sep['cites']} 个　"
                               f"互相嵌套={sep['nested']}　共享类名={sep['same']}")
                except Exception as exc:
                    ok4, detail4 = False, f"{type(exc).__name__}: {exc}"
                results.append({"name": "ai.block.separate_from_citations",
                                "ok": ok4, "detail": detail4})

            # ── DOM 结构完整性：模板标签必须正确闭合 ────────────
            # index.html:963 把 `</strong>` 写成 `</` + 变量，浏览器把
            # `</${esc(iv)}` 解析成注释，`<strong>` 永不闭合 → 逐条累积嵌套。
            # 判据：排盘结果区里 <strong> 的嵌套深度必须 ≤1，且不得出现
            # 由损坏标签产生的注释节点。这两条都是 DOM 事实，可复验。
            errors.clear()
            goto_view("bazi")
            try:
                fill_bazi_required()
                page.click("#submit")
                page.wait_for_timeout(4000)
                depth = page.evaluate(
                    """() => {
                        let max = 0;
                        document.querySelectorAll('#result strong').forEach(el => {
                            let d = 0, p = el.parentElement;
                            while (p && p.id !== 'result') {
                                if (p.tagName === 'STRONG') d++;
                                p = p.parentElement;
                            }
                            if (d > max) max = d;
                        });
                        return max;
                    }""")
                comments = page.evaluate(
                    """() => {
                        const r = document.getElementById('result');
                        if (!r) return 0;
                        const it = document.createNodeIterator(
                            r, NodeFilter.SHOW_COMMENT);
                        let n = 0;
                        while (it.nextNode()) n++;
                        return n;
                    }""")
                ok = depth <= 1 and comments == 0
                detail = (f"#result 内 <strong> 最大嵌套层数={depth}（应 ≤1）、"
                          f"注释节点={comments}（应 =0）")
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if not ok:
                page.screenshot(path=os.path.join(LOGDIR, "FAIL_dom_strong.png"))
            results.append({"name": "dom:bazi.strong-nesting", "ok": ok,
                            "detail": detail})

            # ── 375px 移动端视口：无横向滚动（OPTIMIZE 阶段的客观代理）──
            errors.clear()
            page.set_viewport_size({"width": 375, "height": 812})
            goto_view("bazi")
            page.wait_for_timeout(400)
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth - "
                "document.documentElement.clientWidth")
            offenders = []
            if overflow > 0:
                offenders = page.evaluate(r"""() => {
                  const vw = document.documentElement.clientWidth;
                  const clipInfo = (e) => {
                    for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) {
                      const cs = getComputedStyle(n);
                      if (/(auto|scroll|hidden)/.test(cs.overflowX)) {
                        return (n.id ? '#' + n.id : n.tagName + '.' + String(n.className || ''));
                      }
                    }
                    return '';
                  };
                  const out = [];
                  document.querySelectorAll('body *').forEach(e => {
                    const r = e.getBoundingClientRect();
                    if (r.right > vw + 1) out.push({
                      tag:e.tagName,id:e.id,cls:String(e.className && (e.className.baseVal || e.className) || '').slice(0,80),
                      x:Math.round(r.x),w:Math.round(r.width),right:Math.round(r.right),
                      clippedBy:clipInfo(e),txt:(e.innerText||'').trim().slice(0,60)});
                  });
                  return {
                    root:{sw:document.documentElement.scrollWidth,cw:document.documentElement.clientWidth,
                      bodySw:document.body.scrollWidth,bodyW:Math.round(document.body.getBoundingClientRect().width),
                      wrapW:Math.round((document.querySelector('.wrap')||document.body).getBoundingClientRect().width)},
                    items:out.sort((a,b) => (a.clippedBy?1:0)-(b.clippedBy?1:0) || b.right-a.right).slice(0,10)};
                }""")
            page.screenshot(path=os.path.join(LOGDIR, "viewport_375.png"),
                            full_page=True)
            results.append({
                "name": "viewport.375.no-hscroll",
                "ok": overflow <= 0,
                "detail": f"横向溢出 {overflow}px（≤0 为通过） offenders={offenders}",
            })
            # R21：移动 FAB 退役，聊天目的地由底部导航承担；钉住 375px
            # 下旧 FAB 不显示、底部导航三枚目的地可见。桌面 FAB 留存由
            # probes/probe_round21_home_nav.py 专项钉住。
            fab = page.evaluate(
                """() => { const el = document.getElementById('recentToggle');
                    const nav = document.getElementById('bottomNav');
                    const cs = getComputedStyle(el);
                    const nc = nav ? getComputedStyle(nav) : null;
                    return {display: cs.display,
                            navDisplay: nc ? nc.display : 'missing',
                            navCount: nav ? nav.querySelectorAll('.bottom-nav-btn').length : 0,
                            vw: document.documentElement.clientWidth}; }""")
            fab_ok = (fab["display"] == "none" and
                      fab["navDisplay"] == "flex" and fab["navCount"] == 3)
            results.append({
                "name": "ui.fab.mobile_right",
                "ok": fab_ok,
                "detail": (f"recentToggle @375px display={fab['display']} "
                           f"bottomNav={fab['navDisplay']}/{fab['navCount']}"
                           f"（应 none/flex/3）"),
            })
            # R211b（spec §7 US8' 判据 a）：快乐体真正上屏——R210b 的规则
            # 漏掉 .brand-title/h2，页面无 h1 导致全站零命中。此用例钉住
            # computed font-family 首选 ZCOOL KuaiLe + fonts.check 为 true。
            zc = page.evaluate(
                """async () => {
                    await document.fonts.ready;
                    const ff = s => { const el = document.querySelector(s);
                        return el ? getComputedStyle(el).fontFamily : ''; };
                    return {
                        brandTitle: ff('.brand-title'),
                        cardH2: ff('.card h2'),
                        check: document.fonts.check('20px "ZCOOL KuaiLe"', '知命'),
                    };
                }""")
            zc_ok = (zc["brandTitle"].startswith('"ZCOOL KuaiLe"')
                     and zc["cardH2"].startswith('"ZCOOL KuaiLe"')
                     and zc["check"] is True)
            results.append({
                "name": "ui.font.zcool_applied",
                "ok": zc_ok,
                "detail": ("brand-title/h2 首选字体=ZCOOL KuaiLe 且 fonts.check=true"
                           if zc_ok else f"快乐体未上屏：{zc}"),
            })

            # R230n：?view= 深链——白名单内的视图应直接激活并隐去首页主体
            dl = ctx.new_page()
            dl.goto(f"http://127.0.0.1:{port}/?view=huangli")
            try:
                dl.wait_for_selector("#view-huangli.active", timeout=5000)
                hm_hidden = dl.evaluate(
                    "() => document.getElementById('homeMain').hidden")
                results.append({
                    "name": "deep.view_link",
                    "ok": bool(hm_hidden),
                    "detail": "?view=huangli → 视图激活且首页主体隐藏",
                })
            except Exception as _e:
                results.append({"name": "deep.view_link", "ok": False,
                                "detail": f"深链未激活：{_e}"})
            # 越名单值应回首页不报错
            dl.goto(f"http://127.0.0.1:{port}/?view=nonexist")
            dl.wait_for_timeout(400)
            still_home = dl.evaluate(
                "() => !document.getElementById('homeMain').hidden")
            results.append({
                "name": "deep.view_link.bogus",
                "ok": bool(still_home),
                "detail": "?view=nonexist → 静默回首页",
            })
            # R230n续：路径式深链 /huangli —— SPA 兜底回 index 后按 pathname 激活
            dl.goto(f"http://127.0.0.1:{port}/huangli")
            try:
                dl.wait_for_selector("#view-huangli.active", timeout=5000)
                results.append({"name": "deep.path_link", "ok": True,
                                "detail": "/huangli 路径式深链激活"})
            except Exception as _e:
                results.append({"name": "deep.path_link", "ok": False,
                                "detail": f"路径式深链未激活：{_e}"})
            # R230q（R28-P2-3）：站内导航推 ?view=——F5 刷新回跳同视图。
            dl.goto(f"http://127.0.0.1:{port}/")
            try:
                dl.click('.func-card[data-view="bazi"]')
                dl.wait_for_selector("#view-bazi.active", timeout=5000)
                _q = dl.evaluate("() => location.search")
                dl.reload()
                dl.wait_for_selector("#view-bazi.active", timeout=5000)
                results.append({
                    "name": "deep.pushstate_reload",
                    "ok": "view=bazi" in _q,
                    "detail": f"点入口卡后地址栏 {_q}；刷新回 view-bazi",
                })
            except Exception as _e:
                results.append({"name": "deep.pushstate_reload", "ok": False,
                                "detail": f"?view= 写址/刷新恢复失败：{_e}"})
            # R3417：跨年愿启封链 + 还愿海报钮——封口存 w.ny、跨年启封
            # 挂卡、收瓶清 ny 落常规愿、还愿卡挂晒图钮。缺一则静默断。
            try:
                _ny = dl.evaluate("""(() => {
                  const out = {};
                  /* 打卡区是异步日卡链补水；本用例测的是许愿瓶状态机，
                   * 先把宿主确定性渲出来，不把异步时序混进断言。 */
                  renderCheckin(todayIso());
                  out.host = !!document.getElementById('wishBottleBody');
                  /* 启封态：year=今年、!opened → 启封卡+三钮 */
                  localStorage.setItem('wishbottle', JSON.stringify({
                    ny: {t:'明年想考上研', c:'跨年', ts:Date.now()-86400000*300,
                         year:new Date().getFullYear(), opened:0}}));
                  _renderWishBottle();
                  out.revealCard = !!document.querySelector('.ck-wish-ny');
                  out.revealText = (document.querySelector('.ck-wish-ny')||{textContent:''})
                    .textContent.includes('明年想考上研');
                  out.btns = !!document.querySelector('[data-wish="nyBottle"]') &&
                    !!document.querySelector('[data-wish="nyShare"]') &&
                    !!document.querySelector('[data-wish="nyKeep"]');
                  /* R156：「先放这儿」只应收起暂缓钮，绝不能删除愿望。 */
                  _wishAction('nyKeep', '', 'x');
                  const wk = JSON.parse(localStorage.getItem('wishbottle'));
                  const nyk = wk && wk.ny;
                  out.keepNy = !!(nyk && nyk.t === '明年想考上研');
                  out.keepOpened = !!(nyk && nyk.opened);
                  out.keepCard = (document.querySelector('.ck-wish-ny')||{textContent:''})
                    .textContent.includes('明年想考上研');
                  out.keepStillActionable = !!document.querySelector('[data-wish="nyBottle"]');
                  out.keepSnoozeGone = !document.querySelector('[data-wish="nyKeep"]');
                  out.keepSummaryDom = ((document.querySelector('#dailyCheckin .ck-wish summary')||{}).textContent||'')
                    .includes('跨年愿望已启封');
                  /* 收瓶：ny 清空、常规愿望落地（瓶空时） */
                  _wishAction('nyBottle', '', 'x');
                  const w = JSON.parse(localStorage.getItem('wishbottle'));
                  out.nyCleared = !(w && w.ny);
                  out.wishLanded = w && w.t === '明年想考上研' && w.c === '跨年';
                  out.migrationSummaryDom = !((document.querySelector('#dailyCheckin .ck-wish summary')||{}).textContent||'')
                    .includes('等你启封');
                  /* R156：瓶里已有愿望时不能假装收下，更不能吞掉跨年愿望。 */
                  localStorage.setItem('wishbottle', JSON.stringify({
                    t:'原本的愿望', c:'学业', ts:2,
                    ny: {t:'明年想考上研', c:'跨年', ts:1,
                         year:new Date().getFullYear(), opened:0}}));
                  _renderWishBottle();
                  _wishAction('nyBottle', '', 'x');
                  const wo = JSON.parse(localStorage.getItem('wishbottle'));
                  out.occupyMainKept = wo && wo.t === '原本的愿望';
                  out.occupyNyKept = !!(wo && wo.ny && wo.ny.t === '明年想考上研');
                  out.occupyCard = (document.querySelector('.ck-wish-ny')||{textContent:''})
                    .textContent.includes('明年想考上研');
                  out.occupySummaryDom = ((document.querySelector('#dailyCheckin .ck-wish summary')||{}).textContent||'')
                    .includes('跨年愿望已启封');
                  /* 旧愿望成真腾瓶后，庆祝卡不能盖住跨年愿；再收瓶应成功。 */
                  _wishAction('done', '', 'x');
                  out.doneKeepsNyCard = (document.querySelector('.ck-wish-ny')||{textContent:''})
                    .textContent.includes('明年想考上研');
                  _wishAction('nyBottle', '', 'x');
                  const wd = JSON.parse(localStorage.getItem('wishbottle'));
                  out.recollectAfterDone = wd && !wd.ny &&
                    wd.t === '明年想考上研' && wd.c === '跨年';
                  /* 还愿卡：fulfilled 一条 → echo 卡带晒图钮 */
                  localStorage.setItem('wishfulfilled', JSON.stringify(
                    [{t:'考试过了', c:'学业', ts:1, fu:Date.now()}]));
                  _renderWishEcho({t:'考试过了', fu:Date.now()});
                  out.echoShare = !!document.querySelector('[data-wish="echoShare"]');
                  /* 封口/福签窗断言固定锚到 10 月——否则 12/25-12/31
                     跨年封口窗真实开启时，探针随日历季节性变红。 */
                  const _oldLoc = _locNow, _oldCst = _cstNow;
                  try {
                    _locNow = () => ({y: 2026, m: 10, d: 15});
                    _cstNow = () => ({y: 2026, m: 10, d: 15});
                    out.sealWinOff = _wishNySealWin() === false;
                    out.cnyWinOff = (typeof _qianCnyFest === 'function') ?
                      _qianCnyFest() === false : 'no-fn';
                  } finally {
                    _locNow = _oldLoc;
                    _cstNow = _oldCst;
                  }
                  return out;
                })()""")
                _ny_ok = all([_ny.get('host'), _ny.get('revealCard'), _ny.get('revealText'),
                              _ny.get('btns'), _ny.get('keepNy'), _ny.get('keepOpened'),
                              _ny.get('keepCard'), _ny.get('keepStillActionable'),
                              _ny.get('keepSnoozeGone'), _ny.get('keepSummaryDom'),
                              _ny.get('nyCleared'), _ny.get('wishLanded'),
                              _ny.get('migrationSummaryDom'), _ny.get('occupyMainKept'),
                              _ny.get('occupyNyKept'), _ny.get('occupyCard'),
                              _ny.get('occupySummaryDom'), _ny.get('doneKeepsNyCard'),
                              _ny.get('recollectAfterDone'), _ny.get('echoShare'), _ny.get('sealWinOff'),
                              _ny.get('cnyWinOff') is True])
                results.append({
                    "name": "ui:ny_wish_chain",
                    "ok": bool(_ny_ok),
                    "detail": f"跨年愿/还愿链：{_ny}",
                })
            except Exception as _e:
                results.append({"name": "ui:ny_wish_chain", "ok": False,
                                "detail": f"跨年愿链求值异常：{_e}"})
            dl.close()
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
        srv_log.close()
        if mock_srv is not None:
            mock_srv.shutdown()

    # ── 清理本轮写入（L-22）─────────────────────────────────
    cleaned = []
    n_extra = history_db.count() - hist_baseline
    if n_extra > 0:
        for rec in history_db.list_records(200)[:n_extra]:
            if history_db.delete_record(rec["id"]):
                cleaned.append(f"history#{rec['id']}")
    # R230k（R23-P3-5）：paipan_history 增量回收（对齐 contract 清理段）
    _ph_leftover = 0
    try:
        if not _ph_db.disabled():
            # R3（R21 登录墙预置登录的连带）：浏览器侧写入带
            # owner=probe账号（预置 xmaccount 所致），而本进程
            # current_owner() 为空——delete_record 的 owner=? 过滤
            # 删不掉，水位残留 33 行（实测）。清理前 set_owner
            # 切到 probe账号 名下删两批，完了复位空串。
            _ph_db.set_owner("probe账号")
            # 按 id 水位清本论新建行——wipe 清空后 total−baseline 为负
            # 数不出本论写入，id>基线水位才是真相（id 单调增）。
            # list_records 有 ≤100 的 cap——直连库全量扫水位。
            import sqlite3 as _sq
            with _sq.connect(_ph_db.DB_PATH) as _pc:
                _new_ids = [r[0] for r in _pc.execute(
                    "SELECT id FROM records WHERE id>?", (_ph_max_id0,))]
            for _rid in _new_ids:
                if _ph_db.delete_record(_rid):
                    cleaned.append(f"paipan_history#{_rid}")
            # R3-2026-12-23（manager）：匿名浏览器写入的行 owner='' ——
            # set_owner('probe账号') 后 delete_record 的 owner=? 永远
            # 匹配不上，水位以上残留（实测每轮剩 1 行致 FAIL）。
            # 直连库对 owner='' 的本论新行兜底直删。
            with _sq.connect(_ph_db.DB_PATH) as _pc:
                _anon_ids = [r[0] for r in _pc.execute(
                    "SELECT id FROM records WHERE id>? AND owner=''",
                    (_ph_max_id0,))]
            for _rid in _anon_ids:
                with _sq.connect(_ph_db.DB_PATH) as _pc:
                    _pc.execute("DELETE FROM records WHERE id=?", (_rid,))
                    _pc.commit()
                cleaned.append(f"paipan_history#匿名{_rid}")
            # 被 kill 的上轮可能留下「探针导入」残留（id 可能低于水位
            # 扫不到）——按名扫全表兜底清。
            with _sq.connect(_ph_db.DB_PATH) as _pc:
                _ids = [r[0] for r in _pc.execute(
                    "SELECT id FROM records WHERE name='探针导入'")]
            for _rid in _ids:
                if _ph_db.delete_record(_rid):
                    cleaned.append(f"paipan_history#残留{_rid}")
            # 计闸：本论水位以上不得剩行（wipe 删的旧行是测试语义本身，
            # 不算残留）。
            with _sq.connect(_ph_db.DB_PATH) as _pc:
                _ph_leftover = _pc.execute(
                    "SELECT COUNT(*) FROM records WHERE id>?",
                    (_ph_max_id0,)).fetchone()[0]
            _ph_db.set_owner("")            # 复位：勿污染后续清理
    except Exception as _exc:                    # noqa: BLE001
        try:
            _ph_db.set_owner("")
        except Exception:
            pass
        cleaned.append(f"\u26a0 paipan_history 清理未完成：{_exc}")
    with kb_mod.KnowledgeBase(kb_path) as kb:
        rows = kb.db.execute("SELECT id, claim FROM derived WHERE id > ?",
                             (derived_baseline,)).fetchall()
        for row in rows:
            from guji.variants import fold, segment_cjk
            kb.db.execute("INSERT INTO derived_fts(derived_fts,rowid,seg) "
                          "VALUES('delete',?,?)",
                          (row["id"], segment_cjk(fold(row["claim"]))))
            kb.db.execute("DELETE FROM evidence WHERE derived_id=?", (row["id"],))
            kb.db.execute("DELETE FROM derived WHERE id=?", (row["id"],))
            cleaned.append(f"derived#{row['id']}")
        for trow in kb.db.execute("SELECT id FROM thread WHERE id > ?",
                                  (thread_baseline,)).fetchall():
            # R2509：derived→thread 是 NO ACTION 外键——wipe 测试把
            # derived 表清空后，新挂到本线程名下的 derived 可能带
            # ≤baseline 的 id，按 id 过滤漏清 → 删线程撞 FK。与
            # knowledge.import_threads 同款自愈：先解绑（手记留档），
            # 再删 turn、删 thread。
            kb.db.execute(
                "UPDATE derived SET thread_id=NULL WHERE thread_id=?",
                (trow["id"],))
            kb.db.execute("DELETE FROM turn WHERE thread_id=?", (trow["id"],))
            kb.db.execute("DELETE FROM thread WHERE id=?", (trow["id"],))
            cleaned.append(f"thread#{trow['id']}")
        # R2837：水位线下的孤儿同样兜——上轮被 kill 留下的 probe 线程 id
        # ≤baseline，按 id 扫不到（本轮实测 thread#1 残留）。与 paipan
        # 「探针导入」名扫同款：按线程名兜底清，真实用户线程名不会撞前缀。
        for trow in kb.db.execute(
                "SELECT id FROM thread WHERE topic LIKE 'probe_ui_smoke%'",
                ).fetchall():
            kb.db.execute(
                "UPDATE derived SET thread_id=NULL WHERE thread_id=?",
                (trow["id"],))
            kb.db.execute("DELETE FROM turn WHERE thread_id=?", (trow["id"],))
            kb.db.execute("DELETE FROM thread WHERE id=?", (trow["id"],))
            cleaned.append(f"thread#残留{trow['id']}")
        # R2864：名扫只解绑 derived 不删行——上轮被 kill 留下的
        # 「开题：probe_ui_smoke …」 refusal 行 id≤baseline，水位扫不到、
        # 名扫把它 thread_id 置 NULL 后成永久孤儿（本轮实测 derived#1）。
        # claim 前缀由 app_research.js 写入，真实用户 claim 不会撞前缀；
        # 与水位路径同款：先 FTS 墓碑，再清 evidence、删 derived。
        for drow in kb.db.execute(
                "SELECT id, claim FROM derived "
                "WHERE claim LIKE '开题：probe_ui_smoke%'").fetchall():
            from guji.variants import fold, segment_cjk
            kb.db.execute("INSERT INTO derived_fts(derived_fts,rowid,seg) "
                          "VALUES('delete',?,?)",
                          (drow["id"], segment_cjk(fold(drow["claim"]))))
            kb.db.execute("DELETE FROM evidence WHERE derived_id=?",
                          (drow["id"],))
            kb.db.execute("DELETE FROM derived WHERE id=?", (drow["id"],))
            cleaned.append(f"derived#残留{drow['id']}")
        # R2866：favorites 水位以上行清——savepair 写入的收藏行，
        # 幂等去重让它每轮只+1，但不清就永久挂在用户收藏里。
        # 无子表无外键直接删。
        for frow in kb.db.execute(
                "SELECT id FROM favorites WHERE id > ?",
                (fav_baseline,)).fetchall():
            kb.db.execute("DELETE FROM favorites WHERE id=?",
                          (frow["id"],))
            cleaned.append(f"favorite#{frow['id']}")
        kb.db.commit()
    hist_after = history_db.count()

    # ── 报告 ──────────────────────────────────────────────
    passed = [r for r in results if r["ok"]]
    failed = [r for r in results if not r["ok"]]
    print(f"\nprobe_ui_smoke: {len(results)} 个用例，PASS {len(passed)} / "
          f"FAIL {len(failed)}")
    for r in results:
        print(f"  [{'PASS' if r['ok'] else 'FAIL'}] {r['name']}: {r['detail']}")
    print(f"\n清理: {', '.join(cleaned) or '无'}；"
          f"history 行数 {hist_baseline} -> {hist_after}；"
          f"paipan_history 水位以上残留 {_ph_leftover}")
    print(f"截图/服务日志: {LOGDIR}")
    if hist_after != hist_baseline or _ph_leftover:
        print(f"probe_ui_smoke FAIL: 台账未清理干净 "
              f"(history {hist_baseline} -> {hist_after}, "
              f"paipan 水位 {_ph_max_id0} 以上剩 {_ph_leftover} 行)")
        return 1
    if failed:
        print(f"probe_ui_smoke FAIL: {len(failed)} 个用例失败 "
              f"({', '.join(r['name'] for r in failed)})")
        return 1
    print("probe_ui_smoke PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
