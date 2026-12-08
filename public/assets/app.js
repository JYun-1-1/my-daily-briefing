(() => {
  "use strict";

  const STORAGE = {
    read: "mdb:v1:read",
    bookmarks: "mdb:v1:bookmarks",
    lastVisit: "mdb:v1:last-visit",
    hideRead: "mdb:v1:hide-read",
    bookmarksOnly: "mdb:v1:bookmarks-only",
  };
  const state = {
    data: null,
    read: loadSet(STORAGE.read),
    bookmarks: loadSet(STORAGE.bookmarks),
    lastVisit: localStorage.getItem(STORAGE.lastVisit),
    hideRead: localStorage.getItem(STORAGE.hideRead) === "true",
    bookmarksOnly: localStorage.getItem(STORAGE.bookmarksOnly) === "true",
    expanded: { economy: false, texans: false },
    initialCount: 8,
  };
  const $ = (selector) => document.querySelector(selector);

  document.addEventListener("DOMContentLoaded", init);

  async function init() {
    bindControls();
    updateNetworkState();
    window.addEventListener("online", updateNetworkState);
    window.addEventListener("offline", updateNetworkState);
    renderToday();
    try {
      if ("serviceWorker" in navigator) navigator.serviceWorker.register("./service-worker.js").catch(() => {});
      const response = await fetch("./data/briefing.json", { cache: "no-store" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      state.data = await response.json();
      renderAll();
      localStorage.setItem(STORAGE.lastVisit, new Date().toISOString());
    } catch (error) {
      showAlert("브리핑 데이터를 불러오지 못했습니다. 네트워크 연결 또는 수집 상태를 확인해 주세요.");
      clearSkeletons();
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
    $("#reset-read").addEventListener("click", () => {
      state.read.clear();
      saveSet(STORAGE.read, state.read);
      if (state.data) renderNews();
    });
  }

  function renderAll() {
    renderUpdateMeta();
    renderRates();
    renderSchedules();
    renderTexans();
    renderNews();
    renderSourceStatus();
    const failed = (state.data.source_status || []).filter((item) => !item.ok).length;
    if (failed) showAlert(`${failed}개 출처의 이번 수집이 실패해, 가능한 경우 직전 정상 데이터를 유지했습니다.`);
  }

  function renderToday() {
    $("#current-date").textContent = new Intl.DateTimeFormat("ko-KR", {
      timeZone: "Asia/Seoul",
      year: "numeric",
      month: "long",
      day: "numeric",
      weekday: "short",
    }).format(new Date());
  }

  function renderUpdateMeta() {
    const generated = parseDate(state.data.generated_at);
    $("#updated-at").textContent = generated
      ? `업데이트 ${formatDateTime(generated)}`
      : "업데이트 시간 없음";
    if (generated && Date.now() - generated.getTime() > 18 * 60 * 60 * 1000) {
      showAlert("마지막 정상 업데이트가 18시간 이상 지났습니다. 출처 상태를 확인해 주세요.");
    }
  }

  function renderRates() {
    const root = $("#rate-cards");
    root.replaceChildren();
    const economy = state.data.economy || {};
    root.append(rateCard(economy.bok, "bok", economy.forecasts?.kr), rateCard(economy.fed, "fed", economy.forecasts?.us));
  }

  function rateCard(data, kind, forecasts) {
    const card = el("article", `rate-card ${kind}`);
    const header = el("div", "rate-card-header");
    const flag = el("img", "country-flag");
    flag.src = kind === "bok" ? "./icons/flag-kr.svg" : "./icons/flag-us.svg";
    flag.alt = "";
    header.append(flag, el("h3", "", data?.institution || (kind === "bok" ? "한국은행" : "미국 연방준비제도")));
    card.append(header);
    if (!data) {
      card.append(el("p", "empty-state", "확인 가능한 데이터 없음"));
      if (forecasts) card.append(forecastPanel(forecasts));
      return card;
    }
    const value = el("p", "rate-value", data.rate || "—");
    const decision = el("p", "rate-decision", `${formatDateOnly(data.decision_date)} · ${data.decision || "결과 미확인"}`);
    const facts = el("ul", "rate-facts");
    facts.append(
      fact("다음 결정일", data.next_decision_date ? formatDateOnly(data.next_decision_date) : "공식 일정 미발표"),
      fact("결정일까지", ddayText(data.dday))
    );
    const source = externalLink(data.source_url, "공식 출처 확인", "rate-source");
    card.append(value, decision, facts);
    if (source) card.append(source);
    card.append(forecastPanel(forecasts, data.outlook));
    return card;
  }

  function forecastPanel(group, outlook) {
    const section = el("section", "rate-forecast");
    section.append(el("h4", "", "금리 전망"));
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
    const count = group.initial_count ?? 2;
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
      const publication = el("time", "", item.publication_date.replaceAll("-", "."));
      publication.dateTime = item.publication_date;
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

  function fact(label, value) {
    const item = el("li");
    item.append(el("span", "", label), el("strong", "", value || "—"));
    return item;
  }

  function renderSchedules() {
    const root = $("#policy-schedules");
    root.replaceChildren();
    const economy = state.data.economy || {};
    root.append(scheduleCard("한국은행 금통위", economy.bok), scheduleCard("미국 FOMC", economy.fed));
  }

  function scheduleCard(title, data) {
    const details = el("details", "schedule-card");
    const summary = el("summary");
    summary.append(el("span", "", `${title} 연간 일정`), el("small", "schedule-status", `${data?.schedule?.length || 0}회`));
    details.append(summary);
    const list = el("ul");
    const schedule = data?.schedule || [];
    if (!schedule.length) {
      list.append(el("li", "", "공식 발표 일정 없음"));
    } else {
      const nextDate = data.next_decision_date;
      schedule.forEach((meeting) => {
        const item = el("li", meeting.date === nextDate ? "next" : "");
        item.append(
          el("span", "", formatDateOnly(meeting.date)),
          el("span", "schedule-status", meeting.status || "—"),
          el("span", "schedule-result", meeting.result ? `${meeting.result}${meeting.rate ? ` · ${meeting.rate}` : ""}` : meeting.date === nextDate ? ddayText(data.dday) : "")
        );
        list.append(item);
      });
    }
    details.append(list);
    return details;
  }

  function renderTexans() {
    const data = state.data.texans;
    $("#season-label").textContent = data ? `${data.season} 시즌` : "시즌 데이터 없음";
    $("#season-record").textContent = data?.record || "—";
    const root = $("#game-cards");
    root.replaceChildren();
    if (!data) {
      root.append(el("div", "empty-state", "확인 가능한 경기 데이터 없음"));
      return;
    }
    root.append(gameCard("LAST GAME", data.last_game, true), gameCard("NEXT GAME", data.next_game, false));
  }

  function gameCard(label, game, isLast) {
    const card = el("article", "game-card");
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
    if (safeImageUrl(game.opponent_logo)) {
      const image = document.createElement("img");
      image.className = "opponent-logo";
      image.src = game.opponent_logo;
      image.alt = `${game.opponent_name || game.opponent} 로고`;
      image.addEventListener("error", () => image.replaceWith(el("span", "logo-fallback", game.opponent || "NFL")), { once: true });
      matchup.append(image);
    } else {
      matchup.append(el("span", "logo-fallback", game.opponent || "NFL"));
    }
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
      card.append(score, el("p", "game-status", result.filter(Boolean).join(" · ")));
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
    const forecastDuplicates = new Set(section === "economy" ? state.data.economy?.forecast_news_duplicates : []);
    const filtered = allItems.filter((item) => {
      if (!state.bookmarksOnly && !state.bookmarks.has(item.id) && forecastDuplicates.has(item.id)) return false;
      if (state.hideRead && state.read.has(item.id)) return false;
      if (state.bookmarksOnly && !state.bookmarks.has(item.id)) return false;
      return true;
    });
    const visible = state.expanded[section] ? filtered : filtered.slice(0, state.initialCount);
    root.replaceChildren();
    if (!visible.length) {
      const message = state.bookmarksOnly ? "북마크한 기사가 없습니다." : state.hideRead ? "표시할 읽지 않은 기사가 없습니다." : "확인 가능한 뉴스가 없습니다.";
      root.append(el("div", "empty-state", message));
    } else {
      visible.forEach((item) => root.append(newsCard(item)));
    }
    countNode.textContent = `${visible.length} / ${filtered.length}건`;
    moreButton.hidden = filtered.length <= state.initialCount;
    moreButton.textContent = state.expanded[section]
      ? "접기"
      : section === "economy" ? `경제 뉴스 ${filtered.length - state.initialCount}건 더 보기` : `Texans 뉴스 ${filtered.length - state.initialCount}건 더 보기`;
  }

  function newsCard(item) {
    const read = state.read.has(item.id);
    const bookmarked = state.bookmarks.has(item.id);
    const card = el("article", `news-card${read ? " is-read" : ""}`);
    const body = el("div");
    const meta = el("div", "news-meta");
    meta.append(el("span", "category-chip", item.category || "뉴스"));
    if (isNew(item)) meta.append(el("span", "new-chip", "NEW"));
    if (item.official) meta.append(el("span", "official-label", "공식"));
    meta.append(el("span", "", item.source || "출처 미확인"));
    if (item.published_at) meta.append(el("time", "", relativeTime(item.published_at)));
    const title = el("h3");
    const url = articleUrl(item);
    const link = externalLink(url, item.title || "제목 없음");
    if (link) {
      link.addEventListener("click", () => {
        markRead(item.id);
        card.classList.add("is-read");
        if (state.hideRead) setTimeout(renderNews, 0);
      });
      title.append(link);
    } else {
      title.textContent = item.title || "제목 없음";
    }
    body.append(meta, title);
    if (item.summary) body.append(el("p", "news-summary", item.summary));
    const byline = [item.author ? `작성 ${item.author}` : null, isGoogleNewsUrl(url) ? "Google News 경유" : null].filter(Boolean).join(" · ");
    if (byline) body.append(el("p", "news-byline", byline));
    const bookmark = el("button", "bookmark-button", bookmarked ? "★" : "☆");
    bookmark.type = "button";
    bookmark.setAttribute("aria-label", bookmarked ? "북마크 해제" : "북마크 저장");
    bookmark.setAttribute("aria-pressed", String(bookmarked));
    bookmark.addEventListener("click", () => toggleBookmark(item.id));
    card.append(body, bookmark);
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

  function updateNetworkState() {
    $("#network-banner").hidden = navigator.onLine;
  }

  function showAlert(message) {
    const alert = $("#data-alert");
    alert.textContent = message;
    alert.hidden = false;
  }

  function clearSkeletons() {
    $("#rate-cards").replaceChildren(rateCard(null, "bok"), rateCard(null, "fed"));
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

  function safeImageUrl(value) {
    try {
      return new URL(value).protocol === "https:";
    } catch {
      return false;
    }
  }

  function parseDate(value) {
    if (!value) return null;
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }

  function formatDateOnly(value) {
    const parsed = parseDate(value);
    return parsed ? new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", year: "numeric", month: "short", day: "numeric" }).format(parsed) : "—";
  }

  function formatDateTime(value) {
    return new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }).format(value);
  }

  function relativeTime(value) {
    const parsed = parseDate(value);
    if (!parsed) return "";
    const diffHours = Math.round((parsed.getTime() - Date.now()) / 3600000);
    const rtf = new Intl.RelativeTimeFormat("ko", { numeric: "auto" });
    if (Math.abs(diffHours) < 24) return rtf.format(diffHours, "hour");
    return rtf.format(Math.round(diffHours / 24), "day");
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

