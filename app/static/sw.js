/* 喂养本 Service Worker：只接管本站静态资源，不缓存任何页面与数据。
   静态资源用「网络优先、失败回退缓存」，避免前端更新后手机一直用旧 JS/CSS。 */
const ASSET_VERSION = '__ASSET_VERSION__';
const CACHE = 'feeding-static-' + ASSET_VERSION;
const ASSETS = [
  '/static/app.css?v=' + ASSET_VERSION,
  '/static/app.js?v=' + ASSET_VERSION,
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/apple-touch-icon.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (!url.pathname.startsWith('/static/')) return; // 页面与接口永远走网络

  // 带版本号的 JS/CSS 内容不可变，直接吃缓存；未版本化资源仍网络优先，避免发布后取到旧文件。
  if (url.searchParams.get('v')) {
    event.respondWith(
      caches.match(req).then((cached) => cached || fetch(req).then((resp) => {
        if (resp && resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE).then((cache) => cache.put(req, copy));
        }
        return resp;
      }))
    );
    return;
  }

  event.respondWith(
    fetch(req)
      .then((resp) => {
        if (resp && resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE).then((cache) => cache.put(req, copy));
        }
        return resp;
      })
      .catch(() => caches.match(req))
  );
});
