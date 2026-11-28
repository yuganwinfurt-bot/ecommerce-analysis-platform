import {redirectBuyerPage} from '@/utils/customerStore'
import { getToken, getUserInfo, setAuthScope, authScope } from '@/utils/auth'
import { isLoginPage, loginDestination, normalizedLoginRoute, isBuyerBusinessPath } from '@/utils/authNavigation'
import { createRouter, createWebHistory } from 'vue-router'
import { nextTick } from 'vue'

const mallScrollSelectors = ['.main-content', '.mini-content', '.m-scroll', '.page-container', '.customer-message-list', '.customer-message-detail']
function routeScrollKey(fullPath) { return `mall-scroll:${fullPath}` }
let backNavigationPending = false
let restorableBackPath = ''
let restorableBackPathTimer = null
if (typeof window !== 'undefined') {
  window.addEventListener('popstate', () => { backNavigationPending = true })
}
function clearRestorableBackPathAfterRestore(path) {
  if (typeof window === 'undefined') return
  if (restorableBackPathTimer) window.clearTimeout(restorableBackPathTimer)
  restorableBackPathTimer = window.setTimeout(() => {
    if (restorableBackPath === path) restorableBackPath = ''
    restorableBackPathTimer = null
  }, 5000)
}
export function markBackNavigation() { backNavigationPending = true }
export function isBackNavigation() { return backNavigationPending || Boolean(restorableBackPath) }
function saveMallScroll(fullPath) {
  if (typeof window === 'undefined' || !fullPath) return
  try {
    const positions = {}
    for (const selector of mallScrollSelectors) {
      document.querySelectorAll(selector).forEach((element, index) => {
        positions[`${selector}:${index}`] = [element.scrollTop, element.scrollLeft]
      })
    }
    sessionStorage.setItem(routeScrollKey(fullPath), JSON.stringify(positions))
  } catch { /* Storage can be unavailable in private browsing; navigation still works. */ }
}
export async function restoreMallScroll(fullPath, { force = false } = {}) {
  if (typeof window === 'undefined' || !fullPath) return false
  if (!force && !backNavigationPending && restorableBackPath !== fullPath) return false
  await nextTick()
  await new Promise(resolve => requestAnimationFrame(resolve))
  try {
    const positions = JSON.parse(sessionStorage.getItem(routeScrollKey(fullPath)) || '{}')
    let restored = false
    for (const selector of mallScrollSelectors) {
      document.querySelectorAll(selector).forEach((element, index) => {
        const position = positions[`${selector}:${index}`]
        if (Array.isArray(position)) {
          [element.scrollTop, element.scrollLeft] = position
          restored = true
        }
      })
    }
    return restored
  } catch { return false }
}

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  scrollBehavior(to, from, savedPosition) {
    if (savedPosition) return savedPosition
    if (to.hash) return { el: to.hash, behavior: 'smooth' }
    return { left: 0, top: 0 }
  },
  routes: [
    {path:'/',redirect:'/manager/home'},
    {path:'/mini-store/:pathMatch(.*)*',component:()=>import('@/views/StoreRedirect.vue')},
    {path:'/manager',name:'Layout',component:()=>import('@/layouts/Layout.vue'),children:[
      {path:'mall/:resource',name:'CommerceAdmin',component:()=>import('@/views/CommerceAdmin.vue')},
      {path:'home',name:'Home',component:()=>import('@/views/Home.vue')},
      {path:'platform-logs',name:'PlatformLogs',component:()=>import('@/views/PlatformLogs.vue')},
      {path:'catalog',name:'StaffCatalog',component:()=>import('@/views/StaffCatalog.vue'),meta:{productEditorOnly:true}},
      {path:'catalog/products/:id',name:'StaffCatalogProductDetail',component:()=>import('@/views/ProductDetail.vue'),props:true,meta:{productEditorOnly:true}},
      {path:'chat',name:'Chat',component:()=>import('@/views/Chat.vue')},
      {path:'history',name:'History',component:()=>import('@/views/History.vue')},
      {path:'metrics',name:'Metrics',component:()=>import('@/views/Metrics.vue')},
      {path:'products',name:'ProductList',component:()=>import('@/views/ProductList.vue')},
      {path:'product-listing/:id?',name:'ProductListingPage',component:()=>import('@/views/ProductListingPage.vue'),meta:{productEditorOnly:true}},
      {path:'products/:id',name:'ProductDetail',component:()=>import('@/views/ProductDetail.vue'),props:true},
      {path:'orders',name:'OrderList',component:()=>import('@/views/OrderList.vue')},
      {path:'after-sales',name:'AfterSaleTickets',component:()=>import('@/views/AfterSaleTickets.vue')},
      {path:'message-center',name:'StaffMessageCenter',component:()=>import('@/views/StaffMessageCenter.vue')},
      {path:'reviews',name:'ReviewList',component:()=>import('@/views/ReviewList.vue')},
      {path:'reports',name:'ReportList',component:()=>import('@/views/ReportList.vue')},
      {path:'semantic',name:'SemanticSearch',component:()=>import('@/views/SemanticSearch.vue')},
      {path:'profile',name:'Profile',component:()=>import('@/views/Profile.vue')},
      {path:'password',name:'Password',component:()=>import('@/views/Password.vue')},
      {path:'user',name:'User',component:()=>import('@/views/User.vue')},
      ...['store','cart','favorites','messages','my-orders','addresses','offers','help','feedback'].map(path=>({path,component:()=>import('@/views/StoreRedirect.vue')})),
      {path:'store/products/:id',name:'StorefrontProductDetail',component:()=>import('@/views/StoreRedirect.vue')}
    ]},
    {path:'/login',name:'Login',component:()=>import('@/views/Login.vue')},
    {path:'/register',component:()=>import('@/views/StoreRedirect.vue')},
    {path:'/switch-user',name:'SwitchAccount',component:()=>import('@/views/SwitchAccount.vue')}
  ]
})

router.beforeEach((_to, from) => {
  if (!backNavigationPending) {
    restorableBackPath = ''
    if (restorableBackPathTimer && typeof window !== 'undefined') window.clearTimeout(restorableBackPathTimer)
    restorableBackPathTimer = null
  }
  if (from.matched.length) saveMallScroll(from.fullPath)
})
router.afterEach((to, _from, failure) => {
  if (failure) { backNavigationPending = false; restorableBackPath = ''; return }
  restorableBackPath = backNavigationPending ? to.fullPath : ''
  backNavigationPending = false
  if (restorableBackPath) {
    clearRestorableBackPathAfterRestore(to.fullPath)
    void restoreMallScroll(to.fullPath)
  }
})

// 路由守卫：验证token
router.beforeEach((to) => {
  if (to.path.startsWith('/mini-store') || ['/register'].includes(to.path) || to.path==='/login' && to.query.mode==='user' || ['/manager/store','/manager/cart','/manager/favorites','/manager/messages','/manager/my-orders','/manager/addresses','/manager/offers','/manager/help','/manager/feedback'].includes(to.path) || to.path.startsWith('/manager/store/products/')) return redirectBuyerPage(to)
  const mini = to.path.startsWith('/mini-store')
  const userLogin = to.path === '/login' && to.query.mode === 'user'
  if (mini || userLogin || ['/manager/cart','/manager/favorites','/manager/messages','/manager/my-orders','/manager/addresses','/manager/offers','/manager/feedback'].includes(to.path)) setAuthScope('buyer')
  else if (to.path !== '/switch-user' && !(authScope.value === 'buyer' && isBuyerBusinessPath(to.path))) setAuthScope('staff')
  if (to.path === '/login' && !userLogin) setAuthScope('staff')
  const normalized = normalizedLoginRoute(to, authScope.value, router)
  if (normalized) return normalized
  if (to.path === '/mini-store' || to.path.startsWith('/mini-store/')) {
    const publicPage = to.path === '/mini-store' || to.path === '/mini-store/help' || (to.path.startsWith('/mini-store/products/') && getToken())
    if (!publicPage && (!getToken() || getUserInfo()?.role !== 'customer')) return loginDestination(to, 'buyer', router)
    return true
  }
  const token = getToken()
  const user = getUserInfo()

  if (to.path === '/login' || to.path === '/register' || to.path === '/switch-user') {
    return true
  } else {
    if (!token) {
      const userPaths = [
        '/manager/store',
        '/mini-store',
        '/manager/profile',
        '/manager/password',
        '/manager/cart',
        '/manager/favorites',
        '/manager/messages',
        '/manager/my-orders',
        '/manager/addresses',
        '/manager/offers',
        '/manager/help',
        '/manager/feedback'
      ]
      const isUserPath = userPaths.includes(to.path) || to.path.startsWith('/manager/store/products/')
      return loginDestination(to, isUserPath ? 'buyer' : 'staff', router)
    }
    if (to.meta.productEditorOnly && !['admin', 'user'].includes(user?.role)) {
      return user?.role === 'customer' ? '/manager/store' : '/manager/home'
    }
    if (user?.role === 'customer') {
      const allowedPaths = [
        '/manager/store',
        '/mini-store',
        '/manager/profile',
        '/manager/password',
        '/manager/cart',
        '/manager/favorites',
        '/manager/messages',
        '/manager/my-orders',
        '/manager/addresses',
        '/manager/offers',
        '/manager/help',
        '/manager/feedback'
      ]
      const allowed = allowedPaths.includes(to.path) || to.path.startsWith('/manager/store/products/')
      if (!allowed) return '/manager/store'
    }
    if (['/manager/offers', '/manager/feedback'].includes(to.path) && user?.role !== 'customer') return '/manager/store'
    if (to.path.startsWith('/manager/user') && user?.role !== 'admin') {
      return user?.role === 'customer' ? '/manager/store' : '/manager/home'
    }
    return true
  }
})

export default router
