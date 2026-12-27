<template>
  <div class="selected-map">
    <p v-if="!stops.length">暂无已选卡片地点。</p>
    <template v-else>
      <div class="map-toolbar" data-export-hide>
        <span>{{ located.length }} / {{ displayedStops.length }} 个地点已定位</span>
        <label>路线方式
          <select class="field-control" v-model="mode">
            <option value="transit">公交地铁</option>
            <option value="walking">步行</option>
            <option value="driving">驾车</option>
          </select>
        </label>
      </div>
      <p v-if="locating || routing" data-export-hide role="status">{{ locating ? '正在定位所选地点…' : '正在规划地点间的路线…' }}</p>
      <div v-if="viewport" class="map-frame" :style="{aspectRatio:width+'/'+height}">
        <button v-if="!large" data-export-hide class="expand" type="button" aria-label="放大查看地图" @click="expanded=true">⤢</button>
        <div v-if="canUseInteractive" ref="mapElement" class="interactive-map" data-export-hide></div>
        <div v-if="interactiveReady && large" class="map-tools" data-export-hide>
          <button type="button" aria-label="放大地图" @click="map.zoomIn()">＋</button>
          <button type="button" aria-label="缩小地图" @click="map.zoomOut()">−</button>
          <button type="button" @click="resetView">重置视野</button>
        </div>
        <div class="static-map" :class="{ 'export-only': interactiveReady }">
          <img v-if="AMAP_REST_ENABLED && !baseFailed" :src="staticMapUrl(viewport.center, viewport.zoom, large)" alt="高德地图底图" @error="baseFailed = true" />
          <canvas ref="overlay" :width="width" :height="height" aria-hidden="true" />
          <button
            v-for="stop in markers"
            :key="stop.key"
            type="button"
            class="map-marker"
            :class="{ active: active === stop.key, hotel: stop.kind === 'start' || stop.kind === 'return', hub: stop.kind === 'departure', muted: date && stop.date !== date }"
            :style="{ left: stop.left, top: stop.top }"
            :aria-label="stop.name"
            :title="stop.name"
            @click="active = stop.key"
          >{{ markerNumber(stop) }}</button>
        </div>
      </div>
      <a-modal v-if="expanded" v-model:open="expanded" title="当日路线地图" width="min(90vw,1080px)" :footer="null">
        <SelectedRouteMap large :plan="plan" :date="date" :initial-mode="mode" @mode-change="mode=$event" />
      </a-modal>
      <p v-if="AMAP_REST_ENABLED && !routing && visibleLegs.some(leg => !leg.result?.paths.length && legPaths(leg).length)" class="map-note">虚线仅示意两点方向，实际路线待确认。</p>
      <p v-if="viewport && !interactiveReady" class="map-note">{{ interactiveFailed ? '交互地图暂不可用，已切换到静态地图。' : canUseInteractive ? '正在加载交互地图…' : AMAP_REST_ENABLED ? '当前为静态地图。' : '离线示意 · 虚线表示两点方向。' }}</p>
      <p v-if="baseFailed" role="status">高德底图暂不可用，地点和已取得的路线仍可查看。</p>
      <dl class="route-metrics" aria-label="已取得路线的距离和耗时">
        <div><dt>步行距离</dt><dd>{{ formatDistance(routeMetrics.walking) }}</dd></div>
        <div><dt>公交地铁</dt><dd>{{ formatDistance(routeMetrics.transit) }}</dd></div>
        <div><dt>转场耗时</dt><dd>{{ routeMetrics.duration === null ? '—' : `约 ${Math.ceil(routeMetrics.duration / 60)} 分钟` }}</dd></div>
      </dl>
      <ul class="map-stop-list" data-export-hide aria-label="已选地点">
        <li v-for="stop in displayedStops" :key="stop.key">
          <button type="button" :aria-pressed="active === stop.key" @click="active = stop.key">
            {{ stop.kind === 'visit' ? `${markerNumber(stop)}.` : markerNumber(stop) }} {{ stop.name }}
            <small v-if="placeDetails[stop.key]?.status" class="stop-status">{{ placeDetails[stop.key].status }}</small>
          </button>
        </li>
      </ul>
      <p v-if="activeStop" class="stop-details" data-export-hide>
        <strong>{{ activeStop.name }}</strong>
        <span>第 {{ activeStop.day }} 天</span>
        <span v-if="activeStop.address || placeDetails[activeStop.key]?.address">{{ activeStop.address || placeDetails[activeStop.key].address }}</span>
        <span v-if="placeDetails[activeStop.key]?.status" class="stop-status">高德标注：{{ placeDetails[activeStop.key].status }}</span>
        <a v-if="activeLink" :href="activeLink" target="_blank" rel="noopener noreferrer">高德地图 ↗</a>
        <span v-else-if="!locating">暂未找到准确位置</span>
      </p>
      <ul v-if="missing.length" class="missing-stops">
        <li>暂未定位：{{ missing.map(stop => stop.name).join('、') }}</li>
      </ul>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch, watchEffect } from 'vue'
import { AMAP_REST_ENABLED, locateMapPlace, planMapLeg, staticMapUrl } from '@/services/api'
import { dayItems, routeAnchorKey, routeStopKey } from '@/services/travelSettings'
import type { TravelPlace, Location, MapLeg, MapSelectionPlace, MapTravelMode, TripPlan } from '@/types'

const props = defineProps<{ plan: TripPlan; transportation?: string; date?: string; large?:boolean; initialMode?:MapTravelMode }>()
const emit = defineEmits<{ routes: [legs: Record<string, MapLeg | null>]; modeChange: [mode: MapTravelMode] }>()
const expanded = ref(false)
const width = props.large ? 1024 : 750
const height = props.large ? 560 : 400
// 高德普通静态地图的 zoom 比标准 256 px 瓦片同名级别细一级。
const amapWorldSize = 512
const active = ref('')
const interactiveReady = ref(false)
const interactiveFailed = ref(false)
const mapElement = ref<HTMLElement>()
const webKey = import.meta.env.VITE_AMAP_WEB_JS_KEY
const security = import.meta.env.VITE_AMAP_SECURITY_JS_CODE
const serviceHost = import.meta.env.VITE_AMAP_SERVICE_HOST
const canUseInteractive = AMAP_REST_ENABLED && Boolean(webKey && !webKey.startsWith('your_') && (security || serviceHost))
let api: any
let map: any
let mapOverlays: any[] = []
let disposed = false
const baseFailed = ref(false)
const overlay = ref<HTMLCanvasElement | null>(null)
const locating = ref(false)
const routing = ref(false)
const positions = ref<Record<string, Location>>({})
const placeDetails = ref<Record<string, { address: string; status?: string }>>({})
const mode = ref<MapTravelMode>(
  props.initialMode || (props.transportation === '步行' ? 'walking'
    : ['自驾', '打车'].includes(props.transportation ?? '') ? 'driving' : 'transit'),
)
watch(mode, value => emit('modeChange', value), { immediate: true })

function placeKey(name: string) {
  return name.normalize('NFKC').trim().replace(/\s+/g, '').toLowerCase()
}

type Stop = MapSelectionPlace & {
  key: string
  date: string
  day: number
  dayNumber: number
  number: number
  category?: string
  kind: 'visit' | 'start' | 'return' | 'departure'
  address?: string
  mode?: MapTravelMode
  routeTime?: string | null
}

const stops = computed(() => {
  const selected = new Map((props.plan.map_selection || []).map(card => [placeKey(card.name), card]))
  const ordered: Stop[] = []
  let number = 0
  for (const day of props.plan.days) {
    const items = dayItems(day)
    const base = { date: day.date, day: day.day_index + 1 }
    const addAnchor = (place: TravelPlace | null | undefined, kind: 'start' | 'return' | 'departure', mode?: MapTravelMode, routeTime?: string | null) => {
      if (!place) return
      ordered.push({ ...base, ...place, kind, mode, routeTime, key: routeAnchorKey(day.date, kind), dayNumber: 0, number: 0 })
    }
    addAnchor(day.start_hotel, 'start')
    for (const [index, item] of items.entries()) {
      const card = selected.get(placeKey(item.name))
      ordered.push({ ...base, ...card, kind: 'visit', category: 'type' in item ? '美食' : item.category, name: item.name, key: routeStopKey(day.date, item.name),
        dayNumber: index + 1, number: ++number, location: card?.location || item.location, address: item.address })
    }
    addAnchor(day.end_hotel, 'return')
    addAnchor(day.departure_hub, 'departure', day.departure_transfer?.mode, day.departure_transfer?.route_time)
  }
  return ordered
})

type Leg = { from: Stop; to: Stop; result: MapLeg | null }
const legs = ref<Leg[]>([])
const routeMetrics = computed(() => {
  const totals = { walking: null, transit: null, duration: null } as Record<'walking' | 'transit' | 'duration', number | null>
  for (const { to, result } of legs.value) {
    if (!result || (props.date && to.date !== props.date)) continue
    const legMode = result.mode || to.mode || mode.value
    if (legMode !== 'driving') totals[legMode] = (totals[legMode] ?? 0) + result.distance
    totals.duration = (totals.duration ?? 0) + result.duration
  }
  return totals
})

function formatDistance(meters: number | null) {
  return meters === null ? '—' : `${(meters / 1000).toFixed(1)} km`
}
const displayedStops = computed(() => props.date ? stops.value.filter(stop => stop.date === props.date) : stops.value)
const located = computed(() => displayedStops.value.filter(stop => positions.value[stop.key]))
const missing = computed(() => locating.value ? [] : displayedStops.value.filter(stop => !positions.value[stop.key]))
const activeStop = computed(() => displayedStops.value.find(stop => stop.key === active.value))
function markerNumber(stop: Stop) {
  if (stop.kind === 'departure') return '↗'
  if (stop.kind !== 'visit') return 'H'
  return props.date && stop.date === props.date ? stop.dayNumber : stop.number
}
function routeColor(leg: Leg) { return !props.date || leg.from.date === props.date ? '#0D9488' : '#9FCAC9' }
watch(displayedStops, stops => {
  if (!stops.some(stop => stop.key === active.value)) active.value = stops[0]?.key ?? ''
}, { immediate: true })
watch(legs, rows => emit('routes', Object.fromEntries(rows.map(leg => [leg.to.key, leg.result]))), { deep: true })
const activeLink = computed(() => {
  const stop = activeStop.value
  const point = stop && positions.value[stop.key]
  if (!stop || !point) return ''
  const query = new URLSearchParams({ position: `${point.longitude},${point.latitude}`, name: stop.name, coordinate: 'gaode', callnative: '0' })
  return `https://uri.amap.com/marker?${query}`
})

function validLocation(point?: Location) {
  return !!point && Number.isFinite(point.longitude) && Number.isFinite(point.latitude)
    && Math.abs(point.longitude) <= 180 && Math.abs(point.latitude) <= 85
    && (point.longitude !== 0 || point.latitude !== 0)
}

function cardPosition(sourceUrl?: string): Location | undefined {
  if (!sourceUrl) return
  try {
    const url = new URL(sourceUrl)
    if (url.origin !== 'https://uri.amap.com' || url.pathname !== '/marker') return
    const position = url.searchParams.get('position')?.split(',')
    if (position?.length !== 2 || position.some(part => !part.trim())) return
    const [longitude, latitude] = position.map(Number)
    const point = { longitude, latitude }
    if (validLocation(point)) return point
  } catch {
    // A card without AMap coordinates is resolved by its name.
  }
}

async function forEachLimited<T>(queue: T[], signal: AbortSignal, visit: (item: T) => Promise<void>) {
  let index = 0
  await Promise.all(Array.from({ length: Math.min(3, queue.length) }, async () => {
    while (!signal.aborted && index < queue.length) await visit(queue[index++])
  }))
}

watch(() => [props.plan.city, stops.value] as const, async ([city, selected], _, cleanup) => {
  const request = new AbortController()
  cleanup(() => request.abort())
  locating.value = true
  legs.value = []
  const known: Record<string, Location> = Object.create(null)
  for (const stop of selected) {
    const point = stop.location ?? cardPosition(stop.source_url)
    if (point && validLocation(point)) known[stop.key] = point
    else {
      const coordinate = cardPosition(stop.source_url)
      if (coordinate) known[stop.key] = coordinate
    }
  }
  positions.value = known
  placeDetails.value = {}
  if (AMAP_REST_ENABLED) await forEachLimited(selected.filter(stop => !known[stop.key]), request.signal, async stop => {
    try {
      const match = await locateMapPlace(city, stop.name, request.signal, stop.category)
      if (!request.signal.aborted && match && validLocation(match.location)) {
        positions.value[stop.key] = match.location
        placeDetails.value[stop.key] = {
          address: match.address,
          status: match.name.normalize('NFKC').match(/\((暂停营业|暂时关闭|已关闭|停业)\)$/)?.[1],
        }
      }
    } catch {
      // A failed lookup must leave the card visible without guessing at its position.
    }
  })
  if (!request.signal.aborted) locating.value = false
}, { immediate: true })

watch([locating, mode, stops], async ([busy, travelMode, selected], _, cleanup) => {
  const request = new AbortController()
  cleanup(() => request.abort())
  routing.value = !busy
  legs.value = []
  if (busy) return
  const pairs = selected.slice(1).flatMap((to, index) => {
    const from = selected[index]
    return from.date === to.date ? [{ from, to, result: null }] : []
  })
  legs.value = pairs
  if (AMAP_REST_ENABLED) await forEachLimited(pairs.map((_, index) => index), request.signal, async index => {
    const { from, to } = pairs[index]
    const origin = positions.value[from.key]
    const destination = positions.value[to.key]
    if (!origin || !destination) return
    try {
      const result = await planMapLeg(props.plan.city, to.mode || travelMode, origin, destination, request.signal, to.kind === 'departure' ? { date: to.date, time: to.routeTime } : undefined)
      if (!request.signal.aborted) legs.value[index] = { from, to, result }
    } catch {
      // Keep successful road segments and show which pair has no route.
    }
  })
  if (!request.signal.aborted) routing.value = false
}, { immediate: true })

function worldPoint({ longitude, latitude }: Location) {
  return { x: (longitude + 180) / 360, y: (1 - Math.asinh(Math.tan(latitude * Math.PI / 180)) / Math.PI) / 2 }
}

const visibleLegs = computed(() => legs.value.filter(leg => !props.date || leg.from.date === props.date))
function resetView() {
  map?.setFitView(mapOverlays, false, [34, 34, 34, 34], 16)
}
const viewport = computed(() => {
  const points = [
    ...displayedStops.value.flatMap(stop => positions.value[stop.key] ? [positions.value[stop.key]] : []),
    ...(routing.value ? [] : visibleLegs.value.flatMap(leg => leg.result?.paths.flat() ?? [])),
  ].map(worldPoint)
  if (!points.length) return
  const bounds = points.reduce((box, point) => ({
    left: Math.min(box.left, point.x), right: Math.max(box.right, point.x),
    top: Math.min(box.top, point.y), bottom: Math.max(box.bottom, point.y),
  }), { left: 1, right: 0, top: 1, bottom: 0 })
  const scale = Math.min((width - 108) / (bounds.right - bounds.left), (height - 100) / (bounds.bottom - bounds.top))
  const zoom = Math.max(1, Math.min(16, Math.floor(Math.log2(scale / amapWorldSize))))
  const center = {
    longitude: Number(((bounds.left + bounds.right) / 2 * 360 - 180).toFixed(6)),
    latitude: Number((Math.atan(Math.sinh(Math.PI * (1 - bounds.top - bounds.bottom))) * 180 / Math.PI).toFixed(6)),
  }
  return { center, zoom }
})

function project(point: Location, view: NonNullable<typeof viewport.value>) {
  const position = worldPoint(point)
  const center = worldPoint(view.center)
  const scale = amapWorldSize * 2 ** view.zoom
  return { x: width / 2 + (position.x - center.x) * scale, y: height / 2 + (position.y - center.y) * scale }
}

const visiblePins = computed(() => {
  const pinned = new Map<string, Stop>()
  for (const stop of displayedStops.value) {
    const position = positions.value[stop.key]
    const key = stop.kind === 'start' || stop.kind === 'return'
      ? `hotel|${position?.longitude}|${position?.latitude}` : stop.key
    const current = pinned.get(key)
    if (!current || (props.date && stop.date === props.date && current.date !== props.date)) pinned.set(key, stop)
  }
  return [...pinned.values()]
})

function legPaths(leg: Leg) {
  if (leg.result?.paths.length) return leg.result.paths
  const from = positions.value[leg.from.key]
  const to = positions.value[leg.to.key]
  return from && to ? [[from, to]] : []
}

const markers = computed(() => {
  const view = viewport.value
  if (!view) return []
  return visiblePins.value.flatMap(stop => {
    const position = positions.value[stop.key]
    if (!position) return []
    const point = project(position, view)
    return [{ ...stop, left: `${point.x / width * 100}%`, top: `${point.y / height * 100}%` }]
  })
})

watch(() => viewport.value && staticMapUrl(viewport.value.center, viewport.value.zoom), () => { baseFailed.value = false })
watchEffect(() => {
  const context = overlay.value?.getContext('2d')
  const view = viewport.value
  if (!context || !view) return
  context.clearRect(0, 0, width, height)
  context.lineCap = 'round'
  context.lineJoin = 'round'
  context.lineWidth = 4
  for (const leg of visibleLegs.value) {
    context.strokeStyle = routeColor(leg)
    context.lineWidth = props.date && leg.from.date === props.date ? 5 : 3
    context.setLineDash(leg.result?.paths.length ? [] : [5, 5])
    for (const path of legPaths(leg)) {
      context.beginPath()
      path.forEach((point, index) => {
        const { x, y } = project(point, view)
        if (index === 0) context.moveTo(x, y)
        else context.lineTo(x, y)
      })
      context.stroke()
    }
  }
}, { flush: 'post' })
watch(mapElement, async (element) => {
  map?.destroy()
  map = undefined
  mapOverlays = []
  interactiveReady.value = false
  if (!element || interactiveFailed.value) return
  try {
    Object.assign(window, { _AMapSecurityConfig: serviceHost ? { serviceHost } : { securityJsCode: security } })
    const { default: loader } = await import('@amap/amap-jsapi-loader')
    api = await loader.load({ key: webKey, version: '2.0' })
    if (disposed || mapElement.value !== element) return
    const center = viewport.value?.center
    map = new api.Map(element, {
      dragEnable: true, zoomEnable: true, scrollWheel: true, doubleClickZoom: true,
      zoom: 12, viewMode: '2D', touchZoom: true, resizeEnable: true,
      ...(center ? { center: [center.longitude, center.latitude] } : {}),
    })
    interactiveReady.value = true
  } catch {
    interactiveFailed.value = true
  }
})

watchEffect(() => {
  if (!interactiveReady.value || !map) return
  if (mapOverlays.length) map.remove(mapOverlays)
  const markers = visiblePins.value.flatMap(stop => {
    const position = positions.value[stop.key]
    if (!position) return []
    const badge = document.createElement('button')
    badge.type = 'button'
    badge.className = 'interactive-marker'
    if (stop.kind === 'start' || stop.kind === 'return') badge.classList.add('hotel')
    if (stop.kind === 'departure') badge.classList.add('hub')
    badge.textContent = String(markerNumber(stop))
    badge.setAttribute('aria-label', stop.name)
    if (props.date && stop.date !== props.date) badge.classList.add('muted')
    badge.onclick = () => { active.value = stop.key }
    return [{ stop, marker: new api.Marker({ content: badge, position: [position.longitude, position.latitude], anchor: 'center', zIndex: !props.date || props.date === stop.date ? 120 : 100 }) }]
  })
  const lines = visibleLegs.value.flatMap(leg => legPaths(leg).map(path => new api.Polyline({
    path: path.map(point => [point.longitude, point.latitude]),
    strokeColor: routeColor(leg), strokeWeight: props.date && leg.from.date === props.date ? 6 : 4,
    strokeOpacity: 0.9, strokeStyle: leg.result?.paths.length ? 'solid' : 'dashed', zIndex: leg.from.date === props.date ? 70 : 50,
  })))
  mapOverlays = [...lines, ...markers.map(row => row.marker)]
  map.add(mapOverlays)
  const visible = markers.filter(row => !props.date || row.stop.date === props.date).map(row => row.marker)
  if (visible.length === 1) map.setZoomAndCenter(15, visible[0].getPosition())
  if (visible.length > 1) map.setFitView(visible, false, [34, 34, 34, 34], 16)
}, { flush: 'post' })

onBeforeUnmount(() => {
  disposed = true
  map?.destroy()
})
</script>

<style scoped>
.selected-map { color: var(--text-secondary); }
.map-toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; font-size: 12px; }
.map-toolbar select { min-height: 32px; margin-left: 4px; }
.expand { position:absolute; z-index:500; right:10px; bottom:10px; border:1px solid var(--border-subtle); border-radius:10px; background:#fffffff0; font-size:24px; width:40px; height:40px; cursor:pointer; }
.map-frame { position: relative; aspect-ratio: 750 / 400; overflow: hidden; border: 1px solid var(--border-subtle); border-radius: var(--radius-thumbnail); background: var(--color-primary-soft); }
.static-map.export-only { display: none; }
.map-tools { position: absolute; right: 12px; top: 12px; z-index: 200; display: flex; gap: 4px; }
.map-tools button { background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 6px; min-width: 34px; height: 34px; cursor: pointer; }
.interactive-map, .static-map { position: absolute; inset: 0; }
.map-frame img, .map-frame canvas { position: absolute; inset: 0; display: block; width: 100%; height: 100%; }
.map-frame canvas { pointer-events: none; }
.map-marker, :deep(.interactive-marker) { min-width: 24px; height: 24px; padding: 0 4px; border: 2px solid var(--bg-surface); border-radius: var(--radius-pill); background: var(--color-primary); color: var(--bg-surface); font-weight: 700; font-size: 11px; box-shadow: var(--shadow-card); cursor: pointer; }
.map-marker { position: absolute; transform: translate(-50%, -50%); }
.map-marker.muted, :deep(.interactive-marker.muted) { opacity: .62; }
.map-marker.hotel, :deep(.interactive-marker.hotel) { background: var(--status-success); }
.map-marker.hub, :deep(.interactive-marker.hub) { background: var(--text-secondary); }
.map-marker:not(.muted) { z-index: 1; }
.map-marker.active { z-index: 2; outline: 2px solid var(--color-primary); background: var(--color-primary-hover); }
.route-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); margin: 12px 0 0; text-align: center; }
.route-metrics > div + div { border-inline-start: 1px solid var(--border-subtle); }
.route-metrics dt { font-size: 12px; }
.route-metrics dd { margin: 2px 0 0; color: var(--text-primary); font: 700 15px/1.4 var(--font-num); }
.map-stop-list { display: flex; flex-wrap: wrap; gap: 4px; list-style: none; padding: 0; margin: 12px 0 8px; }
.map-stop-list button { padding: 4px 8px; border: 1px solid var(--border-strong); border-radius: var(--radius-pill); background: var(--bg-surface); color: inherit; cursor: pointer; font-size: 12px; }
.map-stop-list button[aria-pressed="true"] { background: var(--color-primary-soft); border-color: var(--color-primary); color: var(--color-primary-hover); }
.stop-status { color: var(--status-warning); font-weight: 600; }
.stop-details { display: flex; flex-wrap: wrap; gap: 4px 8px; margin: 8px 0 0; font-size: 13px; overflow-wrap: anywhere; }
.missing-stops, .map-note { font-size: 12px; }
.map-note { margin: 4px 0; }
.missing-stops { padding-left: 16px; margin: 8px 0 0; }
</style>
