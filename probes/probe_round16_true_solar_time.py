"""R16 真太阳时/出生地专项回归。

覆盖方案 15 个锚点：双时间轴、跨日、均时差、海外时区、未填分钟、
时辰未知、夏令时显式回拨、未解析地名、称骨/星座口径、契约与离线性。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from guji.bazi import compute  # noqa: E402
from guji.solar_time import resolve_place  # noqa: E402
from web.schemas import BaziRequest  # noqa: E402
from web import services  # noqa: E402


def fail(msg: str) -> None:
    raise AssertionError(msg)


def warn_has(b, needle: str) -> bool:
    return any(needle in w for w in b.warn)


def main() -> None:
    # T01 默认零回归：不传新参数时仍是原北京时间口径，且无校正收据。
    base = compute(1990, 5, 15, 12, "女")
    assert base.render().startswith("庚午年 辛巳月 庚辰日 壬午时"), base.render()
    assert "solar_time" not in base.meta, base.meta.get("solar_time")

    # T02 成都经度+均时差让午时翻巳时，收据完整。
    cd = compute(1990, 6, 15, 11, "女", minute=15,
                 longitude=104.07, solar_time_mode="true_solar")
    st = cd.meta["solar_time"]
    assert cd.hour.endswith("巳"), cd.render()
    assert st["work"].startswith("1990-06-15 10:"), st
    assert abs(st["longitude_minutes"] + 63.72) < 0.02, st
    assert abs(st["total_minutes"] + 63.67) < 0.2, st

    # T03 乌鲁木齐立春：真太阳时约 14:06，但年/月柱仍按物理时刻已交春。
    ur = compute(2024, 2, 4, 16, "女", minute=30,
                 longitude=87.62, solar_time_mode="true_solar")
    assert ur.year == "甲辰" and ur.month == "丙寅", ur.render()
    assert ur.hour.endswith("未"), ur.render()
    assert ur.meta["solar_time"]["work"].startswith("2024-02-04 14:"), ur.meta

    # T04 同物理时刻、不同经度，起运不被真太阳时污染。
    east = compute(2024, 2, 4, 16, "女", minute=30,
                   longitude=120.0, solar_time_mode="true_solar")
    assert ur.meta["qi_yun_age"] == east.meta["qi_yun_age"], (
        ur.meta["qi_yun_age"], east.meta["qi_yun_age"])
    assert ur.meta["qi_yun_date"] == east.meta["qi_yun_date"]

    # T05 成都 00:30 西移跨午夜：日柱随 dt_tst 前移，晚子时口径联动。
    west = compute(2000, 5, 15, 0, "女", minute=30,
                   longitude=104.07, solar_time_mode="true_solar")
    assert west.day == "壬申" and west.hour == "壬子", west.render()
    assert west.meta["solar_time"]["crossed_midnight"] is True
    assert warn_has(west, "夜子时"), west.warn

    # T06 抚远 23:30 东移跨午夜：日柱后移，不再按晚子时告警。
    fuyuan = compute(2000, 5, 14, 23, "女", minute=30,
                     longitude=134.3, solar_time_mode="true_solar")
    assert fuyuan.day == "癸酉" and fuyuan.hour == "壬子", fuyuan.render()
    assert fuyuan.meta["solar_time"]["crossed_midnight"] is True
    assert not warn_has(fuyuan, "夜子时"), fuyuan.warn

    # T07 均时差极值可使平/视太阳时落到不同辰，并给出双口径提示。
    nov_mean = compute(2024, 11, 3, 10, "男", minute=50,
                       longitude=120.0, solar_time_mode="mean_solar")
    nov_true = compute(2024, 11, 3, 10, "男", minute=50,
                       longitude=120.0, solar_time_mode="true_solar")
    feb_mean = compute(2024, 2, 11, 11, "男", minute=5,
                       longitude=120.0, solar_time_mode="mean_solar")
    feb_true = compute(2024, 2, 11, 11, "男", minute=5,
                       longitude=120.0, solar_time_mode="true_solar")
    assert nov_mean.hour.endswith("巳") and nov_true.hour.endswith("午"), (
        nov_mean.hour, nov_true.hour)
    assert feb_mean.hour.endswith("午") and feb_true.hour.endswith("巳"), (
        feb_mean.hour, feb_true.hour)
    assert warn_has(nov_true, "均时差边界"), nov_true.warn

    # T08 纽约自定义 UTC-5：节气按 UTC 物理时刻；真太阳时仍是当地凌晨。
    req = BaziRequest(
        year=2024, month=2, day=4, hour=4, minute=0, gender="女",
        location="纽约", solar_time_mode="true_solar",
        birth_place={"label": "纽约", "lon": -74.01, "tz_offset_min": -300,
                     "precision": "custom", "province": "", "mainland_cn": False})
    ny = services.bazi(req)
    assert ny["paipan"]["render"].startswith("甲辰年 丙寅月"), ny["paipan"]["render"]
    assert "甲寅时" in ny["paipan"]["render"], ny["paipan"]["render"]
    assert ny["paipan"]["solar_time"]["cst"] == "2024-02-04 17:00"

    # T09 未填分钟：成都 12 点桶横跨巳/午，必须诚实提示。
    no_min = compute(1990, 6, 15, 12, "女", minute=None,
                     longitude=104.07, solar_time_mode="true_solar")
    assert warn_has(no_min, "未填出生分钟"), no_min.warn
    assert warn_has(no_min, "横跨巳时与午时"), no_min.warn

    # T10 时辰未知：占位午时不许拿去做真太阳时校正。
    unknown = compute(1990, 6, 15, 12, "女", time_known=False,
                      longitude=104.07, solar_time_mode="true_solar")
    assert "solar_time" not in unknown.meta, unknown.meta.get("solar_time")
    assert unknown.hour.endswith("午"), unknown.render()

    # T11 1988 夏令时只有显式勾选才回拨；香港不误报大陆夏令时。
    no_adj = compute(1988, 8, 7, 16, "男", minute=10,
                     longitude=104.07, solar_time_mode="true_solar")
    adj = compute(1988, 8, 7, 16, "男", minute=10,
                  longitude=104.07, solar_time_mode="true_solar", dst_adjust=True)
    assert no_adj.month == "庚申" and adj.month == "己未", (no_adj.month, adj.month)
    assert adj.meta["solar_time"]["dst_adjust_minutes"] == 60
    assert not any("夏令时" in w for w in adj.warn), adj.warn
    hk_req = BaziRequest(year=1988, month=7, day=1, hour=12, minute=0,
                         gender="女", location="香港", solar_time_mode="true_solar")
    hk = services.bazi(hk_req)
    assert not any("夏令时" in w for w in hk["paipan"]["warn"]), hk["paipan"]["warn"]

    # T12 未解析自由文本只展示不校正，且明确给出未生效收据。
    old_req = BaziRequest(year=1990, month=5, day=15, hour=12, gender="女",
                          location="老家", solar_time_mode="true_solar")
    old = services.bazi(old_req)
    ust = old["paipan"]["solar_time"]
    assert ust["mode"] == "none" and ust["unresolved"] is True, ust
    assert "暂时认不出" in ust["note"] and "直接排" in ust["note"], ust
    assert "壬午时" in old["paipan"]["render"], old["paipan"]["render"]

    # 地名解析边界：唯一地名可解，重名必须带省份消歧。
    assert resolve_place("成都")["lon"] == 104.07
    assert resolve_place("朝阳") is None
    assert resolve_place("北京 朝阳")["lon"] == 116.48
    assert resolve_place("老家") is None

    # T13 称骨跟随 dt_tst 时辰；太阳星座仍按物理时刻轴。
    cg_req = BaziRequest(year=1990, month=6, day=15, hour=11, minute=15,
                         gender="女", location="成都", solar_time_mode="true_solar")
    cg = services.bazi(cg_req)
    assert cg["calc"]["chenggu"]["parts"]["hour"]["label"] == "巳时", cg["calc"]["chenggu"]
    assert cg["paipan"]["sun_sign"] == "双子", cg["paipan"]["sun_sign"]
    assert cg["paipan"]["solar_time"]["precision"] == "county-or-city", cg["paipan"]["solar_time"]

    # T14 静态契约与前端闭环：顶层响应不因本轮增加新键，UI 有候选/收据锚点。
    allowed = {"paipan", "calc", "evidence", "interpretation", "warm",
               "ai_polish", "question", "cross_ref", "birth_solar", "result_ref"}
    extra = set(old) - allowed
    assert not extra, extra
    html = (ROOT / "web/static/index.html").read_text(encoding="utf-8")
    appjs = (ROOT / "web/static/app.js").read_text(encoding="utf-8")
    sw = (ROOT / "web/static/sw.js").read_text(encoding="utf-8")
    assert 'list="placeOptions"' in html and 'id="true_solar_mode"' in html
    assert "solarReceiptHtml" in appjs and "ensurePlaceOptions" in appjs
    assert "/static/china_places.json" in sw
    places = json.loads((ROOT / "web/static/china_places.json").read_text(encoding="utf-8"))
    assert len(places["places"]) >= 2500, len(places["places"])
    assert (ROOT / "web/static/licenses/true-solar-time.txt").exists()

    # T15 无 zoneinfo/tzdata/外网地理编码依赖。
    solar_src = (ROOT / "src/guji/solar_time.py").read_text(encoding="utf-8")
    bazi_src = (ROOT / "src/guji/bazi.py").read_text(encoding="utf-8")
    assert "import zoneinfo" not in solar_src + bazi_src
    assert "ZoneInfo(" not in solar_src + bazi_src
    assert "import requests" not in solar_src
    assert "urllib.request" not in solar_src

    print("probe_round16_true_solar_time PASS: 15 个锚点全部达标")


if __name__ == "__main__":
    main()
