/* Service worker of MouseKinetics Studio: makes the program installable as an app on phones and desktops.
 * The phone camera page and its script are also kept, so the installed icon opens at once (and says "reconnecting"
 * instead of showing a browser error) when the computer is not reachable for a moment. Everything else goes to the network. */
"use strict";

const CACHE = "mks-phone-v1";
const SHELL = ["/telefon", "/telefon.webmanifest"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k.startsWith("mks-phone-") && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.pathname.startsWith("/api/")) return;
  const phone = url.pathname === "/telefon" || url.pathname === "/static/js/telefon.js";
  if (!phone) return;
  // newest version when the computer answers, the last one seen when it does not
  event.respondWith(
    fetch(event.request).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(url.pathname === "/telefon" ? "/telefon" : event.request, copy)); }
      return res;
    }).catch(() => caches.match(url.pathname === "/telefon" ? "/telefon" : event.request).then((hit) => hit || Response.error())),
  );
});
