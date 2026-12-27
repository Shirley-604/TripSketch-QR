import type { DailyHours, DepartureConfig, Location, MapTravelMode } from '@/types'
import policy from '../../../backend/app/data/schedule_policy.json'

export const transferMinutes = policy.transfer
export const mealDuration = policy.mealDuration
export const mealWindows = policy.mealWindows

export function availableMeals(start: number, end: number, overrides?: Partial<Record<keyof typeof mealWindows, number>>) {
  return (Object.keys(mealWindows) as Array<keyof typeof mealWindows>).filter(meal => {
    const [first, last] = mealWindows[meal]
    return Math.max(start, first) + (overrides?.[meal] ?? mealDuration) <= Math.min(end, last)
  })
}

export function visitMinutes(category?: string, duration?: number | null, name?: string) {
  return duration || policy.visitDurationByPlace[name as keyof typeof policy.visitDurationByPlace]
    || policy.duration[category as keyof typeof policy.duration] || policy.duration.景点
}

export const defaultDeparture: DepartureConfig = { method: 'automatic' }

export function clockMinutes(value: string) {
  const [hour, minute] = value.split(':').map(Number)
  return hour * 60 + minute
}

export function displayClock(minutes: number) {
  const rounded = Math.max(0, Math.round(minutes))
  return `${String(Math.floor(rounded / 60)).padStart(2, '0')}:${String(rounded % 60).padStart(2, '0')}`
}

export function travelMode(transportation?: string): MapTravelMode {
  if (transportation === '步行') return 'walking'
  if (transportation === '自驾' || transportation === '打车') return 'driving'
  return 'transit'
}

export function departureMode(departure: DepartureConfig, transportation?: string): MapTravelMode {
  return departure.method === 'metro' ? 'transit' : departure.transfer_mode || travelMode(transportation)
}

export function validPosition(point?: Location | null): point is Location {
  return Boolean(point && (point.latitude || point.longitude) && Math.abs(point.longitude) <= 180 && Math.abs(point.latitude) <= 85)
}

export function cityDistance(origin: Location, target: Location) {
  const latitude = (origin.latitude + target.latitude) * Math.PI / 360
  return Math.hypot((origin.longitude - target.longitude) * 111 * Math.cos(latitude), (origin.latitude - target.latitude) * 111)
}

export function estimatedTransfer(origin: Location | null | undefined, target: Location | null | undefined,
  mode: MapTravelMode, fallback = policy.transfer) {
  if (!validPosition(origin) || !validPosition(target)) return fallback
  const distance = cityDistance(origin, target)
  if (distance < 0.05) return 0
  const rule = policy.routeEstimate[distance < 0.2 ? 'walking' : mode]
  return Math.ceil(distance * rule.stretch * 60 / rule.speed + rule.overhead)
}

export function departureAllowance(departure: DepartureConfig, transportation?: string, lastStop?: Location | null) {
  const rule = policy.departure[departure.method]
  const mode = departureMode(departure, transportation)
  const walkingBuffer = departure.hub && mode === 'transit' ? policy.hubWalkingBuffer : 0
  const buffer = rule.buffer + walkingBuffer
  const travel = departure.hub
    ? estimatedTransfer(lastStop, departure.hub.location, mode, rule.total - rule.buffer)
    : rule.total - rule.buffer
  return { buffer, travel, mode, walkingBuffer }
}

export function dayWindow(index: number, days: number, arrival?: string | null, departureTime?: string | null,
  departure = defaultDeparture, transportation?: string, lastStop?: Location | null,
  hours?: DailyHours | null, pace?: string) {
  const defaults = hours && validDailyHours(hours) ? hours : smartHours(pace)
  const first = clockMinutes(defaults.start)
  const last = clockMinutes(defaults.end)
  const start = index === 0 && arrival
    ? Math.max(first, clockMinutes(arrival) + policy.arrivalDepartureBuffer)
    : first
  const allowance = departureAllowance(departure, transportation, lastStop)
  const end = index === days - 1 && departureTime
    ? Math.min(last, clockMinutes(departureTime) - allowance.buffer) - allowance.travel
    : last
  return { start, end }
}

export function availableMinutes(index: number, days: number, arrival?: string | null, departureTime?: string | null,
  departure = defaultDeparture, transportation?: string, lastStop?: Location | null,
  hours?: DailyHours | null, pace?: string) {
  const { start, end } = dayWindow(index, days, arrival, departureTime, departure, transportation, lastStop, hours, pace)
  return Math.max(0, end - start)
}

export function smartHours(pace?: string): DailyHours {
  const [start, end] = policy.paceHours[pace as keyof typeof policy.paceHours] || policy.paceHours.适中
  return { start: displayClock(start), end: displayClock(end) }
}

export function validDailyHours(hours?: DailyHours | null) {
  return !hours || Boolean(hours.start && hours.end && hours.start < hours.end)
}

export function easeScore(used: number, available: number) {
  return used === 0 ? 100 : available > 0 ? Math.max(0, Math.round(100 * (1 - used / available))) : 0
}

export function easeLabel(score: number) {
  return score >= 50 ? '轻松' : score >= 30 ? '合理有序' : score >= 15 ? '较紧凑' : '建议删减'
}
