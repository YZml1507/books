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

SNAP = """() => {
 const nav = document.querySelector('.bottom-nav');
 const navTop = nav && getComputedStyle(nav).display !== 'none'
   ? nav.getBoundingClientRect().top : innerHeight;
 const empty = document.querySelector('#dmResult .ph-empty');
 const img = document.querySelector('#dmResult .ph-empty-img');
 const shop = document.querySelector('#dmResult .ph-shop');
 const submit = document.getElementById('dmSubmit');
 const er = empty?.getBoundingClientRect();
 const ir = img?.getBoundingClientRect();
 const sr = submit?.getBoundingClientRect();
 return {
   ox: document.documentElement.scrollWidth - innerWidth,
   navTop,
   empty: er ? {top: er.top, bottom: er.bottom, height: er.height,
     text: empty.innerText.trim()} : null,
   img: ir ? {width: ir.width, height: ir.height} : null,
   shopDisplay: shop ? getComputedStyle(shop).display : 'missing',
   submitBottom: sr ? sr.bottom : 0,
   copy: document.querySelector('#dmResult .dm-empty-copy')?.textContent.trim() || ''
 };
}"""

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("320", 320, 568, False), ("320tall", 320, 700, False),
            ("390", 390, 700, False), ("320dark", 320, 568, True),
            ("desktop", 1280, 900, False),
        ]:
            ctx = browser.new_context(
                viewport={"width": width, "height": height}, service_workers="block",
                locale="zh-CN", timezone_id="Asia/Shanghai",
                color_scheme="dark" if dark else "light")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{BASE}?view=dream&r186={label}", wait_until="domcontentloaded")
            page.wait_for_selector("#dmSubmit", timeout=15000)
            page.wait_for_timeout(800)
            snap = page.evaluate(SNAP)
            print(label, {"snap": snap, "errors": errors[:1]})
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if snap["copy"] != "梦是情绪的回声，不是预言书。":
                failures.append(f"{label} 空态安定文案错误：{snap['copy']}")
            if not snap["empty"] or snap["empty"]["height"] > 62:
                failures.append(f"{label} 空态仍过高：{snap['empty']}")
            if snap["submitBottom"] >= snap["navTop"] - 1:
                failures.append(f"{label} 提交钮被底栏压住：{snap['submitBottom']} nav={snap['navTop']}")
            if snap["empty"]["bottom"] > snap["navTop"] + 1:
                failures.append(f"{label} 空态仍被底栏切断：{snap['empty']['bottom']} nav={snap['navTop']}")
            if not snap["img"] or snap["img"]["width"] > 37 or abs(snap["img"]["width"] - snap["img"]["height"]) > 1:
                failures.append(f"{label} 空态图未紧凑：{snap['img']}")
            if label in ("320", "320dark"):
                if snap["shopDisplay"] != "none" or snap["img"]["width"] > 29:
                    failures.append(f"{label} 短屏店况/图示未降级：{snap}")
            else:
                if snap["shopDisplay"] == "none" or "小满" not in snap["empty"]["text"].split("\n")[-1]:
                    failures.append(f"{label} 非短屏店况行丢失：{snap}")
            if snap["ox"] != 0:
                failures.append(f"{label} 横向溢出：{snap['ox']}")

            # 折叠辅助仍是真 disclosure：展开后可点 chip 填入，主按钮仍可见。
            page.click(".dm-chip-fold summary")
            page.wait_for_timeout(150)
            fold_open = page.evaluate("document.querySelector('.dm-chip-fold')?.open")
            chip_box = page.locator(".dm-chip-fold .dm-chip").first.bounding_box()
            if fold_open is not True or not chip_box or chip_box["height"] < 40:
                failures.append(f"{label} 常做梦想 chip 展开后不可点：open={fold_open} box={chip_box}")
            page.locator(".dm-chip-fold .dm-chip").first.click()
            page.wait_for_timeout(150)
            val = page.input_value("#dm_text")
            if "梦见被人追着跑" not in val or not page.locator("#dmCount").inner_text().startswith(str(len(val))):
                failures.append(f"{label} chip 填充/计数错误：{val}")
            submit_box = page.locator("#dmSubmit").bounding_box()
            if not submit_box or submit_box["height"] < 44:
                failures.append(f"{label} 展开后提交钮几何异常：{submit_box}")
            page.screenshot(path=f"/tmp/r186_{label}.png", full_page=False)
            ctx.close()

        # 提交后空态让位给真实结果，不能把 compact 规则误伤到结果卡。
        ctx = browser.new_context(viewport={"width": 320, "height": 700},
                                  service_workers="block", locale="zh-CN",
                                  timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}?view=dream&r186=result", wait_until="domcontentloaded")
        page.wait_for_selector("#dmSubmit", timeout=15000)
        page.fill("#dm_text", "梦见被人追着跑，跑不动")
        page.click("#dmSubmit")
        page.wait_for_selector("#dmMoodRow .dm-mood-b", timeout=15000)
        result = page.evaluate("""() => ({
          empty: !!document.querySelector('#dmResult .ph-empty'),
          text: document.getElementById('dmResult')?.innerText || '',
          ox: document.documentElement.scrollWidth - innerWidth
        })""")
        print("result", {"empty": result["empty"], "head": result["text"][:80], "errors": errors[:1]})
        if errors or result["empty"] or "梦翻翻" not in result["text"] or "看完这个梦" not in result["text"] or result["ox"] != 0:
            failures.append(f"result 结果区/空态替换错误：{result} errors={errors[:1]}")
        page.screenshot(path="/tmp/r186_result.png", full_page=False)
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round186_dream_empty_compact FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round186_dream_empty_compact PASS: 解梦空态紧凑完整，折叠辅助与提交结果无回归")
