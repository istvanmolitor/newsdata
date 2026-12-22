<script setup>
import { computed, ref } from 'vue'
import { api } from '../api'
import StatusBadge from '../components/StatusBadge.vue'

const text = ref('')
const download = ref(true)
const sending = ref(false)
const error = ref('')
const result = ref(null)

const urls = computed(() =>
  text.value
    .split(/\s+/)
    .map((u) => u.trim())
    .filter(Boolean),
)

async function submit() {
  if (!urls.value.length) return
  sending.value = true
  error.value = ''
  result.value = null
  try {
    result.value = await api.addLinks(urls.value, download.value)
    // Az érvénytelen linkek maradnak a mezőben, hogy javítani lehessen őket
    text.value = result.value.results
      .filter((r) => r.status === 'invalid')
      .map((r) => r.url)
      .join('\n')
  } catch (e) {
    error.value = e.message
  } finally {
    sending.value = false
  }
}
</script>

<template>
  <h1>Linkek beküldése</h1>

  <section class="card">
    <form @submit.prevent="submit">
      <label for="urls">Linkek (soronként egy)</label>
      <textarea
        id="urls"
        v-model="text"
        rows="10"
        placeholder="https://index.hu/belfold/...&#10;https://telex.hu/..."
        :disabled="sending"
      ></textarea>
      <div class="toolbar">
        <label class="checkbox">
          <input type="checkbox" v-model="download" :disabled="sending" />
          Új linkek letöltése azonnal
        </label>
        <span class="muted">{{ urls.length }} link</span>
        <button type="submit" :disabled="sending || !urls.length">
          {{ sending ? 'Küldés…' : 'Beküldés' }}
        </button>
      </div>
    </form>
    <p class="muted small">Az új domainek automatikusan létrejönnek.</p>
    <p v-if="error" class="message message-error">{{ error }}</p>
  </section>

  <section v-if="result" class="card">
    <h2>Eredmény</h2>
    <p>
      <strong>{{ result.added }}</strong> új,
      <strong>{{ result.existing }}</strong> már szerepelt,
      <strong>{{ result.invalid }}</strong> érvénytelen.
      <span v-if="result.download_started">A letöltés a háttérben elindult.</span>
    </p>
    <table>
      <thead>
        <tr>
          <th>URL</th>
          <th>Domain</th>
          <th>Eredmény</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in result.results" :key="r.url">
          <td class="url">
            {{ r.url }}
            <div v-if="r.error" class="error-text">{{ r.error }}</div>
          </td>
          <td>
            <RouterLink v-if="r.domain" :to="{ name: 'domain', params: { host: r.domain } }">{{ r.domain }}</RouterLink>
          </td>
          <td><StatusBadge :status="r.status" /></td>
        </tr>
      </tbody>
    </table>
  </section>
</template>
