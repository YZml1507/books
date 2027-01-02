import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from probes.probe_round126_progressive_account import start_server
from playwright.sync_api import sync_playwright

srv, BASE = start_server()
failures = []

idx = open(os.path.join(ROOT, "web", "static", "index.html"), encoding="utf-8").read()
app = open(os.path.join(ROOT, "web", "static", "app.js"), encoding="utf-8").read()
static = {
    "xmNet": "window.__xmNet" in idx,
    "downlink": "_down < 2" in idx and "_down < 2" in app,
    "rtt": "rtt >= 250" in idx and "rtt >= 250" in app,
    "verySlowFontSkip": "if (_verySlow) return;" in idx,
    "slowFontDelay": "var _delay = _constrained ? 4000 : 800;" in idx,
    "posterGate": "var _netOk = !_xn.constrained;" in app,
    "oldPosterRegexGone": "/(^|-)2g/.test" not in app,
}
print("static", static)
for key, ok in static.items():
    if not ok:
        failures.append(f"R198静态钉扎缺失：{key}")


def conn_override(save=False, effective="4g", downlink=9.0, rtt=20):
    return """
      Object.defineProperty(navigator, 'connection', {
        configurable: true,
        value: { effectiveType: '%s', downlink: %s, rtt: %s, saveData: %s }
      });
    """ % (effective, downlink, rtt, "true" if save else "false")


def network_state(page):
    return page.evaluate("""() => {
      const rs = performance.getEntriesByType('resource');
      return {
        net: window.__xmNet || null,
        lxcss: rs.some(r => r.name.includes('lxgw.css')) ||
               !!document.getElementById('lxgwCss'),
        homeFont: rs.some(r => r.name.includes('lxgwwenkai-home')),
        poster: rs.some(r => r.name.includes('app_poster.js')),
        ox: document.documentElement.scrollWidth - innerWidth,
      };
    }""")


try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        def open_net(label, init=None):
            ctx = browser.new_context(
                viewport={"width": 390, "height": 700}, service_workers="block",
                locale="zh-CN", timezone_id="Asia/Shanghai")
            if init:
                ctx.add_init_script(init)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{BASE}?r198={label}", wait_until="load", timeout=30000)
            return ctx, page, errors

        # 正常网络：装饰字体仍按原节奏增强，海报 chunk 仍在空闲窗预热。
        ctx, page, errors = open_net("normal")
        page.wait_for_timeout(1800)
        normal_early = network_state(page)
        page.wait_for_timeout(4600)
        normal_late = network_state(page)
        print("normal", {"early": normal_early, "late": normal_late})
        if errors:
            failures.append(f"normal JS错误：{errors[:2]}")
        if not normal_early["net"] or normal_early["net"]["constrained"]:
            failures.append(f"normal 被误判为受限网络：{normal_early}")
        if not normal_early["lxcss"]:
            failures.append(f"normal 字体增强未按时注入：{normal_early}")
        if not normal_late["poster"]:
            failures.append(f"normal 海报空闲预热缺失：{normal_late}")
        if normal_late["ox"] != 0:
            failures.append(f"normal 横向溢出：{normal_late['ox']}")
        ctx.close()

        # slow4G 典型值：effectiveType 仍可能报 4g，但 downlink/rtt 已显示
        # 受限。海报不预热；字体推迟而不是彻底消失。
        constrained_init = conn_override(effective="4g", downlink=1.65, rtt=150)
        ctx, page, errors = open_net("constrained", constrained_init)
        page.wait_for_timeout(1800)
        constrained_early = network_state(page)
        page.wait_for_timeout(4600)
        constrained_late = network_state(page)
        print("constrained", {"early": constrained_early, "late": constrained_late})
        if errors:
            failures.append(f"constrained JS错误：{errors[:2]}")
        net = constrained_early["net"] or {}
        if not net.get("constrained") or net.get("verySlow"):
            failures.append(f"constrained 网络分层错误：{net}")
        if constrained_early["lxcss"] or constrained_early["homeFont"]:
            failures.append(f"constrained 字体仍抢首次互动窗口：{constrained_early}")
        if constrained_late["poster"]:
            failures.append(f"constrained 海报仍自动预热：{constrained_late}")
        if not constrained_late["lxcss"]:
            failures.append(f"constrained 字体完全消失而非延迟：{constrained_late}")
        # 不自动预热不等于功能缺失：用户真点分享/存图时，同一个按需
        # chunk 加载器仍必须把 poster 组件拉下来。
        page.evaluate("() => _loadPosterJs().then(() => true)")
        constrained_ondemand = network_state(page)
        print("constrained-ondemand", constrained_ondemand)
        if not constrained_ondemand["poster"]:
            failures.append(f"constrained 按需海报 chunk 未加载：{constrained_ondemand}")
        ctx.close()

        # 显式省流量：装饰字体和海报预热都跳过；功能资源仍按需加载，
        # 这里只钉住不做自动下载。
        save_init = conn_override(save=True, effective="4g", downlink=9.0, rtt=20)
        ctx, page, errors = open_net("savedata", save_init)
        page.wait_for_timeout(6400)
        save_st = network_state(page)
        print("savedata", save_st)
        if errors:
            failures.append(f"savedata JS错误：{errors[:2]}")
        if not save_st["net"] or not save_st["net"]["verySlow"]:
            failures.append(f"saveData 未进入极省网络层：{save_st}")
        if save_st["lxcss"] or save_st["homeFont"] or save_st["poster"]:
            failures.append(f"saveData 仍自动下载装饰资源：{save_st}")
        ctx.close()

        # 3g 回归：R198 前注释承诺 ≤3g 不预热，实现只匹配 2g。
        g3_init = conn_override(effective="3g", downlink=1.4, rtt=280)
        ctx, page, errors = open_net("3g", g3_init)
        page.wait_for_timeout(6400)
        g3 = network_state(page)
        print("3g", g3)
        if errors:
            failures.append(f"3g JS错误：{errors[:2]}")
        if g3["poster"]:
            failures.append(f"3g 仍自动预热海报：{g3}")
        ctx.close()

        browser.close()
finally:
    try:
        srv.terminate()
    except Exception:
        pass

if failures:
    print("FAIL")
    for f in failures:
        print("-", f)
    raise SystemExit(1)
print("probe_round198_adaptive_network_loading PASS")
