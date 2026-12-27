<template>
  <a-modal open :title="mealType ? '调整用餐时间' : '调整游览时间'" ok-text="保存调整" cancel-text="取消"
    :ok-button-props="{ disabled: !preview }" @cancel="emit('close')" @ok="preview && emit('save', preview, date)">
    <h3>{{ stop.name }}</h3>
    <p>当前安排 · {{ source.date }} {{ original }}</p>
    <template v-if="mealType">
      <h4>用餐时长</h4>
      <div class="choices">
        <button v-for="minutes in [30,45,60,75,90,105,120]" :key="minutes" class="btn-secondary"
          :aria-pressed="minutes === mealDuration" @click="mealDuration = minutes">{{ minutes }} 分钟</button>
      </div>
      <p class="hint">系统会在用餐时段内安排开始时间，重新核对当天的游览和返程时间。</p>
    </template>
    <template v-else>
    <h4>游览日期</h4>
    <div class="choices">
      <button v-for="day in plan.days" :key="day.date" class="btn-secondary" :disabled="day.schedule_locked"
        :aria-pressed="date === day.date" @click="date = day.date; pick('智能安排')">
        第 {{ day.day_index+1 }} 天 · {{ day.date.slice(5) }}
      </button>
    </div>
    <h4>期望游览时段</h4>
    <div class="choices">
      <button v-for="period in periods" :key="period.label" class="btn-secondary"
        :disabled="period.end-period.start < 30" :aria-pressed="selected === period.label" @click="pick(period.label)">
        {{ period.label }}
      </button>
    </div>
    <button v-if="smart && upper-lower >= 30" class="btn-secondary" style="margin-top:10px" @click="smart=false">自定义时间</button>
    <template v-if="!smart && upper-lower >= 30">
      <h4>自定义时间 · {{ displayClock(range[0]) }} – {{ displayClock(range[1]) }}</h4>
      <Slider range :value="range" :min="lower" :max="upper" :step="15" :tip-formatter="(value?:number)=>displayClock(value??0)" @change="slide" />
      <div class="ends"><span>{{ displayClock(lower) }}</span><span>{{ displayClock(upper) }}</span></div>
    </template>
    <p class="hint">保存后会重排相关日期的其他未锁定地点。智能安排可解除本站的时间锁定。</p>
    </template>
    <div aria-live="polite">
      <p v-if="!mealType && !verified && stop.opening_hours">开放说明 · {{ stop.opening_hours }}</p>
      <p v-if="error" class="error">✕ {{ error }}</p>
      <template v-else-if="preview">
        <p v-if="!mealType" :class="openingWarning ? 'error' : ''">{{ openingWarning || (verified ? '✓ 开放时间 · ' + verified : '⚠ 开放时间待确认，请出行前核实') }}</p>
        <p>✓ 符合{{ checkedDay?.departure_transfer ? '最后一天返程' : checkedDay?.hotel_return ? '回酒店' : '当日结束' }}时间
          <span v-if="checkedDay?.schedule_end"> · 最晚 {{ checkedDay.schedule_end }} 结束游览</span>
          <span v-if="checkedDay?.departure_transfer?.estimated || checkedDay?.hotel_return?.estimated">（交通耗时为估算）</span>
        </p>
        <p>调整后 · {{ date }} {{ proposed }}</p>
      </template>
      <p v-else>正在核对开放时间、转场与返程安排…</p>
    </div>
  </a-modal>
</template>
<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { Slider } from 'ant-design-vue'
import type { TripPlan, DayPlan, Attraction, Meal } from '@/types'
import { DEMO_MODE } from '@/services/demo'
import { previewVisit } from '@/services/api'
import { clockMinutes, displayClock, dayWindow, visitMinutes } from '@/services/schedule'

const props = defineProps<{plan: TripPlan; source: DayPlan; stop: Attraction | Meal}>()
const emit = defineEmits<{close: []; save: [plan: TripPlan, date: string]}>()
const mealType = 'type' in props.stop && props.stop.placeholder ? props.stop.type : undefined
const mealDuration = ref(props.stop.visit_duration || 60)
const date = ref(props.source.date)
const target = computed(()=>props.plan.days.find(d=>d.date===date.value)!)
const bounds = computed(()=>{
  const d=target.value, p=props.plan
  const window=dayWindow(d.day_index,p.days.length,p.arrival_time,p.departure_time,p.departure,d.transportation,
    props.stop.location,p.day_hours?.[d.date] || p.daily_hours,p.itinerary_pace)
  return {start:Math.max(window.start,d.schedule_not_before||0,d.replan_not_before||0),
    end:d.schedule_window_end ? clockMinutes(d.schedule_window_end) : window.end}
})
const lower=computed(()=>Math.ceil(bounds.value.start/15)*15)
const upper=computed(()=>Math.floor(bounds.value.end/15)*15)
const periods=computed(()=>[
  {label:'智能安排',start:lower.value,end:upper.value},
  {label:'上午',start:lower.value,end:Math.min(720,upper.value)},
  {label:'下午',start:Math.max(720,lower.value),end:Math.min(1080,upper.value)},
  {label:'晚上',start:Math.max(1080,lower.value),end:upper.value},
])
function duration(stop: Attraction|Meal) {
  return visitMinutes('type' in stop?'美食':stop.category,stop.visit_duration,stop.name)
}
function span(stop?: Attraction|Meal) {
  return stop?.start_time ? stop.start_time+' – '+displayClock(clockMinutes(stop.start_time)+duration(stop)) : '待安排'
}
const original=span(props.stop)
const smart=ref(false)
const range=ref<[number,number]>([lower.value,upper.value])
const selected=computed(()=>smart.value?'智能安排':periods.value.slice(1).find(p=>range.value[0]>=p.start && range.value[1]<=p.end)?.label)
function pick(label:string) {
  smart.value=label==='智能安排'
  const period=periods.value.find(p=>p.label===label)!
  const length=Math.min(period.end-period.start, Math.max(30,Math.round(duration(props.stop)/15)*15))
  const start=Math.max(period.start,Math.min(period.end-length,smart.value?period.start:period.start+30))
  range.value=[start,start+length]
}
function slide(value:number|[number,number]){
  if (Array.isArray(value) && value[1]-value[0]>=30) { smart.value=false; range.value=value }
}
pick('智能安排')
if(props.stop.start_time && upper.value-lower.value>=30){
  const start=Math.max(lower.value,Math.min(upper.value-30,Math.round(clockMinutes(props.stop.start_time)/15)*15))
  slide([start,Math.min(upper.value,start+Math.max(30,Math.round(duration(props.stop)/15)*15))])
}
const preview=ref<TripPlan>()
const error=ref('')
const verified=ref('')
const checkedDay=computed(()=>preview.value?.days.find(d=>d.date===date.value))
const adjustedStop=computed(()=>checkedDay.value && [...checkedDay.value.attractions,...checkedDay.value.meals].find(s=>mealType ? 'type' in s && s.placeholder && s.type === mealType : s.place_uid===props.stop.place_uid))
const proposed=computed(()=>span(adjustedStop.value))
const openingWarning=computed(()=>adjustedStop.value?.opening_warning || '')
watch([date,range,smart,mealDuration,()=>props.plan],(_,__,cleanup)=>{
  preview.value=undefined
  error.value=''
  verified.value=''
  const controller=new AbortController()
  const timer=setTimeout(async()=>{
    try {
      const result=await previewVisit(props.plan, mealType ? `meal:${mealType}` : props.stop.place_uid!, date.value,
        mealType || smart.value ? undefined : range.value, controller.signal, mealType ? mealDuration.value : undefined)
      if(controller.signal.aborted)return
      verified.value=result.hours_verified ? result.opening_hours : ''
      preview.value=result.plan
    } catch(e:any) {
      if(!controller.signal.aborted) error.value=mealType && DEMO_MODE ? e.message : typeof e.response?.data?.detail==='string'?e.response.data.detail:'无法校验行程，请检查后端连接或更换时段。'
    }
  },350)
  cleanup(()=>{clearTimeout(timer);controller.abort()})
},{immediate:true,flush:'sync'})
</script>
<style scoped>
.choices,.ends {display:flex;flex-wrap:wrap;gap:8px}
.ends {justify-content:space-between}
button[aria-pressed=true] {background:var(--color-primary);color:white}
h4,.hint {margin:18px 0 8px}
.hint,.ends {color:var(--text-muted);font-size:13px}
.error {color:#b42318}
</style>
