// 类型定义

export interface Location {
  longitude: number
  latitude: number
}

export type DepartureMethod = 'automatic' | 'flight' | 'rail' | 'metro' | 'coach' | 'car'
export type TravelAnchorKind = 'hotel' | 'flight' | 'rail' | 'metro' | 'coach' | 'hub'

export interface TravelPlace {
  name: string
  address: string
  city: string
  district: string
  poi_id: string
  location: Location
}

export interface HotelPlanConfig {
  mode: 'same' | 'nightly'
  hotel?: TravelPlace | null
  nights: Record<string, TravelPlace>
}

export interface DepartureConfig {
  method: DepartureMethod
  hub?: TravelPlace | null
  transfer_mode?: MapTravelMode | null
}

export interface DailyHours {
  start: string
  end: string
}

export interface TransferSchedule {
  mode: MapTravelMode
  minutes: number
  estimated: boolean
  start_time?: string | null
  buffer: number
  walking_buffer?: number
  route_time?: string | null
}

export interface ScheduleDetails {
  pinned_start?: number | null
  preferred_date?: string | null
  earliest_start?: number | null
  start_time?: string | null
  tip?: string | null
  opening_hours?: string | null
  opening_warning?: string | null
}

export interface Attraction extends ScheduleDetails {
  must_visit?: boolean
  schedule_warning?: string | null
  name: string
  address: string
  location: Location
  visit_duration: number
  description: string
  category?: string
  rating?: number
  image_url?: string
  ticket_price?: number
  place_uid?: string
  status?: string
}

export interface Meal extends ScheduleDetails {
  placeholder?: boolean
  visit_duration?: number | null
  status?: string | null
  place_uid?: string
  type: 'breakfast' | 'lunch' | 'dinner' | 'snack'
  name: string
  address?: string
  location?: Location
  description?: string
  estimated_cost?: number
}

export interface Hotel {
  name: string
  address: string
  location?: Location
  price_range: string
  rating: string
  distance: string
  type: string
  estimated_cost?: number
}

export interface Budget {
  total_attractions: number
  total_hotels: number
  total_meals: number
  total_transportation: number
  total: number
}

export interface ReferenceSource {
  title: string
  source_name: string
  source_url: string
  description: string
  image_url?: string | null
  source_type?: string | null
  notes?: string | null
}

export interface DayPlan {
  meal_overrides?: Partial<Record<'lunch' | 'dinner', number>>
  meal_reservations_applied?: boolean
  schedule_not_before?: number | null
  replan_not_before?: number | null
  route_saved_minutes?: number
  start_hotel?: TravelPlace | null
  end_hotel?: TravelPlace | null
  hotel_outbound?: TransferSchedule | null
  hotel_return?: TransferSchedule | null
  departure_hub?: TravelPlace | null
  departure_transfer?: TransferSchedule | null
  schedule_start?: string | null
  schedule_end?: string | null
  schedule_window_end?: string | null
  schedule_locked?: boolean
  weather_advice?: string
  date: string
  day_index: number
  description: string
  transportation: string
  accommodation: string
  hotel?: Hotel
  attractions: Attraction[]
  meals: Meal[]
}

export interface WeatherInfo {
  source?: 'amap' | 'open-meteo' | null
  precipitation_probability?: number | null
  long_range?: boolean
  date: string
  day_weather: string
  night_weather: string
  day_temp: number
  night_temp: number
  wind_direction: string
  wind_power: string
}

export interface MapSelectionPlace {
  name: string
  source_url?: string
  location?: Location | null
  stop?: Attraction | Meal | null
}

export type MapTravelMode = 'walking' | 'driving' | 'transit'

export interface MapLeg {
  mode?: MapTravelMode
  distance: number
  duration: number
  fare?: number | null
  paths: Location[][]
}

export interface TripPlan {
  itinerary_pace?: string
  required_meals?: ('lunch' | 'dinner')[]
  daily_hours?: DailyHours | null
  day_hours?: Record<string, DailyHours>
  hotel_plan?: HotelPlanConfig
  departure?: DepartureConfig
  traveler_count?: number | null
  total_budget?: number | null
  city: string
  start_date: string
  end_date: string
  arrival_time?: string | null
  departure_time?: string | null
  days: DayPlan[]
  travel_deferred?: { date: string; stop: Attraction | Meal }[]
  price_catalog?: TripPlan["priced_selection"]
  map_selection?: MapSelectionPlace[]
  unscheduled_places?: { name: string; reason: string; visit_duration?: number | null }[]
  weather_decisions?: Record<string, "keep" | "exclude">
  applied_requirements?: string[]
  weather_conflicts?: { name: string; reason: string; dates: string[] }[]
  weather_info: WeatherInfo[]
  overall_suggestions: string
  budget_notes?: string
  priced_selection?: { name: string; people: number; price?: PlacePrice | null }[]
  budget?: Budget
  reference_sources: ReferenceSource[]
}

export interface TripFormData {
  daily_hours?: DailyHours | null
  hotel_plan?: HotelPlanConfig
  departure?: DepartureConfig
  traveler_count?: number
  total_budget?: number
  weather_decisions?: TripPlan["weather_decisions"]
  selected_places?: RecommendationPlace[]
  excluded_places?: string[]
  city: string
  start_date: string
  end_date: string
  arrival_time?: string | null
  departure_time?: string | null
  travel_days: number
  travel_companions: string
  child_ages?: string[]
  walking_preference?: '正常步行' | '尽量少走路'
  itinerary_pace: string
  budget_level: string
  transportation: string
  accommodation: string
  preferences: string[]
  free_text_input: string
}

export interface PlacePrice { amount: number; label: string; url: string; checked: string; estimated?: boolean }

export interface RecommendationPlace {
  parent_id?: string
  typecode?: string
  visit_duration?: number | null
  guide_note?: { text: string; url: string }
  food_category?: string | null
  district?: string | null
  preferred_date?: string | null
  location?: Location | null
  poi_id?: string | null
  address?: string | null
  opening_hours?: string | null
  price_evidence?: PlacePrice | null
  insight_url?: string | null
  insight_sources?: { title: string; author?: string; url: string }[]
  event_start?: string | null
  event_end?: string | null
  event_date_evidence?: string | null
  recommendation_summary?: string | null
  avoidance_summary?: string | null
  id: number
  city: string
  country: string
  name: string
  category: string
  tags: string[]
  description: string
  budget_level: string
  estimated_cost: number
  currency_code: string
  rating: number
  companions: string[]
  source_name: string
  source_url: string
  reason: string
  score: number
  image_url?: string | null
  source_type?: string | null
  notes?: string | null
}

export interface TripPlanResponse {
  success: boolean
  message: string
  data?: TripPlan
}

export interface RecommendationResponse {
  success: boolean
  message: string
  data: RecommendationPlace[]
  prefetch_pending?: boolean
  page?: number
  has_more?: boolean
}

export type PlaceStatus = 'visited' | 'skipped' | 'pending'

export interface PlaceActionPayload {
  place_uid: string
  name: string
  status: PlaceStatus
  skipped_action?: 'reschedule' | 'remove'
  target_date?: string
}

export interface ReplanPayload {
  plan: TripPlan
  constraints: Record<string, unknown>
  anchor_date: string
  anchor_time?: string
  place_actions: PlaceActionPayload[]
  new_places: Record<string, unknown>[]
}

export interface ReplanResult {
  success: boolean
  message: string
  data?: TripPlan
  notices: string[]
}

export interface PlanVersion {
  id: number
  saved_at: string
  label: string
  plan: TripPlan
}
