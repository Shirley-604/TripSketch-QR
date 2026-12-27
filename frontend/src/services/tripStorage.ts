// Each record is independent: corrupt or unavailable storage must not break pages.
const prefix='trip-planner:v1:';
function valid(key:string,value:string){
  const data=JSON.parse(value);
  if(key==='tripPlan')return Boolean(data && typeof data.city==='string' && Array.isArray(data.days) && data.days.every((day:any)=>Array.isArray(day.attractions)&&Array.isArray(day.meals)));
  if(key==='tripPlanVersions'||key==='tripReplanNewPlaces')return Array.isArray(data);
  return Boolean(data && typeof data==='object' && !Array.isArray(data));
}
function migrate(value: string) {
  return value.replace(/("walking_preference"\s*:\s*)"需要无障碍路线"/g, '$1"尽量少走路"')
}
export const tripStorage = {
  getItem(key:string):string|null {
    const storageKey = prefix + key;
    try {
      const fallback = sessionStorage.getItem(storageKey);
      if (fallback && valid(key, fallback)) return migrate(fallback);
    } catch {}
    try {
      const saved=localStorage.getItem(storageKey);
      if(saved){
        const record=JSON.parse(saved);
        if(record.version!==1 || typeof record.value!=='string')return null;
        return valid(key,record.value)?migrate(record.value):null;
      }
    } catch {}
    try {
      const legacy=sessionStorage.getItem(key);
      if(legacy){if(!valid(key,legacy))return null;this.setItem(key,legacy);}
      return legacy && migrate(legacy);
    }catch{return null;}
  },
  setItem(key:string,value:string): boolean {
    try {
      if (!valid(key, value)) return false;
    } catch {
      return false;
    }
    const storageKey = prefix + key;
    try {
      localStorage.setItem(storageKey, JSON.stringify({version:1, value}));
    } catch {
      try {
        sessionStorage.setItem(storageKey, value);
        return true;
      } catch {
        return false;
      }
    }
    try {
      sessionStorage.removeItem(storageKey);
      sessionStorage.removeItem(key);
    } catch {}
    return true;
  },
  clearTrip() {
    for (const key of ['tripPreferences', 'tripSelection', 'tripPlan', 'tripPlanVersions',
      'tripHotelDraft', 'tripDateOptions', 'tripReplanContext', 'tripReplanNewPlaces']) {
      this.removeItem(key);
    }
  },
  removeItem(key:string) {
    try { localStorage.removeItem(prefix + key); } catch {}
    try {
      sessionStorage.removeItem(prefix + key);
      sessionStorage.removeItem(key);
    } catch {}
  }
};
