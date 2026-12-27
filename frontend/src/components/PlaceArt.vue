<template>
  <svg viewBox="0 0 160 100" fill="none" stroke="#236963" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <circle cx="81" cy="50" r="45" fill="#d5eee5" stroke="none"/>
    <circle cx="106" cy="28" r="13" fill="#ffc775" stroke="none"/>
    <path d="M16 83h128M28 90h25m49 0h24M20 32h21m-14-7h24"/>
    <g v-if="category==='美食'">
      <path d="M33 46h94q-8 34-47 34T33 46Z" fill="#fff6df"/>
      <path d="M60 82h40M38 57h84M81 45l40-30M99 45l34-22M55 38q-11-8 0-17m15 16q-10-8 0-17"/>
    </g>
    <g v-else-if="/乐园|环球|迪士尼|长隆|游乐/.test(name)">
      <circle cx="80" cy="44" r="31" fill="#fff6df"/>
      <path d="M49 44h62M80 13v62M58 22l44 44M58 66l44-44M61 83l19-39 19 39"/>
      <circle v-for="angle in 8" :key="angle" cx="80" cy="13" r="5" fill="#fc986a" :transform="`rotate(${angle*45} 80 44)`"/>
    </g>
    <g v-else-if="category==='活动'||/博物|展览|美术/.test(name)">
      <path d="M29 40l51-25 51 25Z" fill="#fc986a"/>
      <path d="M37 47h86M42 75h76M32 82h96M49 48v26m21-26v26m20-26v26m21-26v26" stroke-width="5"/>
    </g>
    <g v-else-if="category==='探索'||category==='地标'">
      <path d="M29 82V49l21-19 21 19v33m1 0V26h33v56m0 0V48h25v34" fill="#fff6df"/>
      <path d="M42 81V61h15v20m25-42h12m-12 12h12m-12 12h12m21-3h6m-6 10h6"/>
    </g>
    <g v-else>
      <path d="M20 82l42-60 42 60Z" fill="#83c6aa"/>
      <path d="M48 42l14-20 14 20-14-5Z" fill="#fff6df"/>
      <path d="M61 82l36-38 42 38Z" fill="#539f91"/>
      <path d="M95 82q-25-9 4-16" stroke="#fff6df" stroke-width="5"/>
    </g>
  </svg>
</template>
<script setup lang="ts">
defineProps<{name: string; category?: string}>()
</script>
<style scoped>
svg { width: 100%; height: 100%; max-height: 104px; min-height: 0; }
</style>
