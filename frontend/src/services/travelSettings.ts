import type { Attraction, DayPlan, HotelPlanConfig, Location, Meal, RecommendationPlace, TransferSchedule, TripPlan } from '@/types'
import {
  cityDistance, clockMinutes, dayWindow, defaultDeparture, departureAllowance, displayClock,
  estimatedTransfer, mealDuration, mealWindows, travelMode, validPosition, visitMinutes,
} from './schedule'

export const departureLabels = {
  automatic: '自行安排',
  flight: '飞机',
  rail: '高铁 / 火车',
  metro: '地铁 / 城轨',
  coach: '长途汽车',
  car: '自驾 / 打车',
} as const

export const modeLabels = { transit: '公交地铁', driving: '驾车', walking: '步行' } as const

export function emptyHotelPlan(): HotelPlanConfig {
  return { mode: 'same', nights: {} }
}

export function hotelAt(plan: HotelPlanConfig, date?: string) {
  return plan.mode === 'same' ? plan.hotel : date ? plan.nights[date] : undefined
}

type DistrictStop = { district: string; location?: Location | null }
type DistrictSuggestion = { district: string; alternative?: string; reason: string }

function median(values: number[]) {
  const sorted = [...values].sort((left, right) => left - right)
  const middle = Math.floor(sorted.length / 2)
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2
}

function coreDistrict(stops: DistrictStop[], excludeOutliers: boolean): DistrictSuggestion | undefined {
  const points = stops.flatMap(stop => validPosition(stop.location) ? [stop.location] : [])
  const center = points.length ? {
    longitude: median(points.map(point => point.longitude)),
    latitude: median(points.map(point => point.latitude)),
  } : undefined
  const typicalRadius = center ? median(points.map(point => cityDistance(center, point))) : 0
  const districts = new Map<string, number>()
  for (const stop of stops) {
    const distance = center && validPosition(stop.location) ? cityDistance(center, stop.location) : 0
    if (excludeOutliers && points.length >= 3 && distance > Math.max(8, typicalRadius * 2.5)) continue
    if (stop.district) districts.set(stop.district, (districts.get(stop.district) || 0) + 1 / (1 + distance / 5))
  }
  const [district, alternative] = [...districts].sort((a, b) => b[1] - a[1]).map(([name]) => name)
  return district ? { district, alternative, reason: '靠近已选地点较集中的区域，便于安排市内通勤' } : undefined
}

export function suggestHotelDistricts(
  cards: RecommendationPlace[], dates: string[], preferredDates: Record<number, string>,
  resolvedDistricts: Record<number, string>,
) {
  const stops = cards.map(card => ({ ...card, district: card.district || resolvedDistricts[card.id] || '' }))
  const groups = dates.map(date => stops.filter(stop => preferredDates[stop.id] === date))
  const floating = stops.filter(stop => !preferredDates[stop.id])
  const target = Math.max(1, Math.ceil(stops.length / (groups.length || 1)))
  for (const stop of floating) {
    const eligible = groups.filter(group => group.length < target)
    const choices = eligible.length ? eligible : groups
    const ranked = choices.map(group => ({
      group, score: group.length * 2 + (group.length && validPosition(stop.location)
        ? Math.min(...group.map(other => validPosition(other.location) ? cityDistance(stop.location!, other.location) : 8))
        : 2),
    })).sort((left, right) => left.score - right.score)
    ranked[0]?.group.push(stop)
  }
  return {
    same: coreDistrict(stops, true),
    nights: Object.fromEntries(dates.slice(0, -1).flatMap((date, index) => {
      // Each night's catchment blends the evening's places and the following morning's first cluster.
      const evening = groups[index]
      const nextDay = groups[index + 1]
      const nextDistrict = coreDistrict(nextDay, false)
      const current = coreDistrict(evening.length ? evening : nextDay, false)
      if (!current) return []
      const change = nextDistrict && nextDistrict.district !== current.district ? nextDistrict.district : undefined
      return [[date, { ...current, alternative: change || current.alternative,
        reason: change ? `当晚靠近${current.district}，次日主要在${change}活动` : '靠近当晚或次日的主要地点' }]]
    })),
  }
}

export function routeStopKey(date: string, name: string) {
  return `${date}|place|${name.normalize('NFKC').trim().toLowerCase()}`
}

export function routeAnchorKey(date: string, role: 'start' | 'return' | 'departure') {
  return `${date}|anchor|${role}`
}

function duration(stop: Attraction | Meal) {
  return visitMinutes('type' in stop ? '美食' : stop.category, stop.visit_duration, stop.name)
}

export function dayItems(day: DayPlan, includePlaceholders = false) {
  return [...day.attractions, ...day.meals.filter(meal => includePlaceholders || !meal.placeholder)].sort((left, right) => (left.start_time || '').localeCompare(right.start_time || ''))
}

export function retimeOfflinePlan(plan: TripPlan, affectedDates?: ReadonlySet<string>): TripPlan {
  const updated: TripPlan = JSON.parse(JSON.stringify(plan))
  const hotels = updated.hotel_plan || emptyHotelPlan()
  const departure = updated.departure || defaultDeparture
  const deferred = new Map((updated.travel_deferred || []).map(row => [row.stop.name, row]));
  const omitted = new Map((updated.unscheduled_places || []).map(row => [row.name, row]))
  for (const [index, day] of updated.days.entries()) {
    if (day.schedule_locked || (affectedDates && !affectedDates.has(day.date))) continue
    const last = index === updated.days.length - 1
    const previous = updated.days[Math.max(0, index - 1)]
    day.start_hotel = hotelAt(hotels, previous.date)
    day.end_hotel = last ? null : hotelAt(hotels, day.date)
    day.departure_hub = last ? departure.hub : null
    const mode = travelMode(day.transportation)
    const planned = dayItems(day)
    const names = new Set(planned.map(item => item.name))
    const items = [...planned, ...[...deferred.values()].filter(row => row.date === day.date && !names.has(row.stop.name)).map(row => row.stop)]
    const { start, end } = dayWindow(index, updated.days.length, updated.arrival_time, updated.departure_time,
      departure, day.transportation, items[items.length - 1]?.location || day.start_hotel?.location,
      updated.day_hours?.[day.date] || updated.daily_hours, updated.itinerary_pace)
    let current = Math.max(start, day.schedule_not_before || 0, day.replan_not_before || 0)
    const availableStart = current
    let prior = day.start_hotel?.location
    day.hotel_outbound = null
    day.hotel_return = null
    day.departure_transfer = null
    const retained = new Set<string>()
    const placeholders: Meal[] = []
    const served = new Set(items.filter((item): item is Meal => 'type' in item).map(meal => meal.type))
    let previousName = day.start_hotel?.name
    function reserve(meal: keyof typeof mealWindows, cutoff: number, neighbor?: string) {
      const length = day.meal_overrides?.[meal] ?? mealDuration
      const [first, last] = mealWindows[meal]
      const time = Math.max(current, first)
      if (served.has(meal) || time + length > Math.min(last, cutoff)) return false
      placeholders.push({ type: meal, placeholder: true, name: meal === 'lunch' ? '午餐时间' : '晚餐时间',
        start_time: displayClock(time), visit_duration: length,
        description: `约 ${length} 分钟 · ${neighbor ? `可在「${neighbor}」周边就近用餐` : '可在附近就近用餐'}` })
      current = time + length
      served.add(meal)
      return true
    }
    for (const item of items) {
      if (item.status === 'visited') {
        retained.add(item.name)
        current = Math.max(current, item.start_time ? clockMinutes(item.start_time) + duration(item) : current)
        prior = item.location
        previousName = item.name
        continue
      }
      const overnight = day.end_hotel
        ? estimatedTransfer(item.location, day.end_hotel.location, mode)
        : 0
      const meal = 'type' in item ? item.type : undefined
      const earliest = meal === 'dinner' ? 1020 : meal === 'lunch' ? 660 : 0
      const latest = meal === 'dinner' ? 1170 : meal === 'lunch' ? 810 : 1439
      const leg = prior || retained.size ? estimatedTransfer(prior, item.location, mode) : 0
      const proposed = Math.max(current + leg, earliest, item.earliest_start || 0)
      const ranges = /周|星期|工作日|节假日/.test(item.opening_hours || '') ? [] :
        [...(item.opening_hours || '').matchAll(/([0-2]?\d:[0-5]\d)\s*[-–—至~～]\s*([0-2]?\d:[0-5]\d)/g)]
          .flatMap(([, first, last]) => {
            const start = clockMinutes(first), end = clockMinutes(last)
            return start <= end ? [[start, end]] : [[0, end], [start, 1440]]
          }).sort((left, right) => left[0] - right[0])
      const openedAt = (target: number) => {
        const opening = ranges.find(([first, last]) => Math.max(target, first) + duration(item) <= last)
        return opening ? Math.max(target, opening[0]) : ranges.length ? 1440 : target
      }
      let stopStart = openedAt(proposed)
      const departureTravel = last && departure.hub && updated.departure_time
        ? departureAllowance(departure, day.transportation, item.location).travel : 0
      const originalTravel = last && departure.hub && updated.departure_time
        ? departureAllowance(departure, day.transportation, items[items.length - 1]?.location || day.start_hotel?.location).travel : 0
      const cutoff = end + originalTravel - departureTravel
      if (stopStart <= latest && stopStart + duration(item) + overnight <= cutoff) {
        for (const meal of ['lunch', 'dinner'] as const) {
          if (stopStart + duration(item) + (day.meal_overrides?.[meal] ?? mealDuration) > mealWindows[meal][1]
            && reserve(meal, cutoff - overnight, previousName || item.name)) {
            stopStart = openedAt(Math.max(current + leg, earliest, item.earliest_start || 0))
          }
        }
      }
      if (stopStart > latest || stopStart + duration(item) + overnight > cutoff) {
        deferred.set(item.name, { date: day.date, stop: item })
        omitted.set(item.name, { name: item.name, reason: `当天约剩 ${Math.max(0, cutoff - current - overnight)} 分钟，该地点约需 ${duration(item)} 分钟，另需符合转场与开放时段`, visit_duration: duration(item) })
        continue
      }
      if (!retained.size && day.start_hotel) {
        day.hotel_outbound = { mode, minutes: leg, estimated: true, start_time: displayClock(current), buffer: 0 }
      }
      retained.add(item.name)
      omitted.delete(item.name)
      deferred.delete(item.name)
      item.start_time = displayClock(stopStart)
      current = stopStart + duration(item)
      prior = item.location
      previousName = item.name
    }
    day.attractions = items.filter((item): item is Attraction => !('type' in item) && retained.has(item.name))
    const restaurants = items.filter((item): item is Meal => 'type' in item && retained.has(item.name))
    for (const item of items) {
      if ('type' in item && !retained.has(item.name) && !restaurants.some(meal => meal.type === item.type)) served.delete(item.type)
    }
    const hubAdjustment = last && departure.hub && updated.departure_time
      ? departureAllowance(departure, day.transportation, items.at(-1)?.location || day.start_hotel?.location).travel
        - departureAllowance(departure, day.transportation, prior).travel : 0
    const mealCutoff = end + hubAdjustment - (day.end_hotel && retained.size ? estimatedTransfer(prior, day.end_hotel.location, mode) : 0)
    reserve('lunch', mealCutoff, previousName)
    if (updated.required_meals?.includes('dinner') || day.meal_overrides?.dinner || current >= mealWindows.dinner[0]
      || (retained.size >= 2 && start <= 750 && current >= mealWindows.dinner[0] - 60)) {
      reserve('dinner', mealCutoff, previousName)
    }
    day.meals = [...restaurants, ...placeholders]
    day.meal_reservations_applied = true
    const transfer: TransferSchedule = { mode, minutes: 0, estimated: true, buffer: 0, start_time: displayClock(current) }
    if (day.end_hotel && retained.size) day.hotel_return = { ...transfer, minutes: estimatedTransfer(prior, day.end_hotel.location, mode) }
    if (last && (updated.departure_time || day.departure_hub)) {
      const allowance = departureAllowance(departure, day.transportation, prior)
      day.departure_transfer = { ...transfer, mode: allowance.mode, minutes: allowance.travel, buffer: updated.departure_time ? allowance.buffer : 0,
        walking_buffer: updated.departure_time ? allowance.walkingBuffer : 0,
        start_time: updated.departure_time ? displayClock(clockMinutes(updated.departure_time) - allowance.travel - allowance.buffer) : transfer.start_time }
    }
    day.schedule_start = displayClock(Math.min(availableStart, Math.max(0, mealCutoff)))
    day.schedule_end = displayClock(Math.max(0, mealCutoff))
    day.schedule_window_end = displayClock(end)
    if (availableStart >= mealCutoff && !day.attractions.length && !day.meals.length) {
      day.description = '当天抵达、返程或其他时间限制与可游览时段不重合，暂无可安排的活动。'
    }
  }
  updated.unscheduled_places = [...omitted.values()]
  updated.travel_deferred = [...deferred.values()]
  const retained = new Set(updated.days.flatMap(day => dayItems(day).map(item => item.name)))
  const catalog = new Map([...(updated.price_catalog || []), ...(updated.priced_selection || [])].map(row => [row.name, row]))
  updated.price_catalog = [...catalog.values()]
  updated.priced_selection = updated.price_catalog.filter(row => retained.has(row.name))
  return updated
}
