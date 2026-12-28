// Offline shell only: this service worker keeps no drafts, videos, or panel data.
const CACHE = "studio-1";
const PAGE = "/static/app/offline.html";
const SHELL = [PAGE, "/static/app/offline.css", "/static/app/icon-192.png"];
const ASSETS = new Set(SHELL.slice(1));
const DOWN = new Set([502, 503, 504]);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(SHELL.map((url) => new Request(url, { cache: "reload" }))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

function networkFirst(request, fallbackPath) {
  return fetch(request)
    .then((response) =>
      DOWN.has(response.status)
        ? caches.match(fallbackPath).then((cached) => cached || response)
        : response
    )
    .catch(() => caches.match(fallbackPath));
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  if (request.mode === "navigate") {
    event.respondWith(networkFirst(request, PAGE));
    return;
  }
  const url = new URL(request.url);
  if (url.origin === self.location.origin && ASSETS.has(url.pathname)) {
    event.respondWith(networkFirst(request, url.pathname));
  }
});
