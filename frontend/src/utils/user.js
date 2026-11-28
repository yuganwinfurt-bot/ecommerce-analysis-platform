// 仅供页面  setup 函数使用
import { ref } from 'vue'
import { getUserInfo, setToken, setUserInfo, setAuthScope } from './auth'

const userInfo = ref(getUserInfo())
window.addEventListener('commerce-auth-changed', () => { userInfo.value = getUserInfo() }) // 响应式对象 可以随时更新最新的值

export function useUser() {
  function saveLoginData(data) {
    setAuthScope(data.user.role === 'customer' ? 'buyer' : 'staff')
    setToken(data.token)
    setUserInfo(data.user)
    userInfo.value = data.user
  }

  function updateUser(user) {
    setUserInfo(user)
    userInfo.value = user
  }

  function reloadUser() {
    userInfo.value = getUserInfo()
  }

  return {
    userInfo,
    saveLoginData,
    updateUser,
    reloadUser
  }
}
