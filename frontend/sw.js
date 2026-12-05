// Service worker: makes the portal installable as a phone app and shows notifications when it is closed.
// Deliberately does NOT cache the app or any data — every screen always comes fresh from the server, so an
// update is live for everyone at once. Only a small "You're offline" page is kept for when there's no network.
const OFFLINE = "/static/offline.html";
const CACHE = "sd-offline-v1";

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll([OFFLINE, "/static/assets/icon-192.png"])).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// Opening the app with no network: show the offline page instead of the browser's error
self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return;
  e.respondWith(fetch(e.request).catch(() => caches.match(OFFLINE)));
});

// A notification arrives (app open or closed)
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { title: e.data && e.data.text() }; }
  const title = d.title || "IT Service Desk";
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    // The person is looking at the app right now: it updates by itself — just refresh the bell, no pop-up
    const looking = wins.some((w) => w.focused && w.visibilityState === "visible");
    wins.forEach((w) => w.postMessage({ type: "push", data: d }));
    if (looking && d.tag !== "test") return;
    await self.registration.showNotification(title, {
      body: d.body || "", tag: d.tag || undefined, renotify: !!d.tag,
      icon: "/static/assets/icon-192.png", badge: "/static/assets/badge-96.png",
      data: { url: d.url || "/#/notifications" },
    });
  })());
});

// Tapping the notification opens the ticket / task — in the app if it is already open
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/", self.location.origin).href;
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const w of wins) {
      if (new URL(w.url).origin === self.location.origin) {
        await w.focus();
        w.postMessage({ type: "open", url });
        return;
      }
    }
    await self.clients.openWindow(url);
  })());
});
