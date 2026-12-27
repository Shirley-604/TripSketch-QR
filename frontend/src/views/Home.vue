<template>
  <main class="trip-home">
    <header class="home-heading">
      <div><h1>创建旅行计划</h1><p>填写出行信息，再挑选想去的地点。</p></div>
      <a-space wrap>
        <NewTripButton />
        <button v-if="hasSavedPlan" class="btn-secondary" type="button" @click="router.push('/result')">继续上次行程</button>
      </a-space>
    </header>
    <form class="setup-workspace" @submit.prevent="next">
      <section class="setup-sheet surface-panel" aria-labelledby="trip-setup-title">
        <h2 id="trip-setup-title">出行信息</h2>
        <div class="setup-grid">
          <div class="destination-field">
            <label for="destination-city">目的地城市</label>
            <a-select
              id="destination-city"
              v-model:value="form.city"
              class="destination-select"
              :options="availableCities"
              show-search
              option-filter-prop="searchText"
              :placeholder="LOCAL_DEMO ? '请选择上海或北京' : '选择或搜索中国城市'"
              not-found-content="未找到匹配的城市"
              aria-required="true"
            />
          </div>
          <label>出发日期<input class="field-control" v-model="form.start_date" type="date" :min="today" required /></label>
          <label>旅行天数<input class="field-control" v-model.number="form.travel_days" type="number" min="1" max="30" required /><small>返程日期：{{ endDate }}</small></label>
          <label>到达时间（可选）
            <input class="field-control" v-model="form.arrival_time" type="time" />
            <small>第一天抵达目的地的当地时间</small>
          </label>
          <label>离开时间（可选）
            <input class="field-control" v-model="form.departure_time" type="time" :aria-invalid="invalidTimeOrder" />
            <small v-if="invalidTimeOrder" class="field-error" role="alert">同一天出行时，离开时间须晚于到达时间。</small>
            <small v-else>最后一天离开目的地的当地时间</small>
          </label>
          <label>出行人数（1–50 人）<input class="field-control" v-model.number="form.traveler_count" type="number" min="1" max="50" step="1" required /></label>
          <label class="half-row">同行伙伴<select class="field-control" v-model="form.travel_companions"><option v-for="x in companions" :key="x">{{ x }}</option></select></label>
          <label class="half-row">全体预算上限 / 元<input class="field-control" v-model.number="form.total_budget" type="number" min="1" max="10000000" required placeholder="填写你的预算" /><small>包含所选项目、餐饮与市内交通，不含住宿及往返大交通</small></label>
          <fieldset class="half-row choice-field">
            <legend>市内交通</legend>
            <div class="segmented">
              <label v-for="option in transportOptions" :key="option">
                <input v-model="form.transportation" type="radio" name="transportation" :value="option" />
                <span>{{ option }}</span>
              </label>
            </div>
          </fieldset>
          <fieldset class="half-row choice-field">
            <legend>行程节奏</legend>
            <div class="segmented">
              <label v-for="option in paceOptions" :key="option">
                <input v-model="form.itinerary_pace" type="radio" name="itinerary_pace" :value="option" />
                <span>{{ option }}</span>
              </label>
            </div>
          </fieldset>
        </div>
        <div v-if="form.travel_companions === '亲子旅行'" role="group" aria-label="儿童年龄">
          <p>儿童年龄（选填，可多选）</p>
          <a-checkbox-group v-model:value="form.child_ages" :options="['0~3岁','4~6岁','7~12岁','13~17岁']" />
        </div>
        <div role="group" aria-label="步行偏好">
          <p>步行偏好</p>
          <a-radio-group v-model:value="form.walking_preference" @change="walkingEdited=true" :options="['正常步行','尽量少走路']" />
        </div>
        <DailyHoursFields v-model="form.daily_hours" :defaults="smartHours(form.itinerary_pace)" />
        <label>额外要求<textarea class="field-control" v-model="form.free_text_input" rows="3" maxlength="2000" placeholder="例如：第一天最多安排两个地点，第二天晚上去外滩，尽量少走路。" /></label>
      </section>
      <aside class="setup-sidebar">
        <section class="surface-panel preview" aria-labelledby="trip-preview-title">
          <h2 id="trip-preview-title">行程设置预览</h2>
          <div class="preview-trip">
            <strong>{{ form.city || '尚未选择目的地' }}<template v-if="form.travel_days > 0"> · {{ form.travel_days }} 天</template></strong>
            <span v-if="form.start_date && form.travel_days > 0 && endDate !== '请选择日期'" class="preview-dates">{{ form.start_date }} 至 {{ endDate }}</span>
            <div class="preview-pills">
              <span v-if="form.transportation" class="pill pill-teal">{{ form.transportation }}</span>
              <span v-if="form.itinerary_pace" class="pill pill-blue">{{ form.itinerary_pace }}</span>
            </div>
          </div>
          <div class="preview-budget">
            <span>全体预算</span>
            <strong>{{ previewBudget.total }}</strong>
            <small v-if="previewBudget.daily">约 {{ previewBudget.daily }} / 天</small>
          </div>
          <button class="btn-primary next" type="submit">下一步，挑选心动地点 <span aria-hidden="true">→</span></button>
        </section>
        <section class="surface-panel planning-steps" aria-labelledby="planning-steps-title">
          <h2 id="planning-steps-title">规划步骤</h2>
          <ol>
            <li aria-current="step">填写出行信息</li>
            <li>翻卡挑选心动地点</li>
            <li>生成可视化路线与地图</li>
          </ol>
          <p class="budget-note">预算按全体同行人数计算，包含所选项目、餐饮与市内交通。住宿和往返大交通需另计。</p>
        </section>
      </aside>
    </form>
  </main>
</template>
<script setup lang="ts">
import NewTripButton from '@/components/NewTripButton.vue';
import { tripStorage } from "@/services/tripStorage";
import { computed, reactive, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { message } from 'ant-design-vue';
import DailyHoursFields from '@/components/DailyHoursFields.vue';
import { defaultDeparture, smartHours, validDailyHours } from '@/services/schedule';
import { cityOptions, resolveCity } from '@/data/chinaCities';
import { demoCities } from '@/services/demo';
import { LOCAL_DEMO } from '@/services/api';

const availableCities = LOCAL_DEMO
  ? cityOptions.map(group => ({ ...group, options: group.options.filter(city => demoCities.includes(city.value)) }))
      .filter(group => group.options.length)
  : cityOptions;
const router = useRouter();
const route = useRoute();
const localDate = (date: Date) => `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`;
const today=localDate(new Date());
const companions=['个人旅行','情侣旅行','朋友旅行','亲子旅行','家庭旅行','长辈同行'];
const transportOptions = ['公共交通', '自驾', '打车', '步行'];
const paceOptions = ['轻松一些', '适中', '紧凑一些'];
const hasSavedPlan=Boolean(tripStorage.getItem("tripPlan"));
let saved:any={}; try { saved=JSON.parse(tripStorage.getItem('tripPreferences')||'{}') ?? {}; } catch {}
const form=reactive({child_ages:[] as string[], walking_preference:'正常步行',start_date:today,travel_days:3,arrival_time:'',departure_time:'',traveler_count:2,total_budget:3000,travel_companions:'朋友旅行',transportation:'公共交通',free_text_input:'',itinerary_pace:'轻松一些',daily_hours:{start:"09:00",end:"21:00"},...saved,departure:{...defaultDeparture},preferences:[] as string[],city:resolveCity(saved.city ?? '北京')});
if (LOCAL_DEMO && !demoCities.includes(form.city)) form.city = undefined;
let walkingEdited = Boolean(saved.walkingEdited)
watch(() => [form.travel_companions, ...form.child_ages], () => {
  if (!walkingEdited) form.walking_preference = form.travel_companions === '长辈同行' ||
    (form.travel_companions === '亲子旅行' && form.child_ages.includes('0~3岁')) ? '尽量少走路' : '正常步行'
})
const endDate=computed(()=>{const d=new Date(`${form.start_date}T12:00:00`);d.setDate(d.getDate()+Number(form.travel_days)-1);return Number.isNaN(d.getTime())?'请选择日期':localDate(d);});
const yuan = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY', maximumFractionDigits: 2, minimumFractionDigits: 0 });
const previewBudget = computed(() => {
  const budget = Number(form.total_budget);
  const days = Number(form.travel_days);
  return {
    total: budget > 0 ? yuan.format(budget) : '未填写',
    daily: budget > 0 && days > 0 ? yuan.format(budget / days) : '',
  };
});
const invalidTimeOrder = computed(() => Number(form.travel_days) === 1 &&
  Boolean(form.arrival_time && form.departure_time && form.departure_time <= form.arrival_time));
function next() {
  if (!Number.isInteger(form.traveler_count) || form.traveler_count < 1 || form.traveler_count > 50) {
    message.warning('出行人数请填写 1–50 之间的整数');
    return;
  }
  if (invalidTimeOrder.value || !validDailyHours(form.daily_hours)) return;
  const city = resolveCity(form.city);
  if (!city) {
    message.warning('请选择目的地城市');
    return;
  }
  const sameTrip = city === resolveCity(saved.city) && form.start_date === saved.start_date
    && endDate.value === saved.end_date;
  if (route.query.edit !== 'trip' || !sameTrip) {
    try {
      const selection = JSON.parse(tripStorage.getItem('tripSelection') || 'null');
      if (selection?.skipDatePrompt) {
        tripStorage.setItem('tripSelection', JSON.stringify({ ...selection, skipDatePrompt: false }));
      }
    } catch { /* 可继续使用新的行程设置 */ }
  }
  tripStorage.removeItem('tripDateOptions');
  tripStorage.setItem('tripPreferences', JSON.stringify({
    ...form, walkingEdited,
    child_ages: form.travel_companions === '亲子旅行' ? form.child_ages : [],
    city,
    arrival_time: form.arrival_time || undefined,
    departure_time: form.departure_time || undefined,
    end_date: endDate.value,
    budget_level: '适中',
    accommodation: '自行安排，不需要推荐酒店',
  }));
  tripStorage.removeItem('tripReplanContext');
  tripStorage.removeItem('tripReplanNewPlaces');
  router.push('/recommendations');
}
</script>
<style scoped>
.trip-home { max-width: 1320px; margin: auto; padding: 32px 24px 64px; }
.home-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 16px;
  margin-bottom: 24px;
}

h1 { margin: 0 0 8px; }
.home-heading p, small { margin: 0; color: var(--text-secondary); }
.setup-workspace {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  align-items: start;
  gap: 20px;
}
.setup-sheet { padding: 24px; }
h2 { margin: 0 0 16px; }
.setup-sheet h2 {
  padding-inline-start: 10px;
  border-inline-start: 3px solid var(--color-primary);
  margin-bottom: 20px;
}
.setup-grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 16px; }
.setup-grid > * { grid-column: span 2; }
.setup-grid > .half-row { grid-column: span 3; }
label, .destination-field { display: grid; align-content: start; gap: 6px; min-width: 0; font-weight: 600; }
.field-control { width: 100%; min-width: 0; min-height: 40px; font-weight: 400; }
textarea { resize: vertical; }
small { font-size: 12px; font-weight: 400; }
.field-error { color: var(--status-danger); }
.destination-select { width: 100%; }
.destination-select.ant-select-single { height: 40px; }

.choice-field { padding: 0; margin: 0; border: 0; min-width: 0; }
.choice-field legend { margin: 0 0 6px; font-size: inherit; font-weight: 600; }
.choice-field .segmented { border-radius: var(--radius-control); }
.choice-field label { position: relative; flex: 1 1 0; }
.choice-field input { position: absolute; width: 1px; height: 1px; opacity: 0; }
.choice-field span {
  display: grid;
  min-height: 32px;
  place-items: center;
  border: 1px solid transparent;
  border-radius: 6px;
  padding: 4px;
  color: var(--text-secondary);
  font-size: 13px;
  text-align: center;
  cursor: pointer;
}
.choice-field input:checked + span {
  border-color: var(--color-primary);
  background: var(--color-primary-soft);
  color: var(--color-primary-hover);
}
.choice-field input:focus-visible + span { outline: 2px solid var(--color-primary); outline-offset: 2px; }

.setup-sidebar { position: sticky; top: 84px; display: grid; gap: 16px; }
.preview, .planning-steps { padding: 20px; }
.preview-trip {
  display: grid;
  gap: 4px;
  padding: 12px;
  background: var(--color-primary-soft);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-control);
}
.preview-dates { color: var(--text-secondary); font-size: 13px; }
.preview-pills { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
.preview-budget {
  display: grid;
  grid-template-columns: 1fr auto;
  align-items: baseline;
  gap: 2px 12px;
  margin: 16px 0;
}
.preview-budget strong { font: 700 22px/1.3 var(--font-num); }
.preview-budget small { grid-column: 2; text-align: end; }
.next { width: 100%; min-height: 40px; }

.planning-steps ol { display: grid; gap: 10px; margin: 0; padding: 0 0 0 30px; list-style-type: decimal-leading-zero; }
.planning-steps li { padding-inline-start: 4px; color: var(--text-secondary); }
.planning-steps li[aria-current="step"] { color: var(--color-primary); font-weight: 600; }
.planning-steps li::marker { font-family: var(--font-num); }
.budget-note {
  margin: 16px 0 0;
  padding: 10px 12px;
  border: 1px solid var(--status-warning-border);
  border-radius: var(--radius-control);
  background: var(--status-warning-bg);
  color: var(--status-warning);
  font-size: 12px;
}

@media (width < 960px) {
  .setup-workspace { grid-template-columns: minmax(0, 1fr); }
  .setup-sidebar { position: static; }
}
@media (max-width: 640px) {
  .trip-home { padding: 24px 16px 48px; }
  .setup-grid { grid-template-columns: minmax(0, 1fr); }
  .setup-grid > *, .setup-grid > .half-row { grid-column: 1; }
  .setup-sheet { padding: 16px; }
}
</style>
