const ORDER_STATUSES = new Set(['all', 'unpaid', 'paid', 'shipped', 'review', 'completed', 'after_sale'])
const SOURCES = new Set(['orders', 'inbox', 'ticket'])

export function afterSaleNavigationContext(route) {
  const source = SOURCES.has(String(route?.query?.source)) ? String(route.query.source) : 'inbox'
  const orderStatus = ORDER_STATUSES.has(String(route?.query?.orderStatus)) ? String(route.query.orderStatus) : 'all'
  const parsedTicketId = Number(route?.query?.ticketId)
  const ticketId = Number.isSafeInteger(parsedTicketId) && parsedTicketId > 0 ? parsedTicketId : null
  return {
    source: source === 'ticket' && ticketId ? 'ticket' : source === 'orders' ? 'orders' : 'inbox',
    orderStatus,
    ticketId: source === 'ticket' ? ticketId : null,
  }
}

export function afterSaleContextQuery(route, afterSaleId, extras = {}) {
  const id = Number(afterSaleId)
  if (!Number.isSafeInteger(id) || id <= 0) return {}
  const context = afterSaleNavigationContext(route)
  const query = { afterSaleId: String(id), source: context.source }
  if (context.source === 'orders') query.orderStatus = context.orderStatus
  if (context.source === 'ticket' && context.ticketId) query.ticketId = String(context.ticketId)
  if (extras.view === 'progress') query.view = 'progress'
  if (extras.via === 'progress') query.via = 'progress'
  return query
}

function parseHistoryBack() {
  if (typeof window === 'undefined') return null
  const back = window.history.state?.back
  if (typeof back !== 'string' || !back) return null
  try {
    const url = new URL(back, window.location.origin)
    if (url.origin !== window.location.origin) return null
    return url
  } catch {
    return null
  }
}

export function hasExpectedAfterSaleBack(route, destination) {
  const url = parseHistoryBack()
  if (!url) return false
  const context = afterSaleNavigationContext(route)
  const params = url.searchParams
  if (destination === 'progress') {
    return url.pathname === route.path && Number(params.get('afterSaleId')) === Number(route.query.afterSaleId) && params.get('view') === 'progress'
  }
  if (destination === 'orders') {
    return url.pathname === (route.path.startsWith('/mini-store') ? '/mini-store/orders' : '/manager/my-orders')
  }
  if (destination === 'inbox') {
    return url.pathname === route.path && !params.has('afterSaleId') && !params.has('conversationId') && params.get('tab') !== 'support'
  }
  if (destination === 'ticket') {
    return context.source === 'ticket' && Boolean(context.ticketId)
  }
  return false
}

export function safeSupportTicketUrl(ticketId) {
  const id = Number(ticketId)
  if (typeof window === 'undefined' || !Number.isSafeInteger(id) || id <= 0) return null
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname)
  const fallback = local ? 'http://127.0.0.1:3300/tickets' : '/support/tickets'
  let base
  try { base = new URL(import.meta.env?.VITE_CUSTOMER_SERVICE_URL || fallback, window.location.href) }
  catch { return null }
  if (!['http:', 'https:'].includes(base.protocol)) return null
  const normalizedPath = base.pathname.replace(/\/+$/, '')
  base.pathname = `${normalizedPath}/${id}`
  base.search = ''
  base.hash = ''
  return base.toString()
}
