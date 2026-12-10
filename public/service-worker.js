const SCOPE = new URL(self.registration.scope);
const CACHE_PREFIX = `mdb:${SCOPE.pathname}:`;
const SHELL_CACHE = `${CACHE_PREFIX}shell-v7`;
const DATA_CACHE = `${CACHE_PREFIX}data-v2`;
const SHELL = [
  "./", "./index.html", "./assets/magazine.css", "./assets/magazine.js",
  "./manifest.webmanifest", "./icons/icon.svg?v=2", "./icons/icon-192.png?v=2",
  "./icons/icon-512.png?v=2", "./icons/flag-kr.svg", "./icons/flag-us.svg",
];
const DATA_PATHS = new Set(["briefing", "status"].map((name) => new URL(`./data/${name}.json`, SCOPE).pathname));

self.addEventListener("install", (event) => {
  const files = SHELL.map((path) => new Request(new URL(path, SCOPE), { cache: "reload" }));
  event.waitUntil(caches.open(SHELL_CACHE).then((cache) => cache.addAll(files)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys
        .filter((key) => key.startsWith(CACHE_PREFIX) && ![SHELL_CACHE, DATA_CACHE].includes(key))
        .map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== SCOPE.origin || !url.pathname.startsWith(SCOPE.pathname)) return;
  if (DATA_PATHS.has(url.pathname)) {
    event.respondWith(briefingFirst(event.request, url.pathname));
  } else if (event.request.mode === "navigate") {
    event.respondWith(pageFirst(event.request));
  } else {
    event.respondWith(shellFirst(event.request));
  }
});

async function briefingFirst(request, pathname) {
  const cache = await caches.open(DATA_CACHE);
  const key = new URL(pathname, SCOPE);
  try {
    const response = await fetch(request, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.clone().json();
    const briefing = pathname.endsWith("/briefing.json");
    if (data?.schema_version !== 1 ||
        (briefing && !(Array.isArray(data.news?.economy) && Array.isArray(data.news?.texans)))) {
      throw new Error("Invalid briefing JSON");
    }
    const prior = await cache.match(key);
    const stored = await prior?.json().catch(() => null);
    if (stored?.generated_at && (!data.generated_at || Date.parse(data.generated_at) < Date.parse(stored.generated_at))) {
      throw new Error("Older server snapshot");
    }
    await cache.put(key, response.clone()).catch(() => {});
    return response;
  } catch {
    const cached = await cache.match(key);
    if (!cached) return new Response(null, { status: 503 });
    return new Response(cached.body, {
      headers: { "Content-Type": "application/json; charset=utf-8", "X-Briefing-Cache": "fallback" },
    });
  }
}

async function pageFirst(request) {
  try {
    const response = await fetch(request, { cache: "no-store" });
    if (response.ok) return response;
  } catch { /* Use the installed app shell offline. */ }
  return (await caches.open(SHELL_CACHE)).match(new URL("./index.html", SCOPE));
}

async function shellFirst(request) {
  const cache = await caches.open(SHELL_CACHE);
  return (await cache.match(request)) || fetch(request);
}
