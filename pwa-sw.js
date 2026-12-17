// DondeVer PWA Service Worker — cache de assets estáticos
// OJO: este nombre tiene que subir en CADA despliegue que toque static/.
//
// La estrategia de abajo es cache-first para estáticos, así que un visitante
// que vuelve se queda con el CSS y el JS viejos hasta que este nombre cambia
// y el bloque de 'activate' borra la caché anterior.
//
// En un experimento A/B eso no es una molestia, es un falseo: la rama B
// recibiría la hoja de estilos de la rama A y mediríamos dos veces lo mismo.
// Debe ir sincronizado con ab.VERSION_ESTATICOS.
const CACHE_NAME = 'dondever-v3';
const STATIC_ASSETS = [
  '/static/logo.png',
  '/static/icon-192.png',
  '/static/icon-512.png',
  '/static/logo-dondever-sm.png',
];

// Install: pre-cache static assets
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS))
  );
  self.skipWaiting();
});

// Activate: clean old caches
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

// Fetch: network-first for HTML, cache-first for static assets
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);

  // Skip non-GET and cross-origin
  if (event.request.method !== 'GET' || url.origin !== self.location.origin) return;

  // Static assets: cache-first
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(event.request).then((cached) => cached || fetch(event.request).then((resp) => {
        const clone = resp.clone();
        caches.open(CACHE_NAME).then((c) => c.put(event.request, clone));
        return resp;
      }))
    );
    return;
  }

  // Everything else: network-first (don't cache HTML — always fresh data)
  event.respondWith(fetch(event.request).catch(() => caches.match(event.request)));
});
