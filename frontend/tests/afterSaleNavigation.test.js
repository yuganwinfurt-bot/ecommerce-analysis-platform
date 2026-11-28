import test from 'node:test'
import assert from 'node:assert/strict'
import {
  afterSaleContextQuery,
  afterSaleNavigationContext,
  hasExpectedAfterSaleBack,
  safeSupportTicketUrl,
} from '../src/utils/afterSaleNavigation.js'

test('order-origin context only preserves allowlisted order state and after-sale id', () => {
  const route = {
    path: '/manager/messages',
    query: {
      source: 'orders',
      orderStatus: 'shipped',
      returnUrl: 'https://example.invalid/steal',
    },
  }

  assert.deepEqual(afterSaleNavigationContext(route), {
    source: 'orders',
    orderStatus: 'shipped',
    ticketId: null,
  })
  assert.deepEqual(afterSaleContextQuery(route, 7, {
    view: 'progress',
    via: 'progress',
    returnUrl: 'https://example.invalid/steal',
  }), {
    afterSaleId: '7',
    source: 'orders',
    orderStatus: 'shipped',
    view: 'progress',
    via: 'progress',
  })
})

test('invalid source and invalid ids fall back safely', () => {
  assert.equal(afterSaleNavigationContext({ query: { source: 'https://example.invalid' } }).source, 'inbox')
  assert.deepEqual(afterSaleContextQuery({ query: {} }, 0), {})
  assert.equal(afterSaleNavigationContext({ query: { source: 'ticket', ticketId: '0' } }).source, 'inbox')
})

test('back navigation accepts only same-origin expected destinations', () => {
  const oldWindow = globalThis.window
  globalThis.window = {
    location: { origin: 'http://127.0.0.1:35173' },
    history: { state: { back: '/manager/my-orders?status=shipped' } },
  }
  try {
    assert.equal(hasExpectedAfterSaleBack({
      path: '/manager/messages',
      query: { source: 'orders', orderStatus: 'shipped', afterSaleId: '7' },
    }, 'orders'), true)
    globalThis.window.history.state.back = 'https://example.invalid/manager/my-orders'
    assert.equal(hasExpectedAfterSaleBack({
      path: '/manager/messages',
      query: { source: 'orders', afterSaleId: '7' },
    }, 'orders'), false)
  } finally {
    if (oldWindow === undefined) delete globalThis.window
    else globalThis.window = oldWindow
  }
})

test('ticket URL uses a numeric local route instead of an arbitrary return URL', () => {
  const oldWindow = globalThis.window
  globalThis.window = {
    location: { hostname: '127.0.0.1', href: 'http://127.0.0.1:35173/manager/messages' },
  }
  try {
    assert.equal(safeSupportTicketUrl(11), 'http://127.0.0.1:3300/tickets/11')
    assert.equal(safeSupportTicketUrl('javascript:alert(1)'), null)
  } finally {
    if (oldWindow === undefined) delete globalThis.window
    else globalThis.window = oldWindow
  }
})
