self.addEventListener('push', (event) => {
  const id = event.data?.json()?.id;
  if (!/^[0-9a-f]{32}$/.test(id)) return;
  event.waitUntil(self.registration.showNotification('你有一条新消息', { tag: id, data: id }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = new URL(self.registration.scope);
  url.hash = '/personal/me/chat?message=' + event.notification.data;
  event.waitUntil(self.clients.openWindow(url.href));
});
