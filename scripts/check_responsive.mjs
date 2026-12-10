import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, resolve, sep } from "node:path";

const root = resolve(import.meta.dirname, "..");
const baseline = process.env.BRIEFING_QA_BASELINE;
const appWindow = process.env.BRIEFING_QA_APP_WINDOW === "1";
const publicDir = baseline || join(root, "public");
const outputDir = process.env.BRIEFING_QA_OUTPUT || join(root, "work", "responsive");
const browserCandidates = [
  process.env.CHROME_PATH,
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].filter(Boolean);
const chrome = browserCandidates.find(existsSync);
const port = Number(process.env.BRIEFING_QA_CDP_PORT || 9227);
const qaPort = Number(process.env.BRIEFING_QA_HTTP_PORT || 8765);
const subpath = "/my-daily-briefing/";
const targetUrl = process.argv[2] || `http://127.0.0.1:${qaPort}${subpath}`;
const viewports = [360, 390, 600, 768, 1024, 1280, 1920];

if (!chrome) throw new Error("Chrome 또는 Edge 실행 파일을 찾지 못했습니다.");

mkdirSync(outputDir, { recursive: true });
mkdirSync(join(root, "work"), { recursive: true });
const profileDir = process.env.BRIEFING_QA_PROFILE || mkdtempSync(join(root, "work", "browser-qa-"));

function fixture(payload, scenario) {
  if (scenario === "stale") {
    payload.generated_at = new Date(Date.now() - 10 * 3600000).toISOString();
    return payload;
  }
  if (scenario === "new") {
    payload.generated_at = new Date(Date.now() + 60000).toISOString();
    payload.version_id = "qa-new-version";
    return payload;
  }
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
let feedMode;
let fetches = 0;
if (!process.argv[2]) {
  qaServer = createServer((request, response) => {
    const pathname = decodeURIComponent(new URL(request.url, targetUrl).pathname);
    if (!pathname.startsWith(subpath)) return void response.writeHead(404).end("Not found");
    const path = pathname.slice(subpath.length);
    let filePath = resolve(publicDir, path);
    if (filePath !== publicDir && !filePath.startsWith(`${publicDir}${sep}`)) {
      response.writeHead(403).end("Forbidden");
      return;
    }
    try {
      if (statSync(filePath).isDirectory()) filePath = join(filePath, "index.html");
      const isFeed = path === "data/briefing.json";
      const scenario = request.headers["x-briefing-qa"] || feedMode;
      if (isFeed) fetches++;
      if (isFeed && scenario === "failed") return void response.writeHead(503).end("Unavailable");
      response.writeHead(200, { "Content-Type": contentTypes[extname(filePath)] || "application/octet-stream" });
      if (isFeed && scenario === "malformed") return void response.end(JSON.stringify({ schema_version: 0 }));
      const body = readFileSync(filePath);
      response.end(scenario && isFeed ? JSON.stringify(fixture(JSON.parse(body), scenario)) : body);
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
  "--disable-crashpad-for-testing",
  "--no-first-run",
  "--no-default-browser-check",
  `--remote-debugging-port=${port}`,
  `--user-data-dir=${profileDir}`,
  "--remote-allow-origins=*",
  appWindow ? `--app=${targetUrl}` : "about:blank",
], { stdio: ["ignore", "ignore", "pipe"] });
let browserError = "";
browser.stderr.on("data", (chunk) => { browserError = (browserError + chunk).slice(-2500); });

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
    + '.matchup h3,.game-score,.game-date,.game-time,.game-status,.rate-change';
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
    if (heading?.children.length === 2 && heading.firstChild.getBoundingClientRect().top === heading.lastChild.getBoundingClientRect().top && heading.firstChild.getBoundingClientRect().right > heading.lastChild.getBoundingClientRect().left) {
      problems.push(heading.textContent);
    }
  }
  if (cards[0].offsetHeight !== cards[1].offsetHeight || cards[2].offsetHeight !== cards[3].offsetHeight) problems.push('unequal cards');
  for (const section of ['.rate-card-header', '.rate-amount', '.rate-facts']) {
    const left = cards[0].querySelector(section).getBoundingClientRect();
    const right = cards[1].querySelector(section).getBoundingClientRect();
    if (Math.abs(left.top - right.top) > 1 || Math.abs(left.width - right.width) > 1) problems.push('misaligned ' + section);
  }
  for (const card of cards.slice(0, 2)) {
    const [last, next] = card.querySelectorAll('.rate-facts > div');
    if (last.offsetTop !== next.offsetTop || last.offsetLeft >= next.offsetLeft) problems.push('policy dates do not sit side by side');
  }
  if (document.querySelector('#season-record').scrollWidth > document.querySelector('#season-record').clientWidth) problems.push('record overflow');
  if (document.documentElement.scrollWidth > document.documentElement.clientWidth) problems.push('page overflow');
  return problems;
})()`;

async function evaluate(send, expression) {
  const result = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}

async function waitFor(send, expression) {
  for (let attempt = 0; attempt < 110; attempt++) {
    if (await evaluate(send, expression)) return;
    await sleep(100);
  }
  throw new Error(`Timed out waiting for ${expression}`);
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
  if (baseline || appWindow) {
    const widths = baseline ? [390, 1280] : [760];
    for (const width of widths) {
      const height = appWindow ? 1050 : 1000;
      await cdp.send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: width <= 412});
      await cdp.send("Page.navigate", {url: `${targetUrl}?qa=${width}`});
      await waitForApp(cdp.send, width, !baseline);
      if (baseline) await waitFor(cdp.send, "Boolean(navigator.serviceWorker.controller)");
      await cdp.send("Emulation.setScrollbarsHidden", {hidden: true});
      await capture(cdp.send, `${baseline ? "baseline" : "app-window"}-${width}.png`, {x: 0, y: 0, width, height, scale: 1});
      if (appWindow) {
        const info = await evaluate(cdp.send, `({width: innerWidth, mode: ['standalone', 'minimal-ui', 'browser'].find(mode => matchMedia('(display-mode:' + mode + ')').matches), columns: getComputedStyle(document.querySelector('main')).gridTemplateColumns})`);
        writeFileSync(join(outputDir, "app-window.json"), JSON.stringify(info, null, 2));
        console.log(info);
      }
    }
    cdp.close();
  } else {
  await cdp.send("Page.addScriptToEvaluateOnNewDocument", {source: `{
    const original = window.setInterval;
    window.setInterval = (callback, milliseconds, ...args) => {
      if (milliseconds === 1800000) window.runBriefingInterval = callback;
      return original(callback, milliseconds, ...args);
    };
  }`});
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
        if (keys.some(key => key.endsWith('shell-v7')) && !keys.some(key => /shell-v[2-6]$/.test(key))) return;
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
        columns: document.querySelector('#economy').getBoundingClientRect().top === document.querySelector('#texans').getBoundingClientRect().top ? 2 : 1,
        horizontalOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth
      }))()`,
      returnByValue: true,
    });
    const forecasts = await evaluate(cdp.send, `(async () => {
      const {economy} = await (await fetch('./data/briefing.json')).json();
      return [...document.querySelectorAll('.rate-forecast')].map((card, index) => {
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
    const news = await evaluate(cdp.send, `(async () => {
      const data = await (await fetch('./data/briefing.json')).json();
      return ['economy','texans'].map(section => {
        const rows = [...document.querySelectorAll('#' + section + '-news .news-card')];
        return rows.length === Math.min(10, data.news[section].length) && rows.every((row, index) => {
          const item = data.news[section][index];
          const link = row.querySelector('h4 a');
          const rawUrl = item.original_url || item.url || item.relay_url;
          const time = row.querySelector('time');
          const articleDate = item.published_at ? new Date(item.published_at).toISOString() : null;
          const relay = new URL(rawUrl).hostname === 'news.google.com';
          return row.dataset.articleId === item.id && link.textContent === item.title && link.href === new URL(rawUrl).href
            && link.target === '_blank' && (time?.dateTime || null) === articleDate
            && (!time || Boolean(time.textContent)) && row.textContent.includes('Google News 경유') === relay
            && row.classList.contains('is-featured') === (index < (data.news_initial_count || 5) && item.top_eligible !== false);
        });
      });
    })()`);
    const texansTitle = await evaluate(cdp.send, "document.querySelector('#texans-title').textContent");
    results.push({...evaluated.result.value, problems: await evaluate(cdp.send, inspectLayout), forecasts, texansTitle, news});
    await cdp.send("Emulation.setScrollbarsHidden", {hidden: true});
    const {cssContentSize} = await cdp.send("Page.getLayoutMetrics");
    await capture(cdp.send, `briefing-${width}.png`, {x: 0, y: 0, width, height: cssContentSize.height, scale: 1});
    if (width === 390 || width === 1280) {
      await capture(cdp.send, `viewport-${width}.png`, {x: 0, y: 0, width, height: 1000, scale: 1});
    }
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
        if (!rate.includes("10.25–10.50%") || !rate.includes("일정 미발표")) problems.push("Fed fixture");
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
  const interactions = await evaluate(cdp.send, `(() => {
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
      const firstRow = document.querySelector('#economy-news .news-card');
      const article = firstRow.querySelector('h4 a');
      const rect = firstRow.getBoundingClientRect();
      firstRow.scrollIntoView({block:'center', behavior:'instant'});
      const at = firstRow.getBoundingClientRect();
      result.fullRowLink = document.elementFromPoint(at.left + 12, at.top + Math.min(18, rect.height / 2)) === article;
      article.addEventListener('click', event => event.preventDefault(), {once: true});
      article.click();
      result.markedRead = Boolean(document.querySelector('#economy-news .is-read'));
      document.querySelector('#hide-read').click();
      result.hiddenRead = !document.querySelector('#economy-news .news-card');
      document.querySelector('#reset-read').click();
      result.resetRead = Boolean(document.querySelector('#economy-news .news-card'));
      result.officialScheduleLinks = [...document.querySelectorAll('#policy-schedules .official-links a')].filter(link => link.textContent === '공식 일정' && link.protocol === 'https:').length;
      result.nextMeetingRows = document.querySelectorAll('#policy-schedules li.next').length;
      result.lastMeetingRows = document.querySelectorAll('#policy-schedules li.previous').length;
      document.querySelector('#install-guide-link').click();
      result.installGuide = document.querySelector('#install-guide').open;
      return result;
    })()`);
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
  const manifest = await evaluate(cdp.send, `(async () => {
    const url = document.querySelector('link[rel=manifest]').href;
    const manifest = await (await fetch(url)).json();
    return { name: manifest.name, mode: manifest.display, start: new URL(manifest.start_url, url).href,
      scope: new URL(manifest.scope, url).href, images: manifest.icons.map(icon => icon.sizes)};
  })()`);
  Object.assign(pwa, { manifest, installabilityErrors: (await cdp.send("Page.getInstallabilityErrors")).installabilityErrors });
  const refresh = {};
  const currentLookup = (label) => `!document.querySelector('#refresh').disabled && document.querySelector('#lookup-status').textContent.includes(${JSON.stringify(label)})`;
  const tapRefresh = () => evaluate(cdp.send, "document.querySelector('#refresh').click()");
  await tapRefresh();
  await waitFor(cdp.send, currentLookup("동일 버전"));
  refresh.same = true;
  if (qaServer) {
    const beforeAuto = fetches;
    feedMode = "new";
    const ownsTimer = await evaluate(cdp.send, `(() => { if (!window.runBriefingInterval) return false; window.runBriefingInterval(); return true; })()`);
    await waitFor(cdp.send, currentLookup("새 데이터"));
    refresh.timer30m = ownsTimer && fetches > beforeAuto;
    const successful = await evaluate(cdp.send, "localStorage.getItem('mdb:v1:last-successful-lookup')");
    for (const failure of ["failed", "malformed", undefined]) {
      feedMode = failure;
      await tapRefresh();
      await waitFor(cdp.send, currentLookup("조회 실패"));
      const cached = await evaluate(cdp.send, `Promise.all([fetch('./data/briefing.json'), caches.match('./data/briefing.json')]).then(async ([response, cache]) => ({
        header: response.headers.get('X-Briefing-Cache'), cached: (await cache.json()).version_id,
        checked: localStorage.getItem('mdb:v1:last-successful-lookup'), notice: document.querySelector('#data-alert').textContent,
      }))`);
      refresh[failure ?? "rollback"] = cached.header === "fallback" && cached.cached === "qa-new-version" && cached.checked === successful && cached.notice.includes("마지막 정상");
    }
    feedMode = "stale";
    await cdp.send("Network.setBypassServiceWorker", {bypass: true});
    await cdp.send("Page.navigate", {url: `${targetUrl}?qa=stale`});
    await waitForApp(cdp.send, "stale");
    await waitFor(cdp.send, currentLookup("오래된 자료"));
    refresh.stale = await evaluate(cdp.send, "document.querySelector('#lookup-status').dataset.state === 'warn'");
    feedMode = undefined;
    await cdp.send("Network.setBypassServiceWorker", {bypass: false});
  }
  await cdp.send("Network.emulateNetworkConditions", {offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0});
  await cdp.send("Page.navigate", {url: `${targetUrl}?qa=offline`});
  await waitForApp(cdp.send, "offline");
  pwa.offline = await evaluate(cdp.send, "navigator.onLine === false && !document.querySelector('#network-banner').hidden && document.querySelector('#lookup-status').textContent.includes('조회 실패')");
  pwa.offlineForecasts = await evaluate(cdp.send, "document.querySelectorAll('.rate-forecast > .forecast-list a').length");
  pwa.previousShell = previousShell;

  cdp.close();
  const report = { viewports: results, fixtures, interactions, pwa, refresh };
  writeFileSync(join(outputDir, "results.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
  console.log(JSON.stringify(report, null, 2));
  const interactionResult = interactions;
  if (
    results.some((item) => item.problems.length || item.rates !== 2 || item.gameCards !== 2 || !item.economyVisible || !item.texansVisible
      || item.columns !== (item.width >= 1024 ? 2 : 1) || item.news.some(result => !result))
    || results.some(item => item.texansTitle !== "TEAM BRIEFING" || item.forecasts.some(group => !group.visible || !group.visibleMatches || !group.expandedMatches || !group.inside))
    || fixtures.some(item => item.problems.length)
    || interactionResult.expandedEconomyCount <= 10
    || interactionResult.bookmarkFilterPressed !== "true"
    || interactionResult.bookmarkedEconomyCount !== 1
    || interactionResult.bookmarkedTexansCount !== 0
    || interactionResult.bookmarkStorageCount !== 1
    || !interactionResult.scheduleOpen
    || !interactionResult.markedRead || !interactionResult.hiddenRead || !interactionResult.resetRead
    || !interactionResult.fullRowLink || !interactionResult.installGuide || interactionResult.officialScheduleLinks !== 2
    || interactionResult.nextMeetingRows !== 2 || interactionResult.lastMeetingRows !== 2
    || !pwa.cacheMatches || !pwa.offline || !pwa.offlineForecasts
    || !pwa.caches.some(key => key.endsWith("shell-v7")) || pwa.caches.some(key => /shell-v[2-6]$/.test(key))
    || pwa.manifest.start !== targetUrl || pwa.manifest.scope !== targetUrl || pwa.manifest.mode !== "standalone"
    || pwa.installabilityErrors.length || Object.values(refresh).some(result => !result)
  ) {
    process.exitCode = 1;
  }
  }
} catch (error) {
  if (browserError) console.error(browserError);
  throw error;
} finally {
  browser.kill();
  if (qaServer) {
    qaServer.closeAllConnections();
    await new Promise((resolvePromise) => qaServer.close(resolvePromise));
  }
}

