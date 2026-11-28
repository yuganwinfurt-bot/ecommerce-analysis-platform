export function staffMessageKey(event) {
  return event.notification_id != null
    ? `review-reply:${event.notification_id}`
    : `inbox-event:${event.id}`
}
