<script setup>
defineProps({ status: { type: String, required: true } })

const labels = {
  downloaded: 'letöltve',
  pending: 'várakozik',
  failed: 'sikertelen',
  added: 'új',
  existing: 'már szerepelt',
  invalid: 'érvénytelen',
}
</script>

<template>
  <span class="badge" :class="`badge-${status}`">{{ labels[status] ?? status }}</span>
</template>
