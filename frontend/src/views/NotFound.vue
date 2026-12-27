<template>
  <div class="not-found">
    <a-card class="not-found-card">
      <div class="not-found-code">404</div>
      <h2>这一页好像走丢了</h2>
      <p>地址可能输错了，或者页面已经被移动。</p>
      <a-button type="primary" size="large" @click="goHome">← 回到首页</a-button>
    </a-card>
  </div>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()
const goHome = () => router.push('/')
</script>

<style scoped>
.not-found {
  min-height: 60vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 48px 20px;
}

.not-found-card {
  max-width: 520px;
  width: 100%;
  text-align: center;
}

.not-found-code {
  font-family: var(--font-num);
  font-size: 88px;
  font-weight: 800;
  line-height: 1;
  color: var(--color-primary);
  margin-bottom: 12px;
}

.not-found-card h2 {
  margin: 8px 0 12px;
  font-size: 24px;
}

.not-found-card p {
  color: var(--text-secondary);
  margin-bottom: 24px;
}
</style>
