<template>
  <main class="connect-page">
    <button class="btn-ghost back" @click="router.push('/')">← 返回旅行助手</button>
    <section class="surface-panel">
      <h1>连接小红书</h1>
      <div v-if="!XHS_ENABLED" class="setup">
        <h2>小红书笔记尚未启用</h2>
        <p>可以先继续挑选地点。需要读取实时笔记时，请完成以下设置。</p>
        <ol>
          <li>在 <code>backend/.env</code> 配置高德和模型密钥，设置 <code>XIAOHONGSHU_PROVIDER=mcp</code> 并生成本机令牌。</li>
          <li>在 <code>frontend/.env</code> 设置 <code>VITE_XIAOHONGSHU_ENABLED=true</code>。</li>
          <li>重启服务后回到本页，用手机上的小红书 App 扫码。</li>
        </ol>
        <div class="actions">
          <router-link class="btn-primary" to="/recommendations">继续规划</router-link>
          <a class="btn-secondary" href="https://github.com/Shirley-604/TripSketch-QR#小红书登录" target="_blank" rel="noopener noreferrer">查看配置步骤 ↗</a>
        </div>
      </div>
      <template v-else>
        <p>用小红书 App 扫描本页二维码，在手机上确认登录。旅绘会在后台检查登录状态。</p>
        <div class="states">
          <span class="pill" :class="{ 'pill-success': state.connected }">{{ state.connected===null?'正在确认服务状态':state.connected?'✓ 本地服务已连接':'○ 等待本地服务' }}</span>
          <span class="pill" :class="{ 'pill-success': state.logged_in }">{{ state.logged_in===null?'登录状态待确认':state.logged_in?'✓ 小红书已登录':'○ 等待登录' }}</span>
          <span class="pill" :class="{ 'pill-success': state.model_configured, 'pill-warning': state.model_configured === false }">{{ state.model_configured===null?'模型状态待确认':state.model_configured?'✓ 模型已配置':'○ 模型尚未配置' }}</span>
        </div>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <div v-if="!state.logged_in && (loading || image || expired)" class="qr" aria-live="polite">
          <p v-if="loading">正在获取登录二维码……</p>
          <template v-else-if="image">
            <img :src="image" alt="小红书登录二维码" @error="invalidImage" />
            <p>等待手机确认。若二维码失效，请点击下方按钮刷新。</p>
          </template>
          <p v-else>本次扫码等待已结束，请重新获取二维码。</p>
        </div>
        <p v-if="state.logged_in" class="success">小红书已确认登录。</p>
        <div class="actions">
          <button v-if="state.connected && state.logged_in === false" class="btn-primary" :disabled="checking || loading" @click="getQr">{{ loading ? '正在获取……' : image ? '刷新二维码' : '获取登录二维码' }}</button>
          <button class="btn-secondary" :disabled="checking || loading" @click="check">{{ checking?'正在检查……':'检查连接状态' }}</button>
          <button v-if="state.logged_in" class="btn-primary" @click="router.push('/recommendations')">前往挑选地点 →</button>
        </div>
        <div v-if="state.model_configured===false" class="model-note">
          <strong>还需配置模型，才能自动总结推荐与避雷</strong>
          <p>在 backend/.env 填写 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL_ID，然后重启后端。密钥无需填写到此页面或聊天中。</p>
        </div>
        <small>请勿分享登录二维码。若小红书要求额外验证，请按官方提示操作，旅绘不会弹出登录网页或自动发送短信。</small>
      </template>
    </section>
  </main>
</template>
<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import api, { XHS_ENABLED } from '@/services/api';

const router = useRouter();
type State = { connected: boolean|null; logged_in: boolean|null; model_configured: boolean|null };
const unknown: State = { connected:null, logged_in:null, model_configured:null };
const state = ref<State>({...unknown});
const error = ref('');
const checking = ref(false);
const loading = ref(false);
const image = ref('');
const expired = ref(false);
const controller = new AbortController();
let poll: number | undefined;
let expiry: number | undefined;

function clearQr() {
  window.clearInterval(poll);
  window.clearTimeout(expiry);
  image.value = '';
  expired.value = false;
}

function invalidImage() {
  clearQr();
  error.value = '二维码加载失败，请稍后重新获取。';
}

async function getQr() {
  if (loading.value || checking.value) return;
  clearQr();
  loading.value = true;
  error.value = '';
  try {
    const {data} = await api.post('/api/xiaohongshu/qrcode', {}, {signal: controller.signal});
    if (controller.signal.aborted) return;
    if (data.logged_in) {
      state.value.logged_in = true;
      return;
    }
    if (!/^data:image\/(png|jpeg|webp|gif);base64,/i.test(data.image)) return invalidImage();
    image.value = data.image;
    poll = window.setInterval(check, 4000);
    const duration = /^(?:(\d+)m)?(\d+)s$/.exec(data.timeout);
    const seconds = duration ? Number(duration[1] || 0) * 60 + Number(duration[2]) : 240;
    expiry = window.setTimeout(() => {
      clearQr();
      expired.value = true;
      void check();
    }, seconds * 1000);
  } catch (e:any) {
    error.value = e.response?.data?.detail || '无法获取二维码，请检查本机小红书服务。';
  } finally {
    loading.value = false;
  }
}

async function check() {
  if (checking.value || loading.value) return;
  checking.value = true;
  error.value = '';
  try {
    const {data} = await api.get('/api/xiaohongshu/status', {
      signal: controller.signal,
      params: image.value ? {scanning: true} : undefined,
    });
    state.value = data;
    if (data.logged_in || data.scan_ended) clearQr();
    error.value = data.message || '';
  } catch {
    state.value = {...unknown};
    error.value = '旅行助手后端未返回状态，请检查后端连接。';
  } finally {
    checking.value = false;
  }
}

onMounted(() => { if (XHS_ENABLED) void check(); });
onUnmounted(() => {
  controller.abort();
  clearQr();
});
</script>
<style scoped>
.connect-page { max-width: 760px; margin: auto; padding: 24px 16px 64px; }
.back { margin-bottom: 16px; }
.setup h2 { font-size: 18px; }
.setup ol { text-align: left; line-height: 1.8; padding-left: 22px; margin: 20px auto; max-width: 590px; }
.setup code { overflow-wrap: anywhere; }
.surface-panel { padding: 24px; text-align: center; }
h1 { margin: 0 0 12px; }
p { margin: 0; color: var(--text-secondary); }
.states, .actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-block: 20px; }
.qr { display: grid; place-items: center; padding: 16px; background: var(--bg-subtle); border-radius: var(--radius-card); }
.qr img { width: min(224px, 100%); aspect-ratio: 1; object-fit: contain; box-sizing: border-box; padding: 14px; background: white; border-radius: 12px; margin-bottom: 12px; }
.success, .error, .model-note { padding: 12px 16px; border-radius: var(--radius-card); }
.success { background: var(--status-success-bg); color: var(--status-success); }
.error { background: var(--status-danger-bg); color: #B91C1C; }
.model-note { border: 1px solid var(--status-warning-border); background: var(--status-warning-bg); color: var(--status-warning); text-align: left; }
.model-note p { margin-top: 4px; }
small { display: block; margin-top: 20px; color: var(--text-muted); }
</style>

