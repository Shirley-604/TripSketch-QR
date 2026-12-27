<template>
  <a-config-provider :theme="theme">
    <a-layout class="app-shell">
      <header class="app-header">
        <div class="header-inner">
          <router-link to="/" class="app-brand">
            <span class="brand-mark" aria-hidden="true">旅</span>
            <span>旅绘 TripSketch</span>
          </router-link>
          <nav class="app-nav" aria-label="主导航">
            <router-link to="/">首页</router-link>
            <router-link to="/recommendations">挑选地点</router-link>
            <router-link to="/result">行程规划</router-link>
          </nav>
        </div>
      </header>
      <a-layout-content>
        <div v-if="DEMO_MODE" class="demo-banner">{{ LOCAL_DEMO ? '离线演示 · 可体验上海和北京，路线与费用为估算值。' : '演示模式 · 行程由本地规则生成，已启用的在线服务会联网。' }}</div>
        <router-view />
      </a-layout-content>
    </a-layout>
  </a-config-provider>
</template>

<script setup lang="ts">
import { ConfigProvider as AConfigProvider } from "ant-design-vue";
import type { ThemeConfig } from "ant-design-vue/es/config-provider/context";
import { DEMO_MODE } from "@/services/demo";
import { LOCAL_DEMO } from "@/services/api";

const theme: ThemeConfig = {
  token: {
    colorPrimary: "#2563EB",
    colorPrimaryHover: "#1D4ED8",
    colorPrimaryActive: "#1D4ED8",
    colorPrimaryBg: "#EFF6FF",
    colorBgLayout: "#F7F8FA",
    colorBgContainer: "#FFFFFF",
    colorText: "#111827",
    colorTextSecondary: "#4B5563",
    colorTextTertiary: "#6B7280",
    colorBorder: "#D1D5DB",
    colorBorderSecondary: "#E5E7EB",
    colorSuccess: "#0F766E",
    colorWarning: "#B45309",
    colorError: "#DC2626",
    fontFamily: "var(--font-sans)",
    borderRadius: 8,
    borderRadiusLG: 16,
    controlHeight: 36,
  },
  components: {
    Card: { borderRadiusLG: 12 },
  },
};
</script>

<style scoped>
.app-shell { min-height: 100vh; background: var(--bg-canvas); }
.app-header {
  position: sticky;
  top: 0;
  z-index: 10;
  box-sizing: border-box;
  height: 64px;
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border-subtle);
}

.header-inner {
  max-width: 1360px;
  height: 100%;
  margin: auto;
  padding-inline: 24px;
  display: flex;
  align-items: stretch;
  gap: 32px;
}

.app-brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--text-primary);
  font-size: 18px;
  font-weight: 700;
  white-space: nowrap;
}

.brand-mark {
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  border-radius: var(--radius-control);
  background: var(--color-primary-soft);
  color: var(--color-primary);
}

.app-nav { display: flex; flex: 1; gap: 24px; }
.app-nav a {
  display: flex;
  align-items: center;
  border-bottom: 2px solid transparent;
  color: var(--text-secondary);
  font-weight: 600;
  white-space: nowrap;
}

.app-nav a:hover, .app-nav a.router-link-exact-active { color: var(--color-primary); }
.app-nav a.router-link-exact-active { border-color: var(--color-primary); }

.demo-banner {
  padding: 8px 16px;
  text-align: center;
  background: var(--color-primary-soft);
  color: var(--color-primary-hover);
  font-size: 12px;
  border-bottom: 1px solid var(--border-subtle);
}

@media (max-width: 680px) {
  .header-inner { gap: 16px; padding-inline: 12px; }
  .app-brand { gap: 5px; font-size: 13px; }
  .brand-mark { width: 24px; height: 24px; }
  .app-nav { gap: 12px; min-width: 0; overflow-x: auto; }
  .app-nav a { font-size: 12px; }
}
</style>
