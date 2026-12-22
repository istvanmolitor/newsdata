<script setup>
import { onMounted, ref, watch } from 'vue'
import { api, formatDate } from '../api'

// host megadásával egy domain csatornái (felvétellel), nélküle az összes csatorna
const props = defineProps({ host: { type: String, default: null } })
const emit = defineEmits(['imported'])

const feeds = ref([])
const loading = ref(true)
const error = ref('')

const newUrl = ref('')
const saving = ref(false)
const download = ref(false)
const busy = ref(null) // a lekérés alatt álló csatorna id-je, vagy 'all'
const confirmDelete = ref(null)
const message = ref(null)

async function load() {
  loading.value = true
  error.value = ''
  try {
    feeds.value = await api.listFeeds(props.host)
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function addFeed() {
  if (!newUrl.value.trim()) return
  saving.value = true
  message.value = null
  try {
    const f = await api.createFeed(props.host, newUrl.value.trim())
    message.value = f.created
      ? { type: 'ok', text: `Regisztrálva: ${f.url}` }
      : { type: 'info', text: `Már szerepel (${f.domain}): ${f.url}` }
    newUrl.value = ''
    await load()
  } catch (e) {
    message.value = { type: 'error', text: e.message }
  } finally {
    saving.value = false
  }
}

async function runFetch(feedId) {
  busy.value = feedId ?? 'all'
  message.value = null
  try {
    const r = feedId ? await api.fetchFeed(feedId, download.value) : await api.fetchFeeds(props.host, download.value)
    const errors = r.feeds.filter((f) => f.error).length
    const found = r.feeds.reduce((n, f) => n + f.found, 0)
    let text = `${r.feeds.length} csatorna: ${found} link, ebből ${r.added} új.`
    if (r.download_started) text += ' A letöltés a háttérben elindult.'
    if (errors) text += ` ${errors} csatorna lekérése sikertelen.`
    message.value = { type: errors ? 'error' : 'ok', text }
    await load()
    if (r.added) emit('imported')
  } catch (e) {
    message.value = { type: 'error', text: e.message }
  } finally {
    busy.value = null
  }
}

async function remove(feed) {
  if (confirmDelete.value !== feed.id) {
    confirmDelete.value = feed.id
    return
  }
  confirmDelete.value = null
  try {
    await api.deleteFeed(feed.id)
    await load()
  } catch (e) {
    message.value = { type: 'error', text: e.message }
  }
}

watch(() => props.host, load)
onMounted(load)
</script>

<template>
  <section class="card">
    <div class="toolbar">
      <h2 class="grow">RSS csatornák</h2>
      <label class="checkbox">
        <input type="checkbox" v-model="download" />
        Új linkek letöltése azonnal
      </label>
      <button :disabled="busy !== null || !feeds.length" @click="runFetch(null)">
        {{ busy === 'all' ? 'Lekérés…' : 'Mind lekérése' }}
      </button>
    </div>

    <form v-if="host" class="inline-form" @submit.prevent="addFeed">
      <input v-model="newUrl" placeholder="https://.../rss" :disabled="saving" />
      <button type="submit" :disabled="saving || !newUrl.trim()">Regisztrálás</button>
    </form>

    <p v-if="message" class="message" :class="`message-${message.type}`">{{ message.text }}</p>
    <p v-if="error" class="message message-error">{{ error }}</p>
    <p v-else-if="loading" class="muted">Betöltés…</p>
    <p v-else-if="!feeds.length" class="muted">Még nincs regisztrált csatorna.</p>
    <table v-else class="feeds">
      <thead>
        <tr>
          <th>Csatorna</th>
          <th v-if="!host">Domain</th>
          <th class="num">Link</th>
          <th class="num">Új</th>
          <th>Utolsó lekérés</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="f in feeds" :key="f.id">
          <td class="url">
            <div v-if="f.title"><strong>{{ f.title }}</strong></div>
            <a :href="f.url" target="_blank" rel="noopener noreferrer">{{ f.url }}</a>
            <div v-if="f.last_error" class="error-text">{{ f.last_error }}</div>
          </td>
          <td v-if="!host">
            <RouterLink :to="{ name: 'domain', params: { host: f.domain } }">{{ f.domain }}</RouterLink>
          </td>
          <td class="num">{{ f.last_item_count ?? '–' }}</td>
          <td class="num ok">{{ f.last_added ?? '–' }}</td>
          <td class="nowrap">{{ formatDate(f.last_fetched_at) }}</td>
          <td class="actions">
            <button class="secondary" :disabled="busy !== null" @click="runFetch(f.id)">
              {{ busy === f.id ? 'Lekérés…' : 'Lekérés' }}
            </button>
            <button
              class="secondary danger"
              @click="remove(f)"
              @blur="confirmDelete = null"
            >
              {{ confirmDelete === f.id ? 'Biztos?' : 'Törlés' }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>
