import type { TripPlan } from '@/types';

export function describeChanges(before: TripPlan, after: TripPlan) {
  const stops = (plan: TripPlan) => new Map(plan.days.flatMap(day =>
    [...day.attractions, ...day.meals.filter(meal => !meal.placeholder)].map(place => [place.name, day.date] as const)));
  const previous = stops(before);
  const next = stops(after);
  const weather = new Set((after.weather_conflicts || []).map(place => place.name));
  const omitted = new Set((after.unscheduled_places || []).filter(place => !weather.has(place.name)).map(place => place.name));
  const selected = (plan: TripPlan, scheduled: Map<string, string>) => new Set([
    ...scheduled.keys(),
    ...(plan.unscheduled_places || []).map(place => place.name),
    ...(plan.weather_conflicts || []).map(place => place.name),
  ]);
  const remaining = selected(after, next);
  const cost = (plan: TripPlan) => (plan.priced_selection || []).reduce(
    (total, row) => total + (row.price?.amount || 0) * row.people, 0,
  );
  return {
    added: [...next.keys()].filter(name => !previous.has(name)).length,
    moved: [...next].filter(([name, date]) => previous.has(name) && previous.get(name) !== date).length,
    removed: [...selected(before, previous)].filter(name => !remaining.has(name)).length,
    unscheduled: omitted.size,
    previousCost: cost(before),
    nextCost: cost(after),
  };
}
