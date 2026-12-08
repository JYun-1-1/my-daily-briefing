const CACHE_PREFIX = `mdb:${new URL(self.registration.scope).pathname}:`;
const SHELL_CACHE = `${CACHE_PREFIX}shell-v5`;
const DATA_CACHE = `${CACHE_PREFIX}data-v2`;
const SHELL = [
  "./",
  "./index.html",
  "./assets/styles.css?v=4",
  "./assets/app.js?v=5",
  "./manifest.webmanifest",
  "./icons/icon.svg",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
  "./icons/flag-kr.svg",
  "./icons/flag-us.svg"
];

self.addEventListener("install", (event) => {
  // An update must populate the new shell from the deployment, not the browser HTTP cache.
  const shell = SHELL.map(path => new Request(path, { cache: "reload" }));
  const data = ["./data/briefing.json", "./data/status.json"].map(path => new Request(path, { cache: "reload" }));
  event.waitUntil(Promise.all([
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(shell)),
    caches.open(DATA_CACHE).then((cache) => cache.addAll(data)),
  ]).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys
        .filter((key) => key.startsWith(CACHE_PREFIX) && ![SHELL_CACHE, DATA_CACHE].includes(key))
        .map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.includes("/data/") && url.pathname.endsWith(".json")) {
    url.search = "";
    event.respondWith(networkFirst(event.request, DATA_CACHE, null, url.href));
    return;
  }
  if (event.request.mode === "navigate") {
    event.respondWith(networkFirst(event.request, SHELL_CACHE, "./index.html"));
    return;
  }
  event.respondWith(cacheFirst(event.request));
});

async function networkFirst(request, cacheName, fallbackUrl, cacheKey = request) {
  const cache = await caches.open(cacheName);
  try {
    const response = await fetch(request, { cache: "no-store" });
    if (response.ok) {
      await cache.put(cacheKey, response.clone());
      return response;
    }
    const cached = await cache.match(cacheKey, { ignoreSearch: true });
    return cached || response;
  } catch (error) {
    const cached = await cache.match(cacheKey, { ignoreSearch: true });
    if (cached) return cached;
    if (fallbackUrl) return caches.match(fallbackUrl);
    throw error;
  }
}

async function cacheFirst(request) {
  const cached = await caches.match(request, { ignoreSearch: true });
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) {
    const cache = await caches.open(SHELL_CACHE);
    await cache.put(request, response.clone());
  }
  return response;
}

