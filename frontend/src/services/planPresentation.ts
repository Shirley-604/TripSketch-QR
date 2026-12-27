import type { TripPlan } from '@/types';

const cachedPlanReminder = '出发前核对地点开放时间和预约要求。';

function cachedPlanTips(plan: TripPlan): string[] {
  const tips = [cachedPlanReminder];
  const days = plan.days.map(day => ({
    number: day.day_index + 1,
    names: [...new Set([...day.attractions, ...day.meals.filter(meal => !meal.placeholder)].map(place => place.name.trim()).filter(Boolean))],
  })).filter(day => day.names.length);
  const route = days.find(day => day.names.length > 1) ?? days[0];
  if (route) {
    const [first, second] = route.names;
    tips.push(second
      ? `第${route.number}天安排了「${first}」和「${second}」。出发前在地图核对两处地点的交通和步行时间，给转场留出余量。`
      : `第${route.number}天安排了「${first}」。提前确认入口和到达路线，用餐可以安排在附近，减少往返。`);
  }
  const reservations = [...new Set(plan.days.flatMap(day => day.attractions)
    .filter(place => place.category === '活动' || /博物馆|美术馆|展览馆|科技馆/.test(place.name))
    .map(place => place.name))].slice(0, 2);
  if (reservations.length) {
    tips[0] = `优先核对${reservations.map(name => `「${name}」`).join('、')}的开放日期、预约方式和最晚入场时间，再为其他地点预留游览时间。`;
  }
  const timing: string[] = [];
  if (plan.arrival_time) timing.push(`首日 ${plan.arrival_time} 抵达，给进城和寄存行李留出时间`);
  if (plan.departure_time) timing.push(`返程日 ${plan.departure_time} 离开，按车站或机场的要求预留返程时间`);
  if (timing.length) tips.push(timing.join('；') + '。');
  return tips;
}

export function presentPlan(plan: TripPlan) {
  const parts = plan.overall_suggestions.replace(/【出行提醒】[\s\S]*?(?=\s1[.、．]|\n|$)/, '').split(/(?:^|\s)\d+[.、．]\s*|\n+/).map(s=>s.trim()).filter(Boolean);
  const budget = [plan.budget_notes || ''];
  const tips: string[] = [];
  const risks = new Map<string,string[]>();
  for (const w of plan.weather_info || []) {
    const text = w.day_weather + w.night_weather;
    const wind = Math.max(0,...(w.wind_power.match(/\d+/g)||[]).map(Number));
    const names = [/[雷]|暴雨|暴雪|台风/.test(text)?'雷雨或强降水':'',wind>=6?'强风':'',Math.min(Number(w.day_temp),Number(w.night_temp))<=0?'低温':'',/雾|霾/.test(text)?'雾霾':''].filter(Boolean);
    if(names.length){const risk=names.join('、');risks.set(risk,[...(risks.get(risk)||[]),w.date.slice(5).replace('-','/')]);}
  }
  if(risks.size)tips.push([...risks].map(([risk,dates])=>`${dates.join('、')}${risk}`).join('；')+'，请确认是否出行，注意防护。');
  const suggestions = parts.length === 1 && parts[0] === cachedPlanReminder ? cachedPlanTips(plan) : parts;
  for(const part of suggestions){
    // 先按句子粒度拆分，避免一段中顺带提到“预算/价格”就整条被移到预算区。
    const sentences = part.split(/(?<=[。！？!?；;])/).map(s=>s.trim()).filter(Boolean);
    for(const sentence of sentences){
      // 仅当句子主题是价格来源、预算估算时才移到预算区域。
      if(/^(预算|价格|费用|门票|核价|人民币|总计|交通约)/.test(sentence)
        || /预算明细|价格来源|费用来源|预算说明|价格来源汇总|预算按|预算不包含/.test(sentence)){
        budget.push(sentence);continue;
      }
      if(/天气调整可能改变/.test(sentence)){budget.push(sentence);continue;}
      if(/低温|结冰|雷雨|强风|雾霾|防滑|骑行|晴雨|暂无.*预报|天气/.test(sentence)){
        if(!risks.size && !tips.some(t=>/天气|预报|出行/.test(t)))tips.push(sentence);
        continue;
      }
      // 去掉句末多余的分号，再统一补句号，避免出现“；。”连用。
      const normalized = sentence.replace(/[；;]+$/, '');
      tips.push(/[。！？.!?]$/.test(normalized) ? normalized : normalized + '。');
    }
  }
  return {tips:[...new Set(tips)], budgetNotes:[...new Set(budget.filter(Boolean))]};
}
