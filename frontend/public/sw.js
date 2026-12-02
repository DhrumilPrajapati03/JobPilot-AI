// JobDots service worker: shows web push notifications and opens the right page when clicked.
// It caches nothing; the app works the same with or without it.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { title: 'JobDots', body: event.data ? event.data.text() : '' }; }
  const url = typeof data.url === 'string' && data.url.startsWith('/') && !data.url.startsWith('//') ? data.url : '/';
  event.waitUntil(self.registration.showNotification(data.title || 'JobDots', {
    body: data.body || '', tag: data.tag || undefined, icon: '/favicon.svg', badge: '/favicon.svg', data: { url },
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || '/', self.location.origin).href;
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const tab = open.find(c => new URL(c.url).origin === self.location.origin);
    if (tab) { await tab.focus(); return tab.navigate ? tab.navigate(target) : undefined; }
    return self.clients.openWindow(target);
  })());
});
