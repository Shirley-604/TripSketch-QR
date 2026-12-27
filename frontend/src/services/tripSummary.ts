interface SummaryDay {
  date: string;
  stops: { name: string; time?: string; overflow: boolean }[];
}

// Only copy the visible itinerary. Never serialize trip storage, coordinates or source URLs.
export function tripSummary(city: string, people: number, days: SummaryDay[], demo: boolean): string {
  const title = `${city} ${days.length} 日行程 · ${people} 人同行${demo ? '（演示）' : ''}`;
  const sections = days.map((day, index) => {
    const lines = day.stops.map(({ name, time, overflow }) =>
      `${overflow ? '时间冲突' : time || '时间待定'}  ${name}`
    );
    return [`第 ${index + 1} 天 · ${day.date}`, ...(lines.length ? lines : ['自由安排'])].join('\n');
  });
  return [title, ...sections].join('\n\n');
}
