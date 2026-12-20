// 발표용 화면 자료 만들기: 결과 화면 4분할 이미지, 리뷰 직접 확인 단계 이미지, 전체 기능 시연 영상(mp4).
//
// 실제 서비스(웹 + API)를 켠 상태에서 실행한다. 이미 분석을 마친 상품의 결과를 사용하며,
// 쿠팡에 새로 접속하지 않는다(--query를 줄 때만 상품명 검색이 쿠팡 검색을 거친다).
//
//   cd service/apps/web
//   node scripts/capture-media.mjs                       # 이미지 + 영상
//   node scripts/capture-media.mjs --only images         # 이미지만
//   node scripts/capture-media.mjs --only video --query "상품명"
//
// 옵션
//   --web <url>       웹 주소 (기본 http://localhost:3000)
//   --api <url>       API 주소 (기본 http://localhost:8000)
//   --out <dir>       저장 폴더 (기본 presentation-media)
//   --analysis <id>   결과 화면에 쓸 분석 ID (기본: 분석이 끝난 가장 최근 상품)
//   --query <text>    영상에서 상품명 검색 → 후보 선택 과정도 보여 준다
//   --only images|video
//   --speed <배속>    영상 재생 속도 (기본 1, 예: 2 → 2배속)
//
// mp4로 저장하려면 ffmpeg가 필요하다 (맥: brew install ffmpeg). 없으면 프레임만 남기고 안내한다.
import { chromium } from "@playwright/test";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const args = Object.fromEntries(
  process.argv.slice(2).reduce((acc, a, i, all) => {
    if (a.startsWith("--")) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith("--") ? all[i + 1] : "1"]);
    return acc;
  }, []),
);
const WEB = (args.web || "http://localhost:3000").replace(/\/$/, "");
const API = (args.api || "http://localhost:8000").replace(/\/$/, "");
const OUT = path.resolve(args.out || "presentation-media");
const ONLY = args.only || "all";
const SPEED = Number(args.speed) > 0 ? Number(args.speed) : 1;
const HERE = path.dirname(fileURLToPath(import.meta.url));
const FONT_DIR = path.resolve(HERE, "../node_modules/pretendard/dist/web/static/woff2");

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
mkdirSync(path.join(OUT, "tiles"), { recursive: true });

// 개발 서버의 Next.js 표시(좌측 하단 N 버튼 등)는 화면 자료에서 숨긴다.
const HIDE_DEV_UI = `(() => {
  const css = 'nextjs-portal, [data-nextjs-toast], #__next-build-watcher { display: none !important; }';
  const add = () => { const s = document.createElement('style'); s.textContent = css; document.documentElement.appendChild(s); };
  if (document.documentElement) add(); else document.addEventListener('DOMContentLoaded', add);
})();`;

// 영상용 마우스 커서(헤드리스 브라우저 영상에는 커서가 찍히지 않는다)
const CURSOR = `(() => {
  const KEY = '__capture_cursor';
  const add = () => {
    if (document.getElementById(KEY)) return;
    const c = document.createElement('div');
    c.id = KEY;
    c.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;will-change:transform;';
    c.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24" style="filter:drop-shadow(0 1px 2px rgba(0,0,0,.35))"><path d="M4 2l15 11.5-6.6.9 3.9 7.6-2.9 1.4-3.8-7.7L4 20z" fill="#111" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
    const set = (x, y) => { c.style.transform = 'translate(' + (x - 4) + 'px,' + (y - 2) + 'px)'; };
    try { const p = JSON.parse(sessionStorage.getItem(KEY) || 'null'); if (p) set(p[0], p[1]); else set(-50, -50); } catch { set(-50, -50); }
    addEventListener('mousemove', (e) => { set(e.clientX, e.clientY); try { sessionStorage.setItem(KEY, JSON.stringify([e.clientX, e.clientY])); } catch {} }, true);
    addEventListener('mousedown', (e) => {
      const r = document.createElement('div');
      r.style.cssText = 'position:fixed;z-index:2147483646;pointer-events:none;width:34px;height:34px;border-radius:50%;background:rgba(37,99,235,.28);left:' + (e.clientX - 17) + 'px;top:' + (e.clientY - 17) + 'px;transition:transform .45s ease-out,opacity .45s ease-out;';
      document.documentElement.appendChild(r);
      requestAnimationFrame(() => { r.style.transform = 'scale(1.8)'; r.style.opacity = '0'; });
      setTimeout(() => r.remove(), 600);
    }, true);
  };
  if (document.body) add(); else document.addEventListener('DOMContentLoaded', add);
})();`;

async function newPage(browser, { width, height, scale = 2, cursor = false }) {
  const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: scale, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  await ctx.addInitScript(HIDE_DEV_UI);
  if (cursor) await ctx.addInitScript(CURSOR);
  const page = await ctx.newPage();
  return { ctx, page };
}

async function fetchProducts(page) {
  await page.goto(WEB + "/", { waitUntil: "networkidle" });
  const res = await page.evaluate(async (api) => {
    try {
      const r = await fetch(api + "/api/products");
      return r.ok ? await r.json() : { error: `HTTP ${r.status}` };
    } catch (e) {
      return { error: String(e) };
    }
  }, API);
  if (res.error) throw new Error(`API(${API})에서 상품 목록을 가져오지 못했어요: ${res.error}\nAPI 서버가 켜져 있는지 확인해 주세요.`);
  return (res.items || []).filter((p) => p.analysis_id);
}

async function openResult(page, analysisId) {
  await page.goto(`${WEB}/analyses/${analysisId}`, { waitUntil: "networkidle" });
  await page.locator("#sec-compare, #sec-reviews").first().waitFor({ timeout: 60_000 });
  await page.waitForTimeout(1200); // 차트 애니메이션
}

async function scrollToSel(page, sel, gap = 20) {
  await page.evaluate(
    ([s, g]) => {
      const el = document.querySelector(s);
      const header = (document.querySelector("header")?.getBoundingClientRect().height ?? 0);  // 위에 붙은 헤더에 가리지 않게
      if (el) window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - header - g, behavior: "instant" });
    },
    [sel, gap],
  );
  await page.waitForTimeout(500);
}

function fontFaces() {
  const f = (w, file) => `@font-face{font-family:P;font-weight:${w};src:url("${pathToFileURL(path.join(FONT_DIR, file)).href}") format("woff2");}`;
  return existsSync(FONT_DIR) ? f(500, "Pretendard-Medium.woff2") + f(700, "Pretendard-Bold.woff2") : "";
}

/** 타일 이미지를 격자로 붙여 한 장으로 저장한다. */
async function composeGrid(browser, tiles, outFile, { cols = 2, tileWidth = 760 } = {}) {
  const items = tiles
    .map(
      (t, i) => `<figure><figcaption><span>${i + 1}</span>${t.label}</figcaption><div class="shot"><img src="${pathToFileURL(t.file).href}"></div></figure>`,
    )
    .join("");
  const html = `<!doctype html><meta charset="utf-8"><style>${fontFaces()}
    *{box-sizing:border-box}html,body{margin:0;background:#fff}
    body{font-family:P,"Apple SD Gothic Neo","Malgun Gothic",sans-serif;color:#1f2328}
    .grid{display:grid;grid-template-columns:repeat(${cols},${tileWidth}px);gap:36px 32px;padding:36px;width:max-content}
    figure{margin:0}
    figcaption{display:flex;align-items:center;gap:10px;font-size:19px;font-weight:700;margin:0 0 12px 2px}
    figcaption span{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:50%;background:#1f2328;color:#fff;font-size:14px}
    .shot{border:1px solid #d8dde3;border-radius:12px;overflow:hidden;box-shadow:0 2px 10px rgba(15,23,42,.06)}
    img{display:block;width:100%}
  </style><div class="grid">${items}</div>`;
  const tmp = path.join(OUT, "tiles", "_grid.html");
  writeFileSync(tmp, html);
  const ctx = await browser.newContext({ viewport: { width: 400, height: 400 }, deviceScaleFactor: 2 });
  const page = await ctx.newPage();
  await page.goto(pathToFileURL(tmp).href);
  await page.evaluate(() => Promise.all([document.fonts.ready, ...[...document.images].map((i) => i.decode().catch(() => {}))]));
  await page.locator(".grid").screenshot({ path: outFile });
  await ctx.close();
  rmSync(tmp);
  console.log("  저장:", path.relative(process.cwd(), outFile));
}

// ───────────── 1) 결과 화면 4분할 ─────────────
async function captureResults(browser, products) {
  const target = args.analysis ? { analysis_id: args.analysis } : products[0];
  if (!target) throw new Error("분석을 마친 상품이 없어요. 홈페이지에서 상품을 하나 이상 분석한 뒤 다시 실행해 주세요.");
  console.log("결과 화면 캡처:", target.name ?? target.analysis_id);
  const { ctx, page } = await newPage(browser, { width: 1280, height: 860 });
  await openResult(page, target.analysis_id);
  const parts = [
    { sel: null, label: "전체 평균과 사람 리뷰 기준 별점" },
    { sel: "#sec-breakdown", label: "별점별 사람·AI 리뷰 구성" },
    { sel: "#sec-top", label: "사람이 쓴 것으로 보이는 리뷰" },
    { sel: "#sec-reviews", label: "수집한 리뷰와 AI 작성 확률" },
  ];
  const tiles = [];
  for (const [i, p] of parts.entries()) {
    if (p.sel && !(await page.locator(p.sel).count())) continue;
    if (p.sel) await scrollToSel(page, p.sel);
    else {
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.waitForTimeout(400);
    }
    const file = path.join(OUT, "tiles", `result-${i + 1}.png`);
    await page.screenshot({ path: file });
    tiles.push({ file, label: p.label });
  }
  await ctx.close();
  await composeGrid(browser, tiles, path.join(OUT, "result-screens.png"));

  // 상품이 여러 개면 상품별 결과 상단도 한 장으로 모은다.
  const many = args.analysis ? [] : products.slice(0, 4);
  if (many.length >= 2) {
    const { ctx: c2, page: p2 } = await newPage(browser, { width: 1280, height: 860 });
    const t2 = [];
    for (const [i, pr] of many.entries()) {
      await openResult(p2, pr.analysis_id);
      const file = path.join(OUT, "tiles", `product-${i + 1}.png`);
      await p2.screenshot({ path: file });
      t2.push({ file, label: pr.name ?? `상품 ${pr.product_id}` });
    }
    await c2.close();
    await composeGrid(browser, t2, path.join(OUT, "result-products.png"));
  }
}

// ───────────── 2) 리뷰 직접 확인 단계 ─────────────
const CHECK_REVIEWS = [
  "배송 빨라요 근데 생각보다 사이즈가 작아서 좀 아쉽 ㅠㅠ 그래도 이 가격이면 그냥 쓸만해요",
  "이 제품은 가볍고 휴대가 간편하여 외출 시 활용도가 매우 높습니다. 수납 공간도 넉넉해 실용적이며 전반적으로 만족스러운 구매였습니다.",
  "좋아요 잘 쓸게요",
];

async function captureCheck(browser) {
  console.log("리뷰 직접 확인 캡처");
  const { ctx, page } = await newPage(browser, { width: 1100, height: 860 });
  // 판별이 너무 빨라 '판별 중' 화면을 놓치지 않도록 응답만 잠깐 늦춘다(결과는 그대로).
  await page.route("**/api/detect", async (route) => {
    await sleep(1500);
    await route.continue();
  });
  await page.goto(WEB + "/check", { waitUntil: "networkidle" });
  await page.getByLabel(/여러 리뷰를 한 번에/).check();
  await page.locator("textarea").fill(CHECK_REVIEWS.join("\n\n"));
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(300);
  const tiles = [];
  const shot = async (name, label) => {
    const file = path.join(OUT, "tiles", `check-${name}.png`);
    await page.screenshot({ path: file });
    tiles.push({ file, label });
  };
  await shot("1", "리뷰 붙여 넣기");
  await page.getByRole("button", { name: /판별하기/ }).click();
  const pending = await page
    .getByRole("button", { name: /판별 중/ })
    .waitFor({ timeout: 1000 })
    .then(() => true)
    .catch(() => false);
  if (pending) await shot("2", "AI 판별 중");
  await page.locator("#check-results").waitFor({ timeout: 60_000 });
  await page.waitForTimeout(800);
  await scrollToSel(page, "section[aria-labelledby='check-results']");
  await shot("3", "판별 결과 요약");
  const items = page.locator("section[aria-labelledby='check-results'] ol > li");
  if ((await items.count()) > 1) {
    await items.nth(1).evaluate((el) => window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - (document.querySelector("header")?.getBoundingClientRect().height ?? 0) - 20, behavior: "instant" }));
    await page.waitForTimeout(400);
    await shot("4", "리뷰별 AI 작성 확률");
  }
  await ctx.close();
  await composeGrid(browser, tiles, path.join(OUT, "check-steps.png"), { cols: 2, tileWidth: 640 });
}

// ───────────── 3) 시연 영상 ─────────────
async function recordVideo(browser, products) {
  const target = args.analysis ? products.find((p) => p.analysis_id === args.analysis) ?? { analysis_id: args.analysis } : products[0];
  if (!target) throw new Error("분석을 마친 상품이 없어요.");
  console.log("시연 영상 녹화:", target.name ?? target.analysis_id);
  const W = 1280;
  const H = 720;
  const { ctx, page } = await newPage(browser, { width: W, height: H, scale: 1.5, cursor: true });
  const frameDir = path.join(OUT, "_frames");
  rmSync(frameDir, { recursive: true, force: true });
  mkdirSync(frameDir, { recursive: true });

  const cdp = await ctx.newCDPSession(page);
  const frames = [];
  cdp.on("Page.screencastFrame", async ({ data, metadata, sessionId }) => {
    const file = path.join(frameDir, `f${String(frames.length).padStart(6, "0")}.jpg`);
    writeFileSync(file, Buffer.from(data, "base64"));
    frames.push({ file, t: metadata.timestamp });
    await cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  });

  let mx = W / 2;
  let my = H / 2;
  const moveTo = async (x, y, steps = 24) => {
    await page.mouse.move(x, y, { steps });
    mx = x;
    my = y;
  };
  const point = async (loc) => {
    await loc.scrollIntoViewIfNeeded();
    const b = await loc.boundingBox();
    await moveTo(b.x + b.width / 2, b.y + b.height / 2);
    await sleep(250);
  };
  const click = async (loc) => {
    await point(loc);
    await page.mouse.down();
    await page.mouse.up();
    await sleep(400);
  };
  const type = async (loc, text, delay = 45) => {
    await click(loc);
    await page.keyboard.type(text, { delay });
  };
  const smoothScroll = async (to, ms = 1400) => {
    await page.evaluate(
      ([y, d]) =>
        new Promise((done) => {
          const from = window.scrollY;
          const target = typeof y === "number" ? y : Math.max(0, document.querySelector(y)?.getBoundingClientRect().top + window.scrollY - (document.querySelector("header")?.getBoundingClientRect().height ?? 0) - 16);
          const t0 = performance.now();
          const step = (now) => {
            const k = Math.min(1, (now - t0) / d);
            const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
            window.scrollTo(0, from + (target - from) * e);
            if (k < 1) requestAnimationFrame(step);
            else done();
          };
          requestAnimationFrame(step);
        }),
      [to, ms],
    );
    await sleep(300);
  };
  const keepMouse = () => page.mouse.move(mx, my);

  await page.goto(WEB + "/", { waitUntil: "networkidle" });
  await cdp.send("Page.startScreencast", { format: "jpeg", quality: 90, maxWidth: W * 1.5, maxHeight: H * 1.5, everyNthFrame: 1 });
  await keepMouse();
  await sleep(2500);

  // 홈: 수집한 상품
  const collected = page.locator("#collected");
  if (await collected.count()) {
    await smoothScroll("#collected", 1600);
    await sleep(2200);
    await smoothScroll(0, 1200);
  }
  await sleep(600);

  // 상품 분석: 입력 방법 세 가지
  await page.goto(WEB + "/analyze", { waitUntil: "networkidle" });
  await keepMouse();
  await sleep(1200);
  await click(page.getByRole("tab", { name: "이미지" }));
  await sleep(1300);
  if (args.query) {
    await click(page.getByRole("tab", { name: "상품명" }));
    await type(page.locator("#input-query"), args.query, 70);
    await sleep(500);
    await click(page.getByRole("button", { name: "상품 찾기" }));
    const sel = await page.waitForURL(/\/analyze\/select/, { timeout: 60_000 }).then(() => true).catch(() => false);
    if (sel) {
      await keepMouse();
      await sleep(2500);
      await smoothScroll(400, 1500);
      await sleep(1500);
      await smoothScroll(0, 1000);
      await page.goto(WEB + "/analyze", { waitUntil: "networkidle" });
      await keepMouse();
    }
  } else {
    await click(page.getByRole("tab", { name: "상품명" }));
    await sleep(1300);
  }
  await click(page.getByRole("tab", { name: "링크" }));
  const url = target.url || `https://www.coupang.com/vp/products/${target.product_id}`;
  await type(page.locator("#input-url"), url, 25);
  await sleep(600);
  await click(page.getByRole("button", { name: "분석하기" }));
  const reached = await page.waitForURL(/\/analyses\//, { timeout: 30_000 }).then(() => true).catch(() => false);
  if (!reached) await page.goto(`${WEB}/analyses/${target.analysis_id}`);
  await page.locator("#sec-compare, #sec-reviews").first().waitFor({ timeout: 180_000 });
  await keepMouse();
  await sleep(3500);

  // 결과 화면 둘러보기
  for (const sel of ["#sec-breakdown", "#sec-top", "#sec-reviews"]) {
    if (!(await page.locator(sel).count())) continue;
    await smoothScroll(sel, 1500);
    await sleep(2600);
  }
  const starFilter = page.locator("section[aria-labelledby='sec-reviews'] button").filter({ hasText: /1점/ }).first();
  if (await starFilter.count()) {
    await click(starFilter);
    await sleep(2200);
  }
  if (await page.locator("#sec-guide").count()) {
    await smoothScroll("#sec-guide", 1400);
    const acc = page.locator("section[aria-labelledby='sec-guide'] summary, section[aria-labelledby='sec-guide'] button[aria-expanded]").first();
    if (await acc.count()) {
      await click(acc);
      await sleep(2400);
    }
  }
  await smoothScroll(0, 1600);
  await sleep(800);

  // 리뷰 직접 확인
  await page.goto(WEB + "/check", { waitUntil: "networkidle" });
  await keepMouse();
  await sleep(1200);
  await click(page.getByLabel(/여러 리뷰를 한 번에/));
  await type(page.locator("textarea"), CHECK_REVIEWS.join("\n\n"), 18);
  await sleep(700);
  await click(page.getByRole("button", { name: /판별하기/ }));
  await page.locator("#check-results").waitFor({ timeout: 60_000 });
  await sleep(700);
  await smoothScroll("section[aria-labelledby='check-results']", 1500);
  await sleep(2800);
  await smoothScroll(page.viewportSize().height * 0.6 + (await page.evaluate(() => window.scrollY)), 1300);
  await sleep(2400);

  // 작동 원리
  await page.goto(WEB + "/how-it-works", { waitUntil: "networkidle" });
  await keepMouse();
  await sleep(2000);
  const formula = page.locator("summary").filter({ hasText: "수식으로 보기" }).first();
  if (await formula.count()) {
    await smoothScroll(await formula.evaluate((el) => el.getBoundingClientRect().top + window.scrollY - 120), 2000);
    await click(formula);
    await sleep(3000);
  } else {
    await smoothScroll(1400, 2500);
    await sleep(2000);
  }

  // 홈으로 마무리
  await page.goto(WEB + "/", { waitUntil: "networkidle" });
  await keepMouse();
  await sleep(2500);

  await cdp.send("Page.stopScreencast");
  await sleep(300);
  await ctx.close();

  // 프레임 → mp4 (프레임마다 실제 시간 간격을 그대로 쓴다)
  const list = frames
    .map((f, i) => {
      const next = frames[i + 1];
      const d = next ? Math.max(0.001, next.t - f.t) : 1.5;
      return `file '${f.file.replace(/'/g, "'\\''")}'\nduration ${d.toFixed(4)}`;
    })
    .join("\n");
  const listFile = path.join(frameDir, "frames.txt");
  writeFileSync(listFile, `${list}\nfile '${frames.at(-1).file}'\n`);
  const mp4 = path.join(OUT, "realstar-demo.mp4");
  const ffmpeg = process.env.FFMPEG || "ffmpeg";
  const r = spawnSync(
    ffmpeg,
    ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listFile, "-vf", `${SPEED !== 1 ? `setpts=PTS/${SPEED},` : ""}fps=30,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p`, "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-movflags", "+faststart", mp4],
    { stdio: "inherit" },
  );
  if (r.error || r.status !== 0) {
    console.log(`\nffmpeg를 찾지 못했거나 변환에 실패했어요. 프레임은 ${frameDir} 에 남겨 두었어요.`);
    console.log("맥: brew install ffmpeg  /  윈도우: winget install ffmpeg  설치 후 --only video 로 다시 실행해 주세요.");
    return;
  }
  rmSync(frameDir, { recursive: true, force: true });
  const secs = frames.length ? ((frames.at(-1).t - frames[0].t + 1.5) / SPEED).toFixed(0) : 0;
  console.log(`  저장: ${path.relative(process.cwd(), mp4)} (약 ${secs}초)`);
}

const browser = await chromium.launch();
try {
  const { ctx, page } = await newPage(browser, { width: 1280, height: 800, scale: 1 });
  const products = await fetchProducts(page);
  await ctx.close();
  if (ONLY !== "video") {
    await captureResults(browser, products);
    await captureCheck(browser);
  }
  if (ONLY !== "images") await recordVideo(browser, products);
  console.log(`\n완료: ${OUT}`);
} catch (e) {
  console.error("\n" + (e?.message ?? e));
  process.exitCode = 1;
} finally {
  await browser.close();
}
