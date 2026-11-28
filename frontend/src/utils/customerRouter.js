import { useRoute, useRouter } from 'vue-router'
import { markBackNavigation } from '@/router'
import { loginDestination } from './authNavigation'
import { safeBackTarget } from './navigationGuard.mjs'

export function isSafeBackPath(router, back) {
  if (typeof window === 'undefined') return false
  return !!safeBackTarget(back, {
    origin: window.location.origin,
    currentPath: window.location.pathname + window.location.search,
    allowsPath: pathname => /^\/support\/tickets\/[1-9]\d*$/.test(pathname) || router.resolve(pathname).matched.length > 0,
  })
}

export function useCustomerRouter() {
  const route = useRoute(), router = useRouter()
  function destination(target) {
    if (!route.path.startsWith('/mini-store')) return target
    const resolved = router.resolve(target)
    let path = resolved.path
    const paths = { '/manager/store':'/mini-store', '/manager/cart':'/mini-store/cart',
      '/manager/my-orders':'/mini-store/orders', '/manager/addresses':'/mini-store/addresses',
      '/manager/favorites':'/mini-store/favorites', '/manager/messages':'/mini-store/messages',
      '/manager/profile':'/mini-store/profile', '/manager/password':'/mini-store/password',
      '/manager/offers':'/mini-store/offers', '/manager/feedback':'/mini-store/feedback',
      '/manager/help':'/mini-store/help' }
    if (path === '/login') return loginDestination(route, 'buyer', router)
    path = paths[path] || path.replace(/^\/manager\/store\/products\//, '/mini-store/products/')
    return {path, query:resolved.query, hash:resolved.hash}
  }
  function back(fallback = '/mini-store') {
    if (isSafeBackPath(router, window.history.state?.back)) {
      markBackNavigation()
      return router.back()
    }
    return router.replace(destination(fallback))
  }
  return { push: target => router.push(destination(target)),
    replace: target => router.replace(destination(target)),
    resolve: target => router.resolve(destination(target)), back,
    canGoBack: () => isSafeBackPath(router, window.history.state?.back) }
}
