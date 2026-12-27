<template>
  <section class="surface-panel forecast" aria-label="行程天气">
    <header><strong>行程天气</strong>
      <div v-if="forecast.length > 2" class="arrows">
        <button type="button" aria-label="前几天" @click="scrollDays(-1)">←</button>
        <button type="button" aria-label="后几天" @click="scrollDays(1)">→</button>
      </div>
      <button v-if="!DEMO_MODE" type="button" :disabled="loading" @click="load">{{ loading ? '查询中…' : '刷新' }}</button>
    </header>
    <span v-if="DEMO_MODE">演示模式暂无实时预报</span>
    <template v-else-if="!loading">
      <div v-if="forecast.length" ref="strip" class="strip" tabindex="0" aria-label="每日预报，可横向滚动">
        <article v-for="row in forecast" :key="row.date">
          <time :datetime="row.date">{{ row.date.slice(5) }}</time>
          <b :class="{ rain: /雨|雪|雷/.test(row.day_weather + row.night_weather) }">
            {{ row.day_weather }}<template v-if="row.night_weather !== row.day_weather">转{{ row.night_weather }}</template>
          </b>
          <span>{{ row.night_temp }}–{{ row.day_temp }}°C</span>
          <span v-if="row.precipitation_probability != null" class="rain">降水概率 {{ row.precipitation_probability }}%</span>
        </article>
      </div>
      <span v-if="distant" class="note">远期预报仅供参考，出发前请复查。</span>
      <span v-if="failed" role="status">天气查询暂不可用，请稍后刷新。</span>
      <span v-else-if="forecast.length < dates.length" role="status">{{ forecast.length ? '部分日期' : '行程日期' }}暂无预报，最多可查含今天 16 天，请临近出行时再查。</span>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue';
import { getTripWeather } from '@/services/api';
import { DEMO_MODE } from '@/services/demo';
import type { WeatherInfo } from '@/types';
const props = defineProps<{ city: string; dates: string[] }>();
const forecast = ref<WeatherInfo[]>([]);
const loading = ref(false);
const failed = ref(false);
const strip = ref<HTMLElement>();
function scrollDays(direction: number) {
  const el = strip.value;
  if (el) el.scrollBy({ left: direction * el.clientWidth, behavior: 'smooth' });
}
const controller = new AbortController();
const distant = computed(() => forecast.value.some(row => row.long_range));
async function load() {
  if (DEMO_MODE || loading.value) return;
  loading.value = true;
  failed.value = false;
  forecast.value = [];
  try {
    const rows = await getTripWeather(props.city, controller.signal);
    failed.value = !rows.length;
    forecast.value = rows.filter(row => props.dates.includes(row.date));
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
onMounted(load);
onBeforeUnmount(() => controller.abort());
</script>

<style scoped>
.forecast { min-width: 0; display: grid; grid-template-columns: minmax(0,1fr); gap: 6px; padding: 12px; color: var(--text-secondary); font-size: 13px; font-variant-numeric: tabular-nums; }
header { display: flex; align-items: center; justify-content: space-between; }
.arrows { display: flex; gap: 4px; }
.arrows button { width: 28px; height: 24px; border-radius: 6px; background: var(--color-primary-soft); }
strong { font-size: 14px; color: var(--text-primary); }
button { cursor: pointer; padding: 0; border: none; background: none; color: var(--color-primary); }
.strip { display: flex; gap: 6px; overflow-x: auto; scroll-snap-type: x proximity; scrollbar-width: thin; padding-bottom: 3px; }
article { flex: 1 0 105px; display: grid; justify-items: center; align-content: start; background: var(--color-primary-soft); border-radius: 8px; padding: 6px; scroll-snap-align: start; text-align: center; }
.rain { font-size: 12px; }
.rain, a { color: #1d4ed8; }
.note, small { font-size: 12px; line-height: 1.4; }
</style>
