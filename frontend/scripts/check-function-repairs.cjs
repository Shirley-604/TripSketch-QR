const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const ts=require('typescript');
function moduleAt(name,extras={}){
 const exports={}; const context={exports,AbortController,DOMException,TextDecoder,Uint8Array,clearTimeout,setTimeout,fetch,...extras};
 vm.runInNewContext(ts.transpileModule(fs.readFileSync(name,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,context);
 return exports;
}
const memory=()=>{const values=new Map();return {getItem:k=>values.get(k)??null,setItem:(k,v)=>values.set(k,v),removeItem:k=>values.delete(k)}};
(async()=>{
 const {tripSummary}=moduleAt('src/services/tripSummary.ts');
 const summary=tripSummary('上海',2,[
   {date:'2027-03-01',stops:[
     {name:'外滩',time:'09:00',overflow:false,source_url:'private-link',address:'private-address'},
     {name:'博物馆',time:'15:00',overflow:true},
     {name:'晚餐',overflow:false},
   ]},
   {date:'2027-03-02',stops:[]},
 ],true);
 assert.equal(summary,'上海 2 日行程 · 2 人同行（演示）\n\n第 1 天 · 2027-03-01\n09:00  外滩\n时间冲突  博物馆\n时间待定  晚餐\n\n第 2 天 · 2027-03-02\n自由安排');
 assert.ok(!tripSummary('北京',1,[],false).includes('演示'));
 const {companionProfile}=moduleAt('src/services/companions.ts')
 const child=companionProfile('亲子旅行',['4~6岁'])
 assert.ok(child.score({name:'上海动物园'})>child.score({name:'上海科技馆'}))
 assert.ok(companionProfile('亲子旅行',['7~12岁']).score({name:'上海科技馆'})>child.score({name:'上海科技馆'}))
 assert.ok(companionProfile('家庭旅行').score({name:'历史文化街区'})>0)
 assert.ok(companionProfile('长辈同行',[],'尽量少走路').score({name:'登山步道'})<0)
 const local=memory(),session=memory();
 const {tripStorage}=moduleAt('src/services/tripStorage.ts',{localStorage:local,sessionStorage:session});
 tripStorage.setItem('tripPreferences', JSON.stringify({walking_preference:'需要无障碍路线'}));
 assert.equal(JSON.parse(tripStorage.getItem('tripPreferences')).walking_preference,'尽量少走路');
 local.setItem('unrelated','preserved');
 session.setItem('tripSelection','{}');
 tripStorage.setItem('tripHotelDraft','{}');
 tripStorage.setItem('tripPlanVersions','[]');
 tripStorage.clearTrip();
 for(const key of ['tripSelection','tripHotelDraft','tripPlanVersions'])assert.equal(tripStorage.getItem(key),null);
 assert.equal(local.getItem('unrelated'),'preserved');
 const plan={city:'上海',days:[{date:'2026-12-10',attractions:[{name:'外滩'}],meals:[]}],priced_selection:[{name:'外滩',people:3,price:{amount:64}}]};
 tripStorage.setItem('tripPlan',JSON.stringify(plan));assert.equal(JSON.parse(tripStorage.getItem('tripPlan')).city,'上海');
 const reloaded=moduleAt('src/services/tripStorage.ts',{localStorage:local,sessionStorage:memory()}).tripStorage;
 assert.equal(JSON.parse(reloaded.getItem('tripPlan')).days.length,1);
 local.setItem('trip-planner:v1:tripPlan','broken');assert.equal(reloaded.getItem('tripPlan'),null);
 tripStorage.setItem('tripPreferences',JSON.stringify({city:'上海'}));assert.equal(JSON.parse(tripStorage.getItem('tripPreferences')).city,'上海');
 const olderHotel = JSON.stringify({city:'上海',hotelPlan:{mode:'same',hotel:null,nights:{}}});
 const nightlyHotel = JSON.stringify({city:'上海',hotelPlan:{mode:'nightly',nights:{'2026-12-10':{name:'测试酒店'}}}});
 tripStorage.setItem('tripHotelDraft',olderHotel);
 const fullStorage = {...local,setItem(){throw new Error('quota')}};
 const fallbackStorage = moduleAt('src/services/tripStorage.ts',{localStorage:fullStorage,sessionStorage:session}).tripStorage;
 assert.equal(fallbackStorage.setItem('tripHotelDraft',nightlyHotel),true);
 assert.equal(fallbackStorage.getItem('tripHotelDraft'),nightlyHotel);
 tripStorage.setItem('tripHotelDraft',olderHotel);
 assert.equal(fallbackStorage.getItem('tripHotelDraft'),olderHotel);
 const {describeChanges}=moduleAt('src/services/planChanges.ts');
 const next={...plan,days:[{date:'2026-12-11',attractions:[{name:'外滩'}],meals:[]}],priced_selection:[]};
 const changes=describeChanges(plan,next);
 assert.equal(changes.moved,1);
 assert.equal(changes.previousCost,192);
 assert.equal(changes.nextCost,0);
 const withOmission=describeChanges(plan,{...next,days:[],unscheduled_places:[{name:'外滩',reason:'时间不足'}]});
 assert.equal(withOmission.removed,0);
 assert.equal(withOmission.unscheduled,1);
 const waiting=(_url,options)=>new Promise((_resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError'))));
 const cancel=new AbortController();const stream=moduleAt('src/services/stream.ts',{fetch:waiting}).readStream;
 const pending=stream('/test',{},()=>assert.fail('late callback'),cancel.signal);cancel.abort();await assert.rejects(pending,/已取消/);
 const idle=moduleAt('src/services/stream.ts',{fetch:waiting,setTimeout:(fn)=>setTimeout(fn,10)}).readStream;
 await assert.rejects(idle('/test',{},()=>{}),/两分钟/);
 let cancelled = false;
 const resultStream = new ReadableStream({
   start(controller){controller.enqueue(new TextEncoder().encode('data: {"type":"result","data":{"city":"上海"}}\n\n'));},
   cancel(){cancelled=true;},
 });
 const finish = moduleAt('src/services/stream.ts',{fetch:async()=>new Response(resultStream),setTimeout:(fn)=>setTimeout(fn,30)}).readStream;
 await finish('/test',{},event=>assert.equal(event.data.city,'上海'));
 assert.equal(cancelled,true);
 console.log('PASS: persistent restore, corrupt record isolation, change summary, cancellation, idle timeout');
})().catch(error=>{console.error(error);process.exitCode=1;});
