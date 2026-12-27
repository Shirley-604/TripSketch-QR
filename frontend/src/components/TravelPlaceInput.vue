<template>
  <div class="travel-place-input" @keydown.esc.stop="visible = false">
    <label>
      {{ label }}
      <input v-model="query" type="search" autocomplete="off" :placeholder="placeholder" @focus="visible = true"
        @input="visible = true" @keydown.enter.prevent="lookup" />
    </label>
    <div v-if="modelValue" class="selected-place">
      <span>{{ modelValue.name }}<small v-if="modelValue.address"> · {{ modelValue.address }}</small></span>
      <button class="btn-ghost" type="button" @click="clear">移除</button>
    </div>
    <div v-if="visible && (query.trim() || kind !== 'hotel')" class="anchor-results">
      <ul v-if="options.length" :aria-label="`${label}候选`">
        <li v-for="option in options" :key="option.poi_id">
          <button class="btn-ghost" type="button" @click="choose(option)">
            <strong>{{ option.name }}</strong>
            <small>{{ [option.district, option.address].filter(Boolean).join(' · ') }}</small>
          </button>
        </li>
      </ul>
      <p v-if="status" role="status">{{ status }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { AMAP_REST_ENABLED, localTravelAnchors, searchTravelAnchors } from '@/services/api'
import type { TravelAnchorKind, TravelPlace } from '@/types'

const props = defineProps<{
  city: string
  kind: TravelAnchorKind
  label: string
  placeholder: string
  modelValue?: TravelPlace | null
}>()
const emit = defineEmits<{ 'update:modelValue': [value: TravelPlace | null] }>()
const query = ref('')
const visible = ref(false)
const remote = ref<TravelPlace[]>([])
const status = ref('')
const options = computed(() => {
  const local = props.kind === 'hotel' && !query.value.trim() ? [] : localTravelAnchors(props.city, props.kind, query.value)
  const matches = new Map(local.map(place => [place.poi_id, place]))
  for (const place of remote.value) matches.set(place.poi_id, place)
  return [...matches.values()]
})
let pending: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined

function stopLookup() {
  clearTimeout(timer)
  pending?.abort()
  pending = undefined
}

async function lookup() {
  stopLookup()
  if (!visible.value || !query.value.trim()) return
  if (!AMAP_REST_ENABLED) {
    status.value = options.value.length ? '本地已缓存位置' : '本地库没有匹配位置，可先跳过。'
    return
  }
  const request = new AbortController()
  pending = request
  status.value = '正在搜索同城位置…'
  try {
    const found = await searchTravelAnchors(props.city, props.kind, query.value.trim(), request.signal)
    if (request.signal.aborted) return
    remote.value = found
    status.value = options.value.length ? '' : '没有匹配位置，请检查名称或搜索具体门店。'
  } catch {
    if (!request.signal.aborted) status.value = '高德搜索暂不可用，可选择已有位置或稍后补填。'
  }
}

watch([query, () => props.kind, () => props.city], () => {
  stopLookup()
  remote.value = []
  status.value = ''
  if (visible.value && query.value.trim()) timer = setTimeout(lookup, 300)
})

function clear() {
  emit('update:modelValue', null)
  query.value = ''
}

function choose(place: TravelPlace) {
  stopLookup()
  emit('update:modelValue', place)
  visible.value = false
  query.value = ''
}

onBeforeUnmount(stopLookup)
</script>

<style scoped>
.travel-place-input{min-width:0;position:relative}.travel-place-input label{display:grid;gap:5px;color:var(--text-primary);font-weight:600}
.travel-place-input input{width:100%;box-sizing:border-box;border:1px solid var(--border-strong);border-radius:8px;padding:7px 9px;background:var(--bg-surface);color:var(--text-primary);font:inherit}
.selected-place{display:flex;align-items:center;gap:7px;justify-content:space-between;margin:5px 0;color:var(--color-primary-hover);font-size:13px}
.selected-place button{background:none;border:0;color:var(--status-danger);cursor:pointer}
.anchor-results{background:var(--bg-surface);border:1px solid var(--border-strong);border-radius:var(--radius-card);max-height:200px;overflow:auto;margin-top:4px}
.anchor-results ul{margin:0;padding:0;list-style:none}
.anchor-results li+li{border-top:1px solid var(--border-subtle)}
.anchor-results button{width:100%;display:grid;gap:3px;text-align:left;padding:7px 10px;border:0;background:transparent;cursor:pointer;color:var(--text-primary)}
.anchor-results button:hover,.anchor-results button:focus-visible{background:var(--color-primary-soft)}.anchor-results p{margin:6px 9px;font-size:12px}.anchor-results small,.selected-place small{color:var(--text-muted)}
</style>
