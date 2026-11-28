import { ref } from 'vue'

const OVERRIDE = 'sessionAuthOverride'
const BUYER_TOKEN = 'commerce.buyer.token'
const BUYER_USER = 'commerce.buyer.user'
const SCOPE = 'commerce.auth-scope'
function parse(storage, key) { try { return JSON.parse(storage.getItem(key) || 'null') } catch { return null } }
function legacyUser() { return parse(sessionStorage.getItem(OVERRIDE) === '1' ? sessionStorage : localStorage, 'userInfo') }
function initialScope() {
  const url = new URL(window.location.href)
  if (url.pathname.startsWith('/mini-store') || url.pathname.endsWith('/login') && url.searchParams.get('mode') === 'user') return 'buyer'
  return sessionStorage.getItem(SCOPE) === 'buyer' || legacyUser()?.role === 'customer' ? 'buyer' : 'staff'
}
export const authScope = ref(initialScope())
const versions = {buyer: 0, staff: 0}
const controllers = {buyer: new AbortController(), staff: new AbortController()}
function invalidate(scope) {
  versions[scope] += 1
  controllers[scope].abort()
  controllers[scope] = new AbortController()
}
function changed(reason) { window.dispatchEvent(new CustomEvent('commerce-auth-changed', {detail: {scope: authScope.value, reason}})) }
function migrateBuyer() {
  if (sessionStorage.getItem('commerce.buyer.migrated') === '1') return
  sessionStorage.setItem('commerce.buyer.migrated', '1')
  if (sessionStorage.getItem(BUYER_TOKEN)) return
  for (const storage of [sessionStorage, localStorage]) {
    const user = parse(storage, 'userInfo')
    const token = storage.getItem('token')
    if (user?.role !== 'customer' || !token) continue
    sessionStorage.setItem(BUYER_TOKEN, token)
    sessionStorage.setItem(BUYER_USER, JSON.stringify(user))
    storage.removeItem('token'); storage.removeItem('userInfo')
    if (storage === sessionStorage) sessionStorage.removeItem(OVERRIDE)
    break
  }
}
function storageFor(scope) {
  if (scope === 'buyer') { migrateBuyer(); return sessionStorage }
  return sessionStorage.getItem(OVERRIDE) === '1' ? sessionStorage : localStorage
}
function tokenFor(scope) { return storageFor(scope).getItem(scope === 'buyer' ? BUYER_TOKEN : 'token') }
export function setAuthScope(scope) {
  if (!['buyer','staff'].includes(scope) || authScope.value === scope) return
  invalidate(authScope.value)
  authScope.value = scope
  sessionStorage.setItem(SCOPE, scope)
  changed('scope')
}
export function beginSessionAuthOverride() { invalidate(authScope.value); sessionStorage.setItem(OVERRIDE, '1'); changed('scope') }
export function getToken() { return tokenFor(authScope.value) }
export function getUserInfo() {
  const scope = authScope.value
  const user = parse(storageFor(scope), scope === 'buyer' ? BUYER_USER : 'userInfo')
  return user && (scope === 'buyer' ? user.role === 'customer' : ['admin','user'].includes(user.role)) ? user : null
}
export function setToken(token) {
  const scope = authScope.value
  if (tokenFor(scope) !== token) invalidate(scope)
  storageFor(scope).setItem(scope === 'buyer' ? BUYER_TOKEN : 'token', token)
}
export function setUserInfo(user) { storageFor(authScope.value).setItem(authScope.value === 'buyer' ? BUYER_USER : 'userInfo', JSON.stringify(user)); changed('identity') }
export function removeToken() { storageFor(authScope.value).removeItem(authScope.value === 'buyer' ? BUYER_TOKEN : 'token') }
export function removeUserInfo() { storageFor(authScope.value).removeItem(authScope.value === 'buyer' ? BUYER_USER : 'userInfo') }
export function authSnapshot() { const scope = authScope.value; return {scope, version: versions[scope], token: tokenFor(scope), signal: controllers[scope].signal} }
export function isCurrentAuth(snapshot) { return !!snapshot && snapshot.scope === authScope.value && snapshot.version === versions[snapshot.scope] && snapshot.token === tokenFor(snapshot.scope) }
export function logout(reason = 'logout') { invalidate(authScope.value); removeToken(); removeUserInfo(); changed(reason) }
export function expireAuth(snapshot) { if (!snapshot?.token || !isCurrentAuth(snapshot)) return false; logout('expired'); return true }
window.addEventListener('storage', event => {
  if (authScope.value !== 'staff' || !['token','userInfo',null].includes(event.key) || event.storageArea !== localStorage) return
  invalidate('staff'); changed('storage')
})
