import { ElMessage } from 'element-plus'
export function isHandledRequestError(error) { return !!(error?.authHandled || error?.__CANCEL__ || error?.notified) }
export function showRequestError(error, fallback = '请求失败，请稍后重试') {
  if (isHandledRequestError(error) || error === 'cancel' || error === 'close') return
  const message = error?.userMessage || error?.message
  ElMessage.error(typeof message === 'string' && !/^Request failed with status code /.test(message) ? message : fallback)
}
