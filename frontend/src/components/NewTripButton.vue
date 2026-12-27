<template>
  <button type="button" class="btn-secondary" @click="open = true">＋ 新建行程</button>
  <a-modal v-model:open="open" title="新建行程？" ok-text="清除并新建" cancel-text="取消" @ok="reset">
    将清除本机当前行程、历史版本、已选地点和旅行设置。此操作无法撤销。
  </a-modal>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import { tripStorage } from '@/services/tripStorage';
import { useRouter } from 'vue-router';
const router = useRouter();
const open = ref(false);
function reset() {
  tripStorage.clearTrip();
  window.location.replace(router.resolve('/').href);
}
</script>
