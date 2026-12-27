<template>
  <main class="result-container">
    <button v-if="tripPlan" class="btn-ghost result-back" type="button" @click="goBack">← 返回首页</button>
    <div v-if="tripPlan" ref="exportContent" class="main-content">
      <section class="overview surface-panel" data-export-block>
        <div class="overview-heading">
          <div>
            <h1>{{ tripPlan.city }} {{ tripPlan.days.length }} 日行程方案</h1>
            <div class="overview-meta">
              <span class="pill">{{ tripPlan.start_date }} 至 {{ tripPlan.end_date }}</span>
              <span class="pill">{{ people }} 人同行</span>
            </div>
          </div>
          <a-space wrap data-export-hide>
            <a-button @click="adjustAttractions" type="default">
              ＋ 增减景点
            </a-button>

            <NewTripButton :disabled="replanLoading || weatherSaving || settingsSaving" />
            <a-button
              type="primary"
              v-if="!LOCAL_DEMO"
              :loading="replanLoading"
              :aria-expanded="replanMode"
              aria-controls="replan-settings"
              @click="replanMode ? submitReplan() : enterReplanMode()"
            >
              重新规划剩余行程
            </a-button>
            <template v-if="replanMode">
              <a-button @click="goAddPlaces">＋ 添加想去的地方</a-button>
              <a-button @click="exitReplanMode">退出调整</a-button>
            </template>

            <a-button v-if="!replanMode" @click="copySummary">复制行程</a-button>
            <a-dropdown v-if="!replanMode" :trigger="['click']">
              <template #overlay>
                <a-menu>
                  <a-menu-item key="image" @click="exportAsImage">
                    导出长图
                  </a-menu-item>
                  <a-menu-item key="pdf" @click="exportAsPDF">
                    导出 PDF
                  </a-menu-item>
                </a-menu>
              </template>
              <a-button type="default"> 导出长图 / PDF <DownOutlined /> </a-button>
            </a-dropdown>
          </a-space>
        </div>
        <p v-if="tripPlan.arrival_time || tripPlan.departure_time">
          <span v-if="tripPlan.arrival_time">首日 {{ tripPlan.arrival_time }} 抵达</span>
          <span v-if="tripPlan.arrival_time && tripPlan.departure_time"> · </span>
          <span v-if="tripPlan.departure_time">返程日 {{ tripPlan.departure_time }} 离开</span>
        </p>
        <dl class="metrics">
          <div><dt>行程费用</dt><dd>{{ totalLabel }}<small v-if="tripPlan.total_budget"> / {{ money(tripPlan.total_budget) }}</small></dd></div>
          <div><dt>行程地点</dt><dd>{{ placeCount }} 个</dd></div>
          <div><dt>轻松度</dt><dd>{{ ease }}% <small>{{ easeLabel(ease) }}</small></dd></div>
        </dl>
        <p v-if="tripPlan.applied_requirements?.length" class="requirements">已按你的要求安排 · {{ tripPlan.applied_requirements.join('；') }}</p>
      </section>

      <a-card v-if="replanMode" id="replan-settings" size="small" class="replan-bar" data-export-hide title="🧭 智能调整行程">
        <div class="replan-row">
          <span>锚点日期（之前的行程冻结）：</span>
          <a-select v-model:value="anchorDate" size="small" style="width:140px"
            :options="planDates.map(d=>({value:d,label:d}))" />
          <span>当前时刻：</span>
          <input type="time" v-model="anchorTime" class="field-control" />
        </div>
        <div v-if="adjustableDays.length" class="replan-place-list">
          <fieldset v-for="day in adjustableDays" :key="day.date" class="replan-place-day">
            <legend>第 {{ day.day_index + 1 }} 天 · {{ day.date }}</legend>
            <div v-for="place in dayStops(day)" :key="place.place_uid" class="replan-place">
              <strong>{{ place.name }}</strong>
              <div class="replan-actions">
                <a-radio-group
                  :value="getStatus(place)"
                  :disabled="replanLoading"
                  :aria-label="`${place.name}的到访状态`"
                  @change="(event:any) => setStatus(place, event.target.value)"
                >
                  <a-radio value="visited">已去</a-radio>
                  <a-radio value="skipped">没去</a-radio>
                  <a-radio value="pending">待定</a-radio>
                </a-radio-group>
                <a-select
                  v-if="getStatus(place) === 'skipped'"
                  :value="placeActionValue(place.place_uid!)"
                  :disabled="replanLoading"
                  :aria-label="`${place.name}的处理方式`"
                  :options="rescheduleOptions(place.name, stopDuration(place))"
                  @change="(value: unknown) => setSkippedAction(place, String(value))"
                />
              </div>
            </div>
          </fieldset>
        </div>
        <p v-else class="replan-hint">所选日期及之后没有可调整的地点。可选择更早的日期，或添加想去的地方。</p>
        <button class="btn-secondary" v-if="replanLoading" @click="replanController?.abort()">取消重规划 · 保留原行程</button><p v-if="replanLoading" class="replan-progress" role="status">{{ replanProgress || "正在重规划……" }}</p>
      </a-card>
      <a-card v-if="versions.length" size="small" class="version-card" data-export-hide title="🗂 历史版本（点击可回退对比）">
        <a-space wrap>
          <a-button v-for="v in versions" :key="v.id" size="small"
            @click="rollback(v)" :disabled="replanMode">
            #{{ v.id }} {{ v.label }} · {{ v.saved_at }}
          </a-button>
        </a-space>
      </a-card>
      <p v-if="changeSummary" class="change-summary" data-export-hide role="status">
        本次调整 · 新安排 {{ changeSummary.added }} 个 · 改期 {{ changeSummary.moved }} 个 · 移除 {{ changeSummary.removed }} 个
        <template v-if="changeSummary.unscheduled"> · {{ changeSummary.unscheduled }} 个暂未排入
          <button class="btn-ghost" v-if="unscheduledPlaces.length" type="button" @click="showUnscheduled">查看原因</button>
        </template>
        · 已知地点费用 {{ money(changeSummary.previousCost) }} → {{ money(changeSummary.nextCost) }}
      </p>
      <div class="result-grid">
        <aside class="side-column" data-export-hide>
          <section class="result-panel surface-panel">
            <div class="section-heading">
              <h2>行程概览</h2>
              <span>{{ tripPlan.days.length }} 天</span>
            </div>
            <div class="day-options" role="group" aria-label="切换行程日期">
              <button class="day-option" type="button" :aria-pressed="!selectedDate" @click="selectedDate = ''">
                <span class="day-option-heading">查看全部</span>
              </button>
              <button v-for="day in tripPlan.days" :key="day.date" class="day-option" type="button"
                :aria-pressed="selectedDate === day.date" @click="selectedDate = day.date">
                <span class="day-option-heading"><span class="pill day-number">{{ dayNumber(day) }}</span> {{ displayDate(day.date, true) }}</span>
                <span class="day-option-meta">{{ dayStops(day).length }} 个地点<template v-if="dayWeather(day.date)"> · {{ dayWeather(day.date) }}</template></span>
              </button>
            </div>
            <div class="travel-settings-tools">
              <button class="btn-ghost" type="button" :disabled="replanMode" @click="openTravelSettings('hotel')">填入 / 修改已订酒店</button>
              <button class="btn-ghost" type="button" :disabled="replanMode" @click="openTravelSettings('departure')">返程安排</button>
            </div>
          </section>
          <section class="result-panel surface-panel trip-outlook">
            <h2>天气与预算</h2>
            <dl>
              <div><dt>行程天气</dt><dd>{{ weatherOverview }}</dd></div>
              <div><dt>预估人均</dt><dd>{{ money(costTotal / people) }}<small> / 全程</small></dd></div>
            </dl>
          </section>
        </aside>

        <section class="itinerary-column" aria-label="每日行程">
          <a-alert v-if="weatherPlaces.length" class="weather-warning" type="warning" show-icon data-export-hide>
            <template #message>{{ weatherPlaces.length }} 个地点需要确认天气安排</template>
            <template #action><a-button size="small" @click="weatherOpen = true">确认地点</a-button></template>
          </a-alert>
          <article v-for="day in tripPlan.days" :key="day.date"
            class="timeline-day surface-panel" :class="{ 'export-only': selectedDate && selectedDate !== day.date }">
            <header class="day-header" data-export-block>
              <div class="day-heading">
                <span class="pill day-number">{{ dayNumber(day) }}</span>
                <h2>{{ displayDate(day.date) }}</h2>
                <span v-if="dayWeather(day.date)" class="pill weather-badge">{{ dayWeather(day.date) }}</span>
                <span v-if="day.transportation" class="pill pill-teal">{{ day.transportation }}</span>
              </div>
              <button v-if="!day.schedule_locked" class="btn-secondary" type="button" data-export-hide :disabled="replanMode"
                @click="openTravelSettings('hours', day.date)"><SettingOutlined aria-hidden="true" />调整时段</button>
            </header>
            <div class="day-body">
              <p v-if="dailyWeatherTip(day)" class="weather-warning">{{ dailyWeatherTip(day) }}</p>
              <p v-if="day.route_saved_minutes" class="day-context">调整路线顺序后预计节省 {{ day.route_saved_minutes }} 分钟转场。</p>
              <p v-if="!dayStops(day).length" class="day-context" data-export-block>当天暂无地点安排。</p>
              <ol class="timeline">
                <li v-for="row in timelineItems(day)" :key="row.key" class="timeline-item" data-export-block
                  :class="{ 'travel-timeline': row.kind === 'outbound', 'meal-timeline': row.kind === 'stop' && 'type' in row.stop }">
                  <template v-if="row.kind === 'outbound'">
                    <div class="timeline-time">{{ day.hotel_outbound?.start_time || '出发' }}</div>
                    <div class="timeline-card">
                      <h3>从 {{ day.start_hotel?.name }} 出发</h3>
                      <p v-if="day.hotel_outbound">{{ anchorTransferLabel(day.hotel_outbound, row.firstStopKey) }}</p>
                    </div>
                  </template>
                  <template v-else>
                    <div v-if="row.previous" class="timeline-transfer">
                      <span class="pill">{{ transferLabel(day, row.stop, row.previous) }} · 从 {{ row.previous.name }} 出发</span>
                    </div>
                    <div class="timeline-time">{{ row.overflow ? '时间冲突' : row.time || ('type' in row.stop ? mealNames[row.stop.type] : `第 ${row.number} 站`) }}</div>
                    <div class="timeline-card" :class="{ 'with-photo': !('type' in row.stop && row.stop.placeholder) }">
                      <div>
                        <div class="stop-heading">
                          <button v-if="!day.schedule_locked && row.stop.status !== 'visited'
                            && (!LOCAL_DEMO || ('type' in row.stop && row.stop.placeholder))"
                            data-export-hide class="btn-secondary" style="order:3;margin-left:auto" :disabled="replanMode" @click="editing={day,stop:row.stop}">
                            {{ row.stop.pinned_start != null ? '已锁定 · ' : '' }}调整时间
                          </button>
                          <h3>{{ row.stop.name }}</h3><small v-if="stopDuration(row.stop)">约 {{ stopDuration(row.stop) }} 分钟</small>
                        </div>
                        <div class="stop-tags">
                          <span class="pill" :class="'type' in row.stop ? 'pill-danger' : 'pill-teal'">{{ 'type' in row.stop ? mealNames[row.stop.type] : row.stop.category || '景点' }}</span>
                          <span v-if="'rating' in row.stop && row.stop.rating" class="pill pill-warning">评分 {{ row.stop.rating }}</span>
                          <span v-if="tripPlan.priced_selection?.some(price => price.name === row.stop.name && price.price)" class="pill pill-blue">{{ stopPrice(row.stop.name) }}</span>
                        </div>
                        <p v-if="row.stop.address" class="stop-address">{{ row.stop.address }}</p>
                        <p v-if="'type' in row.stop && row.stop.placeholder">{{ row.stop.description }}</p>
                        <p v-if="row.overflow" class="route-overflow">按当前路线耗时，无法在返程截止前完成本站，请调整行程或路线方式。</p>
                        <p v-if="row.stop.opening_warning" class="route-overflow" role="status">{{ row.stop.opening_warning }}</p>
                        <p v-if="'schedule_warning' in row.stop && row.stop.schedule_warning" class="day-context">{{ row.stop.schedule_warning }}</p>
                        <p v-if="stopTip(row.stop)">{{ stopTip(row.stop) }}</p>
                      </div>
                      <PlaceThumbnail v-if="!('type' in row.stop && row.stop.placeholder)"
                        :category="'type' in row.stop ? '美食' : row.stop.category" :name="row.stop.name" :src="placePhoto(row.stop.name, row.stop)" />
                    </div>
                  </template>
                </li>
                <li v-if="day.end_hotel" class="timeline-item travel-timeline" data-export-block>
                  <div class="timeline-time">{{ returnTime(day) || '返程' }}</div>
                  <div class="timeline-card"><h3>返回 {{ day.end_hotel.name }}</h3>
                    <p v-if="day.hotel_return">{{ anchorTransferLabel(day.hotel_return, routeAnchorKey(day.date, 'return')) }}</p>
                  </div>
                </li>
                <li v-if="day.departure_transfer" class="timeline-item travel-timeline" data-export-block>
                  <div class="timeline-time">{{ departureStart(day) || '返程' }}</div>
                  <div class="timeline-card"><h3>{{ day.departure_hub ? `前往 ${day.departure_hub.name}` : '预留离开时间' }}</h3>
                    <p>{{ departureSummary(day) }}</p>
                  </div>
                </li>
              </ol>
              <p v-if="!day.schedule_locked && idleMinutes(day) >= 60" class="day-context" data-export-hide>
                当天空闲约 {{ formatMinutes(idleMinutes(day)) }}
              </p>
              <p v-if="day.hotel && !day.start_hotel && !day.end_hotel" class="day-context" data-export-block>住宿 · {{ day.hotel.name }} {{ day.hotel.address }} {{ day.hotel.price_range }}</p>
            </div>
          </article>

          <details v-if="unscheduledPlaces.length" ref="unscheduledPanel" class="result-panel surface-panel result-details" data-export-block open>
            <summary>未排入的地点 <span class="pill pill-blue">{{ unscheduledPlaces.length }} 个</span></summary>
            <ul class="unscheduled-list">
              <li v-for="place in unscheduledPlaces" :key="place.name" data-export-block>
                <PlaceThumbnail :category="savedCard(place.name)?.category" :name="place.name" :src="placePhoto(place.name)" />
                <div class="unscheduled-copy">
                  <h3>{{ place.name }}</h3>
                  <p>{{ place.reason === '模型未安排' ? '可重新选择日期并尝试安排。' : place.reason }}</p>
                  <span v-if="place.visit_duration" class="pill">约 {{ place.visit_duration }} 分钟</span>
                  <span v-if="savedCard(place.name)?.category" class="pill pill-blue">{{ savedCard(place.name)?.category }}</span>
                </div>
                <div class="unscheduled-actions" data-export-hide>
                  <a-select :aria-label="`${place.name}的处理方式`"
                    :value="actionMap[`unscheduled:${place.name}`] ? placeActionValue(`unscheduled:${place.name}`) : undefined"
                    placeholder="改期或移除" :disabled="replanLoading"
                    :options="rescheduleOptions(place.name, place.visit_duration || visitMinutes(undefined, null, place.name))"
                    @change="(value: unknown) => setUnscheduledAction(place.name, String(value))" />
                  <button v-if="actionMap[`unscheduled:${place.name}`]" class="btn-secondary" type="button"
                    :disabled="replanLoading" @click="submitReplan()">应用调整</button>
                </div>
              </li>
            </ul>
          </details>
        </section>

        <aside class="map-column">
          <section class="result-panel surface-panel map-panel" data-export-block>
            <h2>{{ selectedDate ? '当日路线地图预览' : '全程路线地图预览' }}</h2>
            <SelectedRouteMap :plan="tripPlan" :transportation="mapTransportation" :date="selectedDate" @routes="routeLegs = $event" @mode-change="routeMode = $event" />
          </section>
          <section v-if="travelTips.length" class="result-panel surface-panel travel-tips" data-export-block>
            <h2>出行贴士</h2>
            <ul><li v-for="(tip, index) in travelTips" :key="index">{{ tip }}</li></ul>
          </section>
        </aside>
      </div>

      <details class="result-panel surface-panel result-details" data-export-block>
        <summary>预算明细 <strong>{{ totalLabel }}</strong></summary>
        <progress data-export-hide v-if="tripPlan.total_budget" :value="Math.min(costTotal, tripPlan.total_budget)" :max="tripPlan.total_budget" :aria-label="`行程费用占预算 ${Math.round(costTotal / tripPlan.total_budget * 100)}%`" />
        <p class="day-context">涵盖地点、未选餐次和已取得票价的公交地铁转场。住宿及往返大交通另计。</p>
        <ul class="budget-lines">
          <li data-export-block v-for="row in paidPrices" :key="row.name">
            <span>{{ row.name }} {{ row.price.estimated ? '约 ' : '' }}{{ money(row.price.amount) }} × {{ row.people }} 人</span>
            <strong>{{ money(row.price.amount * row.people) }}</strong>
            <a :href="row.price.url" target="_blank" rel="noopener noreferrer" :title="`${row.price.label} · ${row.price.checked}`">{{ row.price.label }} ↗</a>
          </li>
          <li data-export-block v-if="unselectedMeals">
            <span>未选餐次 {{ unselectedMeals }} 餐 · 按 ¥40 / 人 / 餐估算</span>
            <strong>{{ money(mealCost) }}</strong>
          </li>
          <li data-export-block v-if="transitCost > 0">
            <span>公交地铁 · 高德路线票价</span><strong>{{ money(transitCost) }}</strong>
          </li>
        </ul>
        <details v-if="freePrices.length">
          <summary data-export-block>免费 {{ freePrices.length }} 项</summary>
          <ul class="budget-lines"><li data-export-block v-for="row in freePrices" :key="row.name">{{ row.name }} · {{ row.price.label }}</li></ul>
        </details>
      </details>

      <details v-if="tripPlan.reference_sources?.length" class="result-panel surface-panel result-details" data-export-block>
        <summary>参考来源 <strong>{{ tripPlan.reference_sources.length }} 条</strong></summary>
        <ul><li data-export-block v-for="source in tripPlan.reference_sources" :key="source.source_url">
          <a :href="source.source_url" target="_blank" rel="noopener noreferrer">{{ source.title || source.source_name }} ↗</a>
        </li></ul>
      </details>
    </div>

    <a-empty v-else description="没有找到旅行计划数据">
      <template #image>
        <div class="empty-icon">🗺️</div>
      </template>
      <template #description>
        <span class="empty-hint">暂无旅行计划数据，请先创建行程</span>
      </template>
      <a-button type="primary" @click="goBack">返回首页创建行程</a-button>
    </a-empty>

    <a-modal :open="Boolean(manualCopy)" title="手动复制行程" :footer="null" @cancel="manualCopy = ''">
      <p>浏览器无法自动复制，请选中下方文字并复制。</p>
      <textarea aria-label="行程摘要" class="field-control" style="width:100%" rows="10" readonly
        :value="manualCopy" @focus="selectSummary" />
    </a-modal>
    <VisitTimeDialog v-if="editing && tripPlan" :plan="tripPlan" :source="editing.day" :stop="editing.stop"
      @close="editing=undefined" @save="saveVisit" />
    <a-modal :open="Boolean(settingsKind)" :title="settingsKind === 'hotel' ? '已订酒店' : settingsKind === 'hours' ? `${settingsDate} 出发与返程时间` : '返程安排'"
      ok-text="保存并更新路线" cancel-text="取消" :confirm-loading="settingsSaving"
      :ok-button-props="{ disabled: settingsKind === 'hours' && !validDailyHours(hoursDraft) }"
      :closable="!settingsSaving" :mask-closable="!settingsSaving" :keyboard="!settingsSaving"
      @cancel="settingsKind = undefined" @ok="saveTravelSettings">
      <HotelPlanEditor v-if="settingsKind === 'hotel' && tripPlan" :city="tripPlan.city" :dates="planDates" v-model="hotelDraft" />
      <DailyHoursFields v-if="settingsKind === 'hours'" v-model="hoursDraft" :defaults="defaultHours" automatic-label="沿用全程设置" />
      <div v-if="settingsKind === 'departure' && tripPlan" class="departure-editor">
        <label>返程离开时间（可选）<input v-model="departureTimeDraft" class="field-control" type="time" /></label>
        <DepartureFields v-model="departureDraft" :city="tripPlan.city" :transportation="mapTransportation" />
      </div>
    </a-modal>

    <a-modal
      v-model:open="weatherOpen"
      title="确认受天气影响的地点"
      ok-text="应用选择"
      cancel-text="稍后确认"
      :confirm-loading="weatherSaving"
      :ok-button-props="{ disabled: !weatherPlaces.length || weatherPlaces.some(place => !weatherChoices[place.name]) }"
      :closable="!weatherSaving"
      :mask-closable="!weatherSaving"
      :keyboard="!weatherSaving"
      :cancel-button-props="{ disabled: weatherSaving }"
      @ok="saveWeatherChoices"
    >
      <p v-if="tripPlan?.weather_info.length && tripPlan.weather_conflicts?.length">
        请逐个确认是否仍要前往。<template v-if="tripPlan.weather_info.some(row => row.long_range)">远期预报仅供参考，出发前请复查。</template>
      </p>
      <fieldset v-for="place in weatherPlaces" :key="place.name" class="weather-place">
        <legend>{{ place.name }}</legend>
        <p>{{ place.reason.replace(/（(?:Open-Meteo|高德)）/g, '').replace(/(?:Open-Meteo|高德)，/g, '') }}</p>
        <a-radio-group v-model:value="weatherChoices[place.name]" :aria-label="`${place.name}的天气安排`" :disabled="weatherSaving">
          <a-radio value="keep">仍想去</a-radio>
          <a-radio value="exclude">不去了</a-radio>
        </a-radio-group>
      </fieldset>
    </a-modal>

    <!-- 回到顶部按钮 -->
    <a-back-top :visibility-height="300">
      <div class="back-top-button">↑</div>
    </a-back-top>
  </main>
</template>

<script setup lang="ts">
import NewTripButton from '@/components/NewTripButton.vue';
import { tripSummary } from "@/services/tripSummary";
import { DEMO_MODE } from "@/services/demo";
import { describeChanges } from "@/services/planChanges";
import { tripStorage } from "@/services/tripStorage";
import { LOCAL_DEMO, placePhotoUrl, confirmWeatherPlaces, getShanghaiSnapshot, replanTripStream, updateTravelSettings } from "@/services/api";
import PlaceThumbnail from "@/components/PlaceThumbnail.vue";
import shanghaiCardPhotos from "@/data/shanghaiCardPhotos.json";
import VisitTimeDialog from "@/components/VisitTimeDialog.vue";
import SelectedRouteMap from "@/components/SelectedRouteMap.vue";
import HotelPlanEditor from "@/components/HotelPlanEditor.vue";
import DepartureFields from "@/components/DepartureFields.vue";
import { dayItems as dayStops, departureLabels, emptyHotelPlan, modeLabels, routeAnchorKey, routeStopKey } from "@/services/travelSettings";
import { computed, ref, onMounted, onBeforeUnmount, watch } from "vue";
import { useRouter } from "vue-router";
import { message } from "ant-design-vue";
import { DownOutlined, SettingOutlined } from "@ant-design/icons-vue";
import type { Attraction, DayPlan, DepartureConfig, HotelPlanConfig, TransferSchedule, MapLeg, MapTravelMode, Meal, PlaceActionPayload, PlanVersion, ReplanPayload, TripPlan, PlacePrice, RecommendationPlace } from "@/types";
import DailyHoursFields from '@/components/DailyHoursFields.vue';
import { clockMinutes, dayWindow, defaultDeparture, displayClock, easeScore, easeLabel, estimatedTransfer, cityDistance, validPosition,
  smartHours, travelMode, validDailyHours, visitMinutes } from "@/services/schedule";

const mapTransportation = computed(() => {
  try {
    const prefs = JSON.parse(tripStorage.getItem("tripPreferences") || "{}");
    return typeof prefs?.transportation === "string" ? prefs.transportation : undefined;
  } catch {
    return undefined;
  }
});
const router = useRouter();
const selectedDate = ref("");
const editing = ref<{day: DayPlan;stop: Attraction|Meal}>()
function saveVisit(updated: TripPlan, date: string) {
  if (!editing.value || !tripPlan.value) return
  if (!tripStorage.setItem('tripPlan',JSON.stringify(updated))) {
    message.error('无法保存行程，请检查浏览器存储空间')
    return
  }
  changeSummary.value = describeChanges(tripPlan.value,updated)
  tripPlan.value=updated
  selectedDate.value=date
  ensureFrontendUids()
  saveVersion(updated,'调整'+editing.value.stop.name+'时长')
  editing.value=undefined
  message.success('行程时间与路线已更新')
}
const routeLegs = ref<Record<string, MapLeg | null>>({});
const routeMode = ref<MapTravelMode>();
const mealNames = { breakfast: "早餐", lunch: "午餐", dinner: "晚餐", snack: "小食" };
const tripPlan = ref<TripPlan | null>(null);
const exportContent = ref<HTMLElement>();
const photoKey = (name: string) => name.normalize('NFKC').replace(/\s+/g, '');
const bundledPhotos = new Map(shanghaiCardPhotos.map(photo => [photoKey(photo.name), photo.file]));
const selectionCards = computed(() => {
  const stored = tripStorage.getItem('tripSelection');
  const cards = stored ? JSON.parse(stored).places : [];
  return new Map<string, RecommendationPlace>(Array.isArray(cards)
    ? cards.filter(card => typeof card?.name === 'string' && typeof card.city === 'string' && card.city.replace(/市$/, '') === tripPlan.value?.city.replace(/市$/, ''))
      .map(card => [photoKey(card.name), card])
    : []);
});

function savedCard(name: string) {
  return selectionCards.value.get(photoKey(name));
}

function placePhoto(name: string, stop?: Attraction | Meal) {
  const city = tripPlan.value?.city.trim().toLowerCase();
  const file = city && ['上海', '上海市', 'shanghai'].includes(city) && bundledPhotos.get(photoKey(name));
  if (file) return `${import.meta.env.BASE_URL}shanghai-card-photos/${file}`;
  const proxy = city && placePhotoUrl(name, city);
  if (proxy) return proxy;
  if (stop && 'image_url' in stop && stop.image_url) return stop.image_url;
  return savedCard(name)?.image_url;
}

const weekdays = ['日', '一', '二', '三', '四', '五', '六'];
function displayDate(date: string, short = false) {
  const weekday = new Date(`${date}T00:00:00Z`).getUTCDay();
  const label = short ? date.slice(5).replace('-', '.') : date;
  return Number.isNaN(weekday) ? date : `${label} 周${weekdays[weekday]}`;
}

function dayNumber(day: DayPlan) {
  return `DAY ${String(day.day_index + 1).padStart(2, '0')}`;
}
const settingsKind = ref<'hotel' | 'departure' | 'hours'>();
const settingsDate = ref('');
const hoursDraft = ref<TripPlan['daily_hours']>(null);
const defaultHours = computed(() => tripPlan.value?.daily_hours || smartHours(tripPlan.value?.itinerary_pace));
const settingsSaving = ref(false);
const hotelDraft = ref<HotelPlanConfig>(emptyHotelPlan());
const departureDraft = ref<DepartureConfig>({ ...defaultDeparture });
const departureTimeDraft = ref("");
const weatherOpen = ref(false);
const weatherSaving = ref(false);
const weatherChoices = ref<Record<string, "keep" | "exclude">>({});
const weatherPlaces = computed(() => {
  const plan = tripPlan.value;
  if (!plan) return [];
  const pending = new Map((plan.weather_conflicts ?? []).map(place => [place.name, place]));
  const forecasts = plan.weather_info
    .filter(day => /雨|雪|冰雹|雷|台风/.test(day.day_weather + day.night_weather) || (day.wind_power.match(/\d+/g) ?? []).some(value => Number(value) >= 6))
    .map(day => `${day.date} ${day.day_weather}／${day.night_weather}`).join("、");
  for (const place of plan.unscheduled_places ?? []) {
    if (!place.reason.endsWith("的天气条件不适合该地点") || pending.has(place.name)) continue;
    const reason = place.name === "徐家汇书院"
      ? "旧行程把书院列为受天气影响的地点。书院是室内场馆，选择保留即可重新安排。"
      : `${forecasts ? forecasts + "；" : ""}旧行程因天气跳过了该地点，露天步行可能受风雨影响。`;
    pending.set(place.name, { name: place.name, reason, dates: [] });
  }
  return [...pending.values()];
});
const unscheduledPlaces = computed(() => {
  const pending = new Set(weatherPlaces.value.map(place => place.name));
  return (tripPlan.value?.unscheduled_places ?? []).filter(place => !pending.has(place.name));
});
const unscheduledPanel = ref<HTMLDetailsElement>();

function showUnscheduled() {
  if (!unscheduledPanel.value) return;
  unscheduledPanel.value.open = true;
  unscheduledPanel.value.scrollIntoView({ behavior: 'smooth', block: 'start' });
}
watch(weatherPlaces, (places, previous) => {
  const previousNames = new Set(previous.map(place => place.name));
  const names = places.map(place => place.name);
  weatherChoices.value = Object.fromEntries(names.flatMap(name => {
    const choice = weatherChoices.value[name] ?? tripPlan.value?.weather_decisions?.[name];
    return choice ? [[name, choice]] : [];
  }));
  if (!places.length) weatherOpen.value = false;
  const newPlaces = places.filter(place => !weatherChoices.value[place.name] && !previousNames.has(place.name));
  if (newPlaces.length) {
    weatherOpen.value = true;
  }
});

async function saveWeatherChoices(): Promise<void> {
  const plan = tripPlan.value;
  if (!plan || weatherSaving.value || weatherPlaces.value.some(place => !weatherChoices.value[place.name])) return;
  weatherSaving.value = true;
  try {
    const updated = await confirmWeatherPlaces(plan, weatherChoices.value);
    if (tripPlan.value !== plan) return;
    tripPlan.value = updated;
    ensureFrontendUids();
    tripStorage.setItem("tripPlan", JSON.stringify(updated));
    saveVersion(updated, "确认天气安排");
    weatherOpen.value = false;
  } catch (error: any) {
    message.error(error.response?.data?.detail || "天气安排更新失败，请重试");
  } finally {
    weatherSaving.value = false;
  }
}

watch(tripPlan, async (plan, previous, onCleanup) => {
  if (!plan) return;
  if (!previous || (selectedDate.value && !plan.days.some(day => day.date === selectedDate.value))) {
    selectedDate.value = (plan.days.find(day => dayStops(day).length) || plan.days[0])?.date ?? "";
  }
  if (!["上海", "上海市", "shanghai"].includes(plan.city.trim().toLowerCase())) return;
  if (plan.priced_selection?.length && plan.priced_selection.every(line => line.price)) return;
  let active = true;
  onCleanup(() => { active = false; });
  const key = (name: string) => name.normalize("NFKC").replace(/\s+/g, "").toLowerCase();
  try {
    const snapshot = await getShanghaiSnapshot({ start_date: plan.start_date, end_date: plan.end_date });
    if (!active) return;
    const quotes = new Map<string, PlacePrice>();
    for (const card of Object.values(snapshot.categories).flat()) {
      if (card.price_evidence) quotes.set(key(card.name), card.price_evidence);
    }
    let people = plan.traveler_count ?? plan.priced_selection?.[0]?.people ?? 1;
    try {
      const prefs = JSON.parse(tripStorage.getItem("tripPreferences") || "{}");
      if (!plan.priced_selection?.length && prefs.city === plan.city && Number.isInteger(prefs.traveler_count) && prefs.traveler_count > 0) {
        people = prefs.traveler_count;
      }
    } catch { /* 旧行程可能没有同行人数设置。 */ }
    const rows = plan.priced_selection ?? plan.map_selection?.map(place => ({ name: place.name, people, price: null }));
    if (rows?.length) {
      const active = new Set(plan.days.flatMap(day => dayStops(day)).map(item => item.name));
      plan.priced_selection = rows.filter(line=>active.has(line.name)).map(line => ({ ...line, price: line.price ?? quotes.get(key(line.name)) }));
      tripStorage.setItem("tripPlan", JSON.stringify(plan));
    }
  } catch { /* 保留行程中已记录的报价。 */ }
});
const people = computed(() => tripPlan.value?.traveler_count ?? tripPlan.value?.priced_selection?.[0]?.people ?? 1);
const travelTips = computed(() => (tripPlan.value?.overall_suggestions ?? '')
  .split('\n')
  .map(line => line.replace(/^【出行提醒】/, '').trim())
  .filter(Boolean));
const weatherOverview = computed(() => {
  const plan = tripPlan.value;
  const forecasts = plan?.weather_info.filter(row => row.date >= plan.start_date && row.date <= plan.end_date) ?? [];
  if (!forecasts.length) return '暂无预报';
  const conditions = [...new Set(forecasts.map(row => row.day_weather).filter(Boolean))];
  const lows = forecasts.map(row => row.night_temp).filter(Number.isFinite);
  const highs = forecasts.map(row => row.day_temp).filter(Number.isFinite);
  return [conditions.join(' / '), lows.length && highs.length ? `${Math.min(...lows)}–${Math.max(...highs)}°C` : ''].filter(Boolean).join(' · ');
});
const prices = computed(() => (tripPlan.value?.priced_selection ?? []).filter(
  (row): row is typeof row & { price: PlacePrice } => Boolean(row.price),
));
const paidPrices = computed(() => prices.value.filter(row => row.price.amount > 0));
const freePrices = computed(() => prices.value.filter(row => row.price.amount === 0));
const placeCount = computed(() => (tripPlan.value?.days ?? []).reduce((total, day) => total + dayStops(day).length, 0));
const priceTotal = computed(() => paidPrices.value.reduce((total, row) => total + row.price.amount * row.people, 0));
const transitCost = computed(() => Object.values(routeLegs.value).reduce((total, leg) => total + (leg?.fare ?? 0), 0) * people.value);
const unselectedMeals = computed(() => {
  const plan = tripPlan.value;
  if (!plan) return 0;
  return plan.days.reduce((total, day, index) => {
    if (day.meal_reservations_applied) return total + day.meals.filter(meal => meal.placeholder).length;
    const arrival = index === 0 ? plan.arrival_time : null;
    const departure = index === plan.days.length - 1 ? day.departure_transfer?.start_time || plan.departure_time : null;
    return total + (['lunch', 'dinner'] as const).filter((meal) => {
      const clock = meal === 'lunch' ? '12:00' : '18:00';
      return (!arrival || arrival <= clock) && (!departure || departure > clock)
        && !day.meals.some(item => item.type === meal);
    }).length;
  }, 0);
});
const mealCost = computed(() => unselectedMeals.value * people.value * 40);
const costTotal = computed(() => priceTotal.value + transitCost.value + mealCost.value);
const totalLabel = computed(() => `${mealCost.value || paidPrices.value.some(row => row.price.estimated) ? '约 ' : ''}${money(costTotal.value)}`);
const ease = computed(() => {
  const plan = tripPlan.value;
  if (!plan) return 100;
  const capacity = plan.days.reduce((total, day) => {
    const { start, end } = activityWindow(day);
    return total + Math.max(0, end - start);
  }, 0);
  const used = plan.days.reduce((total, day) => total + dayStops(day).reduce(
    (sum, stop, index) => sum + stopDuration(stop) + (index ? legMinutes(day, stop, dayStops(day)[index - 1]) : 0),
    (day.hotel_outbound?.minutes || 0) + day.meals.filter(meal => meal.placeholder).reduce((sum, meal) => sum + stopDuration(meal), 0)), 0);
  return easeScore(used, capacity);
});

function money(amount: number) {
  return `¥${amount.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}`;
}

function stopDuration(stop: Attraction | Meal) {
  return visitMinutes('type' in stop ? '美食' : stop.category, stop.visit_duration, stop.name);
}

function actualMinutes(key: string) {
  const leg = routeLegs.value[key];
  return leg ? Math.ceil(leg.duration / 60) : undefined;
}

function departureStart(day: DayPlan) {
  const transfer = day.departure_transfer;
  const departureTime = tripPlan.value?.departure_time;
  if (day.schedule_window_end || !transfer || !departureTime || !day.departure_hub) return transfer?.start_time;
  const route = actualMinutes(routeAnchorKey(day.date, 'departure'));
  return route === undefined ? transfer.start_time : displayClock(clockMinutes(departureTime) - transfer.buffer - route);
}

function activityWindow(day: DayPlan) {
  const plan = tripPlan.value;
  if (!plan) return { start: 0, end: 0 };
  const window = dayWindow(day.day_index, plan.days.length, plan.arrival_time, plan.departure_time,
    plan.departure, day.transportation, dayStops(day).at(-1)?.location,
    plan.day_hours?.[day.date] || plan.daily_hours, plan.itinerary_pace);
  return {
    start: Math.max(window.start, day.schedule_not_before || 0, day.replan_not_before || 0),
    end: day.schedule_end ? clockMinutes(day.schedule_end) : window.end,
  };
}

function legMinutes(day: DayPlan, stop: Attraction | Meal, previous: Attraction | Meal) {
  if (validPosition(previous.location) && validPosition(stop.location) && cityDistance(previous.location, stop.location) < 0.2)
    return estimatedTransfer(previous.location, stop.location, 'walking')
  return actualMinutes(routeStopKey(day.date, stop.name))
    ?? estimatedTransfer(previous.location, stop.location, travelMode(day.transportation));
}

function resolvedTimeline(day: DayPlan) {
  let cursor: number | undefined;
  let previous: Attraction | Meal | undefined;
  let number = 0;
  const validated = Boolean(day.schedule_window_end);
  const { end } = activityWindow(day);
  const terminal = departureStart(day);
  const cutoff = Math.min(end, terminal ? clockMinutes(terminal) : end);
  return dayStops(day, true).map(stop => {
    const virtual = 'type' in stop && stop.placeholder;
    const origin = virtual ? undefined : previous;
    if (validated) {
      cursor = stop.start_time ? clockMinutes(stop.start_time) : undefined;
    } else {
      if (origin && cursor !== undefined && stop.status !== 'visited') cursor += legMinutes(day, stop, origin);
      if (stop.start_time) cursor = Math.max(cursor ?? 0, clockMinutes(stop.start_time));
      const actual = virtual || origin ? undefined : actualMinutes(routeStopKey(day.date, stop.name));
      if (day.hotel_outbound?.start_time && actual !== undefined) {
        cursor = Math.max(cursor ?? 0, clockMinutes(day.hotel_outbound.start_time) + actual);
      }
    }
    const time = cursor === undefined ? undefined : displayClock(cursor);
    if (cursor !== undefined) cursor += stopDuration(stop);
    const overflow = !validated && !day.schedule_locked && stop.status !== 'visited' && cursor !== undefined && cursor > cutoff;
    if (!virtual) {
      previous = stop;
      number++;
    }
    return { stop, time, overflow, previous: origin, number };
  });
}

const manualCopy = ref('');
function selectSummary(event: FocusEvent) {
  (event.target as HTMLTextAreaElement).select();
}

async function copySummary() {
  const plan = tripPlan.value;
  if (!plan) return;
  const days = plan.days.map(day => ({
    date: day.date,
    stops: resolvedTimeline(day).map(({ stop, time, overflow }) => ({ name: stop.name, time, overflow })),
  }));
  const text = tripSummary(plan.city, people.value, days, DEMO_MODE);
  try {
    await navigator.clipboard.writeText(text);
    message.success('已复制每天的时间和地点');
  } catch {
    manualCopy.value = text;
  }
}

function timelineItems(day: DayPlan) {
  const stops = resolvedTimeline(day).map(row => ({ ...row, kind: 'stop' as const, key: 'type' in row.stop && row.stop.placeholder ? `meal:${row.stop.type}` : `stop:${row.stop.name}` }));
  if (!day.start_hotel) return stops;
  const first = dayStops(day)[0];
  const outbound = { kind: 'outbound' as const, key: 'hotel-outbound',
    firstStopKey: first ? routeStopKey(day.date, first.name) : '' };
  const start = day.hotel_outbound?.start_time;
  if (!start) return [outbound, ...stops];
  const index = stops.findIndex(row => !row.time || row.time >= start);
  return index < 0 ? [...stops, outbound] : [...stops.slice(0, index), outbound, ...stops.slice(index)];
}

function idleMinutes(day: DayPlan) {
  const { start, end } = activityWindow(day);
  const last = resolvedTimeline(day).at(-1);
  const finish = last?.time ? clockMinutes(last.time) + stopDuration(last.stop) : start;
  const terminal = departureStart(day);
  return Math.max(0, Math.min(end, terminal ? clockMinutes(terminal) : end) - finish);
}

function formatMinutes(minutes: number) {
  const hours = Math.floor(minutes / 60);
  return [hours ? `${hours} 小时` : '', minutes % 60 ? `${minutes % 60} 分钟` : ''].filter(Boolean).join(' ');
}

function returnTime(day: DayPlan) {
  if (day.schedule_window_end) return day.hotel_return?.start_time;
  const rows = resolvedTimeline(day);
  const last = rows[rows.length - 1];
  if (last?.time && !last.overflow) return displayClock(clockMinutes(last.time) + stopDuration(last.stop));
  return day.hotel_return?.start_time;
}

function anchorTransferLabel(transfer: TransferSchedule, key: string) {
  const actual = actualMinutes(key);
  return `${modeLabels[transfer.mode]}约 ${actual ?? transfer.minutes} 分钟${actual === undefined && transfer.estimated ? '（估算）' : ''}`;
}

function departureSummary(day: DayPlan) {
  const transfer = day.departure_transfer;
  if (!transfer) return '';
  const plan = tripPlan.value;
  const method = departureLabels[plan?.departure?.method || 'automatic'];
  const end = plan?.departure_time ? `衔接 ${plan.departure_time} ${method}` : '';
  const parts = [];
  if (day.departure_hub || transfer.minutes) parts.push(anchorTransferLabel(transfer, routeAnchorKey(day.date, 'departure')));
  const walkingBuffer = transfer.walking_buffer || 0;
  const terminalBuffer = transfer.buffer - walkingBuffer;
  if (terminalBuffer) {
    const reason = plan?.departure?.method === 'flight' ? '值机安检' : plan?.departure?.method === 'rail' ? '进站候车' : '到站预留';
    parts.push(`${reason} ${terminalBuffer} 分钟`);
  }
  if (walkingBuffer) parts.push(`进出站步行 ${walkingBuffer} 分钟`);
  if (end) parts.push(end);
  return parts.join(' · ');
}

function openTravelSettings(kind: 'hotel' | 'departure' | 'hours', date = '') {
  const plan = tripPlan.value;
  if (!plan) return;
  hotelDraft.value = JSON.parse(JSON.stringify(plan.hotel_plan || emptyHotelPlan()));
  departureDraft.value = JSON.parse(JSON.stringify(plan.departure || defaultDeparture));
  departureTimeDraft.value = plan.departure_time || '';
  settingsDate.value = date;
  hoursDraft.value = plan.day_hours?.[date] || null;
  settingsKind.value = kind;
}

async function saveTravelSettings() {
  const plan = tripPlan.value;
  if (!plan || settingsSaving.value || (settingsKind.value === 'hours' && !validDailyHours(hoursDraft.value))) return;
  settingsSaving.value = true;
  try {
    const dayHours = settingsKind.value === 'hours' ? { ...plan.day_hours } : undefined;
    if (dayHours) {
      if (hoursDraft.value) dayHours[settingsDate.value] = hoursDraft.value;
      else delete dayHours[settingsDate.value];
    }
    const updated = await updateTravelSettings(plan, hotelDraft.value, departureDraft.value, departureTimeDraft.value || null, dayHours);
    if (tripPlan.value !== plan) return;
    tripPlan.value = updated;
    ensureFrontendUids();
    tripStorage.setItem('tripPlan', JSON.stringify(updated));
    changeSummary.value = describeChanges(plan, updated);
    saveVersion(updated, settingsKind.value === 'hotel' ? '更新住宿路线' : settingsKind.value === 'hours'
      ? `更新 ${settingsDate.value} 出发与返程时间` : '更新返程路线');
    settingsKind.value = undefined;
    message.success('行程与路线已更新');
  } catch (error: any) {
    const detail = error?.response?.data?.detail;
    message.error(typeof detail === 'string' ? detail : '路线更新失败，请重试');
  } finally {
    settingsSaving.value = false;
  }
}

function stopPrice(name: string) {
  const price = prices.value.find(row => row.name === name)?.price;
  if (!price) return '';
  return price.amount === 0 ? '免费' : `${price.estimated ? '约 ' : ''}${money(price.amount)} / 人`;
}

function stopTip(stop: Attraction | Meal) {
  const hours = stop.opening_hours;
  const start = stop.start_time;
  const ranges = hours?.match(/\d{2}:\d{2}[-–—]\d{2}:\d{2}/g) ?? [];
  if (!stop.opening_warning && start && ranges.length && !ranges.some(range => {
    const [first, last] = range.split(/[-–—]/);
    const arrival = clockMinutes(start), finish = arrival + stopDuration(stop);
    const opens = clockMinutes(first), closes = clockMinutes(last);
    return opens <= closes ? opens <= arrival && finish <= closes : (arrival >= opens && finish <= closes + 1440) || finish <= closes;
  })) return `计划游览 ${start}–${displayClock(clockMinutes(start) + stopDuration(stop))}，可能超出开放时间，请核对该日开放时段（已收录 ${hours}）。`;
  const tip = stop.tip?.trim();
  return tip && !/^(?:原文|笔记)?未提及|^暂无/.test(tip) ? tip.split(/[。！？]/)[0] : '';
}

function transferLabel(day: DayPlan, stop: Attraction | Meal, previous: Attraction | Meal) {
  if (validPosition(previous.location) && validPosition(stop.location) && cityDistance(previous.location, stop.location) < 0.2)
    return '园区内步行可达';
  const actual = actualMinutes(routeStopKey(day.date, stop.name));
  const mode = actual === undefined ? travelMode(day.transportation) : routeLegs.value[routeStopKey(day.date, stop.name)]?.mode || routeMode.value;
  const duration = actual === undefined ? `预计转场 ${legMinutes(day, stop, previous)} 分钟` : `高德约 ${actual} 分钟`;
  return mode ? `${modeLabels[mode]} · ${duration}` : duration;
}

function weatherIcon(description: string) {
  return /雷/.test(description) ? '⛈' : /雨/.test(description) ? '☂' : /雪/.test(description) ? '❄' : /云|阴|雾/.test(description) ? '☁' : '☀';
}

function dayWeather(date: string) {
  const weather = tripPlan.value?.weather_info.find(item => item.date === date);
  return weather ? `${weatherIcon(weather.day_weather)} ${weather.day_weather} ${weather.night_temp}–${weather.day_temp}°C` : '';
}

function dailyWeatherTip(day: DayPlan) {
  const weather = tripPlan.value?.weather_info.find(row => row.date === day.date);
  if (!weather) return '该日期暂无预报，请临近出行时再查。';
  const notes = [];
  if (weather.long_range) notes.push('远期预报仅供参考，出发前请复查。');
  if (weather.precipitation_probability != null) notes.push(`当日最高小时降水概率为 ${weather.precipitation_probability}%。`);
  if (/雨|雪|雷|台风|冰雹/.test(weather.day_weather + weather.night_weather)) {
    notes.push(day.weather_advice || `白天${weather.day_weather}，夜间${weather.night_weather}`);
  }
  return notes.join(' ');
}

// ============ 动态重规划 ============
const replanMode = ref(false);
const replanLoading = ref(false);
let replanController:AbortController|undefined;
let resultDisposed=false;
onBeforeUnmount(()=>{resultDisposed=true;replanController?.abort();});
const replanProgress = ref("");
const changeSummary = ref<ReturnType<typeof describeChanges>>();
const actionMap = ref<Record<string, PlaceActionPayload>>({});
const anchorDate = ref("");
const anchorTime = ref("");
const versions = ref<PlanVersion[]>([]);

const planDates = computed(() => tripPlan.value?.days.map(d => d.date) || []);
const adjustableDays = computed(() => (tripPlan.value?.days ?? []).filter(day =>
  !day.schedule_locked && day.date >= anchorDate.value && dayStops(day).length > 0,
));

function _pad(n: number): string { return String(n).padStart(2, "0"); }
function todayStr(): string {
  const d = new Date();
  return `${d.getFullYear()}-${_pad(d.getMonth() + 1)}-${_pad(d.getDate())}`;
}
function nowHHMM(): string {
  const d = new Date();
  return `${_pad(d.getHours())}:${_pad(d.getMinutes())}`;
}

// 与后端 ensure_uids 相同的顺序与格式（p0000 起四位补零），保证勾选 key 一致。
function ensureFrontendUids(): void {
  if (!tripPlan.value) return;
  let counter = 0;
  for (const day of tripPlan.value.days) {
    for (const attraction of day.attractions) {
      if (!attraction.place_uid) {
        attraction.place_uid = `p${String(counter).padStart(4, "0")}`;
      }
      counter += 1;
    }
    day.meals.forEach((meal, index) => {
      if (meal.placeholder) return;
      meal.place_uid ||= `m${day.day_index}-${index}`;
    });
  }
}

function initAnchor(): void {
  if (!tripPlan.value) return;
  const today = todayStr();
  const available = tripPlan.value.days.filter(day => !day.schedule_locked);
  anchorDate.value = (available.find(day => day.date >= today) || available[0])?.date || planDates.value[0];
  anchorTime.value = anchorDate.value === today ? nowHHMM() : '';
}

function getStatus(item: { place_uid?: string }): string {
  return (item.place_uid && actionMap.value[item.place_uid]?.status) || ('status' in item && item.status === 'visited' ? 'visited' : 'pending');
}

function setStatus(
  item: { place_uid?: string; name: string },
  status: "visited" | "skipped" | "pending",
): void {
  const uid = item.place_uid;
  if (!uid) return;
  if (status === "pending") {
    delete actionMap.value[uid];
    return;
  }
  const existing = actionMap.value[uid];
  actionMap.value[uid] = {
    place_uid: uid,
    name: item.name,
    status,
    skipped_action: status === "skipped"
      ? (existing?.skipped_action || "reschedule")
      : undefined,
    target_date: status === "skipped" ? existing?.target_date : undefined,
  };
}

function placeActionValue(uid: string) {
  const action = actionMap.value[uid];
  return action?.target_date || action?.skipped_action || 'reschedule';
}

function rescheduleOptions(name: string, duration: number) {
  const choices = (tripPlan.value?.days || []).filter(day => !day.schedule_locked && day.date >= anchorDate.value);
  return [
    { value: 'reschedule', label: '智能改期' },
    ...choices.map(day => {
      const { start, end } = activityWindow(day);
      const anchor = day.date === anchorDate.value && anchorTime.value ? clockMinutes(anchorTime.value) : start;
      const stops = dayStops(day).filter(stop => stop.name !== name && stop.status !== 'visited'
        && actionMap.value[stop.place_uid || '']?.skipped_action !== 'remove');
      const mealReserve = day.meals.filter(meal => meal.placeholder && meal.start_time && clockMinutes(meal.start_time) >= anchor)
        .reduce((total, meal) => total + stopDuration(meal), 0);
      const activity = stops.reduce((total, stop, index) => total + stopDuration(stop)
        + (index ? legMinutes(day, stop, stops[index - 1]) : 0), mealReserve);
      const remaining = Math.max(0, end - Math.max(start, anchor) - activity
        - (day.hotel_outbound?.minutes || 0));
      return { value: day.date, label: `第 ${day.day_index + 1} 天 · ${day.date.slice(5)} · ${remaining < duration ? '余量不足' : `约剩 ${formatMinutes(remaining)}`}`,
        disabled: remaining < duration };
    }),
    { value: 'remove', label: '彻底移除' },
  ];
}

function setSkippedAction(place: { place_uid?: string; name: string }, value: string): void {
  const uid = place.place_uid;
  if (!uid) return;
  actionMap.value[uid] = {
    place_uid: uid, name: place.name, status: 'skipped',
    skipped_action: value === 'remove' ? 'remove' : 'reschedule',
    target_date: value === 'remove' || value === 'reschedule' ? undefined : value,
  };
}

function setUnscheduledAction(name: string, value: string) {
  if (!replanMode.value) enterReplanMode();
  setSkippedAction({ place_uid: `unscheduled:${name}`, name }, value);
}

function loadVersions(): void {
  try {
    const current = tripPlan.value;
    const saved: PlanVersion[] = JSON.parse(tripStorage.getItem("tripPlanVersions") || "[]");
    const cityKey = (city: string) => city.trim().toLowerCase().replace(/市$/, "");
    versions.value = current ? saved.filter(({ plan }) =>
      cityKey(plan.city) === cityKey(current.city)
      && plan.start_date === current.start_date && plan.end_date === current.end_date
    ) : [];
  } catch {
    versions.value = [];
  }
}

function saveVersion(plan: TripPlan, label: string): void {
  loadVersions();
  const last = versions.value[versions.value.length - 1];
  versions.value.push({
    id: last ? last.id + 1 : 1,
    saved_at: new Date().toLocaleString("zh-CN", { hour12: false }),
    label,
    plan: JSON.parse(JSON.stringify(plan)),
  });
  tripStorage.setItem("tripPlanVersions", JSON.stringify(versions.value));
}

function rollback(version: PlanVersion): void {
  tripPlan.value = JSON.parse(JSON.stringify(version.plan));
  ensureFrontendUids();
  tripStorage.setItem("tripPlan", JSON.stringify(tripPlan.value));
  actionMap.value = {};
  changeSummary.value = undefined;
  replanMode.value = false;
  message.info(`已回退到版本：${version.label}`);
}

function enterReplanMode(): void {
  replanMode.value = true;
  actionMap.value = {};
  initAnchor();
}

function exitReplanMode(): void {
  replanMode.value = false;
  actionMap.value = {};
  tripStorage.removeItem("tripReplanContext");
  tripStorage.removeItem("tripReplanNewPlaces");
}

function goAddPlaces(): void {
  tripStorage.setItem("tripReplanContext", JSON.stringify({
    city: tripPlan.value?.city,
    start_date: tripPlan.value?.start_date,
    end_date: tripPlan.value?.end_date,
    anchor_date: anchorDate.value,
    anchor_time: anchorTime.value,
    actions: Object.values(actionMap.value),
  }));
  router.push("/recommendations");
}

async function submitReplan(): Promise<void> {
  const currentPlan = tripPlan.value;
  if (!currentPlan || replanLoading.value) return;
  replanController=new AbortController();
  replanLoading.value = true;
  replanProgress.value = "正在准备重规划……";
  try {
    const prefs = JSON.parse(tripStorage.getItem("tripPreferences") || "{}");
    const newPlaces: ReplanPayload["new_places"] = JSON.parse(tripStorage.getItem("tripReplanNewPlaces") || "[]");
    const payload: ReplanPayload = {
      plan: {
        ...currentPlan,
        map_selection: currentPlan.map_selection?.length ? currentPlan.map_selection : currentPlan.priced_selection,
      },
      constraints: prefs.city && prefs.city !== currentPlan.city ? {} : prefs,
      anchor_date: anchorDate.value,
      anchor_time: anchorTime.value,
      place_actions: Object.values(actionMap.value),
      new_places: newPlaces,
    };
    const { data, notices } = await replanTripStream(payload, {
      signal:replanController.signal,
      onEvent: (ev) => { if (ev.message) replanProgress.value = ev.message; },
    });
    if(resultDisposed || replanController.signal.aborted)return;
    const changes = describeChanges(currentPlan,data);
    tripPlan.value = data;
    ensureFrontendUids();
    changeSummary.value = changes;
    const details = notices.filter(notice => /^「.+」.*(?:已改到|精简游览)/.test(notice));
    if (details.length) message.info(details.join(' '), 6);
    tripStorage.setItem("tripPlan", JSON.stringify(data));
    saveVersion(data, `重规划 · 锚点 ${anchorDate.value}`);
    tripStorage.removeItem("tripReplanNewPlaces");
    tripStorage.removeItem("tripReplanContext");
    actionMap.value = {};
    replanMode.value = false;
    message.success("剩余行程已重新规划");
  } catch (e: any) {
    message.error(e?.message || "重规划失败，请重试");
  } finally {
    replanLoading.value = false;
  }
}

watch([actionMap,anchorDate,anchorTime],()=>{
  if (replanMode.value && !replanLoading.value && tripPlan.value) {
    const { city, start_date, end_date } = tripPlan.value;
    tripStorage.setItem('tripReplanContext', JSON.stringify({
      city, start_date, end_date, anchor_date: anchorDate.value, anchor_time: anchorTime.value,
      actions: Object.values(actionMap.value),
    }));
  }
},{deep:true});

onMounted(() => {
  const data = tripStorage.getItem("tripPlan");
  if (data) {
    const parsed: TripPlan = JSON.parse(data);
    tripPlan.value = parsed;
    ensureFrontendUids();
    initAnchor();
    loadVersions();
    if (!versions.value.length) saveVersion(parsed, "初始行程");
    // 从卡片页添加地点返回：自动进入调整模式并提示新地点数量。
    try {
      const saved: { anchor_date?: string; anchor_time?: string; actions?: PlaceActionPayload[] } | null =
        JSON.parse(tripStorage.getItem("tripReplanContext") || "null");
      const added = JSON.parse(tripStorage.getItem("tripReplanNewPlaces") || "[]");
      if (!LOCAL_DEMO && (saved || added.length)) {
        replanMode.value = true;
        if (saved?.anchor_date && planDates.value.includes(saved.anchor_date)) anchorDate.value = saved.anchor_date;
        if (saved?.anchor_time) anchorTime.value = saved.anchor_time;
        if (Array.isArray(saved?.actions)) {
          actionMap.value = Object.fromEntries(saved.actions.map(action => [action.place_uid, action]));
        }
        if (added.length) message.info(`已带回 ${added.length} 个新地点，确认后重新规划。`);
      }
    } catch { /* 忽略损坏的缓存 */ }
  }
});

const adjustAttractions = () => {
  if (replanMode.value) exitReplanMode();
  router.push("/recommendations");
};

const goBack = () => {
  if (replanMode.value) exitReplanMode();
  router.push("/");
};

async function exportPlan(format: 'image' | 'pdf') {
  const element = exportContent.value;
  if (!element) return;
  message.loading({ content: '正在导出行程…', key: 'export', duration: 0 });
  try {
    const { default: html2canvas } = await import('html2canvas');
    const pageBreaks: number[] = [];
    const capture = {
      windowWidth: 980,
      scale: 2,
      useCORS: true,
      onclone(_documentCopy: Document, copy: HTMLElement) {
        copy.classList.add('exporting');
        copy.querySelectorAll('details').forEach(details => { details.open = true; });
        copy.querySelectorAll('[data-export-hide]').forEach(node => node.remove());
        const { width, height, top } = copy.getBoundingClientRect();
        // html2canvas reads the scale after the clone has been laid out.
        // Limit both dimensions and pixel area for long itineraries.
        capture.scale = Math.min(2, 30_000 / Math.ceil(height), Math.sqrt(15_000_000 / (Math.ceil(width) * Math.ceil(height))));
        if (format !== 'pdf') return;
        for (const block of copy.querySelectorAll('[data-export-block]')) {
          if (block.matches('.timeline-item:first-child, .unscheduled-list li:first-child, .unscheduled-list li:nth-child(2)')) continue;
          const bounds = block.getBoundingClientRect();
          if (bounds.height) pageBreaks.push(Math.floor((bounds.top - top) * capture.scale));
        }
        pageBreaks.sort((a, b) => b - a);
      },
    };
    const canvas = await html2canvas(element, capture);
    if (!canvas.width || !canvas.height) throw new Error('导出内容为空');
    const name = `${tripPlan.value?.city || '旅行'}行程`;
    if (format === 'image') {
      const link = document.createElement('a');
      link.download = `${name}.png`;
      link.href = canvas.toDataURL('image/png');
      if (link.href === 'data:,') throw new Error('导出图片为空');
      link.click();
    } else {
      const { jsPDF } = await import('jspdf');
      const pdf = new jsPDF({ compress: true });
      const pageWidth = 190;
      const pageHeight = 277;
      const pixelsPerPage = Math.floor(pageHeight * canvas.width / pageWidth);
      for (let offset = 0; offset < canvas.height;) {
        const limit = Math.min(canvas.height, offset + pixelsPerPage);
        // Prefer starting each PDF page at a card boundary. Oversized blocks
        // still advance by one page so all content remains in the file.
        const end = limit === canvas.height ? limit
          : pageBreaks.find(point => point > offset + pixelsPerPage / 3 && point <= limit) ?? limit;
        const page = document.createElement('canvas');
        page.width = canvas.width;
        page.height = end - offset;
        page.getContext('2d')?.drawImage(canvas, 0, offset, page.width, page.height, 0, 0, page.width, page.height);
        if (offset) pdf.addPage();
        pdf.addImage(page, 'PNG', 10, 10, pageWidth, page.height * pageWidth / page.width, undefined, 'FAST');
        offset = end;
      }
      pdf.save(`${name}.pdf`);
    }
    message.success({ content: '行程已导出', key: 'export' });
  } catch {
    message.error({ content: '导出失败，请重试', key: 'export' });
  }
}

const exportAsImage = () => exportPlan('image');
const exportAsPDF = () => exportPlan('pdf');
</script>


<style scoped>
.result-container { max-width: 1440px; margin: auto; padding: 24px 24px 64px; }
.main-content, .side-column, .itinerary-column, .map-column { display: grid; align-content: start; gap: 16px; min-width: 0; }
.overview-heading, .section-heading, .replan-row, .replan-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.result-back { margin-bottom: 8px; padding-inline: 0; }
.overview-heading { gap: 12px 20px; }
.result-panel, .overview { padding: 20px; min-width: 0; overflow-wrap: anywhere; }
.overview h1 { margin: 0 0 12px; }
.overview p { margin: 8px 0 0; color: var(--text-secondary); }
.overview-meta { display: flex; flex-wrap: wrap; gap: 8px; }
.metrics { display: flex; flex-wrap: wrap; gap: 12px 0; margin: 16px 0 0; }
.metrics div { padding: 0 20px; border-inline-start: 1px solid var(--border-subtle); }
.metrics div:first-child { padding-inline-start: 0; border: 0; }
.metrics dt, .trip-outlook dt { color: var(--text-muted); font-size: 12px; }
.metrics dd { margin: 2px 0 0; font-family: var(--font-num); font-size: 18px; font-weight: 700; }
.metrics small, .trip-outlook small { color: var(--text-muted); font-family: var(--font-sans); font-size: 12px; font-weight: 400; }

.result-grid { display: grid; align-items: start; gap: 16px; }
.section-heading { margin-bottom: 12px; color: var(--text-muted); }
.section-heading h2, .result-panel > h2 { margin: 0; }
.day-options { display: grid; gap: 8px; }
.day-option {
  padding: 8px 10px;
  text-align: start;
  border: 1.5px solid var(--border-subtle);
  border-radius: var(--radius-card);
  color: var(--text-primary);
  background: var(--bg-surface);
  cursor: pointer;
}
.day-option:hover { border-color: var(--border-strong); background: var(--bg-subtle); }
.day-option[aria-pressed="true"] { border-color: var(--color-primary); background: var(--color-primary-soft); }
.day-option-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 13px; font-weight: 600; }
.day-option-meta { display: block; margin-top: 4px; font-size: 12px; color: var(--text-secondary); }
.day-number { background: var(--color-primary); color: var(--bg-surface); font-family: var(--font-num); white-space: nowrap; }
.day-option:not([aria-pressed="true"]) .day-number { background: var(--bg-subtle); color: var(--text-secondary); }
.travel-settings-tools { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 8px; }
.travel-settings-tools .btn-ghost { justify-content: flex-start; padding-inline: 8px; font-size: 13px; }
.trip-outlook dl { display: grid; gap: 12px; margin: 12px 0 0; }
.trip-outlook dd { margin: 2px 0 0; font-weight: 600; }

.timeline-day { overflow: hidden; }
.day-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; padding: 16px 20px; border-bottom: 1px solid var(--border-subtle); }
.day-heading, .stop-heading, .stop-tags { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; }
.day-heading { align-items: center; }
.day-heading h2 { margin: 0; font-size: 16px; }
.weather-badge { box-shadow: inset 0 0 0 1px var(--border-subtle); }
.day-body { padding: 16px 20px 20px; }
.weather-warning {
  margin: 0 0 12px;
  padding: 10px 12px;
  border: 1px solid var(--status-warning-border);
  border-radius: var(--radius-control);
  background: var(--status-warning-bg);
  color: var(--status-warning);
}
.itinerary-column > .weather-warning { margin: 0; }
.timeline { list-style: none; padding: 0; margin: 0; }
.timeline-item { position: relative; display: grid; grid-template-columns: 56px minmax(0, 1fr); gap: 8px 28px; align-items: start; padding-bottom: 12px; }
.timeline-item:last-child { padding-bottom: 0; }
.timeline-item::before { content: ""; position: absolute; top: 0; bottom: 0; left: 69px; width: 1px; background: var(--border-strong); }
.timeline-item:first-child::before { top: 23px; }
.timeline-item:only-child::before { display: none; }
.timeline-time { position: relative; grid-column: 1; align-self: stretch; padding-top: 12px; text-align: right; font: 700 15px/1.6 var(--font-num); }
.timeline-time::after, .timeline-transfer::before {
  position: absolute;
  box-sizing: border-box;
  content: "";
  width: 12px;
  height: 12px;
  border: 2px solid var(--bg-surface);
  border-radius: var(--radius-pill);
}
.timeline-item:last-child .timeline-time::before { content: ""; position: absolute; top: 23px; bottom: 0; left: 69px; width: 1px; background: var(--bg-surface); }
.timeline-time::after { top: 17px; left: 64px; background: var(--color-teal); }
.meal-timeline .timeline-time::after { background: var(--color-primary); }
.travel-timeline .timeline-time::after { background: var(--text-muted); }
.timeline-transfer { grid-column: 2; position: relative; align-self: start; }
.timeline-transfer::before { left: -20px; top: 7px; background: var(--bg-surface); border-color: var(--border-strong); }
.timeline-transfer .pill { border: 1px solid var(--border-subtle); font-weight: 500; }
.timeline-card { grid-column: 2; min-width: 0; padding: 12px; border: 1px solid var(--border-subtle); border-radius: var(--radius-card); background: var(--bg-surface); box-shadow: var(--shadow-sm); overflow-wrap: anywhere; }
.timeline-card.with-photo { display: grid; grid-template-columns: minmax(0, 1fr) clamp(64px, 18%, 112px); gap: 12px; }
.timeline-card h3, .unscheduled-copy h3 { margin: 0; }
.timeline-card p, .day-context { margin: 4px 0 0; color: var(--text-secondary); font-size: 13px; }
.day-context + .timeline { margin-top: 12px; }
.timeline-card small, .timeline-card .stop-address { color: var(--text-muted); font-size: 12px; }
.stop-tags { margin: 6px 0; }
.timeline-card .route-overflow { color: #B91C1C; }
.timeline + .day-context { margin-top: 12px; }

.result-details { scroll-margin-top: 110px; }
.result-details summary { cursor: pointer; color: var(--text-primary); font-size: 16px; font-weight: 600; }
.result-details summary > :is(strong, .pill) { float: right; }
.result-details progress { width: 100%; margin-top: 12px; accent-color: var(--color-primary); }
.budget-lines { list-style: none; padding: 0; margin: 8px 0; }
.budget-lines li { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 8px; padding: 4px 0; }
.budget-lines a { font-size: 12px; }
.unscheduled-list { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; padding: 0; list-style: none; margin: 12px 0 0; }
.unscheduled-list li {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr) 116px;
  align-items: center;
  gap: 8px;
  padding: 10px;
  min-width: 0;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-card);
}
.unscheduled-list .place-thumbnail { aspect-ratio: 1; }
.unscheduled-copy h3 { font-size: 14px; }
.unscheduled-copy p { margin: 2px 0 4px; font-size: 12px; color: var(--text-muted); }
.unscheduled-copy .pill { margin: 2px 4px 0 0; }
.unscheduled-actions { display: grid; gap: 4px; }
.unscheduled-actions :deep(.ant-select) { width: 100%; }

.map-panel { padding: 16px; }
.map-panel > h2 { margin-bottom: 12px; }
.travel-tips ul { padding-inline-start: 16px; margin: 8px 0 0; color: var(--text-secondary); }
.travel-tips li + li { margin-top: 4px; }
.replan-place-list { display: grid; gap: 8px; margin: 12px 0; }
.replan-place-day, .weather-place { min-width: 0; border: 1px solid var(--border-subtle); border-radius: var(--radius-control); padding: 10px; }
.replan-place { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 4px 0; }
.replan-actions :deep(.ant-select) { min-width: 140px; }
.replan-progress, .replan-hint { font-size: 13px; color: var(--text-secondary); }
.change-summary { margin: 0; padding: 12px 16px; border: 1px solid var(--border-subtle); border-radius: var(--radius-card); background: var(--color-primary-soft); }
.weather-place { margin: 0 0 8px; }
.departure-editor, .departure-editor > label { display: grid; gap: 8px; }
.empty-icon { font-size: 56px; }
.empty-hint { color: var(--text-muted); }
.back-top-button { width: 40px; height: 40px; display: grid; place-items: center; border-radius: var(--radius-pill); background: var(--color-primary); color: var(--bg-surface); box-shadow: var(--shadow-float); }

@media (min-width: 1160px) {
  .result-grid { grid-template-columns: 240px minmax(0, 1fr) 350px; }
  .day-options { max-height: 55vh; overflow-y: auto; padding: 2px; margin-inline: -2px; }
  .unscheduled-list { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (min-width: 1280px) {
  .result-grid { grid-template-columns: 240px minmax(0, 1fr) 390px; }
}

@media (max-width: 1159px) {
  .day-options { display: flex; overflow-x: auto; padding: 2px; margin-inline: -2px; }
  .day-option { flex: 0 0 auto; }
  .trip-outlook dl { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (max-width: 600px) {
  .result-container { padding: 16px 12px 48px; }
  .result-panel, .overview { padding: 14px; }
  .day-header, .day-body { padding: 12px; }
  .timeline-item { grid-template-columns: 44px minmax(0, 1fr); column-gap: 16px; }
  .timeline-item::before { left: 51px; }
  .timeline-time { font-size: 13px; }
  .timeline-item:last-child .timeline-time::before { left: 51px; }
  .timeline-time::after { left: 46px; }
  .timeline-transfer::before { left: -14px; }
  .timeline-card { padding: 8px; }
  .timeline-card.with-photo { gap: 8px; }
  .metrics div { padding-inline: 10px; }
}

@media (max-width: 380px) {
  .unscheduled-list li { grid-template-columns: 44px minmax(0, 1fr); }
  .unscheduled-actions { width: 116px; grid-column: 2; }
}

.main-content :deep(.export-only) { display: none; }
.main-content.exporting {
  box-sizing: border-box;
  width: 880px;
  padding: 24px;
  background: var(--bg-canvas);
}
.exporting .result-grid { grid-template-columns: minmax(0, 1fr); }
.exporting .map-column { grid-row: 1; grid-template-columns: minmax(0, 1fr) 240px; }
.exporting .map-panel:only-child { grid-column: 1 / -1; }
.exporting .map-panel:only-child :deep(.map-frame) { margin-inline: auto; }
.exporting .result-details summary { display: block; }
.main-content.exporting :deep(.export-only) { display: block; }
.exporting .unscheduled-list { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.exporting .unscheduled-list li { grid-template-columns: 44px minmax(0, 1fr); }
.exporting :deep(.map-frame) { width: 100%; max-width: 540px; }
</style>
