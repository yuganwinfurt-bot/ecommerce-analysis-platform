import assert from 'node:assert/strict'
import test from 'node:test'
import {
  applicationStatusLabel, canConfirmExchangeReceived, canSubmitReturnShipment,
  canSubmitExchangeShipment, canShipOrder, completionBlockedReason, isAfterSaleClosed,
  orderStatusLabel, serviceTypeTone, returnShipmentLabel, returnTrackingLabel,
  staffApplicationStatusLabel, staffOrderStatusLabel, completionActionLabel,
  afterSaleProgressSteps, refundProgressLabel
} from '../src/utils/afterSale.js'

test('退货状态覆盖原订单的已发货，并按寄回物流推进', () => {
  const application = { service_type: 'return', status: 'approved', return_shipped: false }
  const order = { status: 'shipped', after_sale: application }
  assert.equal(orderStatusLabel(order), '等待买家寄回')
  assert.equal(canSubmitReturnShipment(application), true)
  assert.ok(completionBlockedReason(application))
  Object.assign(application, { return_shipped: true, return_tracking_no: 'RETURN-001' })
  assert.equal(orderStatusLabel(order), '待商家收货并退款')
  assert.equal(completionBlockedReason(application), '')
  assert.equal(canSubmitExchangeShipment(application), false)
  assert.equal(canShipOrder(order), false)
  application.return_tracking_no = null
  assert.equal(canSubmitReturnShipment(application), true, '旧数据已寄回但缺少物流单号时允许补填')
})

test('换货发货不能直接结束，买家收货后才允许商家完成', () => {
  const application = { service_type: 'exchange', status: 'approved', return_shipped: true, return_tracking_no: 'RETURN-1', order_status: 'completed' }
  assert.equal(canSubmitExchangeShipment(application), true)
  Object.assign(application, { exchange_tracking_no: 'EXCHANGE-1', order_status: 'shipped' })
  assert.equal(canSubmitExchangeShipment(application), false)
  assert.equal(canConfirmExchangeReceived(application), true)
  assert.match(completionBlockedReason(application), /确认收到/)
  application.order_status = 'completed'
  assert.equal(canConfirmExchangeReceived(application), false)
  assert.equal(completionBlockedReason(application), '')
  assert.equal(applicationStatusLabel(application), '已收换货，待售后完成')
  application.status = 'completed'
  assert.equal(applicationStatusLabel(application), '换货处理已登记完成')
  assert.equal(isAfterSaleClosed(application), true)
  application.order_status = 'shipped'
  assert.equal(canConfirmExchangeReceived(application), true, '兼容旧数据：售后提前结束但换货还未收货')
})

test('售后完成仅表示后台登记，不伪称退款已到账', () => {
  for (const [kind, result, tone] of [['refund', '售后处理已登记完成', 'danger'], ['return', '售后处理已登记完成', 'warning'], ['exchange', '换货处理已登记完成', 'warning']]) {
    const application = { service_type: kind, status: 'completed' }
    assert.equal(orderStatusLabel({ status: 'completed', after_sale: application }), result)
    assert.equal(serviceTypeTone(kind), tone)
    assert.ok(completionBlockedReason(application))
  }
  const rejected = { service_type: 'refund', status: 'rejected' }
  assert.equal(orderStatusLabel({ status: 'completed', after_sale: rejected }), '售后已拒绝')
  assert.equal(isAfterSaleClosed(rejected), true)
  assert.equal(canSubmitReturnShipment(rejected), false)
  assert.equal(returnTrackingLabel({ service_type: 'return', status: 'completed' }), '历史记录未留存')
  assert.equal(returnShipmentLabel({ service_type: 'return', status: 'completed' }), '历史寄回信息未留存')
  assert.equal(refundProgressLabel({ service_type: 'refund', status: 'completed' }), '后台已登记售后处理完成；实际到账需以支付渠道记录为准')
  assert.equal(refundProgressLabel({ service_type: 'refund', status: 'approved' }), '申请已同意；当前系统未接入支付退款，尚无实际退款确认')
  assert.equal(completionActionLabel({ service_type: 'refund', status: 'approved' }), '记录退款处理完成')
  assert.deepEqual(afterSaleProgressSteps({ service_type: 'refund', status: 'pending' }).map(step => step.state), ['done','current','waiting','waiting'])
  const rejectedSteps = afterSaleProgressSteps({ service_type: 'refund', status: 'rejected' })
  assert.deepEqual(rejectedSteps.map(step => step.state), ['done','done','skipped','done'])
  assert.equal(rejectedSteps[2].label, '未进入退款处理')
})

test('商家待办使用商家视角，买家状态保留等待商家的说明', () => {
  const application = { service_type: 'return', status: 'approved', return_shipped: true, return_tracking_no: 'RETURN-1' }
  assert.equal(applicationStatusLabel(application), '待商家收货并退款')
  assert.equal(staffApplicationStatusLabel(application), '待你收货并退款')
  assert.equal(staffOrderStatusLabel({ status: 'shipped', after_sale: application }), '待你收货并退款')
  assert.equal(completionActionLabel(application), '记录退货退款处理完成')
  application.service_type = 'refund'
  assert.equal(staffApplicationStatusLabel(application), '待你退款')
  application.service_type = 'exchange'
  assert.equal(staffApplicationStatusLabel(application), '待你寄出换货商品')
})
