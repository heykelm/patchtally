// Cache only a static offline notice. Never persist dashboard data or credentials.
self.addEventListener("install", (event) =>
  event.waitUntil(
    caches.open("pt-offline-1").then((cache) => cache.add("/offline.html")),
  ),
);
self.addEventListener("fetch", (event) => {
  if (
    event.request.mode === "navigate" &&
    new URL(event.request.url).pathname === "/"
  )
    event.respondWith(
      fetch(event.request).catch(() => caches.match("/offline.html")),
    );
});
