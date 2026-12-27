<template>
  <div class="departure-fields">
    <label>返程方式
      <select :value="modelValue.method" @change="setMethod">
        <option v-for="(label, method) in departureLabels" :key="method" :value="method">{{ label }}</option>
      </select>
    </label>
    <TravelPlaceInput v-if="!['automatic', 'car'].includes(modelValue.method)" :city="city" :kind="kind"
      label="离开站点（可选）" placeholder="搜索机场、火车站或地铁站"
      :model-value="modelValue.hub" @update:model-value="hub => emit('update:modelValue', { ...modelValue, hub })" />
    <label v-if="modelValue.method !== 'automatic' && modelValue.method !== 'car' && modelValue.method !== 'metro'">市内前往方式
      <select :value="modelValue.transfer_mode || ''" @change="setTransfer">
        <option value="">跟随市内交通 · {{ modeLabels[travelMode(transportation)] }}</option>
        <option value="transit">公交地铁</option>
        <option value="driving">驾车 / 打车</option>
        <option value="walking">步行</option>
      </select>
    </label>
    <small v-if="modelValue.method !== 'automatic'" class="departure-hint">
      {{ modelValue.hub ? `抵达预留 ${allowance.buffer} 分钟，另计市内路程` : `未指定站点时共预留 ${allowance.buffer + allowance.travel} 分钟` }}
    </small>
  </div>
</template>

<script setup lang="ts">
import { computed, watch } from 'vue'
import type { DepartureConfig, DepartureMethod, MapTravelMode, TravelAnchorKind } from '@/types'
import { departureAllowance, travelMode } from '@/services/schedule'
import { departureLabels, modeLabels } from '@/services/travelSettings'
import TravelPlaceInput from './TravelPlaceInput.vue'

const props = defineProps<{ city: string; transportation?: string; modelValue: DepartureConfig }>()
const emit = defineEmits<{ 'update:modelValue': [value: DepartureConfig] }>()
const kind = computed<TravelAnchorKind>(() => {
  const method = props.modelValue.method
  return method === 'automatic' || method === 'car' ? 'hub' : method
})
const allowance = computed(() => departureAllowance(props.modelValue, props.transportation))

function setMethod(event: Event) {
  const method = (event.target as HTMLSelectElement).value as DepartureMethod
  emit('update:modelValue', {
    method, hub: null, transfer_mode: ['flight', 'rail', 'coach', 'metro'].includes(method) ? 'transit' : null,
  })
}

function setTransfer(event: Event) {
  const mode = (event.target as HTMLSelectElement).value as MapTravelMode | ''
  emit('update:modelValue', { ...props.modelValue, transfer_mode: mode || null })
}

watch(() => props.city, city => {
  if (props.modelValue.hub && props.modelValue.hub.city.replace(/市$/, '') !== city.replace(/市$/, '')) {
    emit('update:modelValue', { ...props.modelValue, hub: null })
  }
})
</script>

<style scoped>
.departure-fields{display:grid;gap:8px;min-width:0}.departure-fields label{display:grid;gap:5px;font-weight:600}
.departure-fields select{width:100%;font:inherit;border:1px solid var(--border-strong);border-radius:8px;padding:7px 9px;background:var(--bg-surface);color:var(--text-primary)}
.departure-hint{color:var(--text-muted)}
</style>
