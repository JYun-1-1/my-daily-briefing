import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const publicDir = join(root, "public");
const outputDir = join(root, "work", "responsive");
const browserCandidates = [
  process.env.CHROME_PATH,
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
].filter(Boolean);
const chrome = browserCandidates.find(existsSync);
const port = 9227;
const qaPort = 8765;
const targetUrl = process.argv[2] || `http://127.0.0.1:${qaPort}/`;
const viewports = [360, 390, 412, 768, 1280];

if (!chrome) throw new Error("Chrome 또는 Edge 실행 파일을 찾지 못했습니다.");

mkdirSync(outputDir, { recursive: true });
const profileDir = process.env.BRIEFING_QA_PROFILE || mkdtempSync(join(root, "work", "browser-qa-"));

function fixture(payload, scenario) {
  const last = payload.texans.last_game || {};
  const next = payload.texans.next_game || {};
  payload.economy.fed.rate = "10.25–10.50%";
  payload.economy.fed.next_decision_date = null;
  payload.economy.fed.dday = null;
  payload.texans.record = "10-10-1";
  payload.texans.last_game = {
    ...last, round: "CONFERENCE", opponent_name: "Washington Commanders",
    hou_score: 128, opponent_score: 128, result: "TIE", overtime: true,
  };
  payload.texans.next_game = {
    ...next, round: "SUPER BOWL", opponent_name: "Tampa Bay Buccaneers",
    schedule_date: "2027-02-14", time_status: "TBD", status: "SCHEDULED",
  };
  if (scenario === "offseason") payload.texans.next_game = null;
  if (scenario === "live") {
    Object.assign(payload.texans.next_game, {status: "LIVE", hou_score: 121, opponent_score: 103});
    Object.assign(payload.texans.last_game, {hou_score: 131, result: "WIN"});
  }
  return payload;
}

const contentTypes = {
  ".css": "text/css; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".webmanifest": "application/manifest+json; charset=utf-8",
};

let qaServer;
if (!process.argv[2]) {
  qaServer = createServer((request, response) => {
    const pathname = decodeURIComponent(new URL(request.url, targetUrl).pathname);
    let filePath = resolve(publicDir, `.${pathname}`);
    if (filePath !== publicDir && !filePath.startsWith(join(publicDir, "x").slice(0, -1))) {
      response.writeHead(403).end("Forbidden");
      return;
    }
    try {
      if (statSync(filePath).isDirectory()) filePath = join(filePath, "index.html");
      response.writeHead(200, { "Content-Type": contentTypes[extname(filePath)] || "application/octet-stream" });
      const scenario = request.headers["x-briefing-qa"];
      const body = readFileSync(filePath);
      response.end(scenario && pathname === "/data/briefing.json" ? JSON.stringify(fixture(JSON.parse(body), scenario)) : body);
    } catch {
      response.writeHead(404).end("Not found");
    }
  });
  await new Promise((resolvePromise, reject) => {
    qaServer.once("error", reject);
    qaServer.listen(qaPort, "127.0.0.1", resolvePromise);
  });
}

const browser = spawn(chrome, [
  "--headless=new",
  "--disable-gpu",
  "--no-first-run",
  "--no-default-browser-check",
  `--remote-debugging-port=${port}`,
  `--user-data-dir=${profileDir}`,
  "--remote-allow-origins=*",
  "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((resolvePromise) => setTimeout(resolvePromise, ms));

async function waitForJson(url, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok) return await response.json();
    } catch (error) {
      lastError = error;
    }
    await sleep(100);
  }
  throw lastError || new Error(`Timed out waiting for ${url}`);
}

function openCdp(url) {
  const socket = new WebSocket(url);
  const pending = new Map();
  let id = 0;
  const ready = new Promise((resolvePromise, reject) => {
    socket.addEventListener("open", resolvePromise, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (!message.id || !pending.has(message.id)) return;
    const { resolve: resolvePromise, reject } = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) reject(new Error(`${message.error.code}: ${message.error.message}`));
    else resolvePromise(message.result);
  });
  return {
    ready,
    send(method, params = {}) {
      const messageId = ++id;
      return new Promise((resolvePromise, reject) => {
        pending.set(messageId, { resolve: resolvePromise, reject });
        socket.send(JSON.stringify({ id: messageId, method, params }));
      });
    },
    close() { socket.close(); },
  };
}

async function waitForApp(send, query, requireForecasts = true) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const result = await send("Runtime.evaluate", {
      expression: `location.search === ${JSON.stringify(`?qa=${query}`)}
        && document.readyState === 'complete'
        && document.querySelectorAll('#rate-cards .rate-card').length === 2
        && (!${requireForecasts} || document.querySelectorAll('.rate-forecast').length === 2)`,
      returnByValue: true,
    });
    if (result.result.value) return;
    await sleep(100);
  }
  throw new Error(`App did not finish rendering (?qa=${query})`);
}

const inspectLayout = `(() => {
  const cards = [...document.querySelectorAll('.rate-card,.game-card')];
  const lines = '.rate-value,.rate-card-header h3,.game-card-header > *,'
    + '.matchup h3,.game-score,.game-date,.game-time,.game-status';
  const problems = [];
  for (const card of cards) {
    const bounds = card.getBoundingClientRect();
    for (const line of card.querySelectorAll(lines)) {
      const range = document.createRange();
      range.selectNodeContents(line);
      const rects = [...range.getClientRects()].filter(rect => rect.width > 0);
      if (rects.length > 1 || rects.some(rect => rect.left < bounds.left || rect.right > bounds.right)) {
        problems.push(line.textContent);
      }
    }
    const heading = card.querySelector('.game-card-header');
    if (heading?.children.length === 2 && heading.firstChild.getBoundingClientRect().right > heading.lastChild.getBoundingClientRect().left) {
      problems.push(heading.textContent);
    }
  }
  if (cards[0].offsetHeight !== cards[1].offsetHeight || cards[2].offsetHeight !== cards[3].offsetHeight) problems.push('unequal cards');
  if (document.querySelector('#season-record').scrollWidth > document.querySelector('#season-record').clientWidth) problems.push('record overflow');
  if (document.documentElement.scrollWidth > document.documentElement.clientWidth) problems.push('page overflow');
  return problems;
})()`;

async function evaluate(send, expression) {
  const result = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}

async function capture(send, filename, clip) {
  const {data} = await send("Page.captureScreenshot", {format: "png", clip, captureBeyondViewport: true});
  writeFileSync(join(outputDir, filename), Buffer.from(data, "base64"));
}

try {
  await waitForJson(`http://127.0.0.1:${port}/json/version`);
  const pages = await waitForJson(`http://127.0.0.1:${port}/json/list`);
  const page = pages.find((item) => item.type === "page");
  if (!page) throw new Error("No Chrome page target found");
  const cdp = openCdp(page.webSocketDebuggerUrl);
  await cdp.ready;
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Network.enable");
  let previousShell = [];
  if (process.env.BRIEFING_QA_PROFILE) {
    await cdp.send("Page.navigate", {url: `${targetUrl}?qa=upgrade`});
    await waitForApp(cdp.send, "upgrade", false);
    previousShell = await evaluate(cdp.send, "caches.keys()");
    await evaluate(cdp.send, `(async () => {
      localStorage.clear();
      const registration = await navigator.serviceWorker.ready;
      await registration.update();
      for (let attempt = 0; attempt < 50; attempt++) {
        const keys = await caches.keys();
        if (keys.some(key => key.endsWith('shell-v4')) && !keys.some(key => /shell-v[23]$/.test(key))) return;
        await new Promise(resolve => setTimeout(resolve, 150));
      }
      throw new Error('Updated service worker did not activate');
    })()`);
  }

  const results = [];
  const fixtures = [];
  for (const width of viewports) {
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width,
      height: 1000,
      deviceScaleFactor: 1,
      mobile: width <= 412,
    });
    await cdp.send("Page.navigate", { url: `${targetUrl}?qa=${width}` });
    await waitForApp(cdp.send, width);
    const evaluated = await cdp.send("Runtime.evaluate", {
      expression: `(() => ({
        width: window.innerWidth,
        clientWidth: document.documentElement.clientWidth,
        scrollWidth: document.documentElement.scrollWidth,
        bodyScrollWidth: document.body.scrollWidth,
        title: document.title,
        rates: document.querySelectorAll('.rate-card').length,
        economyVisible: document.querySelectorAll('#economy-news .news-card').length,
        texansVisible: document.querySelectorAll('#texans-news .news-card').length,
        gameCards: document.querySelectorAll('.game-card').length,
        alert: document.querySelector('#data-alert')?.hidden === false ? document.querySelector('#data-alert').textContent : '',
        horizontalOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth
      }))()`,
      returnByValue: true,
    });
    const forecasts = await evaluate(cdp.send, `(async () => {
      const {economy} = await (await fetch('./data/briefing.json')).json();
      return [...document.querySelectorAll('.rate-card')].map((card, index) => {
        const group = economy.forecasts[index ? 'us' : 'kr'];
        const list = card.querySelector('.rate-forecast > .forecast-list');
        const anchors = [...list.querySelectorAll('a')];
        const summary = card.querySelector('.forecast-more summary');
        const details = summary?.parentElement;
        const visibleMatches = anchors.length === Math.min(group.initial_count, group.items.length)
          && anchors.every((link, i) => link.href === new URL(group.items[i].url).href && link.textContent === group.items[i].title);
        summary?.click();
        const expandedMatches = group.items.length <= group.initial_count || Boolean(details?.open
          && details.querySelectorAll('li').length === group.items.length - group.initial_count);
        summary?.click();
        const inside = [...card.querySelectorAll('.rate-forecast, .forecast-list a, .forecast-meta, .forecast-target')]
          .every(node => node.scrollWidth <= node.clientWidth);
        return {visible: anchors.length, visibleMatches, expandedMatches, inside};
      });
    })()`);
    const texansTitle = await evaluate(cdp.send, "document.querySelector('#texans-title').textContent");
    results.push({...evaluated.result.value, problems: await evaluate(cdp.send, inspectLayout), forecasts, texansTitle});
    await cdp.send("Emulation.setScrollbarsHidden", {hidden: true});
    const {cssContentSize} = await cdp.send("Page.getLayoutMetrics");
    await capture(cdp.send, `briefing-${width}.png`, {x: 0, y: 0, width, height: cssContentSize.height, scale: 1});
    await cdp.send("Emulation.setScrollbarsHidden", {hidden: false});
    if (width === 390) {
      for (const [selector, label] of [["#rate-cards", "economy"], [".team-overview", "texans"]]) {
        const clip = await evaluate(cdp.send, `(() => {
          const r = document.querySelector('${selector}').getBoundingClientRect();
          return {x: r.x - 5, y: r.y - 5, width: r.width + 10, height: r.height + 10, scale: 1};
        })()`);
        await capture(cdp.send, `briefing-${label}-390.png`, clip);
      }
    }
    if (qaServer) {
      await cdp.send("Network.setBypassServiceWorker", {bypass: true});
      for (const scenario of ["long", "offseason", "live"]) {
        await cdp.send("Network.setExtraHTTPHeaders", {headers: {"x-briefing-qa": scenario}});
        await cdp.send("Page.navigate", {url: `${targetUrl}?qa=${width}-${scenario}`});
        await waitForApp(cdp.send, `${width}-${scenario}`);
        const problems = await evaluate(cdp.send, inspectLayout);
        const text = await evaluate(cdp.send, "document.querySelector('#game-cards').textContent");
        const expected = {
          long: ["128 – 128", "FINAL · TIE · OT", "시간 TBD", "CONFERENCE", "Buccaneers"],
          offseason: ["OFFSEASON", "다음 일정 미확정"],
          live: ["121 – 103", "LIVE", "FINAL · WIN · OT"],
        };
        for (const value of expected[scenario]) if (!text.includes(value)) problems.push(`missing ${value}`);
        const rate = await evaluate(cdp.send, "document.querySelector('.rate-card.fed').textContent");
        if (!rate.includes("10.25–10.50%") || !rate.includes("공식 일정 미발표")) problems.push("Fed fixture");
        fixtures.push({width, scenario, problems});
      }
      await cdp.send("Network.setExtraHTTPHeaders", {headers: {}});
      await cdp.send("Network.setBypassServiceWorker", {bypass: false});
    }
  }

  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width: 390,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: true,
  });
  await cdp.send("Page.navigate", { url: `${targetUrl}?qa=interactions` });
  await waitForApp(cdp.send, "interactions");
  const interactions = await cdp.send("Runtime.evaluate", {
    expression: `(() => {
      document.querySelector('#economy-more').click();
      const expandedEconomyCount = document.querySelectorAll('#economy-news .news-card').length;
      document.querySelector('#economy-news .bookmark-button').click();
      document.querySelector('#bookmark-filter').click();
      document.querySelector('#policy-schedules summary').click();
      const result = {
        expandedEconomyCount,
        bookmarkFilterPressed: document.querySelector('#bookmark-filter').getAttribute('aria-pressed'),
        bookmarkedEconomyCount: document.querySelectorAll('#economy-news .news-card').length,
        bookmarkedTexansCount: document.querySelectorAll('#texans-news .news-card').length,
        bookmarkStorageCount: JSON.parse(localStorage.getItem('mdb:v1:bookmarks') || '[]').length,
        scheduleOpen: document.querySelector('#policy-schedules details').open
      };
      const article = document.querySelector('#economy-news .news-card h3 a');
      article.addEventListener('click', event => event.preventDefault(), {once: true});
      article.click();
      result.markedRead = Boolean(document.querySelector('#economy-news .is-read'));
      document.querySelector('#hide-read').click();
      result.hiddenRead = !document.querySelector('#economy-news .news-card');
      document.querySelector('#reset-read').click();
      result.resetRead = Boolean(document.querySelector('#economy-news .news-card'));
      return result;
    })()`,
    returnByValue: true,
  });
  const pwa = await evaluate(cdp.send, `Promise.race([
    navigator.serviceWorker.ready.then(async registration => {
      if (!navigator.serviceWorker.controller) {
        await new Promise(resolve => navigator.serviceWorker.addEventListener('controllerchange', resolve, {once: true}));
      }
      const status = await (await fetch('./data/status.json')).json();
      const cached = await caches.match('./data/status.json');
      return {scope: registration.scope, version: status.version_id, cacheMatches: (await cached.json()).version_id === status.version_id,
        caches: await caches.keys()};
    }),
    new Promise((_, reject) => setTimeout(() => reject(new Error("Service worker not ready")), 15000))
  ])`);
  await cdp.send("Network.emulateNetworkConditions", {offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0});
  await cdp.send("Page.navigate", {url: `${targetUrl}?qa=offline`});
  await waitForApp(cdp.send, "offline");
  pwa.offline = await evaluate(cdp.send, "navigator.onLine === false && !document.querySelector('#network-banner').hidden");
  pwa.offlineForecasts = await evaluate(cdp.send, "document.querySelectorAll('.rate-forecast > .forecast-list a').length");
  pwa.previousShell = previousShell;

  cdp.close();
  const report = { viewports: results, fixtures, interactions: interactions.result.value, pwa };
  writeFileSync(join(outputDir, "results.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
  console.log(JSON.stringify(report, null, 2));
  const interactionResult = interactions.result.value;
  if (
    results.some((item) => item.problems.length || item.rates !== 2 || item.gameCards !== 2 || !item.economyVisible || !item.texansVisible)
    || results.some(item => item.texansTitle !== "Team Briefing" || item.forecasts.some(group => !group.visible || !group.visibleMatches || !group.expandedMatches || !group.inside))
    || fixtures.some(item => item.problems.length)
    || interactionResult.expandedEconomyCount <= 8
    || interactionResult.bookmarkFilterPressed !== "true"
    || interactionResult.bookmarkedEconomyCount !== 1
    || interactionResult.bookmarkedTexansCount !== 0
    || interactionResult.bookmarkStorageCount !== 1
    || !interactionResult.scheduleOpen
    || !interactionResult.markedRead || !interactionResult.hiddenRead || !interactionResult.resetRead
    || !pwa.cacheMatches || !pwa.offline || !pwa.offlineForecasts
    || !pwa.caches.some(key => key.endsWith("shell-v4")) || pwa.caches.some(key => /shell-v[23]$/.test(key))
  ) {
    process.exitCode = 1;
  }
} finally {
  browser.kill();
  if (qaServer) await new Promise((resolvePromise) => qaServer.close(resolvePromise));
}

