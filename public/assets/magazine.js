(() => {
  "use strict";

  const STORAGE = {
    read: "mdb:v1:read",
    bookmarks: "mdb:v1:bookmarks",
    lastVisit: "mdb:v1:last-visit",
    hideRead: "mdb:v1:hide-read",
    bookmarksOnly: "mdb:v1:bookmarks-only",
    version: "mdb:v1:last-version",
    checked: "mdb:v1:last-successful-lookup",
  };
  const state = {
    data: null,
    read: loadSet(STORAGE.read),
    bookmarks: loadSet(STORAGE.bookmarks),
    lastVisit: localStorage.getItem(STORAGE.lastVisit),
    hideRead: localStorage.getItem(STORAGE.hideRead) === "true",
    bookmarksOnly: localStorage.getItem(STORAGE.bookmarksOnly) === "true",
    expanded: { economy: false, texans: false },
    checkedAt: null,
    lookup: "checking",
    refreshing: false,
  };
  const ZONES = { bok: "Asia/Seoul", fed: "America/New_York" };
  const NEWS_LIMIT = 10;
  const REFRESH_MS = 30 * 60 * 1000;
  const STALE_MS = 8 * 60 * 60 * 1000;
  const DATA_URL = "./data/briefing.json";
  const $ = (selector) => document.querySelector(selector);
  let installPrompt;

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    installPrompt = event;
    if ($("#install-app")) $("#install-app").hidden = false;
  });
  window.addEventListener("appinstalled", () => {
    installPrompt = null;
    $("#install-app").hidden = true;
  });

  document.addEventListener("DOMContentLoaded", init);

  function init() {
    bindControls();
    if (matchMedia("(display-mode: standalone)").matches) $("#install-guide-link").hidden = true;
    $("#install-app").hidden = !installPrompt;
    state.checkedAt = parseDate(localStorage.getItem(STORAGE.checked));
    window.addEventListener("online", refresh);
    window.addEventListener("offline", renderUpdateMeta);
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("./service-worker.js").catch(() => {});
    refresh();
    setInterval(refresh, REFRESH_MS);
    setInterval(updateRelativeTimes, 60 * 1000);
  }

  function snapshotValid(data) {
    return data?.schema_version === 1 && Array.isArray(data.news?.economy) && Array.isArray(data.news?.texans);
  }

  function dataCacheName() {
    return `mdb:${new URL("./", document.baseURI).pathname}:data-v2`;
  }

  async function storedSnapshot() {
    if (!("caches" in window)) return null;
    try {
      const cache = await caches.open(dataCacheName());
      const response = await cache.match(DATA_URL, { ignoreSearch: true });
      const data = await response?.json();
      return snapshotValid(data) ? data : null;
    } catch {
      return null;
    }
  }

  async function refresh() {
    if (state.refreshing) return;
    state.refreshing = true;
    renderUpdateMeta();
    const controller = new AbortController();
    const deadline = setTimeout(() => controller.abort(), 12000);
    const previous = state.data;
    try {
      const response = await fetch(DATA_URL, { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!snapshotValid(data)) throw new Error("Invalid briefing data");
      if (response.headers.get("X-Briefing-Cache") === "fallback" || !navigator.onLine) {
        state.data ||= data;
        throw new Error("Cached response");
      }
      if (previous?.generated_at && (!data.generated_at || Date.parse(data.generated_at) < Date.parse(previous.generated_at))) {
        throw new Error("Older server snapshot");
      }
      const previousVersion = previous?.version_id || localStorage.getItem(STORAGE.version);
      state.lookup = previousVersion && previousVersion === data.version_id ? "same" : "new";
      state.data = data;
      state.checkedAt = new Date();
      localStorage.setItem(STORAGE.checked, state.checkedAt.toISOString());
      localStorage.setItem(STORAGE.lastVisit, state.checkedAt.toISOString());
      if (data.version_id) localStorage.setItem(STORAGE.version, data.version_id);
      if (!navigator.serviceWorker?.controller && "caches" in window) {
        try {
          const cache = await caches.open(dataCacheName());
          await cache.put(DATA_URL, new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json" } }));
        } catch { /* The in-memory edition remains available. */ }
      }
    } catch {
      state.data ||= await storedSnapshot();
      state.lookup = "failed";
    } finally {
      clearTimeout(deadline);
      state.refreshing = false;
      if (state.data && (!previous || previous.version_id !== state.data.version_id)) renderAll();
      else if (state.data) renderSourceStatus();
      if (!state.data) $("#rate-cards").replaceChildren(rateCard(null, "bok"), rateCard(null, "fed"));
      updateRelativeTimes();
      renderUpdateMeta();
    }
  }

  function bindControls() {
    const hideRead = $("#hide-read");
    const bookmarkFilter = $("#bookmark-filter");
    hideRead.setAttribute("aria-pressed", String(state.hideRead));
    bookmarkFilter.setAttribute("aria-pressed", String(state.bookmarksOnly));
    hideRead.addEventListener("click", () => {
      state.hideRead = !state.hideRead;
      localStorage.setItem(STORAGE.hideRead, String(state.hideRead));
      hideRead.setAttribute("aria-pressed", String(state.hideRead));
      if (state.data) renderNews();
    });
    bookmarkFilter.addEventListener("click", () => {
      state.bookmarksOnly = !state.bookmarksOnly;
      localStorage.setItem(STORAGE.bookmarksOnly, String(state.bookmarksOnly));
      bookmarkFilter.setAttribute("aria-pressed", String(state.bookmarksOnly));
      if (state.data) renderNews();
    });
    $("#economy-more").addEventListener("click", () => toggleExpanded("economy"));
    $("#texans-more").addEventListener("click", () => toggleExpanded("texans"));
    $("#refresh").addEventListener("click", refresh);
    $("#install-guide-link").addEventListener("click", () => { $("#install-guide").open = true; });
    $("#install-app").addEventListener("click", async () => {
      const prompt = installPrompt;
      if (!prompt) return;
      installPrompt = null;
      $("#install-app").hidden = true;
      await prompt.prompt();
    });
    $("#reset-read").addEventListener("click", () => {
      state.read.clear();
      saveSet(STORAGE.read, state.read);
      if (state.data) renderNews();
    });
  }

  function renderAll() {
    renderRates();
    renderSchedules();
    renderTexans();
    renderNews();
    renderSourceStatus();
  }

  function renderUpdateMeta() {
    const generated = parseDate(state.data?.generated_at);
    const date = $("#current-date");
    date.textContent = generated ? new Intl.DateTimeFormat("en-US", {
      timeZone: ZONES.bok, weekday: "short", month: "short", day: "numeric", year: "numeric",
    }).format(generated).toUpperCase() : "";
    date.dateTime = generated?.toISOString() || "";
    $("#updated-at").textContent = generated ? `서버 ${formatDateTime(generated)} KST` : "";
    $("#checked-at").textContent = state.checkedAt ? `최근 조회 성공 ${formatDateTime(state.checkedAt)} KST` : "";
    $("#refresh").disabled = state.refreshing;
    const stale = !generated || Date.now() - generated > STALE_MS;
    const offline = !navigator.onLine;
    const status = $("#lookup-status");
    const failedLookup = state.lookup === "failed";
    $("#network-banner").hidden = !offline;
    status.dataset.state = offline || failedLookup || (!state.refreshing && stale) || (stale && state.data)
      ? "warn" : state.refreshing ? "checking" : "ok";
    const result = state.lookup === "same" ? "동일 버전" : "새 데이터";
    status.textContent = offline ? "오프라인 · 조회 실패" : state.refreshing ? "데이터 확인 중" : failedLookup
      ? "조회 실패" : `조회 성공 · ${result}${stale ? " · 오래된 자료" : ""}`;
    const notices = [];
    if (failedLookup) notices.push(state.data ? "마지막 정상 데이터를 표시합니다." : "브리핑 데이터를 불러오지 못했습니다.");
    if (state.data && stale) notices.push("서버 데이터 갱신이 지연되고 있습니다.");
    const failedSources = state.data?.source_status?.filter((item) => !item.ok).length;
    if (failedSources) notices.push(`${failedSources}개 출처의 최근 수집이 실패했습니다.`);
    $("#data-alert").textContent = notices.join(" ");
    $("#data-alert").hidden = !notices.length;
  }

  function renderRates() {
    const root = $("#rate-cards");
    root.replaceChildren();
    const economy = state.data.economy || {};
    root.append(rateCard(economy.bok, "bok"), rateCard(economy.fed, "fed"));
    $("#rate-outlooks").replaceChildren(
      forecastPanel("kr", economy.forecasts?.kr, economy.bok?.outlook),
      forecastPanel("us", economy.forecasts?.us, economy.fed?.outlook),
    );
  }

  function rateCard(data, kind) {
    const card = el("article", `rate-card ${kind}`);
    const header = el("div", "rate-card-header");
    const flag = el("img", "country-flag");
    flag.src = kind === "bok" ? "./icons/flag-kr.svg" : "./icons/flag-us.svg";
    flag.alt = "";
    header.append(flag, el("h3", "", kind === "bok" ? "한국은행 BOK" : "미국 연준 FED"));
    const amount = el("div", "rate-amount");
    const delta = data?.change_pp;
    const change = Number.isFinite(delta)
      ? `${delta > 0 ? "▲" : delta < 0 ? "▼" : "—"} ${Math.abs(delta).toFixed(2)}%p` : "—";
    const changeNode = el("span", `rate-change${delta > 0 ? " up" : delta < 0 ? " down" : ""}`, change);
    if (!Number.isFinite(delta)) changeNode.title = "직전 금리 변동 폭 미확인";
    amount.append(el("strong", "rate-value", data?.rate || "—"), changeNode);
    const facts = el("dl", "rate-facts");
    facts.append(rateFact("직전 결정", data?.decision_date, kind), rateFact("다음 결정", data?.next_decision_date, kind, true));
    card.append(header, amount, facts);
    if (data?.pending_decision_date) card.append(el("p", "rate-review", `${policyDate(data.pending_decision_date, kind)} 결과 확인 중`));
    return card;
  }

  function rateFact(label, date, kind, next = false) {
    const item = el("div");
    const detail = el("dd");
    const time = el("time", "", date ? policyDate(date, kind) : next ? "일정 미발표" : "—");
    if (date) time.dateTime = date;
    detail.append(time);
    if (next && date) {
      const badge = el("span", "dday", ddayText(policyDays(date, kind)));
      badge.dataset.policyDate = date;
      badge.dataset.policyKind = kind;
      detail.append(badge);
    }
    item.append(el("dt", "", label), detail);
    return item;
  }

  function forecastPanel(region, group, outlook) {
    const section = el("section", `rate-forecast ${region}`);
    section.append(el("h4", "", region === "kr" ? "한국 전망" : "미국 전망"));
    const structured = outlook?.type && outlook.type !== "unavailable" && outlook.label;
    if (structured) {
      const labels = {market: "시장 내재", survey: "전문가 설문", official: "중앙은행 공식 전망"};
      const label = [labels[outlook.type], outlook.label].filter(Boolean).join(" · ");
      section.append(externalLink(outlook.source_url, label, "forecast-target") || el("p", "forecast-target", label));
    }
    const items = group?.items || [];
    if (!items.length) {
      if (!structured) section.append(el("p", "forecast-empty", "최근 확인된 금리 전망 기사 없음"));
      return section;
    }
    const count = 2;
    section.append(forecastList(items.slice(0, count)));
    if (items.length > count) {
      const more = el("details", "forecast-more");
      more.append(el("summary", "", "금리 전망 더 보기"), forecastList(items.slice(count)));
      section.append(more);
    }
    return section;
  }

  function forecastList(items) {
    const kinds = {survey: "설문", official: "공식 전망", institution: "기관 전망", interview: "인터뷰", analysis: "분석"};
    const list = el("ul", "forecast-list");
    for (const item of items) {
      const article = el("li");
      const url = articleUrl(item);
      const link = externalLink(url, item.title);
      if (!link) continue;
      const publication = el("time", "", item.publication_date?.replaceAll("-", ".") || "");
      if (item.publication_date) publication.dateTime = item.publication_date;
      const meta = el("p", "forecast-meta");
      meta.append(el("span", "", item.source), publication);
      if (isGoogleNewsUrl(url)) meta.append(el("span", "", "Google News 경유"));
      const meeting = item.meeting_date?.replaceAll("-", ".");
      const timing = item.scope === "next"
        ? `다음 회의 · ${meeting}`
        : item.target_label || meeting || "일반 금리 전망";
      const freshness = item.stale ? "이전 수집 자료" : item.older ? "이전 기사" : null;
      article.append(
        link,
        meta,
        el("p", "forecast-target", [kinds[item.kind], timing, freshness].filter(Boolean).join(" · ")),
      );
      list.append(article);
    }
    return list;
  }

  function renderSchedules() {
    const root = $("#policy-schedules");
    const economy = state.data.economy || {};
    const details = el("details", "schedule-card");
    details.open = root.firstElementChild?.open || false;
    const summary = el("summary");
    const glyph = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    glyph.setAttribute("viewBox", "0 0 24 24");
    glyph.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(glyph.namespaceURI, "path");
    path.setAttribute("d", "M4 5h16v15H4zM4 9h16M8 3v4M16 3v4M8 13h2m4 0h2M8 16h2m4 0h2");
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.6");
    glyph.append(path);
    const year = localDay(ZONES.bok).slice(0, 4);
    const count = (data) => {
      const rows = data?.schedule?.filter((row) => row.date?.startsWith(`${year}-`));
      return rows?.length ? `${rows.length}회` : "미발표";
    };
    summary.append(glyph, el("strong", "", "연간 일정"),
      el("span", "schedule-summary-count", `${year} · 한국은행 ${count(economy.bok)} · FOMC ${count(economy.fed)}`),
      el("span", "schedule-control", "일정 보기"));
    const columns = el("div", "schedule-columns");
    columns.append(scheduleColumn("한국은행 · 한국 날짜", economy.bok, "bok"), scheduleColumn("FOMC · 미국 동부 날짜", economy.fed, "fed"));
    details.append(summary, columns);
    root.replaceChildren(details);
  }

  function scheduleColumn(title, data, kind) {
    const column = el("section", "schedule-column");
    column.append(el("h4", "", title));
    const sources = el("div", "official-links");
    for (const [url, label] of [[data?.schedule_source_url, "공식 일정"], [data?.source_url, "직전 공식 발표"]]) {
      const link = externalLink(url, label);
      if (link) sources.append(link);
    }
    column.append(sources);
    const list = el("ul", "schedule-list");
    const schedule = data?.schedule || [];
    if (!schedule.length) {
      list.append(el("li", "", "공식 발표 일정 없음"));
    } else {
      schedule.forEach((meeting) => {
        const isNext = meeting.date === data.next_decision_date;
        const isLast = meeting.date === data.decision_date;
        const item = el("li", isNext ? "next" : isLast ? "previous" : "");
        const date = el("time", "", `${meeting.date?.slice(0, 4)} · ${policyDate(meeting.date, kind)}`);
        date.dateTime = meeting.date;
        item.append(
          date,
          el("span", "schedule-status", isNext ? "다음 회의" : isLast ? "직전 결정" : meeting.status || "—"),
        );
        if (meeting.result) item.append(el("span", "schedule-result", [meeting.result, meeting.rate].filter(Boolean).join(" · ")));
        list.append(item);
      });
    }
    column.append(list);
    return column;
  }

  function renderTexans() {
    const data = state.data.texans;
    $("#season-label").textContent = data ? `${data.season} 시즌` : "시즌 데이터 없음";
    const record = /^(\d+)-(\d+)(?:-(\d+))?$/.exec(data?.record || "");
    $("#season-record").textContent = record
      ? `${record[1]}승 ${record[2]}패${Number(record[3]) ? ` ${record[3]}무` : ""}` : data?.record || "—";
    const root = $("#game-cards");
    root.replaceChildren();
    if (!data) {
      root.append(el("div", "empty-state", "확인 가능한 경기 데이터 없음"));
      return;
    }
    root.append(gameCard("직전 경기", data.last_game, true), gameCard("다음 경기", data.next_game, false));
  }

  function gameCard(label, game, isLast) {
    const card = el("article", `game-card${isLast ? "" : " upcoming"}`);
    const header = el("div", "game-card-header");
    header.append(el("strong", "", label));
    if (game?.round) header.append(el("span", "", game.round.replace(/^POSTSEASON .+$/, "PLAYOFFS")));
    card.append(header);
    if (!game) {
      card.append(el("p", "game-date", isLast ? "—" : "OFFSEASON"));
      card.append(el("p", "game-status", isLast ? "완료된 경기 없음" : "다음 일정 미확정"));
      return card;
    }
    const matchup = el("div", "matchup");
    matchup.append(el("span", "logo-fallback", game.opponent || "—"));
    const name = el("div", "opponent-info");
    const fullName = game.opponent_name || game.opponent || "상대 미정";
    const shortName = fullName.endsWith("49ers") ? "49ers" : fullName.split(" ").at(-1);
    const teamName = el("h3", "", shortName);
    teamName.title = fullName;
    teamName.setAttribute("aria-label", fullName);
    name.append(teamName, el("p", "", game.home_away || "—"));
    matchup.append(name);
    card.append(matchup);
    const live = ["LIVE", "IN_PROGRESS"].includes(game.status);
    if (isLast || live) {
      const hasScore = game.hou_score != null && game.opponent_score != null;
      const score = el("p", "game-score", hasScore ? `${game.hou_score} – ${game.opponent_score}` : "—");
      if (hasScore) score.setAttribute("aria-label", `Houston Texans ${game.hou_score}, ${fullName} ${game.opponent_score}`);
      const result = live ? ["LIVE"] : ["FINAL", game.result, game.overtime ? "OT" : null];
      card.append(score, el("p", `game-status ${game.result === "WIN" ? "win" : game.result === "LOSS" ? "loss" : ""}`, result.filter(Boolean).join(" · ")));
      return card;
    }
    const start = parseDate(game.date_kst);
    const timeTbd = game.time_status === "TBD" || !start;
    const dateOptions = {timeZone: "Asia/Seoul", month: "numeric", day: "numeric", weekday: "short"};
    const date = timeTbd ? game.schedule_date?.replace(/^(\d{4})-0?(\d+)-0?(\d+)$/, "$2/$3") : new Intl.DateTimeFormat("ko-KR", dateOptions).format(start);
    const time = timeTbd ? "시간 TBD" : `${new Intl.DateTimeFormat("ko-KR", {timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit", hourCycle: "h23"}).format(start)} KST`;
    card.append(el("p", "game-date", date || "일정 미정"), el("p", "game-time", time));
    if (game.status === "AWAITING_RESULT") card.append(el("p", "game-status", "결과 확인 중"));
    else if (!timeTbd && game.dday != null) card.append(el("p", "game-status", ddayText(game.dday)));
    return card;
  }

  function renderNews() {
    renderNewsSection("economy", $("#economy-news"), $("#economy-count"), $("#economy-more"));
    renderNewsSection("texans", $("#texans-news"), $("#texans-count"), $("#texans-more"));
  }

  function renderNewsSection(section, root, countNode, moreButton) {
    const allItems = state.data.news?.[section] || [];
    const filtered = allItems.map((item, index) => ({ item, number: index + 1 })).filter(({ item }) => {
      if (state.hideRead && state.read.has(item.id)) return false;
      if (state.bookmarksOnly && !state.bookmarks.has(item.id)) return false;
      return true;
    });
    const initial = filtered.slice(0, NEWS_LIMIT);
    const visible = state.expanded[section] ? filtered : initial;
    root.replaceChildren();
    if (!visible.length) {
      const message = state.bookmarksOnly ? "북마크한 기사가 없습니다." : state.hideRead ? "표시할 읽지 않은 기사가 없습니다." : "확인 가능한 뉴스가 없습니다.";
      root.append(el("div", "empty-state", message));
    } else {
      const coverCount = state.data.news_initial_count ?? 5;
      visible.forEach(({ item, number }) => root.append(newsCard(item, number, coverCount)));
    }
    countNode.textContent = `${visible.length} / ${filtered.length}건`;
    moreButton.hidden = filtered.length <= initial.length;
    moreButton.setAttribute("aria-expanded", String(state.expanded[section]));
    moreButton.textContent = state.expanded[section]
      ? "접기"
      : section === "economy" ? `경제 뉴스 ${filtered.length - initial.length}건 더 보기` : `Texans 뉴스 ${filtered.length - initial.length}건 더 보기`;
  }

  function newsCard(item, number, coverCount) {
    const read = state.read.has(item.id);
    const bookmarked = state.bookmarks.has(item.id);
    const featured = number <= coverCount && item.top_eligible !== false;
    const card = el("article", `news-card${read ? " is-read" : ""}${featured ? " is-featured" : ""}${number === coverCount + 1 ? " is-additional-start" : ""}`);
    card.dataset.articleId = item.id;
    const rank = el("span", "news-rank", String(number).padStart(2, "0"));
    rank.setAttribute("aria-label", `${number}번${featured ? " 주요 뉴스" : ""}`);
    const body = el("div");
    const meta = el("div", "news-meta");
    meta.append(el("span", "", item.source || "출처 미확인"));
    const published = parseDate(item.published_at);
    if (published) {
      const time = el("time", "article-time", relativeTime(published));
      time.dateTime = published.toISOString();
      time.title = `${formatDateTime(published)} KST`;
      meta.append(time);
    }
    const url = articleUrl(item);
    if (isGoogleNewsUrl(url)) meta.append(el("span", "", "Google News 경유"));
    if (isNew(item)) meta.append(el("span", "new-chip", "NEW"));
    if (item.official) meta.append(el("span", "official-label", "공식"));
    const title = el("h4");
    const link = externalLink(url, item.title || "제목 없음");
    if (link) {
      const markOpened = () => {
        markRead(item.id);
        card.classList.add("is-read");
        if (state.hideRead) setTimeout(renderNews, 0);
      };
      link.addEventListener("click", markOpened);
      link.addEventListener("auxclick", (event) => { if (event.button === 1) markOpened(); });
      title.append(link);
    } else {
      title.textContent = item.title || "제목 없음";
    }
    body.append(title, meta);
    const summary = item.summary?.trim();
    const feedRepeatsTitle = summary === item.title || summary === `${item.title} ${item.source}`;
    if (item.author || (summary && !feedRepeatsTitle)) {
      const context = el("details", "news-context");
      context.append(el("summary", "", "기사 정보"));
      if (item.author) context.append(el("p", "", `작성 ${item.author}`));
      if (summary && !feedRepeatsTitle) context.append(el("p", "", summary));
      body.append(context);
    }
    const bookmark = el("button", "bookmark-button", bookmarked ? "★" : "☆");
    bookmark.type = "button";
    bookmark.setAttribute("aria-label", bookmarked ? "북마크 해제" : "북마크 저장");
    bookmark.setAttribute("aria-pressed", String(bookmarked));
    bookmark.addEventListener("click", () => toggleBookmark(item.id));
    card.append(rank, body, bookmark);
    return card;
  }

  function renderSourceStatus() {
    const root = $("#source-status-list");
    root.replaceChildren();
    const statuses = state.data.source_status || [];
    if (!statuses.length) {
      root.append(el("span", "source-failed", "상태 기록 없음"));
      return;
    }
    statuses.forEach((status) => {
      const count = Number.isFinite(status.item_count) ? ` · ${status.item_count}건` : "";
      root.append(el("span", status.ok ? "" : "source-failed", `${status.ok ? "정상" : "실패"} · ${status.id}${count}`));
    });
  }

  function toggleExpanded(section) {
    state.expanded[section] = !state.expanded[section];
    renderNews();
  }

  function markRead(id) {
    state.read.add(id);
    saveSet(STORAGE.read, state.read);
  }

  function toggleBookmark(id) {
    state.bookmarks.has(id) ? state.bookmarks.delete(id) : state.bookmarks.add(id);
    saveSet(STORAGE.bookmarks, state.bookmarks);
    renderNews();
  }

  function isNew(item) {
    if (!state.lastVisit || !item.published_at) return false;
    const published = parseDate(item.published_at);
    const lastVisit = parseDate(state.lastVisit);
    return Boolean(published && lastVisit && published > lastVisit);
  }

  function el(tag, className = "", text = null) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== null) node.textContent = text;
    return node;
  }

  function externalLink(url, label, className = "") {
    if (!safeWebUrl(url)) return null;
    const link = el("a", className, label);
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  }

  function articleUrl(item) {
    const original = safeWebUrl(item.original_url) && !isGoogleNewsUrl(item.original_url) ? item.original_url : null;
    return [original, item.url, item.relay_url].find(safeWebUrl);
  }

  function isGoogleNewsUrl(value) {
    return safeWebUrl(value) && new URL(value).hostname === "news.google.com";
  }

  function safeWebUrl(value) {
    try {
      return ["https:", "http:"].includes(new URL(value).protocol);
    } catch {
      return false;
    }
  }

  function parseDate(value) {
    if (!value) return null;
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }

  function localDay(timeZone) {
    const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
      timeZone, year: "numeric", month: "2-digit", day: "2-digit",
    }).formatToParts(new Date()).map(({ type, value }) => [type, value]));
    return `${parts.year}-${parts.month}-${parts.day}`;
  }

  function policyDate(value, kind) {
    const date = /^\d{4}-\d\d-\d\d$/.test(value) ? parseDate(value) : null;
    if (!date) return "—";
    // The API supplies civil decision dates, so format their components without a time-zone shift.
    const weekday = new Intl.DateTimeFormat(kind === "fed" ? "en-US" : "ko-KR", { timeZone: "UTC", weekday: "short" }).format(date);
    const monthDay = kind === "fed"
      ? new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(date)
      : value.slice(5).replace("-", ".");
    return `${monthDay} (${weekday})`;
  }

  function policyDays(value, kind) {
    const diff = Date.parse(value) - Date.parse(localDay(ZONES[kind]));
    return Number.isFinite(diff) ? diff / 86400000 : null;
  }

  function formatDateTime(value) {
    return new Intl.DateTimeFormat("ko-KR", { timeZone: ZONES.bok, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(value);
  }

  function relativeTime(value) {
    const parsed = parseDate(value);
    if (!parsed) return "";
    const minutes = Math.floor((Date.now() - parsed) / 60000);
    if (minutes < 0) return "발행 시각 확인 중";
    if (minutes < 1) return "방금 전";
    if (minutes < 60) return `${minutes}분 전`;
    if (minutes < 1440) return `${Math.floor(minutes / 60)}시간 전`;
    return `${Math.floor(minutes / 1440)}일 전`;
  }

  function updateRelativeTimes() {
    for (const time of document.querySelectorAll(".article-time")) time.textContent = relativeTime(time.dateTime);
    for (const badge of document.querySelectorAll("[data-policy-date]")) {
      badge.textContent = ddayText(policyDays(badge.dataset.policyDate, badge.dataset.policyKind));
    }
  }

  function ddayText(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "공식 일정 미발표";
    const day = Number(value);
    if (day === 0) return "D-DAY";
    if (day > 0) return `D-${day}`;
    return "종료";
  }

  function loadSet(key) {
    try {
      const value = JSON.parse(localStorage.getItem(key) || "[]");
      return new Set(Array.isArray(value) ? value : []);
    } catch {
      return new Set();
    }
  }

  function saveSet(key, value) {
    localStorage.setItem(key, JSON.stringify([...value]));
  }
})();
