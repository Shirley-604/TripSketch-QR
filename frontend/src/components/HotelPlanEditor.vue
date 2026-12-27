<template>
  <div class="hotel-editor">
    <label v-if="dates.length > 1" class="hotel-mode">住宿模式
      <select :value="modelValue.mode" @change="setMode">
        <option value="same">全程住同一家酒店</option>
        <option value="nightly">不同天换不同酒店</option>
      </select>
    </label>
    <div v-if="modelValue.mode === 'same' || dates.length < 2">
      <p v-if="suggestions?.same" class="district">
        建议住 {{ suggestions.same.district }}<span v-if="suggestions.same.alternative"> · 备选 {{ suggestions.same.alternative }}</span>
        <small>{{ suggestions.same.reason }}</small>
      </p>
      <TravelPlaceInput :city="city" kind="hotel" label="已订酒店（可选）" placeholder="搜索酒店或具体门店"
        :model-value="modelValue.hotel" @update:model-value="hotel => emit('update:modelValue', { ...modelValue, hotel })" />
    </div>
    <div v-else class="hotel-nights">
      <div v-for="(date, index) in dates.slice(0, -1)" :key="date">
        <p v-if="suggestions?.nights[date]" class="district">
          建议住 {{ suggestions.nights[date].district }}<span v-if="suggestions.nights[date].alternative"> · 备选 {{ suggestions.nights[date].alternative }}</span>
          <small>{{ suggestions.nights[date].reason }}</small>
        </p>
        <TravelPlaceInput :city="city" kind="hotel" :label="`第 ${index + 1} 晚 · ${date}`" placeholder="搜索当晚已订酒店"
          :model-value="modelValue.nights[date]" @update:model-value="hotel => setNight(date, hotel)" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import TravelPlaceInput from './TravelPlaceInput.vue'
import type { HotelPlanConfig, TravelPlace } from '@/types'
import type { suggestHotelDistricts } from '@/services/travelSettings'

const props = defineProps<{
  city: string
  dates: string[]
  modelValue: HotelPlanConfig
  suggestions?: ReturnType<typeof suggestHotelDistricts>
}>()
const emit = defineEmits<{ 'update:modelValue': [value: HotelPlanConfig] }>()

function setMode(event: Event) {
  const mode = (event.target as HTMLSelectElement).value as HotelPlanConfig['mode']
  emit('update:modelValue', { ...props.modelValue, mode })
}

function setNight(date: string, hotel: TravelPlace | null) {
  const nights = { ...props.modelValue.nights }
  if (hotel) nights[date] = hotel
  else delete nights[date]
  emit('update:modelValue', { ...props.modelValue, nights })
}
</script>

<style scoped>
.hotel-editor,.hotel-nights{display:grid;gap:12px}.hotel-mode{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.hotel-mode select,.hotel-editor :deep(input){font:inherit;min-height:36px;box-sizing:border-box;border:1px solid var(--border-strong);border-radius:8px;padding:8px 12px;background:var(--bg-surface);color:var(--text-primary)}
.hotel-nights>div{padding-top:14px;margin-top:4px;border-top:1px solid var(--border-subtle)}
.district{font-size:14px;margin:0 0 10px;color:var(--color-primary-hover);background:var(--color-primary-soft);border-radius:10px;padding:8px 12px}.district small{display:block;margin-top:4px;color:var(--text-muted);font-size:12px}
</style>
