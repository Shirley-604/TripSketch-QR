import { readStream } from './stream';
import { DEMO_MODE, demoPlan, demoRecommendationPage, localRecommendationCards } from "./demo";
import axios from "axios";
import shanghaiAnchors from "@/data/shanghaiTravelAnchors.json";
import { retimeOfflinePlan } from "@/services/travelSettings";
import type {
  Location,
  DepartureConfig,
  HotelPlanConfig,
  TravelAnchorKind,
  TravelPlace,
  MapLeg,
  MapTravelMode,
  RecommendationPlace,
  RecommendationResponse,
  ReplanPayload,
  TripFormData,
  TripPlan,
  TripPlanResponse,
  WeatherInfo,
} from "@/types";

export const XHS_ENABLED = import.meta.env.VITE_XIAOHONGSHU_ENABLED === "true";
export const AMAP_REST_ENABLED = import.meta.env.VITE_AMAP_REST_ENABLED === 'true';
export const LOCAL_DEMO = DEMO_MODE && !AMAP_REST_ENABLED && !XHS_ENABLED;

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 120000, // 2分钟超时
  headers: {
    "Content-Type": "application/json",
  },
});

// 请求拦截器
apiClient.interceptors.request.use(
  (config) => {
    return config;
  },
  (error) => {
    console.error("请求错误:", error);
    return Promise.reject(error);
  },
);

// 响应拦截器
apiClient.interceptors.response.use(
  (response) => {
    return response;
  },
  (error) => {
    console.error("响应错误:", error.response?.status, error.message);
    return Promise.reject(error);
  },
);

/**
 * 生成旅行计划
 */
export async function generateTripPlan(
  formData: TripFormData,
): Promise<TripPlanResponse> {
  if (DEMO_MODE) return { success: true, message: "前端演示行程", data: demoPlan(formData) };
  try {
    const response = await apiClient.post<TripPlanResponse>(
      "/api/trip/plan",
      formData,
    );
    return response.data;
  } catch (error: any) {
    console.error("生成旅行计划失败:", error);
    throw new Error(
      error.response?.data?.detail || error.message || "生成旅行计划失败",
    );
  }
}

export async function getRecommendedPlaces(payload: {
  city: string;
  preferences: string[];
  budget_level: string;
  travel_companions: string;
  source?: "local" | "amap" | "xiaohongshu" | "hybrid";
  category?: string;
  food_category?: string;
  start_date?: string;
  end_date?: string;
  limit?: number;
  page?: number;
}, refresh = false): Promise<RecommendationResponse> {
  const useNotes = XHS_ENABLED && (payload.source === 'xiaohongshu' || payload.source === 'hybrid');
  if (DEMO_MODE && !AMAP_REST_ENABLED && !useNotes) return demoRecommendationPage(payload);
  try {
    const response = await apiClient.post<RecommendationResponse>(
      "/api/poi/recommendations",
      payload,
      { timeout: 190000, params: refresh ? { refresh: true } : undefined },
    );
    return response.data;
  } catch (error: any) {
    console.error("获取推荐地点失败:", error);
    throw new Error(
      error.response?.data?.detail || error.message || "获取推荐地点失败",
    );
  }
}

export interface ShanghaiSnapshot {
  categories: Record<string, RecommendationPlace[]>;
  photos: Record<number, { source_url: string; credit: string }>;
  updated_at: string | null;
  refresh: { status: 'idle' | 'running' | 'done' | 'failed'; message: string };
}

export const shanghaiCardPhotoUrl = (placeId: number) => `${API_BASE_URL}/api/poi/shanghai-snapshot/photos/${placeId}`;

type SnapshotDates = { start_date?: string; end_date?: string };

export async function getShanghaiSnapshot(dates: SnapshotDates): Promise<ShanghaiSnapshot> {
  if (DEMO_MODE && !AMAP_REST_ENABLED) {
    const categories: ShanghaiSnapshot['categories'] = { 景点: [], 美食: [], 地标: [], 活动: [] };
    for (const card of localRecommendationCards('上海', dates.start_date, dates.end_date)) {
      categories[card.category]?.push(card);
    }
    return { categories, updated_at: null, photos: {}, refresh: { status: 'idle', message: '离线推荐库' } };
  }
  const response = await apiClient.get<ShanghaiSnapshot>("/api/poi/shanghai-snapshot", { params: dates, timeout: 10000 });
  return response.data;
}

export async function refreshShanghaiSnapshot(dates: SnapshotDates): Promise<ShanghaiSnapshot["refresh"]> {
  const response = await apiClient.post<ShanghaiSnapshot["refresh"]>("/api/poi/shanghai-snapshot/refresh", dates, { timeout: 10000 });
  return response.data;
}

export function placePhotoUrl(name: string, city: string) {
  return DEMO_MODE ? undefined : API_BASE_URL + '/api/poi/photo?' + new URLSearchParams({name, city, raw:'true'})
}

export async function getPlacePhoto(name: string, city: string): Promise<{photo_url:string;source:string} | null> {
  if (DEMO_MODE) return null;
  try {
    const response = await fetch(placePhotoUrl(name, city)!)
    if (!response.ok || response.status === 204) return null
    return {photo_url: URL.createObjectURL(await response.blob()),
      source: response.headers.get('X-Photo-Source') === 'xhs' ? '小红书' : '高德地图'}
  } catch (error) {
    console.error("获取地点图片失败:", error);
    return null;
  }
}

export interface TripPlanStreamEvent {
  type: "progress" | "chunk" | "result" | "error" | "log";
  step?: string;
  progress?: number;
  message?: string;
  content?: string;
  data?: TripPlan;
  level?: "info" | "success" | "warning" | "error";
  title?: string;
  detail?: string;
}

interface StreamHandlers { onEvent?: (event: TripPlanStreamEvent) => void; signal?: AbortSignal; }
export async function generateTripPlanStream(formData:TripFormData, handlers:StreamHandlers={}):Promise<TripPlanResponse> {
  if (DEMO_MODE) return {success:true,message:'演示行程',data:demoPlan(formData)};
  let result:TripPlan|undefined;
  await readStream<TripPlanStreamEvent>(`${API_BASE_URL}/api/trip/plan/stream`,formData,event=>{
    handlers.onEvent?.(event);if(event.type==='result')result=event.data;
  },handlers.signal);
  if(!result)throw new Error('未收到完整行程，可直接重试');
  return {success:true,message:'生成成功',data:result};
}

export interface ReplanStreamEvent {
  type: "progress" | "result" | "error";
  progress?: number;
  message?: string;
  data?: TripPlan;
  notices?: string[];
}

/**
 * 流式动态重规划：返回新计划与提示信息，同时通过 onEvent 回传进度。
 */
export async function confirmWeatherPlaces(plan: TripPlan, decisions: Record<string, "keep" | "exclude">): Promise<TripPlan> {
  const response = await apiClient.post<TripPlan>("/api/trip/weather-decisions", { plan, decisions });
  return response.data;
}

export async function replanTripStream(payload:ReplanPayload, handlers:{onEvent?:(event:ReplanStreamEvent)=>void;signal?:AbortSignal}={}):Promise<{data:TripPlan;notices:string[]}> {
  let result:TripPlan|undefined;let notices:string[]=[];
  await readStream<ReplanStreamEvent>(`${API_BASE_URL}/api/trip/replan/stream`,payload,event=>{
    handlers.onEvent?.(event);if(event.type==='result'){result=event.data;notices=event.notices||[];}
  },handlers.signal);
  if(!result)throw new Error('未收到完整重规划结果，上一版行程已保留');
  return {data:result,notices};
}

/**
 * 健康检查
 */
export async function healthCheck(): Promise<any> {
  try {
    const response = await apiClient.get("/health");
    return response.data;
  } catch (error: any) {
    console.error("健康检查失败:", error);
    throw new Error(error.message || "健康检查失败");
  }
}

export default apiClient;


export interface PlaceSource {
  title: string;
  author?: string;
  url: string;
}

export interface PlaceInsights {
  recommendation_summary: string;
  avoidance_summary: string;
  source_url: string;
  source_name: string;
  source_count?: number;
  sources?: PlaceSource[];
}

export async function getPlaceInsights(city: string, name: string, category?: string): Promise<PlaceInsights | null> {
  if (!XHS_ENABLED && !DEMO_MODE) return null;
  if (!XHS_ENABLED) return {
    recommendation_summary: "适合慢逛拍照，可与周边地点组合安排。",
    avoidance_summary: "热门时段可能拥挤，出发前确认预约与开放时间。",
    source_url: "", source_name: "示例摘要，尚未接入小红书用户帖",
  };
  const response = await apiClient.post("/api/poi/place-insights", { city, name, category }, { timeout: 190000 });
  if (!response.data?.data) throw new Error(response.data?.message || '没有找到该地点可引用的笔记正文');
  return response.data.data;
}


export async function searchPlaceCards(city: string, keywords: string, dates: SnapshotDates, signal?: AbortSignal) {
  const response = await apiClient.get<RecommendationPlace[]>('/api/poi/search-cards', {
    params: { city, keywords, ...dates }, signal, timeout: 8000,
  });
  return response.data;
}

export function localTravelAnchors(city: string, kind: TravelAnchorKind, keywords: string): TravelPlace[] {
  if (city.replace(/市$/, '') !== '上海') return [];
  const query = keywords.trim().replace(/^上海/, '').toLowerCase();
  return shanghaiAnchors.filter(anchor => (kind === 'hub' ? anchor.kind !== 'hotel' : anchor.kind === kind)
    && (!query || [anchor.name, anchor.address, anchor.district].some(part => part.toLowerCase().includes(query))));
}

export async function searchTravelAnchors(city: string, kind: TravelAnchorKind, keywords: string, signal?: AbortSignal) {
  const response = await apiClient.get<TravelPlace[]>('/api/map/travel-anchors', {
    params: { city, kind, keywords }, signal, timeout: 8000,
  });
  return response.data;
}

export async function resolveDistrict(city: string, location?: Location, address?: string | null, signal?: AbortSignal) {
  const response = await apiClient.get<string | null>('/api/map/district', {
    params: { city, ...location, address }, signal, timeout: 6000,
  });
  return response.data;
}

export async function updateTravelSettings(plan: TripPlan, hotelPlan: HotelPlanConfig, departure: DepartureConfig,
  departureTime: string | null, dayHours?: TripPlan['day_hours']) {
  if (DEMO_MODE && !AMAP_REST_ENABLED) {
    const next = { ...plan, hotel_plan: hotelPlan, departure, departure_time: departureTime,
      day_hours: dayHours ?? plan.day_hours };
    const globalChange = JSON.stringify(plan.hotel_plan) !== JSON.stringify(hotelPlan)
      || JSON.stringify(plan.departure) !== JSON.stringify(departure)
      || (plan.departure_time ?? null) !== departureTime;
    const affectedDates = new Set(plan.days.filter(day => JSON.stringify(plan.day_hours?.[day.date] ?? plan.daily_hours)
      !== JSON.stringify(next.day_hours?.[day.date] ?? next.daily_hours)).map(day => day.date));
    return retimeOfflinePlan(next, globalChange ? undefined : affectedDates);
  }
  return (await apiClient.post<TripPlan>('/api/trip/travel-settings', {
    plan, hotel_plan: hotelPlan, departure, departure_time: departureTime, day_hours: dayHours,
  })).data;
}

export async function locateMapPlace(city: string, name: string, signal?: AbortSignal, category?: string) {
  const response = await apiClient.get<{ name: string; address: string; location: Location } | null>(
    '/api/map/selection/poi', { params: { city, name, category }, signal },
  );
  return response.data;
}

export async function planMapLeg(city: string, mode: MapTravelMode, origin: Location, destination: Location, signal: AbortSignal,
  departure?: { date: string; time?: string | null }) {
  const response = await apiClient.post<MapLeg | null>('/api/map/route/coordinates', { city, mode, origin, destination, prefer_subway: Boolean(departure), travel_date: departure?.time ? departure.date : undefined, travel_time: departure?.time || undefined }, { signal });
  return response.data;
}

export const staticMapUrl = ({ longitude, latitude }: Location, zoom: number, large = false) => {
  const query = new URLSearchParams({ longitude: String(longitude), latitude: String(latitude), zoom: String(zoom), marker: 'false', large: String(large) });
  return `${API_BASE_URL}/api/map/static?${query}`;
};

export async function getTripWeather(city: string, signal: AbortSignal): Promise<WeatherInfo[]> {
  const response = await apiClient.get<{ data: WeatherInfo[] }>('/api/map/weather', {
    params: { city }, signal, timeout: 10000,
  });
  return response.data.data;
}

export async function previewVisit(plan: TripPlan, uid: string, date: string, range: number[] | undefined, signal: AbortSignal, meal_duration?: number) {
  if (DEMO_MODE && meal_duration && (uid === 'meal:lunch' || uid === 'meal:dinner')) {
    const type = uid === 'meal:lunch' ? 'lunch' : 'dinner'
    const original = plan.days.find(day => day.date === date)
    if (!original || original.schedule_locked) throw new Error('当天不可调整')
    const candidate = retimeOfflinePlan({...plan, days: plan.days.map(day =>
      day === original ? {...day, meal_overrides:{...day.meal_overrides, [type]:meal_duration}} : day)})
    const updated = candidate.days.find(day => day.date === date)!
    const stops = [...updated.attractions, ...updated.meals]
    if (!updated.meals.some(m => m.placeholder && m.type === type && m.visit_duration === meal_duration)
      || [...original.attractions, ...original.meals].some(stop => !stops.some(s =>
        s.name === stop.name && (stop.pinned_start == null || s.start_time === stop.start_time)))) {
      throw new Error('用餐时长与当日安排冲突，请缩短用餐时间。')
    }
    return {plan:{...plan, days:plan.days.map(day => day === original ? updated : day)}, hours_verified:false, opening_hours:''}
  }
  return (await apiClient.post<{plan:TripPlan; hours_verified:boolean;opening_hours:string}>('/api/trip/adjust-visit',
    {plan, uid, date, meal_duration, start:range?.[0], end:range?.[1]}, {signal})).data
}
