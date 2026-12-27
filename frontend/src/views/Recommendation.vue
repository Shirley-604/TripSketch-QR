<template>
  <main class="discovery">
    <header class="discovery-heading">
      <div>
        <h1>{{ config.city }} · 挑选地点</h1>
        <div class="trip-meta">
          <span class="pill">{{ config.travel_days }} 天</span>
          <span class="pill">{{ config.traveler_count }} 人</span>
          <span class="pill">全体预算 ¥{{ config.total_budget }}</span>
        </div>
      </div>
      <div class="heading-actions">
        <router-link class="btn-secondary" to="/connect/xiaohongshu">小红书连接（可选） →</router-link>
        <button class="btn-secondary" @click="router.push({ path: '/', query: { edit: 'trip' } })">← 修改旅行设置</button>
      </div>
    </header>

    <div v-if="replanAddMode" class="replan-banner surface-panel">
      <b>➕ 添加模式</b>
      <span>在卡片上点“想去”挑选新地点，完成后点下方按钮返回行程，智能体会把新地点与剩余地点一起重新安排，已完成行程不受影响。</span>
      <button class="btn-secondary" @click="cancelReplanAdd">取消并返回行程</button>
    </div>

    <div class="discovery-workspace">
      <aside ref="filtersElement" class="discovery-filters">
        <TripWeather v-if="config.city" :city="config.city" :dates="calendarDates" />
        <section class="surface-panel filter-panel" aria-labelledby="category-title">
          <h2 id="category-title">地点分类</h2>
          <div class="card-search" @keydown.esc.stop="clearSearch">
            <label class="card-search-input"><span>搜索地点</span>
              <input class="field-control" v-model="searchQuery" type="search" placeholder="输入名称、分类或行政区" autocomplete="off" @keydown.enter.prevent="runSearch" />
            </label>
            <button v-if="searchQuery" class="btn-ghost" type="button" @click="clearSearch" aria-label="清空地点搜索">清空</button>
            <div v-if="searchQuery.trim()" class="card-search-matches">
              <p v-if="searchStatus" role="status">{{ searchStatus }}</p>
              <ul v-if="searchMatches.length" aria-label="地点搜索结果">
                <li v-for="{ card, local } in searchMatches" :key="card.id">
                  <div><strong>{{ card.name }}</strong>
                    <small>{{ local ? '推荐库已有' : '高德地图' }} · {{ card.category }}<template v-if="card.district"> · {{ card.district }}</template></small>
                    <small v-if="card.address">{{ card.address }}</small>
                    <small v-if="card.price_evidence">{{ card.price_evidence.amount === 0 ? '免费' : `${card.price_evidence.estimated ? '约 ' : ''}¥${card.price_evidence.amount} / 人` }}</small>
                  </div>
                  <div class="card-search-actions">
                    <button class="btn-secondary" type="button" @click="showSearchCard(card)">查看卡片</button>
                    <button class="btn-secondary" type="button" :disabled="decisions[card.id] === 'yes' || alreadyScheduled(card)" @click="pickSearchCard(card)">＋ 想去</button>
                  </div>
                </li>
              </ul>
              <p v-else-if="!searchStatus">没有匹配地点。</p>
            </div>
          </div>
          <div class="refresh-row">
            <button class="btn-secondary" :disabled="loading || shanghaiRefreshing" @click="isShanghai ? refreshShanghai() : load(true)">{{ shanghaiRefreshing ? '更新中…' : '重新获取' }}</button>
          </div>
          <div class="notice"><strong>{{ config.travel_companions }} · {{ profile.need }}</strong><p>优先推荐 {{ profile.hints }}</p></div>
          <nav class="category-list" aria-label="地点分类">
            <button v-for="tab in tabs" :key="tab" type="button" :aria-pressed="category === tab" @click="focusedCard = undefined; category = tab">
              <span>{{ tab }}</span>
            </button>
          </nav>
          <div v-if="category === '美食'" class="food-filters" aria-label="美食细分类">
            <button class="btn-secondary" v-for="group in foodGroups" :key="group" :aria-pressed="foodFilter === group" @click="foodFilter = group">{{ group }}</button>
          </div>
          <p v-if="category === '探索'" class="notice">{{ isShanghai ? '上海适合散步和拍照的小众街区、店铺与机位。' : '非主流、非热门的小众店铺与打卡机位，和传统旅游景区区分开。' }}</p>
          <p class="notice" role="status">{{ isShanghai ? shanghaiRefreshMessage : notice }}</p>
        </section>

        <section class="summary surface-panel" aria-labelledby="trip-summary-title">
          <h2 id="trip-summary-title">行程轻松度与预算</h2>
          <div class="summary-values" aria-live="polite">
            <div class="summary-ease" :class="easeClass">
              <div class="summary-line">
                <span>行程轻松度</span>
                <strong>{{ ease }}% <small>{{ easeLabel }}</small></strong>
              </div>
              <progress :value="ease" max="100" aria-label="行程轻松度"></progress>
            </div>
            <div class="summary-cost">
              <div class="summary-line">
                <span>已选地点费用小计</span>
                <strong :class="{ red: estimate > config.total_budget }">¥{{ estimate.toLocaleString() }}</strong>
              </div>
              <small>按 {{ config.traveler_count }} 人计算</small>
            </div>
          </div>
          <p v-if="estimate>config.total_budget" class="warning" role="alert">预计超出预算 ¥{{ Math.round(estimate-config.total_budget) }}，建议移除部分项目或返回调整预算。</p>
        </section>
        <section v-if="!replanAddMode" class="generation-panel surface-panel" aria-label="住宿与每日时间安排">
          <div v-if="!replanAddMode" class="generation-settings">
            <details v-if="chosen.length" class="hotel-card-settings">
              <summary>🏨 住宿安排（可选）</summary>
              <HotelPlanEditor :city="config.city" :dates="calendarDates" v-model="hotelPlan" :suggestions="hotelSuggestions" />
            </details>
            <DailyHoursFields v-model="dailyHours" :defaults="smartHours(config.itinerary_pace)" />
          </div>
        </section>
      </aside>

      <section class="card-stage" aria-label="推荐地点卡片">
        <div v-if="loading" class="empty surface-panel">正在整理适合你的地点……</div>
        <template v-else-if="current">
          <article class="card surface-panel">
            <div class="photo" :class="{ portrait: currentShanghaiPhoto?.portrait && !broken[current.id] }">
              <img v-if="photoUrl && currentShanghaiPhoto?.portrait && !broken[current.id]" class="photo-backdrop" :src="photoUrl" alt="" aria-hidden="true" />
              <img v-if="photoUrl && !broken[current.id]" :src="photoUrl" :alt="current.name" @error="markBroken" />
              <div v-else class="placeholder" :class="{ 'event-cover': current.category === '活动' }">
                <PlaceArt :name="current.name" :category="current.category" />
                <small class="pill pill-teal">{{ current.category }}</small>
                <strong>{{ current.name }}</strong>
                <small v-if="current.category === '活动' && current.event_start">{{ current.event_start }}<template v-if="current.event_end && current.event_end !== current.event_start"> — {{ current.event_end }}</template></small>
                <small v-else>{{ fetchingPhotos.has(current.id) ? '正在查找实景照片…' : '暂无可用图片' }}</small>
              </div>
              <a v-if="photoCredit && photoUrl && !broken[current.id]" class="photo-credit" :href="photoCredit.source_url" target="_blank" rel="noopener noreferrer">{{ photoCredit.credit }} ↗</a>
            </div>
            <div class="body">
              <small class="pill pill-blue">{{ current.category }} · {{ current.city }}</small>
              <small v-if="profile.score(current)>0" class="pill pill-teal">{{ config.travel_companions }}推荐</small>
              <h2>{{ current.name }}</h2>
              <p v-if="current.category === '活动'" class="event-dates">举办日期：{{ current.event_start }} — {{ current.event_end }}</p>
              <p>{{ current.description }}</p>
              <details v-if="current.opening_hours"><summary>查看开放时间</summary>{{ current.opening_hours }}<br>高德地点信息，出行前请复核。</details>
              <section v-if="XHS_ENABLED || DEMO_MODE || insight" class="reason">
                <div class="insight-heading">
                  <div>
                    <strong>{{ current.source_name }}</strong>
                    <small class="insight-label">{{ XHS_ENABLED ? '小红书用户帖 · 推荐与避雷' : DEMO_MODE ? '推荐与避雷 · 示例摘要' : '地点摘要' }}</small>
                  </div>
                  <button v-if="XHS_ENABLED && insight && !insightLoading" class="btn-secondary" type="button" @click="loadInsights(current,true)">
                    ↻ 重新提取笔记
                  </button>
                </div>
                <button v-if="!insight && !insightLoading" style="display:block;margin:16px auto" type="button" class="btn-primary" @click="loadInsights(current,true)">{{ XHS_ENABLED ? '点击读取小红书推荐与避雷' : '查看示例摘要' }}</button>
                <p v-if="insightLoading">正在综合读取最多 5 篇小红书笔记，可能需要几十秒，可继续挑选地点……</p>
                <ul v-if="insight" class="insight-points">
                  <li class="insight-positive"><strong class="pill pill-success">推荐亮点</strong><span>{{ summaryPoints.recommendation }}</span></li>
                  <li class="insight-caution"><strong class="pill pill-danger">避雷与须知</strong><span>{{ summaryPoints.avoidance || '未提及避雷' }}</span></li>
                </ul>
                <p v-if="insightMessage && !insightLoading" role="status">{{ insightMessage }}</p>
                <div v-if="insight?.source_count" class="source-list">
                  <small class="insight-label">综合 {{ insight.source_count }} 篇小红书笔记，可逐篇查看原文：</small>
                  <a v-for="src in insightSources" :key="src.url" :href="src.url" target="_blank" rel="noopener noreferrer">{{ src.title || '小红书原文' }} ↗</a>
                </div>
                <a v-else-if="insightSource" :href="insightSource" target="_blank" rel="noopener noreferrer">查看小红书原文 ↗</a>
              </section>
              <div v-if="current.guide_note" class="reference-guide">
                <strong>文旅游览提示</strong>
                <p>{{ current.guide_note.text }}</p>
                <a :href="current.guide_note.url" target="_blank" rel="noopener noreferrer">查看文旅原文 ↗</a>
              </div>
              <footer v-if="current.price_evidence || safeSource" class="card-footer">
                <div v-if="current.price_evidence" class="cost">
                  <strong>{{ current.price_evidence.amount === 0 ? '免费' : `${current.price_evidence.estimated ? '约 ' : ''}¥${current.price_evidence.amount} / 人` }}</strong>
                  <a :href="current.price_evidence.url" target="_blank" rel="noopener noreferrer">{{ current.price_evidence.label }} ↗</a>
                </div>
                <a v-if="safeSource" :href="safeSource" target="_blank" rel="noopener noreferrer">查看来源 · {{ current.source_name }} ↗</a>
              </footer>
            </div>
          </article>
          <div class="decisions">
            <button v-if="!focusedCard" class="btn-secondary" :disabled="index === 0" @click="index--">← 上一张</button>
            <button class="btn-primary" :aria-pressed="decisions[current.id] === 'yes'" @click="choose('yes')" :disabled="alreadyScheduled(current)">＋ 想去 · 加入行程</button>
            <button class="btn-secondary" :aria-pressed="decisions[current.id] === 'maybe'" @click="choose('maybe')">◇ 暂定</button>
            <button class="btn-secondary" :aria-pressed="decisions[current.id] === 'no'" @click="choose('no')">× 不感兴趣</button>
            <button v-if="focusedCard" class="btn-secondary" @click="focusedCard = undefined">返回推荐卡片</button>
            <button v-else class="btn-secondary" :disabled="index === filtered.length - 1" @click="index++">下一张 →</button>
          </div>
        </template>
        <div v-else-if="!loading" class="empty surface-panel">{{ category === '美食' && foodFilter !== '全部' ? '当前美食细分类没有可选地点。' : categoryPlaces.length ? '这个分类的推荐地点都已加入行程。' : isShanghai && category === '活动' ? '所选旅行日期内暂无已确认的缓存活动。' : xhsPending ? '小红书地点正在后台整理，可先浏览其他分类。' : '这个分类暂时没有推荐，试试其他分类。' }}</div>
        <div v-if="categoryHasMore" class="load-more"><button class="btn-secondary" :disabled="loadingMore" @click="loadMore">{{ loadingMore ? '正在搜寻更多……' : '继续搜寻 ↓' }}</button></div>
      </section>

      <section class="generation-footer" aria-label="生成行程">
          <div class="generation-actions">
            <button class="btn-secondary" v-if="generating" @click="generationController?.abort()">取消生成 · 保留已选地点</button>
            <button v-if="!replanAddMode" class="btn-primary generate" :disabled="generating || !chosen.length || loading || !validDailyHours(dailyHours)" @click="generate">{{ generating ? progress : `生成行程 · 已选 ${chosen.length} 个地点 →` }}</button>
            <button v-else class="btn-primary generate" :disabled="!newChoices.length || loading" @click="confirmAddPlaces">确认添加 {{ newChoices.length }} 个地点并返回行程 →</button>
          </div>
      </section>

      <aside class="discovery-sidebar" :style="filtersHeight ? { height: filtersHeight + 'px' } : undefined">
        <section class="picked surface-panel" aria-labelledby="picked-title">
          <div class="picked-heading">
            <h2 id="picked-title">我的旅行清单 <small v-if="picked.length">（{{ picked.length }}）</small></h2>
            <button class="btn-secondary" type="button" :disabled="!picked.length" @click="bulkMode = !bulkMode; bulkIds = []">{{ bulkMode ? '取消' : '批量移除' }}</button>
          </div>
          <div v-if="bulkMode" class="bulk-actions">
            <label><input type="checkbox" :checked="picked.length > 0 && bulkIds.length === picked.length" @change="bulkIds = ($event.target as HTMLInputElement).checked ? picked.map(p => p.id) : []" /> 全选</label>
            <button type="button" class="btn-secondary" :disabled="!bulkIds.length" @click="removeSelected">移除已选 {{ bulkIds.length }} 项</button>
          </div>
          <label v-if="picked.length && !replanAddMode" class="picked-preference">
            <input v-model="skipDatePrompt" type="checkbox" /> 选卡时直接智能安排
          </label>
          <p v-if="!picked.length" class="picked-empty">还没有已选或暂定的地点。</p>
          <div v-else class="picked-rows">
            <div v-for="p in picked" :key="p.id" class="picked-row" :class="{ focused: focusedCard?.id === p.id }">
              <span><input v-if="bulkMode" v-model="bulkIds" type="checkbox" :value="p.id" :aria-label="`选择移除 ${p.name}`" /><button type="button" class="picked-name" @click="focusPicked(p)">{{ p.name }}</button> <small v-if="decisions[p.id] === 'maybe'">暂定，不计入预算</small></span>
              <button class="btn-secondary" v-if="decisions[p.id] === 'maybe'" type="button" @click="requestDate(p)">加入</button>
              <button v-else class="btn-secondary picked-date" type="button" :aria-label="`修改 ${p.name} 的安排日期`" @click="requestDate(p, true)">
                {{ preferredDates[p.id] || '智能安排' }}
              </button>
              <button class="picked-remove" type="button" :aria-label="`移除 ${p.name}`" :title="`移除 ${p.name}`" @click="removePick(p.id)">×</button>
            </div>
          </div>
        </section>

      </aside>
    </div>

    <a-modal :open="Boolean(datePlace)" title="安排到哪天？" :footer="null" @cancel="datePlace = undefined">
      <p v-if="datePlace">{{ datePlace.name }} · 约 {{ visitMinutes(datePlace.category, datePlace.visit_duration, datePlace.name) }} 分钟</p>
      <div class="date-options">
        <button class="btn-secondary" type="button" @click="pickDate()">帮我安排（智能）</button>
        <button class="btn-secondary" v-for="day in dateOptions" :key="day.date" type="button" :disabled="day.disabled" @click="pickDate(day.date)">
          第 {{ day.index + 1 }} 天 · {{ day.date }} · {{ day.remaining ? `约剩 ${day.remaining} 分钟` : '已满' }}
        </button>
      </div>
      <label v-if="!replanAddMode" class="date-preference"><input v-model="skipDatePrompt" type="checkbox" /> 本轮选卡直接智能安排</label>
    </a-modal>
  </main>
</template>
<script setup lang="ts">
import { tripStorage } from "@/services/tripStorage";
import { DEMO_MODE, demoCities, localRecommendationCards } from '@/services/demo';
import type { PlaceInsights, PlaceSource, ShanghaiSnapshot } from '@/services/api';
import { nextTick, onBeforeUnmount, computed, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { message } from 'ant-design-vue';
import shanghaiCardPhotos from '@/data/shanghaiCardPhotos.json';
import { AMAP_REST_ENABLED, LOCAL_DEMO, locateMapPlace, resolveDistrict, searchPlaceCards, XHS_ENABLED, getPlaceInsights, getRecommendedPlaces, getPlacePhoto, generateTripPlanStream, getShanghaiSnapshot, refreshShanghaiSnapshot, shanghaiCardPhotoUrl } from '@/services/api';
import type { DailyHours, HotelPlanConfig, Location, RecommendationPlace, ReplanPayload, TripFormData, TripPlan } from '@/types';
import PlaceArt from '@/components/PlaceArt.vue'
import TripWeather from '@/components/TripWeather.vue';
import DailyHoursFields from '@/components/DailyHoursFields.vue';
import HotelPlanEditor from '@/components/HotelPlanEditor.vue';
import { emptyHotelPlan, hotelAt, suggestHotelDistricts } from '@/services/travelSettings';
import { cityDistance, clockMinutes, dayWindow, defaultDeparture, estimatedTransfer, mealDuration, availableMeals, travelMode, validPosition, easeLabel as labelEase, easeScore, smartHours, transferMinutes, validDailyHours, visitMinutes } from '@/services/schedule';
const router=useRouter();
let initial:any=null;try{initial=JSON.parse(tripStorage.getItem('tripPreferences')||'null')}catch{}
let replanCtxRaw: { city?: string; start_date?: string; end_date?: string; anchor_date?: string; anchor_time?: string } | null = null;
try { replanCtxRaw = JSON.parse(tripStorage.getItem('tripReplanContext') || 'null'); } catch {}
const savedPlan: TripPlan | null = JSON.parse(tripStorage.getItem('tripPlan') || 'null');
const config = {
  ...(initial || { city: '', travel_days: 3, traveler_count: 1, total_budget: 3000 }),
  preferences: [] as string[],
  ...(replanCtxRaw?.city && {
    city: replanCtxRaw.city,
    start_date: replanCtxRaw.start_date,
    end_date: replanCtxRaw.end_date,
  }),
};
import { companionProfile } from '@/services/companions'
const profile = companionProfile(config.travel_companions, config.child_ages, config.walking_preference)
const dailyHours = ref<DailyHours | null>(config.daily_hours || null);
const isShanghai = ['上海', '上海市'].includes(config.city);
const snapshotDates = { start_date: config.start_date, end_date: config.end_date };
const shanghaiSnapshot = ref<ShanghaiSnapshot | null>(null);
const shanghaiRefreshing = ref(false);
const shanghaiRefreshMessage = ref('');
let shanghaiPoll: ReturnType<typeof setTimeout> | undefined;
let shanghaiDisposed = false;

type StayDates = { city: string; start_date?: string; end_date?: string };
type SavedSelection = {
  version: number;
  config: string;
  places: RecommendationPlace[];
  decisions: Record<number, string>;
  preferredDates?: Record<number, string>;
  hotelPlan?: HotelPlanConfig;
  skipDatePrompt?: boolean;
};
function sameStay(stay?: StayDates | null) {
  return Boolean(stay && stay.city === config.city
    && stay.start_date === config.start_date && stay.end_date === config.end_date);
}
let savedSelection: SavedSelection | null = null;
let savedSelectionConfig: StayDates | undefined;
try {
  const selection = JSON.parse(tripStorage.getItem('tripSelection') || 'null') as SavedSelection | null;
  if (selection?.version === 4) {
    savedSelectionConfig = JSON.parse(selection.config);
    savedSelection = selection;
  }
} catch {}
const hotelDraftKey = 'tripHotelDraft';
const hotelDraft: (StayDates & { hotelPlan: HotelPlanConfig }) | null =
  JSON.parse(tripStorage.getItem(hotelDraftKey) || 'null');
const legacyHotelPlan = sameStay(savedSelectionConfig) ? savedSelection?.hotelPlan : undefined;
const restoredHotelPlan = hotelDraft && sameStay(hotelDraft) ? hotelDraft.hotelPlan : legacyHotelPlan;
const hotelPlan = ref<HotelPlanConfig>(restoredHotelPlan
  ?? (sameStay(savedPlan) ? savedPlan?.hotel_plan : undefined) ?? emptyHotelPlan());
const replanAddMode=computed(()=>!!replanCtxRaw);
let queuedPlaces: ReplanPayload['new_places'] = [];
try {
  if (replanCtxRaw) {
    const stored = JSON.parse(tripStorage.getItem('tripReplanNewPlaces') || '[]');
    if (Array.isArray(stored)) queuedPlaces = stored;
  }
} catch { /* A damaged draft does not block new selections. */ }
function saveHotelDraft() {
  if (replanAddMode.value) return;
  tripStorage.setItem(hotelDraftKey, JSON.stringify({
    city: config.city, ...snapshotDates, hotelPlan: hotelPlan.value,
  }));
}
if (legacyHotelPlan && !(hotelDraft && sameStay(hotelDraft))) saveHotelDraft();
watch(hotelPlan, saveHotelDraft, { flush: 'sync' });
const tabs=['美食','景点','活动','探索'];const category=ref(profile.tab);const index=ref(0);const places=ref<RecommendationPlace[]>([]);const decisions=ref<Record<number,string>>({});const photos=ref<Record<number,string>>({});const broken=ref<Record<number,boolean>>({});const loading=ref(false);const generating=ref(false);const notice=ref('');const progress=ref('正在生成行程……');
// 分页状态：每个“分类|来源”记录已加载页数、是否还有更多、是否正在追加。
const currentPage=ref<Record<string,number>>({});
const hasMore=ref<Record<string,boolean>>({});
const loadingMore=ref(false);
const foodGroups = ['全部', '本帮菜 / 地方菜', '小吃', '火锅', '烧烤', '日韩料理', '西餐', '咖啡甜品', '其他'];
const foodFilter = ref('全部');
const pageKey = computed(() => category.value === '美食' ? `美食|${foodFilter.value}` : category.value);
const categoryHasMore=computed(()=>!isShanghai && !!hasMore.value[pageKey.value]);
const visibleIds=ref<number[]>([]);
const chosen=computed(()=>places.value.filter(p=>decisions.value[p.id]==='yes'));
const newChoices = computed(() => chosen.value.filter(place => !alreadyScheduled(place)));
function hasCachedNotes(place: RecommendationPlace): boolean {
  return Boolean(usableSummary(place.recommendation_summary) || usableSummary(place.avoidance_summary));
}
const categoryPlaces = computed(() => {
  const cards = places.value.filter(p => visibleIds.value.includes(p.id) && p.category === category.value).sort((a, b) => Number(hasCachedNotes(b)) - Number(hasCachedNotes(a)))
  if (category.value !== '景点' || isShanghai) return cards
  return cards.filter(child => !cards.some(parent => {
    if (parent === child || parent.name === child.name) return false
    if (parent.poi_id && child.parent_id === parent.poi_id) return true
    if (parent.name.length >= 3 && child.address?.includes(parent.name) && !/附近|对面|旁/.test(child.address)) return true
    return child.typecode?.startsWith('11') && parent.typecode?.startsWith('11')
      && child.name.startsWith(parent.name) && validPosition(parent.location) && validPosition(child.location)
      && cityDistance(child.location, parent.location) < 0.3
  }))
})
const filtered=computed(()=>categoryPlaces.value.filter(place=>{
  if (category.value === '美食' && foodFilter.value !== '全部' && (place.food_category || '其他') !== foodFilter.value) return false;
  if (alreadyScheduled(place)) return false;
  if(decisions.value[place.id]==='yes')return false;
  // 高德和小红书可能用不同的 ID 返回合并规则认定的同一地点。
  const otherSource=place.source_type==='amap'?'xiaohongshu':place.source_type==='xiaohongshu'?'amap':null;
  return !otherSource || !chosen.value.some(p=>p.source_type===otherSource && p.city===place.city && p.category===place.category && p.name===place.name);
}));
watch(()=>filtered.value.length,length=>{
  index.value=Math.min(index.value,Math.max(0,length-1));
});
watch(foodFilter, () => { index.value = 0; if (!isShanghai && !DEMO_MODE) void load(); });
function focusPicked(place: RecommendationPlace) {
  focusedCard.value = place
  nextTick(() => document.querySelector('.photo')?.scrollIntoView({block:'nearest'}))
}
const focusedCard = ref<RecommendationPlace>();
const current = computed(() => focusedCard.value || filtered.value[index.value]);
const searchQuery = ref('');
const searchStatus = ref('');
const searchRemote = ref<RecommendationPlace[]>([]);
const extraCardIds = new Set<number>();
let searchController: AbortController | undefined;
let searchTimer: ReturnType<typeof setTimeout> | undefined;

const searchMatches = computed(() => {
  const query = placeKey(searchQuery.value) || searchQuery.value.trim();
  if (!query) return [];
  const snapshotCards = shanghaiSnapshot.value ? Object.values(shanghaiSnapshot.value.categories).flat() : [];
  const demoCards = DEMO_MODE && !AMAP_REST_ENABLED
    ? localRecommendationCards(config.city, config.start_date, config.end_date) : [];
  const corpus = new Map<string, { card: RecommendationPlace; local: boolean }>();
  const added = new Set(places.value.map(card => card.id));
  for (const card of [...places.value, ...snapshotCards, ...demoCards]) {
    if (![card.name, card.category, card.description, card.district, card.address].some(
      text => text && (placeKey(text) || text).includes(query),
    )) continue;
    const key = placeKey(card.name);
    if (!corpus.has(key)) corpus.set(key, { card, local: !extraCardIds.has(card.id) });
  }
  for (const card of searchRemote.value) {
    const key = placeKey(card.name);
    if (!corpus.has(key) && ![...corpus.values()].some(row => row.card.poi_id && row.card.poi_id === card.poi_id)) {
      const existing = added.has(card.id) ? places.value.find(place => place.id === card.id) : undefined;
      corpus.set(key, { card: existing || card, local: false });
    }
  }
  return [...corpus.values()].sort((left, right) =>
    Number(placeKey(right.card.name).includes(query)) - Number(placeKey(left.card.name).includes(query))
    || Number(right.local) - Number(left.local)).slice(0, 12);
});

function alreadyScheduled(place: RecommendationPlace) {
  if (!replanAddMode.value || !savedPlan) return false;
  const name = placeKey(place.name);
  return [...savedPlan.days.flatMap(day => [...day.attractions, ...day.meals.filter(meal => !meal.placeholder)]),
    ...(savedPlan.unscheduled_places || []).filter(item => savedPlan.weather_decisions?.[item.name] !== "exclude"), ...(savedPlan.weather_conflicts || []),
    ...(savedPlan.map_selection || []), ...queuedPlaces]
    .some(item => typeof item.name === 'string' && placeKey(item.name) === name);
}

function clearSearch() {
  searchQuery.value = '';
  searchStatus.value = '';
  searchRemote.value = [];
  clearTimeout(searchTimer);
  searchController?.abort();
}

async function runSearch() {
  clearTimeout(searchTimer);
  searchController?.abort();
  const query = searchQuery.value.trim();
  if (!query) return;
  if (!AMAP_REST_ENABLED) {
    searchStatus.value = searchMatches.value.length ? '本地推荐库' : '本地推荐库没有匹配地点。';
    return;
  }
  const controller = new AbortController();
  searchController = controller;
  searchStatus.value = '正在补充同城高德地点…';
  try {
    const cards = await searchPlaceCards(config.city, query, snapshotDates, controller.signal);
    if (controller.signal.aborted) return;
    searchRemote.value = cards;
    searchStatus.value = '';
  } catch {
    if (!controller.signal.aborted) searchStatus.value = '高德搜索暂不可用，可使用推荐库里的结果。';
  }
}

watch(searchQuery, query => {
  searchRemote.value = [];
  searchStatus.value = '';
  searchController?.abort();
  clearTimeout(searchTimer);
  if (query.trim()) searchTimer = setTimeout(runSearch, 300);
});

function registerSearchCard(card: RecommendationPlace) {
  const existing = places.value.find(place => place.id === card.id || (place.poi_id && place.poi_id === card.poi_id)
    || placeKey(place.name) === placeKey(card.name));
  if (existing) return existing;
  const normalized = card.category === '地标' ? { ...card, category: '探索' } : card;
  extraCardIds.add(normalized.id);
  places.value = [normalized, ...places.value];
  return normalized;
}

function showSearchCard(card: RecommendationPlace) {
  focusedCard.value = registerSearchCard(card);
  clearSearch();
}

function pickSearchCard(card: RecommendationPlace) {
  if (alreadyScheduled(card)) return;
  requestDate(registerSearchCard(card));
  clearSearch();
}

const photoNameKey = (name: string) => name.normalize('NFKC').replace(/\s+/g, '');
const bundledPhotos = new Map(shanghaiCardPhotos.map(row => [photoNameKey(row.name), row]));
function shanghaiPhoto(place: RecommendationPlace, snapshot: ShanghaiSnapshot | null) {
  const bundled = bundledPhotos.get(photoNameKey(place.name));
  if (bundled) {
    return {
      credit: { source_url: bundled.sourceUrl, credit: bundled.credit },
      portrait: bundled.portrait,
      url: import.meta.env.BASE_URL + 'shanghai-card-photos/' + bundled.file,
    };
  }
  const credit = snapshot?.photos?.[place.id];
  return credit ? { credit, url: shanghaiCardPhotoUrl(place.id), portrait: false } : undefined;
}

const currentShanghaiPhoto = computed(() => isShanghai && current.value
  ? shanghaiPhoto(current.value, shanghaiSnapshot.value)
  : undefined);
const remoteCredits=ref<Record<number,string>>({})
const photoCredit = computed(() => {
  const place=current.value
  if (!place || !remoteCredits.value[place.id]) return currentShanghaiPhoto.value?.credit
  const credit=remoteCredits.value[place.id]
  return {credit,source_url:credit==='小红书'?'https://www.xiaohongshu.com/':place.source_type==='amap'?place.source_url:'https://www.amap.com/'}
});
const photoUrl = computed(() => {
  const place = current.value;
  if (!place) return '';
  if (isShanghai) return currentShanghaiPhoto.value?.url || photos.value[place.id]
  return DEMO_MODE ? place.image_url : photos.value[place.id]
});

watch([filtered, index, shanghaiSnapshot], ([cards, position, snapshot]) => {
  if (!isShanghai || !snapshot) return;
  for (const next of cards.slice(position + 1, position + 3)) {
    const photo = shanghaiPhoto(next, snapshot);
    if (photo) {
      const image = new Image();
      image.src = photo.url;
    }
  }
});
const insightCache=ref<Record<number,PlaceInsights|null>>({});
const insightLoading=ref(false);
const insightMessage=ref('');
const insight=computed(()=>current.value?insightCache.value[current.value.id]:null);
function usableSummary(text?: string | null): string {
  const value = text?.replace(/#[^#\s]+\[话题\]#|#[^#\s，。！？、；：,.!?;:]+#?/gu, '').trim() ?? '';
  if ((value.match(/[\u3400-\u9fff]/gu) ?? []).length < 3) return '';
  return /^(?:原文)?未提及(?:避雷(?:信息)?)?[。！!，,\s]*$/.test(value) ? '' : value;
}

const summaryPoints = computed(() => ({
  recommendation: usableSummary(insight.value?.recommendation_summary?.replace(
    /^(?:\s*\*{0,2}\s*推荐(?:理由|原因)?\s*\*{0,2}\s*[：:]\s*\*{0,2}\s*)+/u, '',
  )) || '暂无可引用的用户帖推荐',
  avoidance: usableSummary(insight.value?.avoidance_summary?.replace(
    /^(?:\s*\*{0,2}\s*避雷(?:提醒|建议)?\s*\*{0,2}\s*[：:]\s*\*{0,2}\s*)+/u, '',
  )),
}));
const insightSource=computed(()=>{try{const u=new URL(insight.value?.source_url||'');return u.protocol==='https:' && (u.hostname==='xiaohongshu.com'||u.hostname.endsWith('.xiaohongshu.com')||u.hostname==='xhslink.com')?u.href:''}catch{return ''}});
const insightSources=computed(()=>{
  const out:PlaceSource[]=[];const seen=new Set<string>();
  for(const src of insight.value?.sources||[]){
    try{
      const u=new URL(src.url);
      if(!['https:','http:'].includes(u.protocol)||seen.has(u.href))continue;
      seen.add(u.href);out.push({title:src.title,author:src.author,url:u.href});
    }catch{/* 忽略非法链接 */}
  }
  return out;
});
const manualInsights = new Set<number>();
let insightRequest=0;
async function loadInsights(place: RecommendationPlace | undefined, manual=false){
  insightMessage.value='';
  const request=++insightRequest;
  insightLoading.value=false;
  if(!place)return;
  if(!manual){
    if (manualInsights.has(place.id) || insightCache.value[place.id]) return;
    const recommendation = usableSummary(place.recommendation_summary);
    const avoidance = usableSummary(place.avoidance_summary);
    if(recommendation || avoidance){
      const sources = place.insight_sources;
      insightCache.value[place.id] = {
        recommendation_summary: recommendation, avoidance_summary: avoidance,
        source_url: place.insight_url || place.source_url, source_name: place.source_name,
        sources, source_count: sources?.length || undefined,
      };
      return;
    }
    return;
  }
  insightLoading.value=true;
  try{
    insightCache.value[place.id]=await readNotes(place);
    manualInsights.add(place.id);
    if(request===insightRequest) insightMessage.value='';
  }catch(error){if(request===insightRequest)insightMessage.value=error instanceof Error ? error.message : "笔记请求失败，请重试";}finally{if(request===insightRequest)insightLoading.value=false;}
}
const pendingNotes = new Map<number, ReturnType<typeof getPlaceInsights>>();
function readNotes(place:RecommendationPlace) {
  const pending = pendingNotes.get(place.id)
  if (pending) return pending
  const task = getPlaceInsights(place.city,place.name,place.category).finally(()=>pendingNotes.delete(place.id))
  pendingNotes.set(place.id, task)
  return task
}
const attempted = new Set<number>()
watch([current,index], ([place,i],_,cleanup)=>{
  if (!place || focusedCard.value || !XHS_ENABLED) return
  const timer=setTimeout(async ()=>{
    const next=filtered.value[i+1]
    if (!next || pendingNotes.size || usableSummary(next.recommendation_summary) || insightCache.value[next.id] || attempted.has(next.id)) return
    attempted.add(next.id)
    try {
      const result=await readNotes(next)
      if (result) insightCache.value[next.id]=result
    } catch { /* 保留手动重试入口 */ }
  },2200)
  cleanup(()=>clearTimeout(timer))
},{immediate:true})
watch(current,place=>void loadInsights(place),{immediate:true});
const safeSource=computed(()=>{try{const u=new URL(current.value?.source_url||'');return ['https:','http:'].includes(u.protocol)?u.href:''}catch{return ''}});
const filtersElement = ref<HTMLElement>();
const filtersHeight = ref(0);
let filtersObserver: ResizeObserver | undefined;
onMounted(() => {
  filtersObserver = new ResizeObserver(entries => {
    filtersHeight.value = entries[0]?.borderBoxSize[0]?.blockSize || filtersElement.value?.offsetHeight || 0;
  });
  if (filtersElement.value) filtersObserver.observe(filtersElement.value);
});
onBeforeUnmount(() => filtersObserver?.disconnect());
const bulkMode = ref(false);
const bulkIds = ref<number[]>([]);
function removeSelected() {
  for (const id of bulkIds.value) removePick(id);
  bulkIds.value = [];
  bulkMode.value = false;
}
const picked=computed(()=>places.value.filter(p=>['yes','maybe'].includes(decisions.value[p.id])));
watch(() => picked.value.map(place => place.id), ids => {
  bulkIds.value = bulkIds.value.filter(id => ids.includes(id));
});
const quoted=computed(()=>chosen.value.filter(p=>p.price_evidence));
const estimate=computed(()=>Math.round(quoted.value.reduce((sum,p)=>sum+p.price_evidence!.amount*config.traveler_count,0)*100)/100);
const preferredDates = ref<Record<number, string>>({});
const datePlace = ref<RecommendationPlace>();
const skipDatePrompt = ref(!replanAddMode.value && sameStay(savedSelectionConfig) && savedSelection?.skipDatePrompt === true);
const calendarDates = computed(() => {
  if (replanAddMode.value && savedPlan) return savedPlan.days.map(day => day.date);
  return Array.from({ length: Number(config.travel_days) }, (_, index) => {
    const date = new Date(`${config.start_date}T00:00:00Z`);
    date.setUTCDate(date.getUTCDate() + index);
    return Number.isFinite(date.getTime()) ? date.toISOString().slice(0, 10) : '';
  }).filter(Boolean);
});
const departureConfig = computed(() => replanAddMode.value ? (savedPlan?.departure || defaultDeparture) : config.departure || defaultDeparture);
const finalStopLocation = computed(() => {
  const hub = departureConfig.value.hub;
  if (!hub) return;
  const lastDate = calendarDates.value[calendarDates.value.length - 1];
  const locations = chosen.value.flatMap(card => (!preferredDates.value[card.id] || preferredDates.value[card.id] === lastDate)
    && validPosition(card.location) ? [card.location] : []);
  return locations.sort((a, b) => cityDistance(a, hub.location) - cityDistance(b, hub.location))[0];
});
function capacity(index: number, placesForDay: RecommendationPlace[]) {
  const plan = replanAddMode.value ? savedPlan : null;
  const day = plan?.days[index];
  if (day?.schedule_locked || (day && replanCtxRaw?.anchor_date && day.date < replanCtxRaw.anchor_date)) return { start: 0, end: 0, minutes: 0 };
  const { start, end } = dayWindow(index, calendarDates.value.length,
    plan ? plan.arrival_time : config.arrival_time, plan ? plan.departure_time : config.departure_time,
    departureConfig.value, day?.transportation || config.transportation, finalStopLocation.value,
    plan ? (day && plan.day_hours?.[day.date]) || plan.daily_hours : dailyHours.value,
    plan ? plan.itinerary_pace : config.itinerary_pace);
  const anchor = replanCtxRaw?.anchor_date === day?.date && replanCtxRaw?.anchor_time
    ? clockMinutes(replanCtxRaw.anchor_time) : 0;
  const earliest = Math.max(start, anchor, day?.schedule_not_before || 0, day?.replan_not_before || 0);
  const dates = calendarDates.value;
  const hotels = plan?.hotel_plan || hotelPlan.value;
  const origin = day?.start_hotel || hotelAt(hotels, dates[Math.max(0, index - 1)]);
  const terminal = index < dates.length - 1 ? day?.end_hotel || hotelAt(hotels, dates[index]) : null;
  const located = (cards: RecommendationPlace[]) => cards.map(card => card.location).filter(validPosition);
  const dayPoints = located(placesForDay);
  const points = dayPoints.length ? dayPoints : located(chosen.value);
  const center = points.reduce<Location | undefined>((point, current, _, all) => ({
    latitude: (point?.latitude || 0) + current.latitude / all.length,
    longitude: (point?.longitude || 0) + current.longitude / all.length,
  }), undefined);
  const mode = travelMode(day?.transportation || config.transportation);
  const outbound = origin && !anchor ? (day?.hotel_outbound?.minutes ?? estimatedTransfer(origin.location, center, mode)) : 0;
  const inbound = terminal ? (day?.hotel_return?.minutes ?? estimatedTransfer(center, terminal.location, mode)) : 0;
  return { start: earliest, end: end - inbound, minutes: Math.max(0, end - earliest - outbound - inbound) };
}
const resolvedDistricts = ref<Record<number, string>>({});
watch(chosen, (cards, _, onCleanup) => {
  if (!AMAP_REST_ENABLED) return;
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  const pending = cards.filter(card => !card.district && !(card.id in resolvedDistricts.value));
  let index = 0;
  async function fillDistrict() {
    while (!controller.signal.aborted && index < pending.length) {
      const card = pending[index++];
      try {
        const point = validPosition(card.location) ? card.location
          : (await locateMapPlace(config.city, card.name, controller.signal, card.category).catch(() => null))?.location;
        const result = await resolveDistrict(config.city, point, card.address, controller.signal);
        if (!controller.signal.aborted) resolvedDistricts.value[card.id] = result || '';
      } catch { /* usable district suggestions remain available for other cards */ }
    }
  }
  for (let worker = 0; worker < Math.min(3, pending.length); worker++) void fillDistrict();
});
const hotelSuggestions = computed(() =>
  suggestHotelDistricts(chosen.value, calendarDates.value, preferredDates.value, resolvedDistricts.value));
const dateOptions = computed(() => calendarDates.value.map((date, index) => {
  const place = datePlace.value;
  const selected = chosen.value.filter(card => preferredDates.value[card.id] === date && card.id !== place?.id);
  const day = replanAddMode.value ? savedPlan?.days[index] : undefined;
  const stops = day ? [...day.attractions, ...day.meals].filter(stop => stop.status !== 'visited'
    && !('type' in stop && stop.placeholder)) : [];
  const window = capacity(index, place ? [...selected, place] : selected);
  const covered = new Set(day?.meals.filter(meal => !meal.placeholder).map(meal => meal.type));
  const missing = availableMeals(window.start, window.end, day?.meal_overrides)
    .filter(meal => !covered.has(meal)).slice(selected.filter(card => card.category === '美食').length)
    .map(meal => day?.meal_overrides?.[meal] ?? mealDuration);
  const spent = selected.reduce((total, stop) => total + visitMinutes(stop.category, stop.visit_duration, stop.name), 0)
    + stops.reduce((total, stop) => total + visitMinutes('type' in stop ? '美食' : stop.category, stop.visit_duration, stop.name), 0);
  const remaining = Math.max(0, window.minutes - spent - missing.reduce((sum, minutes) => sum + minutes, 0)
    - Math.max(0, stops.length + selected.length - 1) * transferMinutes);
  const needed = place ? visitMinutes(place.category, place.visit_duration, place.name)
    - (place.category === '美食' ? missing[0] ?? 0 : 0)
    + (stops.length + selected.length ? transferMinutes : 0) : 0;
  return { date, index, remaining, disabled: Boolean(
    !window.minutes || (place && (remaining < needed
      || (place.event_start && date < place.event_start) || (place.event_end && date > place.event_end))),
  ) };
}));
const ease = computed(() => {
  if (!chosen.value.length) return 100;
  let flexibleMeals = chosen.value.filter(card => card.category === '美食' && !preferredDates.value[card.id]).length;
  let minuteTotal = 0;
  let mealTotal = 0;
  let activeDays = 0;
  for (const [index, date] of calendarDates.value.entries()) {
    const assigned = chosen.value.filter(card => preferredDates.value[card.id] === date);
    const window = capacity(index, assigned);
    minuteTotal += window.minutes;
    if (!window.minutes) continue;
    activeDays++;
    const unfilled = Math.max(0, availableMeals(window.start, window.end).length
      - assigned.filter(card => card.category === '美食').length);
    const covered = Math.min(flexibleMeals, unfilled);
    flexibleMeals -= covered;
    mealTotal += unfilled - covered;
  }
  const transfers = Math.max(0, chosen.value.length - activeDays);
  const used = chosen.value.reduce((total, place) => total + visitMinutes(place.category, place.visit_duration, place.name),
    transfers * transferMinutes + mealTotal * mealDuration);
  return easeScore(used, minuteTotal);
});
const easeClass = computed(() => ease.value >= 50 ? 'green' : ease.value >= 30 ? 'yellow' : ease.value >= 15 ? 'orange' : 'red');
const easeLabel = computed(() => labelEase(ease.value));
watch(category, () => { index.value = 0; void load(); });
function saveSelection() {
  if (replanAddMode.value) return false;
  return tripStorage.setItem('tripSelection', JSON.stringify({
    version: 4, config: JSON.stringify(config), places: places.value, decisions: decisions.value, preferredDates: preferredDates.value, skipDatePrompt: skipDatePrompt.value,
  }));
}
watch([decisions, preferredDates, skipDatePrompt], saveSelection, { deep: true });
watch(dailyHours, hours => {
  if (replanAddMode.value || !validDailyHours(hours)) return;
  config.daily_hours = hours;
  tripStorage.setItem('tripPreferences', JSON.stringify(config));
  saveSelection();
});

function markBroken() { if (current.value) broken.value[current.value.id] = true; }

function requestDate(place: RecommendationPlace, forcePrompt = false) {
  datePlace.value = place;
  if (skipDatePrompt.value && !forcePrompt) pickDate();
}

function pickDate(date?: string) {
  const place = datePlace.value;
  if (!place) return;
  if (focusedCard.value?.id === place.id) focusedCard.value = undefined;
  if (date) preferredDates.value[place.id] = date;
  else delete preferredDates.value[place.id];
  decisions.value[place.id] = 'yes';
  datePlace.value = undefined;
  index.value = Math.min(index.value, Math.max(0, filtered.value.length - 1));
}

function removePick(id: number) {
  delete decisions.value[id];
  delete preferredDates.value[id];
}

function choose(value: string) {
  if (!current.value) return;
  if (value === 'yes') {
    requestDate(current.value);
    return;
  }
  delete preferredDates.value[current.value.id];
  decisions.value[current.value.id] = value;
  if (index.value < filtered.value.length - 1) index.value++;
}

function placeKey(name: string) {
  return name.normalize('NFKC').replace(/\s+/g, '').replace(/^上海/, '').toLowerCase();
}

function uniqueAcrossCategories(cards: RecommendationPlace[]) {
  const rank = ['活动', '美食', '景点', '探索'];
  const byName = new Map<string, RecommendationPlace>();
  for (const card of cards) {
    const key = placeKey(card.name);
    const prior = byName.get(key);
    if (!prior || decisions.value[card.id] === 'yes' ||
        (decisions.value[prior.id] !== 'yes' && rank.indexOf(card.category) < rank.indexOf(prior.category))) {
      byName.set(key, card);
    }
  }
  return [...byName.values()];
}

let recommendationRequest=0;
const categoryCache=new Map<string,{time:number,data:RecommendationPlace[],message:string}>();
const xhsPending=ref(false);
function showShanghai() {
  const snapshot = shanghaiSnapshot.value;
  if (!snapshot) return;
  const allGroups = Object.values(snapshot.categories);
  const availableIds = new Set(allGroups.flat().map(place => place.id));
  // “地标”分类已并入“探索”：探索读取快照中的地标组，其余分类各取对应组。
  const sourceKey = category.value === '探索' ? '地标' : category.value;
  const groups = [snapshot.categories[sourceKey] ?? []];
  const summaryPriority = (place: RecommendationPlace) =>
    2 * Number(Boolean(usableSummary(place.recommendation_summary))) +
    Number(Boolean(usableSummary(place.avoidance_summary)));
  const groupCards = groups.flat()
    .sort((first, second) => Number(hasCachedNotes(second)) - Number(hasCachedNotes(first)) || summaryPriority(second) - summaryPriority(first) || profile.score(second) - profile.score(first));
  const ids = new Set<number>();
  const visible = groupCards.filter(place => {
    if (ids.has(place.id)) return false;
    ids.add(place.id);
    return true;
  }).map(place => place.category === '地标' ? { ...place, category: '探索' } : place);
  places.value = [...visible, ...places.value.filter(place => !ids.has(place.id)
    && (availableIds.has(place.id) || extraCardIds.has(place.id) || decisions.value[place.id] === 'yes'))];
  visibleIds.value = [...ids];
  index.value = 0;
  notice.value = '';
}

async function pollShanghai() {
  if (shanghaiDisposed) return;
  try {
    const snapshot = await getShanghaiSnapshot(snapshotDates);
    if (shanghaiDisposed) return;
    shanghaiSnapshot.value = snapshot;
    shanghaiRefreshMessage.value = snapshot.refresh.message;
    shanghaiRefreshing.value = snapshot.refresh.status === 'running';
    if (shanghaiRefreshing.value) {
      shanghaiPoll = setTimeout(pollShanghai, 1800);
    } else {
      showShanghai();
    }
  } catch {
    if (shanghaiDisposed) return;
    shanghaiRefreshing.value = false;
    shanghaiRefreshMessage.value = '暂时无法检查更新进度，现有卡片仍可浏览。';
  }
}

async function refreshShanghai() {
  if (DEMO_MODE && !AMAP_REST_ENABLED) {
    await load(true);
    return;
  }
  shanghaiRefreshing.value = true;
  try {
    const state = await refreshShanghaiSnapshot(snapshotDates);
    if (shanghaiDisposed) return;
    shanghaiRefreshMessage.value = state.message;
    shanghaiPoll = setTimeout(pollShanghai, 1200);
  } catch {
    shanghaiRefreshing.value = false;
    shanghaiRefreshMessage.value = '暂时无法启动更新，现有卡片仍可浏览。';
  }
}

onBeforeUnmount(() => {
  shanghaiDisposed = true;
  clearTimeout(shanghaiPoll);
  clearTimeout(searchTimer);
  searchController?.abort();
});

async function load(refresh=false, append=false){
  if (isShanghai) {
    if (shanghaiSnapshot.value) {
      showShanghai();
      return;
    }
    loading.value = true;
    try {
      await pollShanghai();
      showShanghai();
    } finally {
      loading.value = false;
    }
    return;
  }
  const request=++recommendationRequest;
  const key = pageKey.value;
  if(refresh)categoryCache.delete(key);
  const page=append ? (currentPage.value[key]||1)+1 : 1;
  const payload={city:config.city,preferences:config.preferences||[],travel_companions:config.travel_companions,child_ages:config.child_ages,walking_preference:config.walking_preference,budget_level:config.total_budget/(config.travel_days*config.traveler_count)<300?'经济型':config.total_budget/(config.travel_days*config.traveler_count)>800?'品质型':'适中',category:category.value,food_category:category.value==='美食' && foodFilter.value!=='全部' ? foodFilter.value : undefined,start_date:config.start_date,end_date:config.end_date,limit:12,page};
  const replaceApply=(data:RecommendationPlace[])=>{
    const retained=places.value.filter(p=>!data.some(r=>r.id===p.id));
    places.value=uniqueAcrossCategories([...data,...retained]);visibleIds.value=data.map(p=>p.id);
  };
  const appendApply=(data:RecommendationPlace[])=>{
    const existing=new Set(visibleIds.value);
    const fresh=data.filter(p=>!existing.has(p.id));
    if(!fresh.length)return;
    const retained=places.value.filter(p=>!fresh.some(r=>r.id===p.id));
    places.value=uniqueAcrossCategories([...retained,...fresh]);
    visibleIds.value=[...visibleIds.value,...fresh.map(p=>p.id)];
  };
  if(!append){
    loading.value=true;xhsPending.value=false;visibleIds.value=[];notice.value='正在查询地点……';index.value=0;
    currentPage.value[key]=0;hasMore.value[key]=false;
    const cached=categoryCache.get(key);
    if(cached && Date.now()-cached.time<300000){replaceApply(cached.data);notice.value=cached.message;loading.value=false;currentPage.value[key]=1;return;}
  } else {
    loadingMore.value=true;
  }
  let base:RecommendationPlace[]=[];let baseMessage='';let baseHasMore=false;
  let xhsData:RecommendationPlace[]=[];let xhsMessage='';let xhsHasMore=false;let prefetchPending=false;
  const show=()=>{
    const samePlace = (a:RecommendationPlace,b:RecommendationPlace) => a.name === b.name || !!a.poi_id && a.poi_id === b.poi_id
    const combined = base.map(place => {
      const note = xhsData.find(n => samePlace(n, place))
      return note ? {...place, recommendation_summary:note.recommendation_summary,
        avoidance_summary:note.avoidance_summary, insight_url:note.source_url} : place
    })
    combined.push(...xhsData.filter(note => !base.some(place => samePlace(note, place))))
    combined.sort((a,b)=>profile.score(b)-profile.score(a));
    if(append){appendApply(combined);}else{replaceApply(combined);}
    hasMore.value[key]=baseHasMore||xhsHasMore;
    currentPage.value[key]=page;
    notice.value=[...new Set([baseMessage,xhsMessage,xhsPending.value?'小红书在后台补充，可先挑选已有地点，补齐后本页自动更新':''].filter(Boolean))].join('；');
    if(!append && !xhsPending.value && combined.length)categoryCache.set(key,{time:Date.now(),data:combined,message:notice.value});
  };
  const tasks:Promise<void>[]=[];
  tasks.push((async()=>{try{const res=await getRecommendedPlaces({...payload,source:'amap'},refresh);if(request!==recommendationRequest)return;base=res.data;baseMessage=res.message;baseHasMore=!!res.has_more;show();}catch(e:any){if(request===recommendationRequest){baseMessage=e.message;show();}}finally{if(request===recommendationRequest){loading.value=false;loadingMore.value=false;}}})());
  if (XHS_ENABLED) {
    if(!append)xhsPending.value=true;
    tasks.push((async()=>{try{const res=await getRecommendedPlaces({...payload,source:'xiaohongshu'},refresh);if(request!==recommendationRequest)return;xhsData=res.data;xhsMessage=res.message;xhsHasMore=!!res.has_more;prefetchPending=!!res.prefetch_pending;}catch(e:any){if(request===recommendationRequest)xhsMessage=e.message;}finally{if(request===recommendationRequest){xhsPending.value=false;loading.value=false;loadingMore.value=false;show();}}})());
  }
  await Promise.all(tasks);
  if(prefetchPending && !append)schedulePrefetchPoll({...payload,source:'hybrid'},key,PREFETCH_POLL_ATTEMPTS);
}
function loadMore(){ if(!loadingMore.value && categoryHasMore.value) void load(false,true); }
const PREFETCH_POLL_DELAY=20000;const PREFETCH_POLL_ATTEMPTS=3;
function schedulePrefetchPoll(pollPayload:{city:string;preferences:string[];travel_companions:string;budget_level:string;source:'hybrid'|'amap'|'xiaohongshu';category?:string;food_category?:string;start_date?:string;end_date?:string;limit?:number},key:string,attempts:number){
  setTimeout(async()=>{
    if(shanghaiDisposed || pageKey.value !== key || !visibleIds.value.length)return;
    try{
      const res=await getRecommendedPlaces({...pollPayload});
      if(res.prefetch_pending){
        if(attempts>1)schedulePrefetchPoll(pollPayload,key,attempts-1);
        return;
      }
      if (shanghaiDisposed || pageKey.value !== key) return;
      res.data.sort((a,b)=>profile.score(b)-profile.score(a));
      const retained=places.value.filter(p=>!res.data.some(r=>r.id===p.id));
      places.value=uniqueAcrossCategories([...res.data,...retained]);visibleIds.value=res.data.map(p=>p.id);
      if(res.data.length)categoryCache.set(key,{time:Date.now(),data:res.data,message:res.message});
      notice.value=res.message;
    }catch{/* 轮询失败静默忽略，用户仍可手动点击“重新获取” */}
  },PREFETCH_POLL_DELAY);
}
const fetchingPhotos=ref(new Set<number>())
async function loadPhoto(place: RecommendationPlace) {
  const id = place.id
  if (DEMO_MODE || photos.value[id] || fetchingPhotos.value.has(id) ||
      (isShanghai && shanghaiPhoto(place, shanghaiSnapshot.value))) return
  fetchingPhotos.value.add(id)
  const result = await getPlacePhoto(place.name, place.city)
  fetchingPhotos.value.delete(id)
  if (!result) return
  if (shanghaiDisposed) {
    URL.revokeObjectURL(result.photo_url)
    return
  }
  const keys = Object.keys(photos.value).map(Number)
  const oldest = keys.find(key => key !== current.value?.id)
  if (oldest !== undefined && keys.length >= 12) {
    URL.revokeObjectURL(photos.value[oldest])
    delete photos.value[oldest]
    delete remoteCredits.value[oldest]
  }
  photos.value[id] = result.photo_url
  remoteCredits.value[id] = result.source
  broken.value[id] = false
}
watch([current, filtered, index], ([place, cards, position], _, cleanup) => {
  if (!place || DEMO_MODE) return
  void loadPhoto(place)
  if (focusedCard.value || isShanghai) return
  const timer = setTimeout(() => cards.slice(position+1, position+3).forEach(loadPhoto), 200)
  cleanup(() => clearTimeout(timer))
}, {immediate:true})
onBeforeUnmount(() => Object.values(photos.value).forEach(url => URL.revokeObjectURL(url)))

function confirmAddPlaces(){
  const added=newChoices.value.map(p=>({
    name:p.name,city:p.city,category:p.category,description:p.description,
    rating:p.rating,image_url:p.image_url,estimated_cost:p.estimated_cost,price_evidence:p.price_evidence,
    source_name:p.source_name,source_url:p.source_url,preferred_date:preferredDates.value[p.id],
    location:p.location,address:p.address,opening_hours:p.opening_hours,avoidance_summary:p.avoidance_summary,
    event_start:p.event_start,event_end:p.event_end,visit_duration:p.visit_duration,
  }));
  tripStorage.setItem('tripReplanNewPlaces',JSON.stringify([...queuedPlaces, ...added]));
  router.push('/result');
}
function cancelReplanAdd(){
  router.push('/result');
}
let generationController:AbortController|undefined;
let generationDisposed=false;
onBeforeUnmount(()=>{generationDisposed=true;generationController?.abort();});
async function generate() {
  const controller = new AbortController();
  generationController = controller;
  generating.value = true;
  progress.value = '正在生成行程…';
  try {
    const request: TripFormData = {
      ...config,
      daily_hours: dailyHours.value,
      hotel_plan: hotelPlan.value,
      selected_places: chosen.value.map(place => ({
        ...place, preferred_date: preferredDates.value[place.id],
        avoidance_summary: insightCache.value[place.id]?.avoidance_summary || place.avoidance_summary,
      })),
      excluded_places: places.value.filter(place => decisions.value[place.id] === 'no').map(place => place.name),
      // Each new card generation requires fresh consent, even on the same dates.
      weather_decisions: {},
    };
    const response = await generateTripPlanStream(request, {
      signal: controller.signal,
      onEvent: event => { if (event.type === 'progress') progress.value = event.message || '正在规划……'; },
    });
    if (generationDisposed || controller.signal.aborted) return;
    if (!response.data) throw Error(response.message || '未获得行程');
    if (!tripStorage.setItem('tripPlan', JSON.stringify(response.data))) {
      throw new Error('行程已生成，但浏览器无法保存结果。');
    }
    // Keep edits made while the request was running for the next generation.
    if (hotelPlan.value === request.hotel_plan && saveSelection()) {
      tripStorage.removeItem(hotelDraftKey);
    }
    for (const key of ['tripPlanVersions', 'tripReplanContext', 'tripReplanNewPlaces']) tripStorage.removeItem(key);
    if (await router.push('/result')) throw new Error('行程已生成，打开结果页失败。');
  } catch (error: any) {
    if (!controller.signal.aborted) message.error(error.message || '生成失败，请重试');
  } finally {
    generating.value = false;
  }
}
onMounted(() => {
  if (initial && LOCAL_DEMO && !demoCities.includes(String(config.city).replace(/市$/, ''))) {
    message.info('当前为离线演示，请选择上海或北京。');
    void router.replace('/');
    return;
  }
  if (!initial) {
    void router.replace('/');
    return;
  }
  if (!replanAddMode.value && savedSelection && Array.isArray(savedSelection.places)
    && sameStay(savedSelectionConfig)) {
    places.value = savedSelection.places.map(place => place.category === '地标' ? { ...place, category: '探索' } : place);
    decisions.value = savedSelection.decisions || {};
    preferredDates.value = savedSelection.preferredDates || {};
    for (const place of places.value) if (place.reason === '高德地点检索') extraCardIds.add(place.id);
  }
  void load();
});
</script>
<style scoped>
.discovery { max-width: 1360px; margin: auto; padding: 32px 24px 64px; }
.discovery-heading, .heading-actions, .trip-meta, .insight-heading, .card-footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.discovery-heading, .insight-heading, .card-footer { justify-content: space-between; }
.discovery-heading { gap: 16px; margin-bottom: 24px; }
h1 { margin: 0 0 8px; }
.trip-meta { gap: 6px; }
.heading-actions a:hover { color: var(--color-primary-hover); }
.replan-banner {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  padding: 16px;
  margin-bottom: 16px;
  background: var(--color-primary-soft);
}
.replan-banner span { flex: 1 1 320px; }

.discovery-workspace {
  display: grid;
  grid-template: "filters stage sidebar" minmax(0, 1fr) "filters generate sidebar" auto / 250px minmax(0, 1fr) 320px;
  align-items: start;
  gap: 16px;
}
.discovery-filters, .discovery-sidebar { display: grid; min-width: 0; gap: 16px; }
.discovery-filters { grid-area: filters; }
.card-stage { grid-area: stage; min-width: 0; }
.discovery-sidebar {
  grid-area: sidebar;
  position: sticky;
  top: 84px;
  align-content: start;
}
.filter-panel, .summary, .picked, .generation-panel { padding: 16px; }
.filter-panel h2, .summary h2, .picked h2 { margin: 0 0 12px; font-size: 16px; }

.card-search {
  display: flex;
  align-items: end;
  position: relative;
  gap: 4px;
}
.card-search-input { display: grid; gap: 4px; min-width: 0; flex: 1; font-size: 12px; }
.card-search-input input { width: 100%; min-width: 0; }
.card-search > button { padding-inline: 6px; white-space: nowrap; }
.card-search-matches {
  position: absolute;
  z-index: 5;
  top: calc(100% + 4px);
  inset-inline-start: 0;
  width: min(360px, calc(100vw - 66px));
  max-height: 360px;
  overflow: auto;
  overflow-wrap: anywhere;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-float);
  padding: 8px;
}
.card-search-matches p { margin: 4px 8px; font-size: 12px; }
.card-search-matches ul { list-style: none; padding: 0; margin: 0; }
.card-search-matches li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 8px; border-bottom: 1px solid var(--border-subtle); }
.card-search-matches small { display: block; color: var(--text-muted); }
.card-search-actions { display: flex; gap: 4px; }

.refresh-row { display: flex; justify-content: flex-end; margin: 8px 0 12px; }
.refresh-row button, .food-filters button { min-height: 30px; padding: 4px 8px; font-size: 12px; }
.category-list { display: grid; gap: 6px; }
.category-list button {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 38px;
  padding: 4px 10px;
  border: 1.5px solid var(--border-subtle);
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-weight: 600;
  cursor: pointer;
}
.category-list button:hover { border-color: var(--color-primary); }
.category-list button[aria-pressed="true"],
.food-filters button[aria-pressed="true"],
.decisions .btn-secondary[aria-pressed="true"] {
  border-color: var(--color-primary);
  background: var(--color-primary-soft);
  color: var(--color-primary-hover);
}
.category-list .pill { background: var(--color-primary); color: var(--bg-surface); }
.food-filters { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
.food-filters button { border-radius: var(--radius-pill); }
.notice { margin: 0; color: var(--text-secondary); font-size: 12px; }
.notice:not(:empty) { margin-top: 8px; }

.summary-values { display: grid; gap: 12px; }
.summary-line { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 2px 8px; }
.summary-line span, .summary-cost > small { color: var(--text-muted); font-size: 12px; }
.summary-line strong { font-family: var(--font-num); }
.summary-line small { font-size: 11px; }
.summary-cost { padding-top: 12px; border-top: 1px solid var(--border-subtle); }
.summary-cost strong { font-size: 18px; overflow-wrap: anywhere; }
.summary progress {
  display: block;
  appearance: none;
  width: 100%;
  height: 6px;
  margin-top: 6px;
  border: 0;
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  color: inherit;
}
.summary progress::-webkit-progress-bar { background: var(--bg-subtle); border-radius: var(--radius-pill); }
.summary progress::-webkit-progress-value { background: currentColor; border-radius: var(--radius-pill); }
.summary progress::-moz-progress-bar { background: currentColor; border-radius: var(--radius-pill); }
.green { color: var(--status-success); }
.yellow, .orange { color: var(--status-warning); }
.red, .warning { color: #B91C1C; }
.warning { margin: 12px 0 0; padding: 8px; background: var(--status-danger-bg); border-radius: var(--radius-control); }

.card { overflow: hidden; }
.photo { position: relative; width: 100%; aspect-ratio: 16 / 9; background: var(--color-primary-soft); }
.photo > img, .placeholder { position: absolute; inset: 0; width: 100%; height: 100%; }
.photo > img { display: block; object-fit: cover; }
.photo.portrait { overflow: hidden; }
.photo.portrait > .photo-backdrop { filter: blur(20px) brightness(.75); transform: scale(1.15); }
.photo.portrait > img:not(.photo-backdrop) { object-fit: contain; }
.counter, .photo-credit {
  position: absolute;
  right: 12px;
  background: rgba(255, 255, 255, .92);
  backdrop-filter: blur(8px);
}
.counter { top: 12px; }
.photo-credit { bottom: 12px; padding: 3px 8px; border-radius: var(--radius-control); font-size: 12px; }
.placeholder { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; padding: 12px; text-align: center; overflow-wrap: anywhere; }
.placeholder strong { font-size: clamp(16px, 3vw, 24px); line-height: 1.4; }
.placeholder small { color: var(--text-secondary); }
.event-cover { background: linear-gradient(140deg, var(--color-primary-soft), var(--color-teal-soft)); }
.body { padding: 24px; overflow-wrap: anywhere; }
.body h2 { margin: 8px 0; font-size: 20px; }
.body p { margin: 8px 0 12px; color: var(--text-secondary); }
.body a { font-size: 12px; }
.reason, .reference-guide { padding: 12px; border: 1px solid var(--border-subtle); border-radius: var(--radius-card); background: var(--bg-subtle); }
.reason .btn-ghost { font-size: 12px; }
.insight-label { display: block; font-size: 12px; color: var(--text-muted); }
.insight-points { display: grid; gap: 8px; list-style: none; padding: 0; margin: 8px 0; }
.insight-points li { display: grid; grid-template-columns: auto minmax(0, 1fr); align-items: start; gap: 8px; padding: 8px; border-radius: var(--radius-control); color: var(--text-secondary); }
.insight-positive { background: var(--status-success-bg); }
.insight-caution { background: var(--status-danger-bg); }
.picked-row.focused { background: var(--color-primary-soft); }
.picked-row button.picked-name { color: var(--color-primary); background: transparent; border: 0; padding: 0; cursor: pointer; text-align: left; font-size: inherit; white-space: normal; }
.picked-name:hover, .picked-name:focus-visible { text-decoration: underline; }
.source-list a { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.source-list { display: grid; grid-template-columns: minmax(0,1fr); gap: 4px; margin-top: 8px; }
.reference-guide { margin-top: 12px; background: var(--color-primary-soft); }
.card-footer { border-top: 1px solid var(--border-subtle); margin-top: 16px; padding-top: 12px; }
.cost { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 8px; font-family: var(--font-num); }

.decisions, .load-more { display: flex; gap: 6px; margin-top: 12px; }
.decisions button { flex: 1 1 auto; padding-inline: 8px; font-size: 13px; white-space: nowrap; }
.decisions .btn-primary { flex-grow: 2; }
.load-more { justify-content: center; }
.empty { padding: 48px 12px; text-align: center; color: var(--text-muted); }

.picked h2 small, .picked-empty, .picked-row small { color: var(--text-muted); font-size: 12px; }
.picked-empty { margin: 0; }
.picked-preference { display: flex; align-items: center; gap: 6px; margin-bottom: 10px; font-size: 12px; }
.picked-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 6px;
  padding: 8px 0;
  border-top: 1px solid var(--border-subtle);
  overflow-wrap: anywhere;
}
.picked-row button.picked-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  min-height: 28px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #d92d20;
  font-size: 22px;
  line-height: 1;
  cursor: pointer;
}
.picked-row button.picked-remove:hover { background: #fee4e2; }
.picked-row button.picked-remove:focus-visible { outline: 2px solid #d92d20; outline-offset: 2px; }
.picked-row:last-child { padding-bottom: 0; }
.picked-row small { display: block; }
.picked-row button { min-height: 30px; padding: 4px 6px; font-size: 12px; white-space: nowrap; }
.hotel-card-settings { padding-bottom: 12px; border-bottom: 1px solid var(--border-subtle); }
.hotel-card-settings summary { cursor: pointer; font-weight: 600; }
.hotel-card-settings :deep(.hotel-editor) { margin-top: 12px; }
.generation-panel :deep(.daily-hours) { margin-block: 12px 0; padding: 12px 0 0; border: 0; }
.generation-panel :deep(.daily-hours:first-child) { margin-top: 0; padding-top: 0; }
.generation-panel :deep(.hours-mode) { gap: 6px; }
.generation-actions { display: grid; gap: 8px; margin-top: 12px; }
.generation-actions:first-child { margin-top: 0; }
.generate { width: 100%; min-height: 40px; }
.date-options { display: grid; gap: 8px; }
.date-options button { justify-content: flex-start; }
.date-preference { display: block; margin-top: 12px; }

@media (width >= 1180px) and (height >= 560px) {
  .discovery-sidebar {
    max-height: calc(100dvh - 104px);
    grid-template-rows: minmax(0, auto) minmax(0, auto);
  }
  .picked, .generation-panel { display: flex; flex-direction: column; min-height: 0; }
  .picked h2, .picked-preference, .generation-actions { flex-shrink: 0; }
  .picked-rows, .generation-settings { min-height: 0; overflow-y: auto; }
}
@media (width < 1180px) {
  .discovery-workspace {
    grid-template: "filters stage" "filters generate" "sidebar sidebar" / 230px minmax(0, 1fr);
  }
  .discovery-sidebar { position: static; }
}
@media (width < 760px) {
  .discovery-workspace { grid-template: "filters" "stage" "generate" "sidebar" / minmax(0, 1fr); }
  .category-list { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .decisions { flex-wrap: wrap; }
}
.generation-footer { grid-area: generate; min-width: 0; }
.generation-footer .generate { min-height: 64px; font-size: 20px; }
.picked-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-shrink: 0; }
.picked-heading h2 { margin: 0; }
.picked-heading button, .bulk-actions button { padding: 6px 8px; white-space: nowrap; font-size: 12px; }
.bulk-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 12px 0; }
.discovery-sidebar { position: static; max-height: none; display: flex; flex-direction: column; }
.picked { display: flex; flex-direction: column; min-height: 0; height: 100%; overflow: hidden; }
.picked-rows { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; scrollbar-gutter: stable; }
.picked-preference { margin-top: 12px; flex-shrink: 0; }
@media (width < 1180px) {
  .discovery-sidebar { height: 480px !important; }
}
@media (max-width: 640px) {
  .discovery { padding: 24px 16px 48px; }
  .body { padding: 16px; }
  .insight-points li { grid-template-columns: minmax(0, 1fr); justify-items: start; }
}
</style>
