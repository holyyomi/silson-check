import asyncio, os, sys, json
from playwright.async_api import async_playwright

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = os.environ.get("TARGET_URL") or ("file://" + os.path.join(BASE, "index.html"))
OUT = "/workspace/attachments/2026-12-11"
os.makedirs(OUT, exist_ok=True)

UNIT_JS = r"""
() => {
  const C = window.SilsonCalc;
  const out = [];
  const eq = (name, got, want) => out.push({name, got, want, ok: JSON.stringify(got) === JSON.stringify(want)});
  // 할인·할증 구간 경계
  eq('tier 0원', C.tierOf(0).grade, 1);
  eq('tier 999,999원', C.tierOf(999999).grade, 2);
  eq('tier 1,000,000원', C.tierOf(1000000).grade, 3);
  eq('tier 1,499,999원', C.tierOf(1499999).grade, 3);
  eq('tier 1,500,000원', C.tierOf(1500000).grade, 4);
  eq('tier 2,999,999원', C.tierOf(2999999).grade, 4);
  eq('tier 3,000,000원', C.tierOf(3000000).grade, 5);
  eq('5등급 계수', C.tierOf(3000000).factor, 3);
  eq('1등급 계수', C.tierOf(0).factor, -0.05);
  // 세대 평균 보험료 추정
  eq('1세대→4세대 5.4만', C.estimatePremium(1, 4, 54000), 16000);
  eq('2세대→4세대 3.37만', C.estimatePremium(2, 4, 33700), 17000);
  eq('3세대→4세대 2.8만', C.estimatePremium(3, 4, 28000), 25000);
  eq('4세대→5세대 2만', C.estimatePremium(4, 5, 20000), 14000);
  eq('1세대→5세대 5.4만', C.estimatePremium(1, 5, 54000), 11000);
  // 시나리오 A: 1세대 5.4만, 비급여 0
  const a = C.compute({gen: 1, target: 4, curPremium: 54000, payout: 0, gyega: 0});
  eq('A 연 절감', a.premiumSave, 456000);
  eq('A 할인', a.surcharge, -3840);
  eq('A 합계', a.net, 459840);
  eq('A 판정', a.verdict, 'switch');
  eq('A 3년', a.threeYear, 1379520);
  // 시나리오 B: 1세대 5.4만, 비급여 300만
  const b = C.compute({gen: 1, target: 4, curPremium: 54000, payout: 3000000, gyega: 0});
  eq('B 등급', b.tier.grade, 4);
  eq('B 전환후 수령', b.newPayout, 2100000);
  eq('B 자기부담 증가', b.outIncrease, 900000);
  eq('B 할증', b.surcharge, 153600);
  eq('B 합계', b.net, -597600);
  eq('B 판정', b.verdict, 'keep');
  // 시나리오 C: 3세대 2.8만, 비급여 0 (차이 작음)
  const c = C.compute({gen: 3, target: 4, curPremium: 28000, payout: 0, gyega: 0});
  eq('C 연 절감', c.premiumSave, 36000);
  eq('C 합계', c.net, 42000);
  eq('C 판정', c.verdict, 'tie');
  // 시나리오 D: 4세대는 5세대로 자동
  const d = C.compute({gen: 4, target: 4, curPremium: 20000, payout: 0, gyega: 0});
  eq('D 대상', d.target.key, 5);
  eq('D 자동전환', d.coerced, true);
  // 시나리오 E: 급여 의료비 반영
  const e = C.compute({gen: 2, target: 4, curPremium: 33700, payout: 0, gyega: 600000});
  eq('E 급여 증가', e.gyExtra, 60000);
  eq('E 합계', e.net, 144480);
  // 시나리오 F: 4세대→5세대, 비급여 80만
  const f = C.compute({gen: 4, target: 5, curPremium: 20000, payout: 800000, gyega: 0});
  eq('F 등급', f.tier.grade, 2);
  eq('F 자기부담 증가', f.outIncrease, 228571);
  eq('F 합계', f.net, -156571);
  eq('F 판정', f.verdict, 'keep');
  // 방어: 빈 입력
  const g = C.compute({});
  eq('빈 입력 유한값', isFinite(g.net), true);
  eq('빈 입력 추정', g.estimated, true);
  return out;
}
"""

async def main():
    failures = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()

        # ---------- 로직 단위 테스트 ----------
        ctx = await browser.new_context(viewport={"width": 390, "height": 844})
        page = await ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.goto(URL)
        await page.wait_for_timeout(300)
        units = await page.evaluate(UNIT_JS)
        for t in units:
            if not t["ok"]:
                failures.append(f"UNIT {t['name']}: got {t['got']!r} want {t['want']!r}")
        print(f"unit tests: {sum(1 for t in units if t['ok'])}/{len(units)} passed")
        if errors:
            failures.append("pageerror: " + " | ".join(errors))

        # ---------- 모바일 시나리오 ----------
        await page.locator('[data-gen="1"]').click()
        await page.fill("#curPremium", "54000")
        await page.fill("#payout", "1200000")
        await page.wait_for_timeout(200)
        await page.locator("#calcBtn").click()
        await page.wait_for_timeout(700)
        assert await page.locator("#result").is_visible()
        verdict = await page.locator("#result h2").inner_text()
        net = await page.locator("#result .range").inner_text()
        print("mobile result:", verdict, "|", net)

        dims = await page.evaluate("""() => ({
            sw: document.documentElement.scrollWidth,
            cw: document.documentElement.clientWidth,
            iw: window.innerWidth,
            h: document.documentElement.scrollHeight
        })""")
        print("mobile dims", dims)
        if dims["sw"] > dims["cw"] + 1:
            failures.append(f"mobile horizontal overflow: scrollWidth {dims['sw']} > clientWidth {dims['cw']}")
        wide = await page.evaluate("""() => {
            const out = [];
            document.querySelectorAll('body *').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.right > window.innerWidth + 1 || r.left < -1) {
                    out.push(el.tagName + '.' + el.className + ' ' + Math.round(r.left) + '..' + Math.round(r.right));
                }
            });
            return out.slice(0, 12);
        }""")
        if wide:
            failures.append("mobile wide elements: " + " | ".join(wide))
            print("wide", wide)

        await page.screenshot(path=os.path.join(OUT, "silson-check-mobile.png"), full_page=True)

        # 결과 상단 접힘 확인용 뷰포트 컷
        await page.screenshot(path=os.path.join(OUT, "silson-check-mobile-view.png"), full_page=False)

        # 다크 모드 확인
        ctx_dark = await browser.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark")
        pg_dark = await ctx_dark.new_page()
        await pg_dark.goto(URL)
        await pg_dark.fill("#curPremium", "54000")
        await pg_dark.locator("#calcBtn").click()
        await pg_dark.wait_for_timeout(600)
        await pg_dark.screenshot(path=os.path.join(OUT, "silson-check-mobile-dark.png"), full_page=False)
        dark_dims = await pg_dark.evaluate("() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
        if dark_dims["sw"] > dark_dims["cw"] + 1:
            failures.append("dark mobile overflow")

        # ---------- 4세대 가입자 → 5세대 강제 ----------
        await page.evaluate("() => { document.getElementById('againBtn').click(); }")
        await page.wait_for_timeout(300)
        await page.locator('[data-gen="4"]').click()
        await page.wait_for_timeout(200)
        disabled = await page.locator('[data-target="4"]').is_disabled()
        pressed5 = await page.locator('[data-target="5"]').get_attribute("aria-pressed")
        print("gen4: target4 disabled =", disabled, "| target5 pressed =", pressed5)
        if not disabled or pressed5 != "true":
            failures.append("gen4 target handling wrong")
        await page.locator("#calcBtn").click()
        await page.wait_for_timeout(600)
        r5 = await page.locator("#result .basis").first.inner_text()
        print("gen4 basis:", r5)
        if "5세대" not in r5:
            failures.append("gen4 result not on 5th gen")

        # 5세대 도수 제외 문구 확인
        body = await page.locator("#result").inner_text()
        if "도수치료" not in body:
            failures.append("5th gen cautions missing")

        # ---------- PC ----------
        ctx_pc = await browser.new_context(viewport={"width": 1440, "height": 1000})
        pg = await ctx_pc.new_page()
        await pg.goto(URL)
        await pg.wait_for_timeout(300)
        await pg.fill("#curPremium", "54000")
        await pg.fill("#payout", "1200000")
        await pg.locator("#calcBtn").click()
        await pg.wait_for_timeout(700)
        dims_pc = await pg.evaluate("""() => ({
            sw: document.documentElement.scrollWidth,
            cw: document.documentElement.clientWidth,
            iw: window.innerWidth,
            h: document.documentElement.scrollHeight
        })""")
        print("pc dims", dims_pc)
        if dims_pc["sw"] > dims_pc["cw"] + 1:
            failures.append(f"pc horizontal overflow: {dims_pc['sw']} > {dims_pc['cw']}")
        wide_pc = await pg.evaluate("""() => {
            const out = [];
            document.querySelectorAll('body *').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.right > window.innerWidth + 1 || r.left < -1) {
                    out.push(el.tagName + '.' + el.className + ' ' + Math.round(r.left) + '..' + Math.round(r.right));
                }
            });
            return out.slice(0, 12);
        }""")
        if wide_pc:
            failures.append("pc wide elements: " + " | ".join(wide_pc))
            print("wide pc", wide_pc)
        await pg.screenshot(path=os.path.join(OUT, "silson-check-pc.png"), full_page=True)

        # ---------- GA4 호출 확인 ----------
        calls = await pg.evaluate("() => (window.dataLayer || []).map(a => Array.from(a).slice(0, 2).join(':')).slice(0, 12)")
        print("dataLayer:", calls)
        if not any("calc_complete" in c for c in calls):
            failures.append("calc_complete event not fired")

        await browser.close()

    print("\nFAILURES:", len(failures))
    for f in failures:
        print(" -", f)
    return 0 if not failures else 1

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
