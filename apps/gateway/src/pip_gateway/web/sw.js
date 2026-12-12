// Present so the page can be installed. It caches nothing: a call needs the
// house anyway, and stale code is worse than no page.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
