import {issueBuyerHandoffApi} from '@/api/user'
const local=['localhost','127.0.0.1','[::1]'].includes(window.location.hostname)
export const customerStoreRoot=new URL(import.meta.env.VITE_CUSTOMER_STORE_URL || (local?'http://127.0.0.1:36173/':'/store/'),window.location.href)
const routes={'/login':'/login','/register':'/register','/manager/store':'/shop','/manager/cart':'/cart','/manager/favorites':'/favorites','/manager/my-orders':'/orders','/manager/messages':'/messages','/manager/addresses':'/addresses','/manager/offers':'/offers','/manager/help':'/help','/manager/feedback':'/feedback','/manager/profile':'/profile','/manager/password':'/password'}
export function customerStoreUrl(path='/',query={}){const url=new URL(customerStoreRoot);const target=routes[path] || path.replace(/^\/manager\/store\/products\//,'/products/');url.pathname=url.pathname.replace(/\/$/,'')+(target==='/'?'/':target);url.search='';url.hash='';for(const[k,v]of Object.entries(query)){if(v!=null)url.searchParams.set(k,String(v))}return url.href}
export function redirectBuyerPage(route){window.location.replace(customerStoreUrl(route.path,route.query));return false}

export async function authorizeBuyerPopup(userId,popup){
  const result=await issueBuyerHandoffApi(userId)
  if(popup.closed)throw new Error('新页面已关闭，请重试')
  popup.opener=null
  popup.location.replace(customerStoreUrl('/handoff')+'#ticket='+encodeURIComponent(result.data.ticket))
}
