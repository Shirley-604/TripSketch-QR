import type { RecommendationPlace } from '@/types'

const profiles: Record<string, [string, string, string, RegExp]> = {
  个人旅行: ['探索','自由、灵活、探索','小众景点 · 城市漫步 · 博物馆与美术馆 · 独立书店与咖啡馆 · 当地特色体验', /小众|漫步|博物馆|美术馆|书店|书房|咖啡|特色体验|老街|街区/],
  情侣旅行: ['探索','浪漫、体验、氛围','城市夜景 · 日落观景点 · 江边散步 · 浪漫餐厅 · 摄影打卡点 · 艺术展览', /夜景|日落|观景|江边|滨江|浪漫|约会|摄影|拍照|艺术|美术馆|外滩/],
  朋友旅行: ['景点','互动、娱乐、共同体验','热门景点 · 网红打卡点 · 特色美食 · 音乐节与演出 · 主题乐园 · 多人互动项目', /热门|网红|打卡|特色|音乐|演出|剧场|乐园|互动|迪士尼|欢乐谷|烤肉|火锅|外滩/],
  亲子旅行: ['景点','趣味、安全、舒适','科技馆 · 动物园 · 海洋馆 · 儿童乐园 · 自然科普场馆 · 亲子互动体验', /科技馆|动物园|海洋|水族|乐园|儿童|自然博物|天文馆|科普|亲子|互动|少儿|恐龙|迪士尼/],
  家庭旅行: ['景点','兼顾不同成员的兴趣和体力','综合性景区 · 历史文化景点 · 城市公园 · 休闲街区 · 家庭餐厅 · 室内外结合的活动', /景区|历史|文化|公园|休闲|街区|家庭|亲子|室内外|古镇|园林|本帮菜|博物馆/],
  长辈同行: ['景点','舒适、便利、减少体力消耗','历史文化景点 · 博物馆 · 古典园林 · 城市公园 · 茶馆 · 休闲观光项目', /历史|文化|博物馆|园林|公园|茶馆|茶楼|观光|游船|豫园|纪念馆/],
}
const ages: Record<string, RegExp> = {
  '0~3岁': /公园|室内|儿童|亲子/, '4~6岁': /动物园|乐园|海洋|水族/,
  '7~12岁': /科技馆|博物馆|天文|科普/, '13~17岁': /乐园|艺术|潮流|互动/,
}
export function companionProfile(group: string, children: string[] = [], walking = '正常步行') {
  const [tab, need, hints, match] = profiles[group] || profiles.个人旅行
  function score(p: RecommendationPlace) {
    const text = [p.name, p.description, p.recommendation_summary, p.food_category, ...(p.tags || [])].join(' ')
    let value = match.test(p.name) ? 5 : match.test(text) ? 2 : 0
    if (group === '亲子旅行') {
      for (const age of children) if (ages[age]?.test(text)) value += 4
      if (children.includes('0~3岁') && /刺激|过山车/.test(text)) value -= 8
    }
    if (walking !== '正常步行' && /徒步|登山|爬山|步道|长距离/.test(text)) value -= 6
    return value
  }
  return { tab, need, hints, score }
}
