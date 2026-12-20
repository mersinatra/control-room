// Bump the version whenever a file in the offline shell changes.
var PREFIX = 'control-room-';
var VERSION = PREFIX + 'v6';
var FILES = ['./', './index.html', './manifest.webmanifest', './apple-touch-icon.png', './icon-192.png', './icon-512.png'];
var SHELL = FILES.map(function (file) { return new URL(file, self.registration.scope).href; });

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(VERSION).then(function (cache) {
    // A new worker must not seed its offline copy with the previous deployment's HTTP cache.
    return cache.addAll(SHELL.map(function (url) {
      return new Request(url, { cache: 'reload' });
    }));
  }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener('activate', function (e) {
  e.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (k) {
        return k.startsWith(PREFIX) && k !== VERSION;
      }).map(function (k) { return caches.delete(k); }));
    }).then(function () { return self.clients.claim(); })
  );
});

// Return the cached shell immediately, keeping the worker alive until refresh finishes.
self.addEventListener('fetch', function (e) {
  if (e.request.method !== 'GET') return;
  var url = new URL(e.request.url);
  url.search = '';
  if (SHELL.indexOf(url.href) < 0) return;

  var cache = caches.open(VERSION);
  var cached = cache.then(function (c) { return c.match(url.href); });
  var network = fetch(e.request);
  e.waitUntil(network.then(function (response) {
    if (!response.ok || response.redirected) return;
    var copy = response.clone();
    return cache.then(function (c) { return c.put(url.href, copy); });
  }).catch(function () { /* Offline or out of space. Keep the last good copy. */ }));
  e.respondWith(cached.then(function (hit) { return hit || network; }));
});
