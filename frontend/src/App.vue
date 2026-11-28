<template>
  <router-view :key="sessionViewKey" />
</template>
<script setup>
import { computed } from 'vue'
import { useUser } from '@/utils/user'
import { authScope } from '@/utils/auth'
const {userInfo} = useUser()
const sessionViewKey = computed(() => `${authScope.value}:${userInfo.value?.id || 'guest'}`)
</script>
