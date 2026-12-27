"""由真实日期预报生成的规则；不把短期预报外推到未来行程。"""
import re
from datetime import datetime, timedelta
from ..models.schemas import Attraction, WeatherConflict, WeatherInfo
from .destination_scope import city_key

INDOOR = ("博物馆", "美术馆", "科技馆", "展览馆", "室内", "商场", "购物中心", "剧院", "图书馆", "海洋馆", "特展", "图文展", "艺术中心", "书院", "纪念馆", "水族馆", "展示馆")
OUTDOOR = ("公园", "湖", "山", "海滩", "沙滩", "露营", "徒步", "骑行", "漂流", "登高", "户外", "自然", "古道", "步道")

def is_indoor(attraction, city: str = ""):
    # 旧选卡的类别可能只有「景点」，保留已知公共图书馆的正式简称。
    if city_key(city) == "上海" and attraction.name.strip() == "徐家汇书院":
        return True
    return (
        any(keyword in attraction.name or keyword in (attraction.address or "") for keyword in INDOOR)
        or (attraction.name.endswith("展") and not any(keyword in attraction.name for keyword in OUTDOOR))
        or (
            any(keyword in (attraction.category or "") for keyword in INDOOR)
            and not any(keyword in attraction.name for keyword in OUTDOOR)
        )
    )


def policies(request, forecasts):
    by_date = {w.date: w for w in forecasts}
    result = []
    for i in range(request.travel_days):
        date = (datetime.strptime(request.start_date, "%Y-%m-%d") + timedelta(days=i)).strftime("%Y-%m-%d")
        w = by_date.get(date)
        row = dict(date=date, forecast_available=bool(w), indoor_only=False, prefer_indoor=False, avoid_cycling=False, advice=[])
        if not w:
            row["advice"] = ["该日期暂无可用预报，不能判断晴雨；准备室内备选，出发前重新查询。"]
        else:
            text = w.day_weather
            if w.night_weather != w.day_weather and any(k in w.night_weather for k in ('雨','雪','雷')):
                row['advice'].append(('夜间强对流风险，避免夜间户外活动。' if any(k in w.night_weather for k in ('雷','暴雨','台风')) else '') + '夜间预报：' + w.night_weather + '；夜间外出另行核对，白天安排按日间预报判断。')
            wind = max([int(n) for n in re.findall(r"\d+", w.wind_power)] or [0])
            precipitation = any(token in text for token in ("雨", "雪", "冰雹"))
            mild = precipitation and any(token in text for token in ("小雨", "毛毛雨", "零星雨", "小雪"))
            severe = any(token in text for token in ("中雨", "大雨", "暴雨", "雷", "中雪", "大雪", "暴雪", "台风", "沙尘", "冰雹", "冻雨")) or wind >= 6
            if severe or (precipitation and not mild):
                row.update(indoor_only=True, avoid_cycling=True)
                row["advice"].append("优先室内活动，避免骑行和长时间露天步行。")
            elif mild or any(token in w.night_weather for token in ("小雨", "毛毛雨", "小雪")):
                row.update(prefer_indoor=True, avoid_cycling=mild)
                if mild:
                    row["advice"].append("弱降水时可继续游览。请备伞、留意湿滑路面，缩短滨江等露天路段的停留。")
            if severe:
                row["advice"].append("强对流、强风或强降水：取消登山、涉水、游船、露营及跨区奔波；就近室内活动，必要时留在住宿地，遵循当地预警及停运信息。")
            if int(w.day_temp) >= 35:
                row["avoid_cycling"] = True
                row["advice"].append("高温：11—16点安排室内，户外放清晨或傍晚，补水并减少长距离步行。")
            if min(int(w.day_temp), int(w.night_temp)) <= 0:
                row["avoid_cycling"] = True
                row["advice"].append("低温或结冰风险：缩短户外停留，防寒防滑，不安排骑行。")
            if "雾" in text or "霾" in text:
                row["avoid_cycling"] = True
                row["advice"].append("低能见度或霾：减少户外运动，优先公共交通，避免山路自驾。")
            if not row["advice"]:
                row["advice"].append("按开放时间安排户外活动，保留室内备选；夜间天气与白天分开考虑。")
        row["confirm_outdoor"] = row["indoor_only"] or bool(w and "雨" in w.day_weather)
        result.append(row)
    return result


def weather_reason(item: Attraction, dates: list[str], weather: dict[str, WeatherInfo]) -> str:
    def summary(row: WeatherInfo) -> str:
        details = []
        if row.wind_power:
            details.append(f"风力 {row.wind_power} 级")
        suffix = f"（{'，'.join(details)}）" if details else ""
        return f"{row.date} 白天{row.day_weather}、夜间{row.night_weather}{suffix}"

    forecasts = "、".join(summary(weather[day]) for day in dates if day in weather)
    detail = f"{forecasts}；" if forecasts else "可安排的日期有不利天气；"
    if re.search(r"外滩|滨江|步道", item.name):
        return detail + "沿江路段以露天步行为主，遇雨路面可能湿滑，风雨也会影响观景。"
    return detail + "该地点为露天活动或尚未确认有室内场地，风雨可能影响步行和游览。"


def apply_weather(plan, request, forecasts):
    rules = {p["date"]: p for p in policies(request, forecasts)}
    plan.weather_info = [w for w in forecasts if w.date in rules]
    warnings = {}
    pending = {item.name: item for item in plan.weather_conflicts}
    # Keep the balanced light-rain schedule until we know which visits actually
    # land on rainy days. Night-only rain does not block daytime visits.
    confirmation_rule = "confirm_outdoor" if request.selected_places else "indoor_only"
    confirm_dates = {date for date, rule in rules.items() if rule[confirmation_rule]}
    placed_on_safe_dates = {
        item.name for day in plan.days if day.date not in confirm_dates
        for item in day.attractions
    }
    forecasts_by_date = {forecast.date: forecast for forecast in plan.weather_info}
    for w in plan.weather_info:
        text = w.day_weather + w.night_weather
        wind = max([int(n) for n in re.findall(r"\d+", w.wind_power)] or [0])
        risks = []
        if any(k in text for k in ("雷", "暴雨", "暴雪", "台风")): risks.append("雷雨或强降水")
        if wind >= 6: risks.append("强风")
        if min(int(w.day_temp), int(w.night_temp)) <= 0: risks.append("低温或结冰")
        if "雾" in text or "霾" in text: risks.append("雾霾或低能见度")
        if risks:
            warnings.setdefault("、".join(risks), []).append(w.date)
    if warnings:
        plan.overall_suggestions = "【出行提醒】" + "；".join(f"{'、'.join(dates)} {risk}" for risk, dates in warnings.items()) + "，请确认是否仍要出行。\n" + plan.overall_suggestions
    for day in plan.days:
        rule = rules.get(day.date)
        if not rule:
            continue
        advice = list(rule["advice"])
        if rule["avoid_cycling"] and day.transportation != "自驾":
            day.transportation = "地铁、公交优先；必要时正规出租车，缩短露天步行"
        if day.date in confirm_dates:
            kept = []
            for attraction in day.attractions:
                if is_indoor(attraction, request.city):
                    kept.append(attraction)
                elif attraction.name not in placed_on_safe_dates and attraction.name not in pending:
                    pending[attraction.name] = WeatherConflict(
                        name=attraction.name, attraction=attraction, dates=[day.date],
                        reason=weather_reason(attraction, [day.date], forecasts_by_date),
                    )
            if len(kept) != len(day.attractions):
                day.attractions = kept
                day.description = "、".join(item.name for item in [*kept, *day.meals]) or "暂无已确认的活动。"

        day.weather_advice = "；".join(advice)
    plan.weather_conflicts = list(pending.values())
    if any(r["indoor_only"] or r["avoid_cycling"] for r in rules.values()):
        plan.budget_notes = (plan.budget_notes + " 天气调整后的门票与交通费用，以最终预约为准。").strip()
    return plan
