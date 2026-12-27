<template>
  <section class="daily-hours" aria-label="每日出发与返程时间">
    <header>
      <h3>每日出发与返程时间</h3>
      <output aria-live="polite">{{ hours.start }} – {{ hours.end }}</output>
    </header>
    <Slider range :value="range" :min="min" :max="max" :step="15" :allow-cross="false"
      :tip-formatter="minutes => displayClock(minutes ?? 0)" :aria-label-for-handle="['出发时间', '最晚回酒店时间']"
      @update:value="update" />
    <footer>
      <span>{{ displayClock(min) }}</span>
      <button type="button" @click="value = null">{{ automaticLabel }}（{{ defaults.start }}–{{ defaults.end }}）</button>
      <span>{{ displayClock(max) }}</span>
    </footer>
    <small v-if="!validDailyHours(value)" role="alert">最晚回酒店时间须晚于出发时间。</small>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { Slider } from 'ant-design-vue';
import type { DailyHours } from '@/types';
import { clockMinutes, displayClock, validDailyHours } from '@/services/schedule';

const value = defineModel<DailyHours | null>({ default: null });
const props = withDefaults(defineProps<{ defaults: DailyHours; automaticLabel?: string }>(), {
  automaticLabel: '智能安排',
});
const hours = computed(() => value.value || props.defaults);
const range = computed<[number, number]>(() => [clockMinutes(hours.value.start), clockMinutes(hours.value.end)]);
// Preserve early starts and late returns from existing trips.
const min = computed(() => Math.min(360, Math.floor(range.value[0] / 15) * 15));
const max = computed(() => Math.max(1380, Math.min(1439, Math.ceil(range.value[1] / 15) * 15)));
function update(next: number | number[]) {
  if (Array.isArray(next) && next[0] < next[1]) {
    value.value = { start: displayClock(next[0]), end: displayClock(next[1]) };
  }
}
</script>

<style scoped>
.daily-hours { margin-block: 20px; border: 1px solid var(--border-subtle); border-radius: var(--radius-card); padding: 14px 16px; background: var(--bg-surface); }
header, footer { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
h3 { font-size: 14px; font-weight: 600; margin: 0; }
output { color: var(--color-primary); font-weight: 600; font-variant-numeric: tabular-nums; }
footer { font-size: 12px; color: var(--text-secondary); }
button { background: none; border: none; padding: 0; cursor: pointer; color: var(--color-primary); }
small { color: var(--status-danger); }
</style>
