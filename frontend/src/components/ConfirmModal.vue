<script setup>
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, required: true },
  confirmLabel: { type: String, default: 'Törlés' },
  busyLabel: { type: String, default: 'Törlés…' },
  busy: { type: Boolean, default: false },
  error: { type: String, default: '' },
})
const emit = defineEmits(['confirm', 'cancel'])

const cancelButton = ref(null)

function cancel() {
  if (!props.busy) emit('cancel')
}

function onKeydown(e) {
  if (e.key === 'Escape') cancel()
}

watch(
  () => props.open,
  async (open) => {
    if (open) {
      document.addEventListener('keydown', onKeydown)
      await nextTick()
      cancelButton.value?.focus()
    } else {
      document.removeEventListener('keydown', onKeydown)
    }
  },
)
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal-backdrop" @click.self="cancel">
      <div class="modal" role="dialog" aria-modal="true" :aria-label="title">
        <h2>{{ title }}</h2>
        <div class="modal-body"><slot /></div>
        <p v-if="error" class="message message-error">{{ error }}</p>
        <div class="modal-actions">
          <button ref="cancelButton" class="secondary" :disabled="busy" @click="cancel">Mégse</button>
          <button class="danger-solid" :disabled="busy" @click="emit('confirm')">
            {{ busy ? busyLabel : confirmLabel }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
