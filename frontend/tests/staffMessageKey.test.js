import assert from 'node:assert/strict'
import test from 'node:test'
import { staffMessageKey } from '../src/utils/staffMessageKey.js'

test('不同消息来源即使数据库主键相同也使用不同列表键', () => {
  const inboxEvent = { id: 8, event_type: 'after_sale_request' }
  const reviewReply = { id: 'review-reply-8', notification_id: 8, event_type: 'review_reply' }
  assert.notEqual(staffMessageKey(inboxEvent), staffMessageKey(reviewReply))
  assert.equal(staffMessageKey(inboxEvent), 'inbox-event:8')
  assert.equal(staffMessageKey(reviewReply), 'review-reply:8')
})
