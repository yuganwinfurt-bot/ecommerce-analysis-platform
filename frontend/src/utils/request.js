import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'
import { apiBaseUrl } from './apiBase'
import { authSnapshot, isCurrentAuth, expireAuth, getToken, authScope } from './auth'
import { isLoginPage, loginDestination } from './authNavigation'

const service = axios.create({baseURL:apiBaseUrl,timeout:30000})
const isAuthRequest = config => /\/api\/auth\/(login|register)\/?$/.test(String(config?.url || '').split('?')[0])
function canceled() { const error = new axios.CanceledError('原会话请求已取消'); error.authHandled = true; return error }
function redirectToLogin(scope) {
  const current = router.currentRoute.value
  if (isLoginPage(current)) return
  void router.replace(loginDestination(current, scope, router)).catch(() => {})
}
function stale(config) { return !config?.detachedLogout && !isCurrentAuth(config?._authSnapshot) }
function expired(config) {
  if (!isLoginPage(router.currentRoute.value) && expireAuth(config?._authSnapshot)) {
    ElMessage.error('登录状态已失效，请重新登录')
    redirectToLogin(config._authSnapshot.scope)
  }
  return canceled()
}
service.interceptors.request.use(config => {
  if (config.detachedLogout) return config
  const snapshot = authSnapshot()
  if (!isAuthRequest(config) && (!snapshot.token || isLoginPage(router.currentRoute.value))) return Promise.reject(canceled())
  config._authSnapshot = snapshot
  config.signal = config.signal ? AbortSignal.any([config.signal,snapshot.signal]) : snapshot.signal
  if (snapshot.token) config.headers.Authorization = `Bearer ${snapshot.token}`
  return config
})
service.interceptors.response.use(response => {
  if (stale(response.config)) return Promise.reject(canceled())
  const data = response.data
  if (data.code === 200) return data
  if (data.code === 401 && !isAuthRequest(response.config)) return Promise.reject(expired(response.config))
  const error = new Error(data.message || '请求失败，请稍后重试')
  error.code = data.code; error.userMessage = error.message
  if (!response.config.silentError) { ElMessage.error(error.message); error.notified = true }
  return Promise.reject(error)
}, error => {
  if (axios.isCancel(error) || error.authHandled || stale(error.config) || error.config?.detachedLogout) return Promise.reject(canceled())
  const status = error.response?.status
  const detail = error.response?.data?.message || error.response?.data?.detail
  if (status === 401 && !isAuthRequest(error.config)) return Promise.reject(expired(error.config))
  let message = typeof detail === 'string' ? detail : status === 401 ? '账号或密码错误' : '请求失败，请稍后重试'
  if (status === 504) message = '服务器处理超时；后台同步任务可能仍在运行，请刷新进度'
  else if (!error.response) message = ['ECONNABORTED','ETIMEDOUT'].includes(error.code) ? '请求等待超时；若已提交同步，任务可能仍在运行，请刷新进度' : '网络连接中断，请检查网络后重试'
  error.message = message; error.userMessage = message
  if (!error.config?.silentError) { ElMessage.error(message); error.notified = true }
  return Promise.reject(error)
})
window.addEventListener('commerce-auth-changed', event => {
  if (event.detail.reason === 'storage' && !getToken()) redirectToLogin(authScope.value)
})
export default service
