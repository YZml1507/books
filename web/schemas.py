"""web/schemas.py — 请求模型与校验（原 app.py 内联的 Pydantic 层）。

分层职责（宪法 III「分层架构不可越界」在 web 层的落地）：
    schemas.py    只做**输入形状与值域校验**，不碰业务、不碰 DB
    services.py   编排 src/guji 的业务模块，返回纯 dict
    routers/*.py  只做 HTTP 绑定：解析 → 调 service → 抛 HTTPException
    deps.py       路径常量与资源句柄（Corpus/KnowledgeBase 的生命周期）

校验纪律保持与重构前逐字一致（web selftest 的 err.* 断言逐条依赖这些
中文报错文本与状态码：非法输入 400、排盘计算失败 422）。
"""
from __future__ import annotations

from datetime import date

import re
import unicodedata

from pydantic import BaseModel, Field, field_validator

YEAR_LO, YEAR_HI = 1900, 2100
SCOPES = ("day", "range", "life")
CALENDARS = ("solar", "lunar")
GENDERS = ("男", "女")

# R230k（R23-P3-4）：零宽格式符（ZWSP/ZWNJ/ZWJ/BOM）不在 str.strip()
# 的空白集合里——纯零宽串会过「非空」检查，落成空白气泡/空白排盘问句。
# R230q（R28-P3-10）：LRM/RLM 与 bidi 覆盖符（RLO/PDF/LRI…）同属
# 方向控制——不触发 HTML 注入但能把线程列表排版搅乱（esc() 挡不住）。
_ZW_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\u061c\ufeff"
    # R2364（R119-P1-2）：C0/C1 控制字一并剥——NUL/换行/CR 此前原样
    # 进台账标题（hehun 昵称、六爻/塔罗 question 落 name 字段）。
    # R2508（审-P0）：孤代理（\ud800-\udfff）在 Python str 里合法、
    # pydantic str 字段拦得住，但 dict/Any 字段值能漏到 sqlite 绑定
    # /json.dumps 序列化 → UnicodeEncodeError 穿透成 500。
    r"\x00-\x1f\x7f-\x9f\ud800-\udfff]")


def strip_zw(s: str | None) -> str | None:
    if s is None:
        return None
    s = _ZW_RE.sub("", s).strip()
    return s or None


def _iso_canonical(v: str, msg: str) -> "date":
    """R2502：Py3.11+ 的 date.fromisoformat 放宽收下 20260101、2026-W01-1
    等非规范 ISO 形——值能过校验，但下游按 '-' split 的口径会炸成 500，
    或落成非规范 daily_cache 键。isoformat 往返比对，只放 YYYY-MM-DD。"""
    try:
        d = date.fromisoformat(v)
    except (ValueError, TypeError):
        raise ValidationError(msg) from None
    if d.isoformat() != v:
        raise ValidationError(msg) from None
    return d


def _check_client_date(v: str | None) -> None:
    """R230l/m：client_date（浏览器本地日）统一校验。None 放行（可选字段，
    缺席回落服务器日——旧行为），给了就必须是界内 YYYY-MM-DD。"""
    if v is None:
        return
    _cd = _iso_canonical(v, "client_date 要写成 2026-01-01 这样")
    if not (YEAR_LO <= _cd.year <= YEAR_HI):
        raise ValidationError(f"client_date 年份需在 {YEAR_LO}-{YEAR_HI}")


class ValidationError(ValueError):
    """业务校验失败（路由层转 HTTP 400）。

    与 Pydantic 的 422 区分：Pydantic 管"形状不对"（缺字段/类型错），
    本异常管"值域不对"（年份越界、scope 非法……），照原契约转 400。
    """


class ComputeError(ValueError):
    """排盘/计算失败（路由层转 HTTP 422）——合法参数但组合非法，如 2 月 30 日。"""


class NotFoundError(LookupError):
    """资源不存在（路由层转 HTTP 404）——如历史记录 id、研究线程 tid 不存在。"""


def _check_ymdh(tag: str, year: int, month: int, day: int, hour: int) -> None:
    """合婚两侧共用的值域校验（报错文本与重构前逐字一致）。"""
    if not (YEAR_LO <= year <= YEAR_HI):
        raise ValidationError(f"{tag}年份需在 {YEAR_LO}-{YEAR_HI}，收到 {year}")
    if not (1 <= month <= 12):
        raise ValidationError(f"{tag}月份需在 1-12，收到 {month}")
    if not (1 <= day <= 31):
        raise ValidationError(f"{tag}日需在 1-31，收到 {day}")
    if not (0 <= hour <= 23):
        raise ValidationError(f"{tag}时辰需在 0-23，收到 {hour}")


class BirthPlace(BaseModel):
    """结构化出生地（R16）：只有解析到经度的地点才允许参与校正。"""
    label: str = Field(..., max_length=100, description="规范地名，如 四川 成都")
    lon: float = Field(..., description="经度，东经为正")
    tz_offset_min: int = Field(480, description="标准时区相对 UTC 的分钟偏移")
    precision: str = Field("county-or-city", max_length=24)
    province: str | None = Field(None, max_length=32)
    mainland_cn: bool = True


class BaziRequest(BaseModel):
    year: int = Field(..., description="公历年份（calendar_type=solar 时直接使用）")
    month: int = Field(..., description="月 1-12")
    day: int = Field(..., description="日 1-31")
    hour: int = Field(..., description="时 0-23")
    # R230f（R18-P1-1）：节气当小时内出生，整数时辰会被截到节前一侧
    # （如立春 17:07 时 17:30 出生的盘年柱/月柱全错）。可选分钟字段——
    # 不给按 :00 算（与旧行为一致），给了走真实时刻。
    minute: int | None = Field(None, description="分 0-59，可选")
    # R230a-7（R13-P1-3）：时辰留空时前端补 12 并置 False——后端拿到
    # 标志给提示，不再静默按午时排。旧客户端不传此键 → 默认 True 兼容。
    hour_known: bool = True
    # R11：性别参与大运顺逆，缺省必须报错；不能再静默按男/女排。
    gender: str = ""
    # R229c：自由文本上限 200（TarotRequest 同款）——否则超长串原样回显
    # 进 warm.reply 撑破横屏（R5 审计 P1，实测 scrollWidth 3105px）。
    question: str | None = Field(None, max_length=200)
    calendar_type: str = "solar"          # solar | lunar
    lunar_year: int | None = None
    lunar_month: int | None = None
    lunar_day: int | None = None
    lunar_leap: bool = False              # 是否闰月
    scope: str = "day"                    # day | range | life
    range_start: str | None = Field(None, description="范围起点 YYYY-MM-DD")
    range_end: str | None = Field(None, description="范围终点 YYYY-MM-DD")
    ask_date: str | None = Field(None, description="问事日期 YYYY-MM-DD，默认今天")
    ask_hour: int | None = Field(None, description="问事时辰 0-23，默认不比对流时")
    # R229n（R6-#8）：location 加界——此前无 max_length，任意长串会被
    # 原样 echo 进响应与 LLM facts 链（与 question 200 字同纪律）。
    location: str | None = Field(None, max_length=100,
                               description="出生地展示文本（可选）")
    # R16：真太阳时必须走结构化出生地；自由文本 location 只展示，绝不静默猜坐标。
    birth_place: BirthPlace | None = None
    solar_time_mode: str = "none"       # none | true_solar | mean_solar
    dst_adjust: bool = False            # 用户确认填的是夏令时钟面时先回拨 1 小时

    def validate_ranges(self) -> None:
        """值域校验：非法输入抛 ValidationError（路由层转 400 中文报错）。

        报错文本与校验顺序与重构前逐字一致——web selftest 的 err.bazi.*
        逐条断言这些消息与状态码，改动措辞即改动契约。
        """
        if self.calendar_type not in CALENDARS:
            raise ValidationError("历法只能是公历或农历")
        if self.scope not in SCOPES:
            raise ValidationError(f"范围只能是 {'/'.join(SCOPES)}")
        self.question = strip_zw(self.question)   # R230k
        # R2506（审-F2）：location 同样回显进 calc_out/台账 req_json，
        # 控制字/双向符此前不过 strip_zw。
        self.location = strip_zw(self.location)
        if self.birth_place:
            self.birth_place.label = strip_zw(self.birth_place.label) or ""
            self.birth_place.province = strip_zw(self.birth_place.province)
            if not self.birth_place.label:
                raise ValidationError("出生地名称不能为空")
            if not (-180 <= self.birth_place.lon <= 180):
                raise ValidationError("出生地经度需在 -180 到 180 之间")
            if not (-840 <= self.birth_place.tz_offset_min <= 840):
                raise ValidationError("出生地 UTC 偏移需在 -14 到 +14 小时之间")
        if self.solar_time_mode not in ("none", "true_solar", "mean_solar"):
            raise ValidationError("真太阳时模式需为 none、true_solar 或 mean_solar")
        if self.calendar_type == "lunar":
            if not (self.lunar_year and self.lunar_month and self.lunar_day):
                raise ValidationError("农历输入需提供农历年月日")
            if not (1 <= self.lunar_month <= 12):
                raise ValidationError("农历月需在 1-12")
            if not (1 <= self.lunar_day <= 30):
                raise ValidationError("农历日需在 1-30")
        # R2510（审-SC-P1）：lunar 分支此前连公历年月日的粗界都跳过——
        # year=-999/month=13/day=40 直通，排盘按 lunar_* 算对了但
        # 脏值原样落台账（历史卡标题「-999-13-40」）+进备份导出。
        # 前端农历模式把农历值复制进这三栏（同名同值），两历收同款
        # 粗界不挡正常输入；精确合法性仍由各历自己的换算兜住。
        if not (YEAR_LO <= self.year <= YEAR_HI):
            raise ValidationError(
                f"年份需在 {YEAR_LO}-{YEAR_HI} 之间（节气表适用范围）")
        if not (1 <= self.month <= 12):
            raise ValidationError("月份需在 1-12")
        if not (1 <= self.day <= 31):
            raise ValidationError("日需在 1-31")
        if not (0 <= self.hour <= 23):
            raise ValidationError("时辰需在 0-23")
        # R230f：分钟可选但给了就必须合法
        if self.minute is not None and not (0 <= self.minute <= 59):
            raise ValidationError("分钟需在 0-59")
        if self.gender not in GENDERS:
            raise ValidationError("性别只能是 男 或 女")
        if self.ask_hour is not None and not (0 <= self.ask_hour <= 23):
            raise ValidationError("占卜时辰需在 0-23")
        if self.ask_date is not None:
            d = _iso_canonical(self.ask_date, "占卜日期要写成 2026-01-01 这样")
            if not (YEAR_LO <= d.year <= YEAR_HI):
                raise ValidationError(
                    f"占卜年份需在 {YEAR_LO}-{YEAR_HI} 之间")
        if self.scope == "range":
            if not (self.range_start and self.range_end):
                raise ValidationError("选了「一段日子」的话，开头和结尾两天都要填哦")
            _ds = _iso_canonical(self.range_start,
                                 "范围起止要写成 2026-01-01 这样")
            _de = _iso_canonical(self.range_end,
                                 "范围起止要写成 2026-01-01 这样")
            # R2510（审-SC-P2）：起止年份此前无界——1500 年照样
            # calc_range（跨度≤31 照过），与 ask_date 的 1900-2100
            # 界不齐（同义参数两种语义）。
            if not (YEAR_LO <= _ds.year <= YEAR_HI
                    and YEAR_LO <= _de.year <= YEAR_HI):
                raise ValidationError(
                    f"范围年份需在 {YEAR_LO}-{YEAR_HI} 之间")


class AskRequest(BaseModel):
    q: str = Field(..., min_length=1, max_length=200, description="研究问题/检索词")
    allow_damaged: bool = False
    max_addresses: int = Field(3, ge=1, le=6)


class ThreadEvidence(BaseModel):
    """R228i：work_id/file 无校验时，verify() 会 os.path.join(raw_dir, work_id)
    后 glob *.txt 读任意目录——绝对路径与 ../ 都能穿透（实测 oracle 成立）。
    work_id 只许语料目录名形态；file 只作展示用不碰盘，只限长度。"""
    work_id: str = Field("", max_length=64)
    file: str = Field("", max_length=200)
    quote: str = Field("", max_length=2000)
    # R2525：int64 界——超大整数进 SQLite 绑定点 OverflowError，
    # 落「底层失败→503」而不是「参数非法→400」。
    raw_start: int | None = Field(None, ge=-(2**63), le=2**63 - 1)
    raw_end: int | None = Field(None, ge=-(2**63), le=2**63 - 1)
    page_anchor: str | None = Field(None, max_length=200)
    scheme: str | None = Field(None, max_length=32)
    addr1: int | None = Field(None, ge=-(2**63), le=2**63 - 1)
    addr2: str | None = Field(None, max_length=64)
    role: str = Field("supports", max_length=32)

    @field_validator("work_id")
    @classmethod
    def _work_id_safe(cls, v: str) -> str:
        if not v:
            return v                    # 空 work_id（纯文字 claim）合法
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", v):
            raise ValidationError("work_id 只接受语料目录名（字母数字._-）")
        if ".." in v:
            raise ValidationError("work_id 不允许含 ..")
        return v

    @field_validator("quote")
    @classmethod
    def _quote_required_with_source(cls, v: str, info) -> str:
        # R230a-32（R14-P2-4）：给了出处（work_id）却不给引文，等于声称
        # 有凭据但不可核验——verify() 对空 quote 是恒真漏洞。
        if info.data.get("work_id") and not v.strip():
            raise ValidationError("给了出处就得给引文（quote 不能为空）")
        return v


class ThreadRecordRequest(BaseModel):
    """研究线程写入（R34b）：一条 derived claim + 可选证据（G8 纪律）。"""
    kind: str = Field(..., description="summary | diff | link | answer | refusal")
    claim: str = Field(..., min_length=1, max_length=2000)
    method: str = Field(..., min_length=1, max_length=100)
    # R229n（R6-#4）：evidence/confidence/topic 加界——此前无上限，单请求
    # 可携数千条 evidence 批量写库（写放大）。与 facts ≤20×500 同纪律。
    evidence: list[ThreadEvidence] = Field(default_factory=list,
                                           max_length=64)
    confidence: str | None = Field(None, max_length=50)
    thread_id: int | None = None
    # R228s：thread_id 缺席时后端自动开新线程，topic 作线程题
    topic: str | None = Field(None, max_length=100)
    # R3369（审-P1-3）：备份回灌孤儿手记——明确要求不绑线程时
    # 置 true，跳过自动开线程。
    orphan: bool = False

    @field_validator("confidence")
    @classmethod
    def _conf_enum(cls, v: str | None) -> str | None:
        # R3369（审-低-8）：confidence 此前任意字符串入库——前端
        # _CONF_CN 只认识四档，别的值裸贴。白名单收口。
        if v is None or v == "":
            return None
        if v not in ("high", "mid", "low", "open"):
            raise ValueError("confidence 只能是 high/mid/low/open 之一")
        return v

    @field_validator("claim", "method", "topic", "confidence")
    @classmethod
    def _no_c0(cls, v: str | None) -> str | None:
        # R230a-36（R14-P2-4 续）：C0 控制字符在写路径剥掉——读路径
        # （fts_phrase）已剥，写路径不剥会让含 \x00 的 claim 永不可被
        # derived_fts 检回（不对称）。
        # R230q（R28-P3-10）：Cf 方向控制符（RLO/bidi 覆盖等）同剥——
        # 线程题带 RLO 入库会把列表排版搅成乱序。
        if v is None:
            return None
        return _ZW_RE.sub("", "".join(ch for ch in v if ord(ch) >= 0x20))

    @field_validator("claim")
    @classmethod
    def _claim_not_blank(cls, v: str) -> str:
        # R230r（R30-#17）：min_length=1 挡不住「   」——剥洗后空白
        # 的 claim 会建出 topic 为空的幽灵线程。
        if not v.strip():
            raise ValueError("claim 不能是空白")
        return v


class LiuyaoRequest(BaseModel):
    method: str = "coins"        # coins | time
    # R3348（审-低）：seed 三处统一上界——超大 int 此前照收进
    # random.Random（无意义但合法）；负值也给界外 422。
    seed: int | None = Field(None, ge=0, le=2 ** 63)
    # coins 法：可选 seed（复验用），不传则真随机
    # R2350g（R104-P1-3）：分享链 seed 重放只是「给接收方看一眼 TA 摇到
    # 的卦」——不该写进接收方的台账。record=false 走纯算不落库。
    record: bool = True
    year: int | None = None      # time 法：公历年/月/日/时
    month: int | None = None
    day: int | None = None
    hour: int | None = None
    question: str | None = Field(None, max_length=200)
    # R230m（R24-P2-3 同类）：cross_ref「今日值宫」锚浏览器本地日。
    client_date: str | None = Field(None, max_length=10,
                                    description="浏览器本地日 YYYY-MM-DD，可选")

    def validate_ranges(self) -> None:
        _check_client_date(self.client_date)
        if self.method not in ("coins", "time"):
            raise ValidationError("起卦方式只认摇钱或报时两种")
        # R2506（审-F2）：question 落台账 name——控制字剥掉与 method
        # 无关，此前 coins 早退跳过 strip_zw。
        self.question = strip_zw(self.question)
        if self.method != "time":
            return
        if not all(v is not None for v in (self.year, self.month,
                                           self.day, self.hour)):
            raise ValidationError("时间起卦需年份、月份、日、时辰")
        if not (YEAR_LO <= self.year <= YEAR_HI):
            raise ValidationError(f"年份需在 {YEAR_LO}-{YEAR_HI}，收到 {self.year}")
        if not (1 <= self.month <= 12):
            raise ValidationError(f"月份需在 1-12，收到 {self.month}")
        if not (1 <= self.day <= 31):
            raise ValidationError(f"日需在 1-31，收到 {self.day}")
        if not (0 <= self.hour <= 23):
            raise ValidationError(f"时辰需在 0-23，收到 {self.hour}")


class QimingRequest(BaseModel):
    surname: str = Field(..., description="姓氏（单字）")
    year: int = Field(..., description="公历年")
    month: int = Field(..., description="月 1-12")
    day: int = Field(..., description="日 1-31")
    hour: int = Field(..., description="时 0-23")
    # R11：性别参与大运顺逆，缺省必须报错；不能再静默按男/女排。
    gender: str = ""
    # R2349s（R84-P1-12）：时辰留空时前端补 12 并置 False——不再静默按
    # 固定时辰排。旧客户端不传 → 默认 True 兼容。
    hour_known: bool = True
    # R228j：top_n 此前无界（文档面只写了建议范围），大值让响应膨胀；
    # style 无枚举校验——拼错的值静默按 all 出结果，用户以为没生效。
    top_n: int = Field(20, ge=1, le=50)
    seed: int | None = Field(None, ge=0, le=2 ** 63,
                             description="随机种子（换一批时传入，None=默认确定性输出）")
    style: str = Field("all", description="v3（P3）风格档：classics=诗经类 / chuci=楚辞类 / fresh=柔美 / all=全部")
    # R3206：农历生日起名——与 BaziRequest 同构。
    calendar_type: str = "solar"
    lunar_year: int | None = None
    lunar_month: int | None = None
    lunar_day: int | None = None
    lunar_leap: bool = False
    # R3340（审-P3）：用户排除字通道——家里钦定不要的字（避讳/不喜）
    # 直接不进候选。免校验字表长度（≤20 字）。
    avoid_chars: str = Field("", max_length=20,
                             description="用户明确不要出现在名字里的字")

    def validate_ranges(self) -> None:
        if not (YEAR_LO <= self.year <= YEAR_HI):
            raise ValidationError(f"年份需在 {YEAR_LO}-{YEAR_HI}，收到 {self.year}")
        if self.calendar_type not in CALENDARS:
            raise ValidationError("历法需为 solar/lunar")
        if self.calendar_type == "lunar":
            if not (self.lunar_year and self.lunar_month and self.lunar_day):
                raise ValidationError("选了农历的话，农历年月日都要填")
            if not (1 <= self.lunar_month <= 12):
                raise ValidationError(f"农历月需在 1-12，收到 {self.lunar_month}")
            if not (1 <= self.lunar_day <= 30):
                raise ValidationError(f"农历日需在 1-30，收到 {self.lunar_day}")
        # R2349s（R84-P2-15）：复姓（欧阳/司马…）此前被「单字」拒掉，
        # 而 " " 空格却恰好过 len==1 校验产出名带前导空格。先 strip 再
        # 放 1-2 字。
        self.surname = strip_zw((self.surname or "").strip())
        if not self.surname or len(self.surname) > 2:
            raise ValidationError("姓氏填 1-2 个字就行（复姓也支持）")
        # R2355（R111-P2-5）：emoji/拉丁字母过 len 校验后产出
        # 「😀沃球」这类名——限 CJK 字形（含扩展 A 区）。
        if not re.fullmatch(r"[一-鿿豈-﫿]{1,2}", self.surname):
            raise ValidationError("姓氏用汉字哦（1-2 个，复姓也行）")
        # R228j：style 枚举——非法值不许静默当 all
        if self.style not in ("all", "classics", "chuci", "fresh"):
            raise ValidationError("这个风格还没有，换综合/诗经/楚辞/清新试试")
        if not (1 <= self.month <= 12):
            raise ValidationError(f"月份需在 1-12，收到 {self.month}")
        if not (1 <= self.day <= 31):
            raise ValidationError(f"日需在 1-31，收到 {self.day}")
        if not (0 <= self.hour <= 23):
            raise ValidationError(f"时辰需在 0-23，收到 {self.hour}")
        if self.gender not in GENDERS:
            raise ValidationError(f"性别需为 男/女，收到 {self.gender}")


class ChatRequest(BaseModel):
    """AI 陪伴层请求（R206b，specs/009 US1；D-259b）。

    message 上限 500 字（防滥用）；facts 由前端从已得排盘结果透传
    （坐标事实字符串，非 PII——不含生日，只有干支五行词）。"""
    session_id: str = Field(..., description="会话 id（前端生成 UUID）")
    message: str = Field(..., description="用户消息（≤500 字）")
    facts: list[str] | None = None
    # R230l（R24-P2-3）：黄历事实的「今天」基准。不给按服务器日（旧行为）；
    # 前端传浏览器本地日，跨零点 ±TZ 窗口不漂移。
    client_date: str | None = Field(None, max_length=10,
                                    description="浏览器本地日 YYYY-MM-DD，可选")
    # R3124b（specs/012-P0）：结果快照引用——前端聊某张卡时带上，
    # 服务端按它从自己的结果缓存里取判词层进权威信道。客户端
    # 伪造 ref 只能拿到空集（缓存里没有就是没有），伪造内容进不来。
    result_ref: str | None = Field(None, max_length=40)

    def validate_ranges(self) -> None:
        if not self.session_id or len(self.session_id) > 64:
            raise ValidationError("会话号格式不对")
        msg = strip_zw(self.message) or ""      # R230k：零宽剥后可为空
        if not msg:
            raise ValidationError("消息不能为空")
        _check_client_date(self.client_date)
        if len(msg) > 500:
            raise ValidationError(f"消息超长（≤500 字），收到 {len(msg)} 字")
        # R230t（R32-P2-12）：校验算出的干净串回写——此前零宽字符原文
        # 进 prompt 并进会话历史。
        self.message = msg
        # R228r：facts 无界可塞爆 LLM system prompt——限条数+单条长度。
        for f in (self.facts or []):
            if not isinstance(f, str) or len(f) > 500:
                raise ValidationError("facts 单条需为 ≤500 字字符串")
        if self.facts and len(self.facts) > 20:
            raise ValidationError("facts 最多 20 条")


class NameReviewRequest(BaseModel):
    """AI 起名点评请求（R207b）。names ≤6 个。"""
    names: list[str] = Field(..., description="候选完整名列表（≤6）")
    facts: list[str] | None = None

    def validate_ranges(self) -> None:
        # R2510（审-SC-P2）：names 元素此前只 strip()——C0/零宽/双向符
        # 原样进 LLM prompt（spawn_name_review_task）与会话记录。
        clean = [n for n in
                 (strip_zw(n) or "" for n in (self.names or [])) if n]
        if not clean:
            raise ValidationError("候选名不能为空")
        if len(clean) > 6:
            raise ValidationError(f"候选名最多 6 个，收到 {len(clean)} 个")
        for n in clean:
            if len(n) > 8:
                raise ValidationError(f"名字过长：{n[:8]}…")
        self.names = clean   # 净化串回写（同 self.message 口径）
        # R230a-6（R12-P2-6）：facts 此前无校验——单请求可塞 ~50 万字进
        # prompt（仅全局 512KB 体帽兜底）。与 ChatRequest 同款界。
        if self.facts:
            if len(self.facts) > 20:
                raise ValidationError("facts 最多 20 条")
            for f in self.facts:
                if not isinstance(f, str) or len(f) > 500:
                    raise ValidationError("facts 单条需为 ≤500 字字符串")


class TarotRequest(BaseModel):
    seed: int | None = Field(None, ge=0, le=2 ** 63,
                             description="随机种子（固定 seed → 固定牌面，可复验；不传则随机）")
    # R228j：文档写 1-10 但此前无 Field 界——n=9999 内部钳制改语义，改边界即拒
    n: int = Field(3, ge=1, le=10, description="抽牌张数 1-10，默认 3（过去/现在/未来）")
    question: str | None = Field(None, max_length=200)
    # R2350k：自点牌背——0-77 牌表下标，给了就忽略 seed 抽牌、
    # 用选定下标成牌（正逆位仍由 seed 推）。n 以 len(cards) 为准。
    cards: list[int] | None = Field(None, max_length=10)
    # R2350l：命名牌阵 key（tarot.NAMED_SPREADS），给了张数按牌阵长度。
    spread: str | None = Field(None, max_length=20)
    # R2350g（R104-P1-3）：分享重放免台账。
    record: bool = True
    # R230m：cross_ref「今日值宫」锚浏览器本地日。
    client_date: str | None = Field(None, max_length=10,
                                    description="浏览器本地日 YYYY-MM-DD，可选")

    def validate_ranges(self) -> None:
        _check_client_date(self.client_date)
        self.question = strip_zw(self.question)


class TarotDrawRequest(BaseModel):
    seed: int | None = None
    # R2517（审-P3-10）：契约自称单张——n≤10 时 interpretation 覆盖全部
    # 抽牌但 card 只回 [0]，调用方拿到的语义错位。收紧 le=1 对齐契约。
    n: int = Field(1, ge=1, le=1)
    question: str | None = Field(None, max_length=200)

    def validate_ranges(self) -> None:
        self.question = strip_zw(self.question)


class DreamRequest(BaseModel):
    """R3178：解梦——自由文本进、写死词库出（象征三件套：
    老话口径/情绪回声/微行动）。不判吉凶、不预言。"""
    text: str = Field(..., min_length=1, max_length=400,
                      description="梦境描述，一两句话即可")

    def validate_ranges(self) -> None:
        self.text = (strip_zw(self.text) or "").strip()
        if not self.text:
            raise ValidationError("跟我说说梦里最清楚的画面——一句话也行")


class DailyRequest(BaseModel):
    """R3307（审-中6）：日签 POST 变体——bday=用户生日此前走 GET query，
    边缘/CDN 日志与 F12 抓包都可见；改 body 后敏感参数不进 URL。
    GET 端点保留（无 bday 的低敏调用与旧客户端兼容）。"""
    date: str | None = Field(None, max_length=10)
    bday: str = Field("", max_length=10)
    # R3633：pbday=已存另一半生日 → personal.partner_energy 同式出分。
    pbday: str = Field("", max_length=10)


class LunarConvertRequest(BaseModel):
    """R3307（审-中6）：农历换算 POST 变体——y/m/d/leap 是生日坐标，
    同 bday 理由不进 URL。"""
    y: int = Field(..., ge=1900, le=2100)
    m: int = Field(..., ge=1, le=12)
    d: int = Field(..., ge=1, le=30)
    leap: int = Field(0, ge=0, le=1)


class PaipanImportRequest(BaseModel):
    """R231a（R36-P3-3）：备份文件导入——records 上限与台账 KEEP_MAX 对齐，
    逐行字段的形状/长度在 paipan_history.import_rows 里二次收敛。
    R2400u 续：threads（研究线程备份）同样回灌，上限 50 与备份导出对齐。"""
    records: list[dict] = Field(default_factory=list, max_length=500)
    threads: list[dict] = Field(default_factory=list, max_length=50)


class PrefsRequest(BaseModel):
    """用户偏好写入：自由键值（theme / recent_modules / …）。

    原实现直接收裸 dict 参数，FastAPI 把它当请求体但不做任何形状校验。
    这里用 `model_config extra='allow'` 保留"任意键"的原契约，同时让
    OpenAPI 有一个具名模型，且非 JSON-object 请求体在边界即被拒。
    """
    model_config = {"extra": "allow"}

    def to_dict(self) -> dict:
        return self.model_dump()


class HehunRequest(BaseModel):
    """八字合婚（R121b，D-167b）：两人公历生日（同 BaziRequest 的 solar 约定）。"""
    a_year: int = Field(..., description="甲 公历年")
    a_month: int = Field(..., description="甲 月 1-12")
    a_day: int = Field(..., description="甲 日 1-31")
    a_hour: int = Field(..., description="甲 时 0-23")
    a_gender: str = ""   # R11：缺省报错，不静默按男排
    # R2349s（R84-P1-12）：时辰不详侧前端补 12 + 置 False——不再静默
    # 按 10 点排盘参与判定。
    a_hour_known: bool = True
    b_year: int = Field(..., description="乙 公历年")
    b_month: int = Field(..., description="乙 月 1-12")
    b_day: int = Field(..., description="乙 日 1-31")
    b_hour: int = Field(..., description="乙 时 0-23")
    b_gender: str = ""   # R11：缺省报错，不静默按女排
    b_hour_known: bool = True
    # R230z（R36-P1-2）：双方昵称（可空）——结果卡/海报/历史记录/存这对
    # 全部以「小鱼 × 阿哲」呈现，不再是冷冰冰的甲/乙。
    a_name: str | None = Field(None, max_length=16, description="甲昵称，可空")
    b_name: str | None = Field(None, max_length=16, description="乙昵称，可空")
    # R3152：可空问句——「能结婚吗/为什么老吵架」让判词对着问的说，
    # 而不是只给通稿判词。与 liuyao/tarot 的 question 同纪律。
    question: str | None = Field(None, max_length=200, description="最想问的事，可空")
    # R3206：只记得农历生日的人（尤其长辈报生日）此前合婚门都进不了。
    # 与 BaziRequest 同构——双侧各带历法组。
    a_calendar: str = "solar"
    a_lunar_year: int | None = None
    a_lunar_month: int | None = None
    a_lunar_day: int | None = None
    a_lunar_leap: bool = False
    b_calendar: str = "solar"
    b_lunar_year: int | None = None
    b_lunar_month: int | None = None
    b_lunar_day: int | None = None
    b_lunar_leap: bool = False
    # R3313（审-P1-5）：邀请态下读者是乙侧（受邀者）——判词里「我」的
    # 指称要贴乙侧；缺省 False 兼容旧前端与台账回放。
    reader_is_b: bool = False
    # R3431-P2（审）：合拍指数卡此前全站唯一不锚浏览器本地日——
    # 海外时区零点前后按服务器 CST 翻篇，与用户「今天」错位。
    client_date: str | None = Field(None, max_length=10,
                                    description="浏览器本地日 YYYY-MM-DD，可选")

    def validate_ranges(self) -> None:
        _check_client_date(self.client_date)
        _check_ymdh("甲", self.a_year, self.a_month, self.a_day, self.a_hour)
        _check_ymdh("乙", self.b_year, self.b_month, self.b_day, self.b_hour)
        for _who, _cal, _ly, _lm, _ld in (
            ("甲", self.a_calendar, self.a_lunar_year,
             self.a_lunar_month, self.a_lunar_day),
            ("乙", self.b_calendar, self.b_lunar_year,
             self.b_lunar_month, self.b_lunar_day),
        ):
            if _cal not in CALENDARS:
                raise ValidationError(f"{_who}方历法需为 solar/lunar")
            if _cal == "lunar":
                if not (_ly and _lm and _ld):
                    raise ValidationError(f"{_who}方选了农历，农历年月日都要填")
                if not (1 <= _lm <= 12):
                    raise ValidationError(f"{_who}方农历月需在 1-12")
                if not (1 <= _ld <= 30):
                    raise ValidationError(f"{_who}方农历日需在 1-30")
        # R228i：gender 此前零校验——非法值落进 dayun_dir 的 else 分支
        # 按「逆」静默排大运（bazi.py:324），输出错误结果还打了 200。
        if self.a_gender not in GENDERS:
            raise ValidationError("甲方性别需为 男 或 女")
        if self.b_gender not in GENDERS:
            raise ValidationError("乙方性别需为 男 或 女")
        self.a_name = strip_zw((self.a_name or "").strip() or None)
        self.b_name = strip_zw((self.b_name or "").strip() or None)
        # question 同 strip_zw 纪律（R230k：零宽不当非空）
        self.question = strip_zw((self.question or "").strip() or None)


# R178b（D-229b）：原 `DailyRequest` 已删除——`/api/daily` 的 `date` 改为
# 查询参数（原来声明为 GET 的请求体模型，查询串被忽略，是 bug 不是契约）。
# 保留一个空壳只会让人以为它还在用，故整体移除。


class FavoriteAddRequest(BaseModel):
    """R228j：三字段此前零界——type 无白名单、ref_id/title 无长度上限，
    一次请求可无限写行。favorites 表无上限，参考 KEEP_MAX 语义先卡输入面。"""
    type: str = Field(..., max_length=32)
    ref_id: str = Field(..., max_length=64)
    title: str = Field(..., max_length=200)

    @field_validator("type")
    @classmethod
    def _type_whitelist(cls, v: str) -> str:
        if v not in ("bazi", "taohua", "hehun", "qiming", "liuyao",
                     "huangli", "xingzuo", "tarot", "daily", "book",
                     "thread"):
            raise ValidationError("收藏类型未知")
        return v

    @field_validator("ref_id", "title", mode="before")
    @classmethod
    def _strip_ctrl(cls, v: str) -> str:
        # R2510（审-SC-P2）：title/ref_id 此前只卡长度——C0/双向符
        # 原样入库，收藏列表渲染可被 RLO 搅成乱序。与线程字段同款
        # 剥法（C0 + 零宽一并去）。
        if not isinstance(v, str):
            return v
        return _ZW_RE.sub(
            "", "".join(ch for ch in v if ord(ch) >= 0x20)).strip()


class CoupleCheckinRequest(BaseModel):
    """合拍打卡同步（R3343）：写入本方打卡日集合，返回两人交集。

    pair_id = 客户端 SHA-256（两份规范生日串按字典序拼接）——服务端
    只见哈希不见生日；member ∈ {0,1} 由字典序定。days 上限 400
    （与 KB 层 _CAP_COUPLE_MEMBER_DAYS 同口径），逐日必须是真实日期。
    """
    pair_id: str = Field(..., min_length=64, max_length=64)
    member: int = Field(..., ge=0, le=1)
    days: list[str] = Field(default_factory=list, max_length=400)

    @field_validator("pair_id")
    @classmethod
    def _pid_hex(cls, v: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", v):
            raise ValidationError("这组对数对不上，重新分享一下再试")
        return v

    @field_validator("days")
    @classmethod
    def _days_real(cls, v: list[str]) -> list[str]:
        out = []
        for d in v:
            if not isinstance(d, str) or \
                    not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                continue
            try:
                date.fromisoformat(d)
            except ValueError:
                continue
            out.append(d)
        return out


# ---------- 小满轻账号（R3358：昵称+口令码，不要邮箱/手机） ----------

class AccountAuthRequest(BaseModel):
    """注册/登录/拉备份共用。昵称 1-24 字（剥零宽+控制符），
    口令码 6-64 位——上限放宽留给将来 passphrase 升级。"""
    nickname: str = Field(..., min_length=1, max_length=24)
    passcode: str = Field(..., min_length=6, max_length=64)

    @field_validator("nickname")
    @classmethod
    def _nick_clean(cls, v: str) -> str:
        v = _ZW_RE.sub(
            "", "".join(ch for ch in v if ord(ch) >= 0x20)).strip()
        # R3362（R3359 审-低）：NFKC 归一——Alice/ａｌｉｃｅ 不同形
        # 原来算三个账号，用户自认同名登不上会懵。
        v = unicodedata.normalize("NFKC", v).strip()
        if not v:
            raise ValidationError("昵称得写点东西")
        return v


class AccountBackupPushRequest(AccountAuthRequest):
    """推送备份：负载是导出器整套 bundle JSON 文本——服务端不透明
    存放不解析，只卡体积（现有全量导出实测 ~500KB，1.2MB 上限留
    余量）。base_updated_at 是客户端最近一次看到的云端 updated_at，
    供乐观并发比对；缺省=无条件覆盖（首次推送）。"""
    payload: str = Field(..., min_length=2, max_length=1_200_000)
    base_updated_at: str | None = Field(default=None, max_length=40)


class MuyuKnockRequest(BaseModel):
    """敲敲木鱼共敲上报（R3424）：n=这一批敲了几下。

    上限 500——客户端按批上报（攒 N 下才发一次），单批 500 已留足；
    无身份字段，服务端只累加日期计数。"""
    n: int = Field(..., ge=1, le=500)
