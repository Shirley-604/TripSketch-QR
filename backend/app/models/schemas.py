"""数据模型定义"""

from typing import Annotated, List, Literal, Optional, Union
from pydantic import BeforeValidator, BaseModel, Field, field_validator, model_validator
from datetime import date


# ============ 请求模型 ============

WalkingPreference = Annotated[
    Literal["正常步行", "尽量少走路"],
    BeforeValidator(lambda value: "尽量少走路" if value == "需要无障碍路线" else value),
]
MealDuration = Annotated[int, Field(strict=True, ge=30, le=120, multiple_of=15)]
MapMode = Literal["walking", "driving", "transit"]
DepartureMethod = Literal["automatic", "flight", "rail", "metro", "coach", "car"]
DAILY_CLOCK = r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"


class DailyHours(BaseModel):
    start: str = Field(pattern=DAILY_CLOCK)
    end: str = Field(pattern=DAILY_CLOCK)

    @model_validator(mode="after")
    def validate_order(self) -> "DailyHours":
        if self.end <= self.start:
            raise ValueError("最晚回酒店时间须晚于出发时间。")
        return self


class TravelPlace(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    address: str = ""
    city: str
    district: str = ""
    poi_id: str = ""
    location: "RoutePoint"


class HotelPlanConfig(BaseModel):
    mode: Literal["same", "nightly"] = "same"
    hotel: Optional[TravelPlace] = None
    nights: dict[str, TravelPlace] = Field(default_factory=dict)


class DepartureConfig(BaseModel):
    method: DepartureMethod = "automatic"
    hub: Optional[TravelPlace] = None
    transfer_mode: Optional[MapMode] = None


class TripRequest(BaseModel):
    """旅行规划请求"""
    hotel_plan: HotelPlanConfig = Field(default_factory=HotelPlanConfig)
    departure: DepartureConfig = Field(default_factory=DepartureConfig)
    daily_hours: Optional[DailyHours] = None
    traveler_count: int = Field(default=1, ge=1, le=50)
    total_budget: float = Field(default=3000, gt=0)
    weather_decisions: dict[str, Literal["keep", "exclude"]] = Field(default_factory=dict)
    selected_places: List[dict] = Field(default_factory=list)
    excluded_places: List[str] = Field(default_factory=list)
    city: str = Field(..., description="目的地城市", example="北京")
    start_date: str = Field(..., description="开始日期 YYYY-MM-DD", example="2025-06-01")
    end_date: str = Field(..., description="结束日期 YYYY-MM-DD", example="2025-06-03")
    arrival_time: Optional[str] = Field(
        default=None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$", description="首日抵达目的地的当地时间 HH:MM"
    )
    departure_time: Optional[str] = Field(
        default=None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$", description="返程日离开目的地的当地时间 HH:MM"
    )
    travel_days: int = Field(..., description="旅行天数", ge=1, le=30, example=3)
    child_ages: List[Literal["0~3岁","4~6岁","7~12岁","13~17岁"]] = Field(default_factory=list, max_length=4)
    walking_preference: WalkingPreference = "正常步行"
    travel_companions: str = Field(default="个人旅行", description="出行类型", example="家庭旅行")
    itinerary_pace: str = Field(default="适中", description="行程节奏", example="轻松一些")
    budget_level: str = Field(default="适中", description="预算档位", example="适中")
    transportation: str = Field(..., description="交通方式", example="公共交通")
    accommodation: str = Field(..., description="住宿偏好", example="经济型酒店")
    preferences: List[str] = Field(default=[], description="旅行偏好标签", example=["历史文化", "美食"])
    free_text_input: Optional[str] = Field(default="", description="额外要求", example="希望多安排一些博物馆")
    
    @model_validator(mode="after")
    def validate_travel_times(self) -> "TripRequest":
        if self.travel_days == 1 and self.arrival_time and self.departure_time:
            if self.departure_time <= self.arrival_time:
                raise ValueError("同一天出行时，离开时间须晚于到达时间。")
        return self

    class Config:
        json_schema_extra = {
            "example": {
                "city": "北京",
                "start_date": "2025-06-01",
                "end_date": "2025-06-03",
                "travel_days": 3,
                "travel_companions": "家庭旅行",
                "itinerary_pace": "轻松一些",
                "budget_level": "适中",
                "transportation": "公共交通",
                "accommodation": "经济型酒店",
                "preferences": ["历史文化", "美食"],
                "free_text_input": "希望多安排一些博物馆"
            }
        }


class RecommendationRequest(BaseModel):
    category: Optional[str] = None
    food_category: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    """地点推荐请求"""
    city: str = Field(..., description="目的地城市", example="东京")
    preferences: List[str] = Field(default=[], description="旅行偏好", example=["历史文化", "休闲"])
    budget_level: str = Field(default="适中", description="预算档位", example="适中")
    child_ages: List[Literal["0~3岁","4~6岁","7~12岁","13~17岁"]] = Field(default_factory=list, max_length=4)
    walking_preference: WalkingPreference = "正常步行"
    travel_companions: str = Field(default="个人旅行", description="出行类型", example="朋友旅行")
    source: str = Field(default="local", description="推荐来源: local/xiaohongshu/hybrid")
    limit: int = Field(default=6, ge=1, le=12, description="每页返回数量")
    page: int = Field(default=1, ge=1, description="页码，从1开始")


class POISearchRequest(BaseModel):
    """POI搜索请求"""
    keywords: str = Field(..., description="搜索关键词", example="故宫")
    city: str = Field(..., description="城市", example="北京")
    citylimit: bool = Field(default=True, description="是否限制在城市范围内")


class RouteRequest(BaseModel):
    """路线规划请求"""
    origin_address: str = Field(..., description="起点地址", example="北京市朝阳区阜通东大街6号")
    destination_address: str = Field(..., description="终点地址", example="北京市海淀区上地十街10号")
    origin_city: Optional[str] = Field(default=None, description="起点城市")
    destination_city: Optional[str] = Field(default=None, description="终点城市")
    route_type: str = Field(default="walking", description="路线类型: walking/driving/transit")


# ============ 响应模型 ============

class Location(BaseModel):
    """地理位置"""
    longitude: float = Field(..., description="经度")
    latitude: float = Field(..., description="纬度")


class RoutePoint(BaseModel):
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-85, le=85)


class MapLegRequest(BaseModel):
    origin: RoutePoint
    destination: RoutePoint
    city: str = Field(min_length=1, max_length=40)
    mode: MapMode
    prefer_subway: bool = False
    travel_date: Optional[date] = None
    travel_time: Optional[str] = Field(default=None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


class MapLeg(BaseModel):
    mode: MapMode | None = None
    distance: float
    duration: int
    fare: Optional[float] = Field(default=None, ge=0)
    paths: list[list[RoutePoint]]


class ScheduleDetails(BaseModel):
    pinned_start: Optional[int] = Field(None, ge=0, lt=1440)
    earliest_start: Optional[int] = None
    preferred_date: Optional[str] = None
    required_date: Optional[str] = None
    start_time: Optional[str] = None
    tip: Optional[str] = None
    opening_hours: Optional[str] = None
    opening_warning: Optional[str] = None


class Attraction(ScheduleDetails):
    """景点信息"""
    must_visit: bool = False
    schedule_warning: Optional[str] = None
    event_start: Optional[str] = None
    event_end: Optional[str] = None
    name: str = Field(..., description="景点名称")
    address: str = Field(..., description="地址")
    location: Location = Field(..., description="经纬度坐标")
    visit_duration: int = Field(..., description="建议游览时间(分钟)")
    description: str = Field(..., description="景点描述")
    category: Optional[str] = Field(default="景点", description="景点类别")
    rating: Optional[float] = Field(default=None, description="评分")
    photos: Optional[List[str]] = Field(default_factory=list, description="景点图片URL列表")
    poi_id: Optional[str] = Field(default="", description="POI ID")
    image_url: Optional[str] = Field(default=None, description="图片URL")
    ticket_price: int = Field(default=0, description="门票价格(元)")
    place_uid: Optional[str] = Field(default=None, description="地点稳定标识，用于重规划勾选")
    status: Optional[str] = Field(default=None, description="地点状态: visited/skipped/pending")


class Meal(ScheduleDetails):
    """餐饮信息"""
    placeholder: bool = False
    status: Optional[str] = None
    visit_duration: Optional[int] = None
    place_uid: Optional[str] = Field(default=None, description="餐饮地点稳定标识，用于重规划")
    type: str = Field(..., description="餐饮类型: breakfast/lunch/dinner/snack")
    name: str = Field(..., description="餐饮名称")
    address: Optional[str] = Field(default=None, description="地址")
    location: Optional[Location] = Field(default=None, description="经纬度坐标")
    description: Optional[str] = Field(default=None, description="描述")
    estimated_cost: int = Field(default=0, description="预估费用(元)")


class Hotel(BaseModel):
    """酒店信息"""
    name: str = Field(..., description="酒店名称")
    address: str = Field(default="", description="酒店地址")
    location: Optional[Location] = Field(default=None, description="酒店位置")
    price_range: str = Field(default="", description="价格范围")
    rating: str = Field(default="", description="评分")
    distance: str = Field(default="", description="距离景点距离")
    type: str = Field(default="", description="酒店类型")
    estimated_cost: int = Field(default=0, description="预估费用(元/晚)")


class TransferSchedule(BaseModel):
    mode: MapMode
    minutes: int
    estimated: bool = True
    start_time: Optional[str] = None
    buffer: int = 0
    walking_buffer: int = 0
    route_time: Optional[str] = None


class DayPlan(BaseModel):
    meal_overrides: dict[Literal["lunch", "dinner"], MealDuration] = Field(default_factory=dict)
    meal_reservations_applied: bool = False
    schedule_not_before: Optional[int] = None
    schedule_stop_limit: Optional[int] = None
    replan_not_before: Optional[int] = None
    route_saved_minutes: int = 0
    start_hotel: Optional[TravelPlace] = None
    end_hotel: Optional[TravelPlace] = None
    hotel_outbound: Optional[TransferSchedule] = None
    hotel_return: Optional[TransferSchedule] = None
    departure_hub: Optional[TravelPlace] = None
    departure_transfer: Optional[TransferSchedule] = None
    schedule_start: Optional[str] = None
    schedule_end: Optional[str] = None
    schedule_window_end: Optional[str] = None
    schedule_locked: bool = False
    """单日行程"""
    date: str = Field(..., description="日期 YYYY-MM-DD")
    day_index: int = Field(..., description="第几天(从0开始)")
    description: str = Field(..., description="当日行程描述")
    transportation: str = Field(..., description="交通方式")
    weather_advice: str = Field(default="", description="当日天气调整及备选建议")
    accommodation: str = Field(..., description="住宿")
    hotel: Optional[Hotel] = Field(default=None, description="推荐酒店")
    attractions: List[Attraction] = Field(default=[], description="景点列表")
    meals: List[Meal] = Field(default=[], description="餐饮列表")


class WeatherInfo(BaseModel):
    """天气信息"""
    source: Literal["amap", "open-meteo"] | None = None
    long_range: bool = False
    precipitation_probability: int | None = Field(default=None, ge=0, le=100)
    date: str = Field(..., description="日期 YYYY-MM-DD")
    day_weather: str = Field(default="", description="白天天气")
    night_weather: str = Field(default="", description="夜间天气")
    day_temp: Union[int, str] = Field(default=0, description="白天温度")
    night_temp: Union[int, str] = Field(default=0, description="夜间温度")
    wind_direction: str = Field(default="", description="风向")
    wind_power: str = Field(default="", description="风力")

    @field_validator('day_temp', 'night_temp', mode='before')
    @classmethod
    def parse_temperature(cls, v):
        """解析温度,移除°C等单位"""
        if isinstance(v, str):
            # 移除°C, ℃等单位符号
            v = v.replace('°C', '').replace('℃', '').replace('°', '').strip()
            try:
                return int(v)
            except ValueError:
                return 0
        return v


class Budget(BaseModel):
    """预算信息"""
    total_attractions: int = Field(default=0, description="景点门票总费用")
    total_hotels: int = Field(default=0, description="酒店总费用")
    total_meals: int = Field(default=0, description="餐饮总费用")
    total_transportation: int = Field(default=0, description="交通总费用")
    total: int = Field(default=0, description="总费用")


class ReferenceSource(BaseModel):
    """行程参考来源"""
    title: str = Field(..., description="来源标题")
    source_name: str = Field(..., description="来源名称")
    source_url: str = Field(..., description="来源链接")
    description: str = Field(default="", description="来源摘要")
    image_url: Optional[str] = Field(default=None, description="封面图")
    source_type: Optional[str] = Field(default=None, description="来源类型")
    notes: Optional[str] = Field(default=None, description="补充说明")


class SelectedMapPlace(BaseModel):
    name: str
    source_url: str = ""
    location: Optional[Location] = None
    stop: Optional[Attraction | Meal] = None


class UnscheduledPlace(BaseModel):
    name: str
    reason: str
    visit_duration: Optional[int] = None


class WeatherConflict(BaseModel):
    name: str
    reason: str
    dates: List[str] = Field(default_factory=list)
    attraction: Attraction
    earliest: Optional[int] = None


class PlacePrice(BaseModel):
    amount: float = Field(ge=0)
    label: str
    url: str
    checked: str
    estimated: bool = False


class PricedSelection(BaseModel):
    name: str
    people: int = Field(ge=1)
    price: Optional[PlacePrice] = None


class DeferredStop(BaseModel):
    date: str
    stop: Attraction | Meal


class TripPlan(BaseModel):
    itinerary_pace: str = "适中"
    required_meals: List[Literal["lunch", "dinner"]] = Field(default_factory=list)
    daily_hours: Optional[DailyHours] = None
    day_hours: dict[str, DailyHours] = Field(default_factory=dict)
    travel_deferred: List[DeferredStop] = Field(default_factory=list)
    hotel_plan: HotelPlanConfig = Field(default_factory=HotelPlanConfig)
    departure: DepartureConfig = Field(default_factory=DepartureConfig)
    traveler_count: Optional[int] = Field(default=None, ge=1, le=50)
    total_budget: Optional[float] = Field(default=None, gt=0)
    """旅行计划"""
    city: str = Field(..., description="目的地城市")
    start_date: str = Field(..., description="开始日期")
    end_date: str = Field(..., description="结束日期")
    arrival_time: Optional[str] = Field(default=None, description="首日到达时间 HH:MM")
    departure_time: Optional[str] = Field(default=None, description="返程离开时间 HH:MM")
    days: List[DayPlan] = Field(..., description="每日行程")
    priced_selection: Optional[List[PricedSelection]] = None
    price_catalog: List[PricedSelection] = Field(default_factory=list, description="已选地点报价存档，不直接计入小计")
    map_selection: List[SelectedMapPlace] = Field(default_factory=list, description="选卡地图地点")
    unscheduled_places: List[UnscheduledPlace] = Field(default_factory=list, description="未能安排的已选地点及原因")
    applied_requirements: List[str] = Field(default_factory=list)
    schedule_constraints: dict = Field(default_factory=dict)
    weather_decisions: dict[str, Literal["keep", "exclude"]] = Field(default_factory=dict)
    weather_conflicts: List[WeatherConflict] = Field(default_factory=list)
    weather_info: List[WeatherInfo] = Field(default=[], description="天气信息")
    overall_suggestions: str = Field(..., description="分行给出结合地点、预约和转场的建议，不含价格预算或重复天气提醒")
    budget_notes: str = Field(default="", description="价格来源、费用估算和待核价说明")
    budget: Optional[Budget] = Field(default=None, description="预算信息")
    reference_sources: List[ReferenceSource] = Field(default=[], description="参考来源")


class VisitAdjustment(BaseModel):
    meal_duration: MealDuration | None = None
    plan: TripPlan
    uid: str
    date: date
    start: Optional[int] = Field(None, ge=0, lt=1440)
    end: Optional[int] = Field(None, ge=0, le=1440)


class TravelSettingsRequest(BaseModel):
    plan: TripPlan
    day_hours: Optional[dict[str, DailyHours]] = None
    hotel_plan: HotelPlanConfig = Field(default_factory=HotelPlanConfig)
    departure: DepartureConfig = Field(default_factory=DepartureConfig)
    departure_time: Optional[str] = Field(default=None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


class TripPlanResponse(BaseModel):
    """旅行计划响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: Optional[TripPlan] = Field(default=None, description="旅行计划数据")


class WeatherDecisionsRequest(BaseModel):
    plan: TripPlan
    decisions: dict[str, Literal["keep", "exclude"]]


# ============ 动态重规划模型 ============

PLACE_STATUS_VISITED = "visited"
PLACE_STATUS_SKIPPED = "skipped"
PLACE_STATUS_PENDING = "pending"
SKIPPED_RESCHEDULE = "reschedule"
SKIPPED_REMOVE = "remove"


class PlaceAction(BaseModel):
    """用户对单个地点的勾选结果"""
    place_uid: str = Field(..., description="地点稳定标识")
    name: str = Field(..., description="地点名称")
    status: str = Field(..., description="状态: visited/skipped/pending")
    skipped_action: Optional[str] = Field(default=None, description="没去时: reschedule/remove")
    target_date: Optional[date] = None

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        if v not in {PLACE_STATUS_VISITED, PLACE_STATUS_SKIPPED, PLACE_STATUS_PENDING}:
            raise ValueError("status 只能是 visited、skipped 或 pending")
        return v


class ReplanRequest(BaseModel):
    """动态重规划请求"""
    plan: dict = Field(..., description="当前旅行计划（TripPlan 的 JSON）")
    constraints: dict = Field(default_factory=dict, description="原始旅行约束，如节奏、交通、同行方式")
    anchor_date: str = Field(..., description="锚点日期 YYYY-MM-DD，该日期之前的行程冻结")
    anchor_time: Optional[str] = Field(default=None, description="锚点时刻 HH:MM，用于当天剩余时间安排")
    place_actions: List[PlaceAction] = Field(default_factory=list)
    new_places: List[dict] = Field(default_factory=list, description="从卡片页新添加的地点")


class ReplanResponse(BaseModel):
    """动态重规划响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: Optional[TripPlan] = Field(default=None, description="重规划后的旅行计划")
    notices: List[str] = Field(default_factory=list, description="舍弃地点、容量不足等提示")


class PlaceInsightSource(BaseModel):
    title: str = ""
    author: str = ""
    url: str


class RecommendationPlace(BaseModel):
    parent_id: str | None = None
    typecode: str | None = None
    visit_duration: Optional[int] = Field(default=None, ge=15, le=720)
    food_category: Optional[str] = None
    location: Optional[Location] = None
    poi_id: Optional[str] = None
    address: Optional[str] = None
    opening_hours: Optional[str] = None
    district: Optional[str] = None
    preferred_date: Optional[str] = None
    price_evidence: Optional[PlacePrice] = None
    insight_url: Optional[str] = None
    insight_sources: List[PlaceInsightSource] = Field(default_factory=list)
    event_start: Optional[str] = None
    event_end: Optional[str] = None
    event_date_evidence: Optional[str] = None
    recommendation_summary: Optional[str] = Field(default=None, max_length=200)
    avoidance_summary: Optional[str] = Field(default=None, max_length=200)
    """推荐地点"""
    id: int = Field(..., description="ID")
    city: str = Field(..., description="城市")
    country: str = Field(..., description="国家")
    name: str = Field(..., description="地点名称")
    category: str = Field(..., description="类别")
    tags: List[str] = Field(default=[], description="标签")
    description: str = Field(..., description="描述")
    budget_level: str = Field(..., description="预算档位")
    estimated_cost: float = Field(..., description="预估花费")
    currency_code: str = Field(..., description="货币代码")
    rating: float = Field(..., description="评分")
    companions: List[str] = Field(default=[], description="适合的同行类型")
    source_name: str = Field(..., description="来源名称")
    source_url: str = Field(..., description="来源链接")
    reason: str = Field(..., description="推荐理由")
    score: float = Field(..., description="匹配分数")
    image_url: Optional[str] = Field(default=None, description="图片URL")
    source_type: Optional[str] = Field(default=None, description="来源类型")
    notes: Optional[str] = Field(default=None, description="补充说明")


class RecommendationResponse(BaseModel):
    """地点推荐响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: List[RecommendationPlace] = Field(default=[], description="推荐地点")
    # 小红书后台预取是否仍在进行；为 true 时页面可在补齐后重新拉取。
    prefetch_pending: bool = Field(default=False, description="小红书笔记是否仍在后台补齐")
    page: int = Field(default=1, description="当前页码")
    has_more: bool = Field(default=False, description="是否还有下一页可加载")


class POIInfo(BaseModel):
    city: str = ""
    typecode: str = ""
    """POI信息"""
    id: str = Field(..., description="POI ID")
    name: str = Field(..., description="名称")
    type: str = Field(..., description="类型")
    address: str = Field(..., description="地址")
    location: Location = Field(..., description="经纬度坐标")
    tel: Optional[str] = Field(default=None, description="电话")


class POISearchResponse(BaseModel):
    """POI搜索响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: List[POIInfo] = Field(default=[], description="POI列表")


class RouteInfo(BaseModel):
    """路线信息"""
    distance: float = Field(..., description="距离(米)")
    duration: int = Field(..., description="时间(秒)")
    route_type: str = Field(..., description="路线类型")
    description: str = Field(..., description="路线描述")


class RouteResponse(BaseModel):
    """路线规划响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: Optional[RouteInfo] = Field(default=None, description="路线信息")


class WeatherResponse(BaseModel):
    """天气查询响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: List[WeatherInfo] = Field(default=[], description="天气信息")


# ============ 错误响应 ============

class ErrorResponse(BaseModel):
    """错误响应"""
    success: bool = Field(default=False, description="是否成功")
    message: str = Field(..., description="错误消息")
    error_code: Optional[str] = Field(default=None, description="错误代码")
