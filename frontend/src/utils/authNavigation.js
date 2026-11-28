import { safeBackTarget } from './navigationGuard.mjs'

const buyerPaths = new Set(['/manager/store','/manager/cart','/manager/favorites','/manager/messages','/manager/my-orders','/manager/addresses','/manager/offers','/manager/help','/manager/feedback','/manager/profile','/manager/password'])
export function isLoginPage(route) { return ['/login','/register','/switch-user'].includes(route.path || route.pathname) || (route.path || route.pathname) === '/mini-store' && (route.query?.tab || route.searchParams?.get('tab')) === 'login' }
export function isBuyerBusinessPath(path) { return path.startsWith('/mini-store') || buyerPaths.has(path) || /^\/manager\/store\/products\/[^/]+$/.test(path) }
export function safeLoginNext(candidate, scope = 'buyer', router) {
  const seen = new Set()
  for (let depth = 0; depth < 16; depth++) {
    if (typeof candidate !== 'string' || candidate.length > 32768 || !candidate.startsWith('/') || candidate.startsWith('//') || /[\\\x00-\x1f]/.test(candidate)) return null
    let url
    try { url = new URL(candidate, window.location.origin) } catch { return null }
    if (url.origin !== window.location.origin || seen.has(url.href)) return null
    seen.add(url.href)
    if (isLoginPage(url)) { candidate = url.searchParams.get('next') || url.searchParams.get('redirect'); continue }
    url.searchParams.delete('next'); url.searchParams.delete('redirect')
    return safeBackTarget(url.pathname + url.search + url.hash, {
      origin: window.location.origin, currentPath: '/__auth_validation__',
      allowsPath: pathname => (scope === 'buyer' ? isBuyerBusinessPath(pathname) : pathname.startsWith('/manager/')) && (!router || router.resolve(pathname).matched.length > 0),
    })
  }
  return null
}
export function loginDestination(route, scope, router) {
  const next = safeLoginNext(isLoginPage(route) ? route.query?.next || route.query?.redirect : route.fullPath, scope, router)
  if (route.path.startsWith('/mini-store')) return {path:'/mini-store',query:{tab:'login',...(next ? {next} : {})}}
  return {path:'/login',query:{...(scope === 'buyer' ? {mode:'user'} : {}),...(next ? {redirect:next} : {})}}
}
export function normalizedLoginRoute(route, scope, router) {
  if (!isLoginPage(route) || route.path === '/switch-user' || route.path === '/register') return null
  const clean = loginDestination(route, scope, router)
  if (route.query.isolated === '1') clean.query.isolated = '1'
  return router.resolve(clean).fullPath === route.fullPath ? null : clean
}
