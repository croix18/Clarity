// Keeps Clarity working with no connection. It only ever serves Clarity's own files;
// videos are never sent to it or anywhere else.
const VERSION = "clarity-phone-1.2.0";
const FILES = [
  "./", "index.html", "styles.css", "app.js", "mp4.js", "mkv.js", "convert.js", "manifest.webmanifest",
  "icons/icon-192.png", "icons/icon-512.png", "icons/maskable-192.png", "icons/maskable-512.png",
  "icons/apple-touch-icon.png", "icons/favicon.png",
  "fonts/dm-sans-latin-400-normal.woff", "fonts/dm-sans-latin-500-normal.woff",
  "fonts/dm-sans-latin-600-normal.woff", "fonts/dm-serif-display-latin-400-normal.woff",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  e.respondWith(caches.match(e.request, { ignoreSearch: true }).then((hit) => hit || fetch(e.request)));
});
