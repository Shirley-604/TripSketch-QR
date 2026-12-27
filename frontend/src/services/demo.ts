import type {
  PlacePrice,
  RecommendationPlace,
  TripFormData,
  TripPlan,
} from '@/types';
import rawPlaces from '@/data/demoRealPlaces.json';
import { estimatedTransfer, travelMode, visitMinutes } from '@/services/schedule';
import { hotelAt, retimeOfflinePlan } from '@/services/travelSettings';
import shanghaiCards from '../../../backend/app/data/shanghai_public_card_seed.json';
import shanghaiGuideNotes from '../../../backend/app/data/shanghai_guide_notes.json';
const guideNotes = new Map(Object.entries(shanghaiGuideNotes).map(([name, note]) => [name.normalize('NFKC'), note]));

export const DEMO_MODE = import.meta.env.VITE_DEMO_MODE !== 'false';

// 采集到的高德真实地点（JSON 中可选字段为空字符串，这里统一在映射时归一）。
interface RawPlace {
  id: number;
  city: string;
  country: string;
  name: string;
  category: string;
  tags: string[];
  description: string;
  budget_level: string;
  estimated_cost: number;
  currency_code: string;
  rating: number;
  companions: string[];
  source_name: string;
  source_url: string;
  reason: string;
  score: number;
  image_url: string;
  source_type: string;
  notes?: string;
  price_evidence?: PlacePrice | null;
  insight_url?: string;
  insight_sources?: { title: string; author?: string; url: string }[];
  event_start?: string;
  event_end?: string;
  event_date_evidence?: string;
  recommendation_summary?: string;
  avoidance_summary?: string;
}

function nullIfEmpty(value?: string): string | null {
  return typeof value === 'string' && value.trim() ? value : null;
}

// 离线真实照片：本地 public/demo-photos 下按地点 id 命名的 JPEG，无需联网即可显示。
function localPhoto(id: number): string {
  return `${import.meta.env.BASE_URL}demo-photos/${id}.jpg`;
}

// 真实高德地点规范化为前端 RecommendationPlace，并把图片指向本地真实照片。
const REAL_PLACES: RecommendationPlace[] = (rawPlaces as unknown as RawPlace[]).map((row) => ({
  id: row.id,
  city: row.city,
  country: row.country,
  name: row.name,
  category: row.category,
  tags: row.tags ?? [],
  description: row.description,
  budget_level: row.budget_level,
  estimated_cost: row.estimated_cost,
  currency_code: row.currency_code,
  rating: row.rating,
  companions: row.companions ?? [],
  source_name: row.source_name,
  source_url: row.source_url,
  reason: row.reason,
  score: row.score,
  image_url: localPhoto(row.id),
  source_type: 'amap',
  notes: nullIfEmpty(row.notes),
  price_evidence: row.price_evidence ?? null,
  insight_url: nullIfEmpty(row.insight_url),
  insight_sources: row.insight_sources ?? [],
  event_start: nullIfEmpty(row.event_start),
  event_end: nullIfEmpty(row.event_end),
  event_date_evidence: nullIfEmpty(row.event_date_evidence),
  recommendation_summary: nullIfEmpty(row.recommendation_summary),
  avoidance_summary: nullIfEmpty(row.avoidance_summary),
}));

export const demoCities = [...new Set(['上海', ...REAL_PLACES.map(row => row.city.replace(/市$/, ''))])];

export function localRecommendationCards(city: string, start?: string, end?: string): RecommendationPlace[] {
  const key = city.replace(/市$/, '');
  if (key === '上海') return shanghaiCards.flatMap((row, index) => {
    const card = row as unknown as RecommendationPlace;
    if (card.category === '活动' && (!card.event_start || !card.event_end ||
        (end && card.event_start > end) || (start && card.event_end < start))) return [];
    // Bundled POIs may share the seed ID zero; offline IDs are deterministic and unique.
    return [{ ...card, id: 100000 + index, image_url: undefined, guide_note: guideNotes.get(card.name.normalize('NFKC')) }];
  });
  return REAL_PLACES.filter(row => row.city.replace(/市$/, '') === key);
}

// 离线演示每页固定 6 张，便于在课堂上演示“继续搜寻”。
const DEMO_PAGE_SIZE = 6;

export interface DemoPagePayload {
  city: string;
  category?: string;
  start_date?: string;
  end_date?: string;
  page?: number;
  limit?: number;
}

export function demoRecommendationPage(payload: DemoPagePayload) {
  const category = payload.category || '探索';
  const rows = localRecommendationCards(payload.city, payload.start_date, payload.end_date).filter(place => place.category === category);
  const size = Math.min(DEMO_PAGE_SIZE, payload.limit || DEMO_PAGE_SIZE);
  const page = Math.max(1, payload.page || 1);
  const start = (page - 1) * size;
  const data = rows.slice(start, start + size);
  return {
    success: true,
    message: '演示模式 · 真实地点与本地真实照片，未调用外部服务。',
    data,
    page,
    has_more: start + size < rows.length,
  };
}

export function demoPlan(form: TripFormData): TripPlan {
  const selected = (form.selected_places || []).map(place => ({
    ...place, preferred_date: place.preferred_date && place.preferred_date >= form.start_date
      && place.preferred_date <= form.end_date ? place.preferred_date : null,
  }));
  const count = form.traveler_count || 1;
  const dates = Array.from({ length: form.travel_days }, (_, i) => {
    const date = new Date(`${form.start_date}T12:00:00`);
    date.setDate(date.getDate() + i);
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  });
  const groups = dates.map(date => selected.filter(place => place.preferred_date === date));
  const used = groups.map(group => group.reduce((sum, place) => sum + visitMinutes(place.category, place.visit_duration, place.name), 0));
  const mode = travelMode(form.transportation);
  for (const place of selected.filter(place => !place.preferred_date)) {
    const smallest = Math.min(...groups.map(group => group.length));
    const choices = dates.flatMap((date, index) => {
      if (groups[index].length > smallest) return [];
      const hotels = form.hotel_plan;
      const anchors = hotels ? [hotelAt(hotels, dates[Math.max(0, index - 1)]),
        index < dates.length - 1 ? hotelAt(hotels, date) : null] : [];
      const hotelTravel = anchors.reduce((sum, anchor) => sum + (anchor ? estimatedTransfer(anchor.location, place.location, mode) : 0), 0);
      return [{ index, score: used[index] * 0.3 + hotelTravel }];
    });
    const best = choices.sort((left, right) => left.score - right.score)[0].index;
    groups[best].push(place);
    used[best] += visitMinutes(place.category, place.visit_duration, place.name);
  }
  const days = dates.map((dayDate, i) => {
    const dayPlaces = groups[i];
    const meals = dayPlaces.filter((p) => p.category === '美食');
    return {
      date: dayDate,
      day_index: i,
      description: dayPlaces.length ? dayPlaces.map((p) => p.name).join(' → ') : '自由探索，预留休息时间',
      transportation: form.transportation,
      accommodation: '自行安排',
      attractions: dayPlaces.filter((p) => p.category !== '美食').map((p) => ({
        name: p.name,
        address: p.address || p.description || `${form.city} · 位置待地图确认`,
        location: p.location || { longitude: 0, latitude: 0 },
        visit_duration: visitMinutes(p.category, p.visit_duration, p.name),
        earliest_start: null,
        preferred_date: p.preferred_date,
        opening_hours: p.opening_hours,
        description: p.description,
        category: p.category,
        image_url: p.image_url || undefined,
        ticket_price: p.estimated_cost * count,
      })),
      meals: meals.map((p, j) => ({
        type: (j === 0 ? 'lunch' : j === 1 ? 'dinner' : 'snack') as 'lunch' | 'dinner' | 'snack',
        name: p.name,
        visit_duration: visitMinutes(p.category, p.visit_duration, p.name),
        preferred_date: p.preferred_date,
        opening_hours: p.opening_hours,
        description: p.description,
        address: p.address ?? undefined,
        location: p.location ?? undefined,
        estimated_cost: p.estimated_cost * count,
      })),
    };
  });
  const attractions = selected.filter((p) => p.category !== '美食').reduce((n, p) => n + p.estimated_cost * count, 0);
  const meals = selected.filter((p) => p.category === '美食');
  const selectedMealCost = meals.reduce((n, p) => n + p.estimated_cost, 0) * count;
  const transport = form.travel_days * 30 * count;
  const plan = retimeOfflinePlan({
    hotel_plan: form.hotel_plan,
    departure: form.departure,
    itinerary_pace: form.itinerary_pace,
    daily_hours: form.daily_hours,
    traveler_count: count,
    total_budget: form.total_budget,
    priced_selection: selected.map(place => ({ name: place.name, people: count, price: place.price_evidence })),
    map_selection: selected.map(place => ({ name: place.name, source_url: place.source_url, location: place.location })),
    city: form.city,
    start_date: form.start_date,
    end_date: form.end_date,
    arrival_time: form.arrival_time,
    departure_time: form.departure_time,
    days,
    weather_info: [],
    overall_suggestions: '这是前端演示行程，按所选真实地点分配到每天，市内转场采用本地估算。',
    budget: {
      total_attractions: attractions,
      total_hotels: 0,
      total_meals: selectedMealCost,
      total_transportation: transport,
      total: attractions + selectedMealCost + transport,
    },
    reference_sources: [],
  });
  if (plan.budget) {
    const mealAllowance = plan.days.flatMap(day => day.meals).filter(meal => meal.placeholder).length * 40 * count;
    plan.budget.total_meals += mealAllowance;
    plan.budget.total += mealAllowance;
  }
  return plan;
}
