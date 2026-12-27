<template>
  <div class="place-thumbnail">
    <img v-if="src && failedSrc !== src" :src="src" :alt="name" @error="failedSrc = src" />
    <PlaceArt v-else :name="name" :category="category" />
  </div>
</template>

<script setup lang="ts">
import PlaceArt from './PlaceArt.vue'
import { ref } from 'vue';

defineProps<{ name: string; category?: string; src?: string | null }>();
const failedSrc = ref<string | null>();
</script>

<style scoped>
.place-thumbnail {
  display: grid;
  place-items: center;
  align-self: start;
  aspect-ratio: 4 / 3;
  overflow: hidden;
  border-radius: var(--radius-thumbnail);
  background: var(--color-primary-soft);
  color: var(--color-primary-hover);
  font-size: 20px;
  font-weight: 600;
}

.place-thumbnail img { display: block; width: 100%; height: 100%; object-fit: cover; }
</style>
