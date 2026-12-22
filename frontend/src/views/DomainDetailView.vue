<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, formatDate } from '../api'
import ConfirmModal from '../components/ConfirmModal.vue'
import FeedsCard from '../components/FeedsCard.vue'
import StatusBadge from '../components/StatusBadge.vue'

const props = defineProps({ host: { type: String, required: true } })

const PAGE_SIZE = 50
const domain = ref(null)
const links = ref({ items: [], total: 0 })
const status = ref('')
const type = ref('')
const TYPES = { article: 'cikk', page: 'oldal', rss: 'RSS', sitemap: 'sitemap', robotstxt: 'robots.txt', 'person-wiki': 'személy (wiki)' }
const parsing = ref(false)
const parseMessage = ref('')
const offset = ref(0)
const error = ref('')
const loading = ref(false)
const router = useRouter()
const showDelete = ref(false)
const deleting = ref(false)
const deleteError = ref('')

const page = computed(() => Math.floor(offset.value / PAGE_SIZE) + 1)
const pages = computed(() => Math.max(1, Math.ceil(links.value.total / PAGE_SIZE)))

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [d, l] = await Promise.all([
      api.getDomain(props.host),
      api.listLinks(props.host, {
        status: status.value,
        type: type.value,
        limit: PAGE_SIZE,
        offset: offset.value,
      }),
    ])
    domain.value = d
    links.value = l
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function parseArticles() {
  parsing.value = true
  parseMessage.value = ''
  try {
    const r = await api.parseDomainArticles(props.host)
    parseMessage.value = `Feldolgozva: ${r.parsed} cikk, ${r.skipped} nem cikk, ${r.failed} hibás`
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    parsing.value = false
  }
}

function openDelete() {
  deleteError.value = ''
  showDelete.value = true
}

async function removeDomain() {
  deleting.value = true
  deleteError.value = ''
  try {
    await api.deleteDomain(props.host)
    showDelete.value = false
    router.push('/')
  } catch (e) {
    deleteError.value = e.message
  } finally {
    deleting.value = false
  }
}

watch([status, type], () => {
  offset.value = 0
})
watch(() => [props.host, status.value, type.value, offset.value], load, { immediate: true })
</script>

<template>
  <p><RouterLink to="/">← Domainek</RouterLink></p>
  <div class="title-row">
    <h1>{{ host }}</h1>
    <button v-if="domain" class="secondary danger" @click="openDelete">Domain törlése</button>
  </div>

  <p v-if="error" class="message message-error">{{ error }}</p>

  <template v-if="domain">
    <div class="stats">
      <div class="stat"><span>{{ domain.total }}</span>összes</div>
      <div class="stat ok"><span>{{ domain.downloaded }}</span>letöltve</div>
      <div class="stat warn"><span>{{ domain.pending }}</span>várakozik</div>
      <div class="stat err"><span>{{ domain.failed }}</span>sikertelen</div>
      <RouterLink class="stat" :to="{ name: 'articles', query: { domain: host } }">
        <span>{{ domain.articles }}</span>cikk →
      </RouterLink>
    </div>

    <div class="toolbar">
      <button class="secondary" :disabled="parsing" @click="parseArticles">
        {{ parsing ? 'Feldolgozás…' : 'Letöltött cikkek feldolgozása' }}
      </button>
      <span v-if="parseMessage" class="muted small">{{ parseMessage }}</span>
    </div>

    <FeedsCard :host="host" @imported="load" />

    <ConfirmModal
      :open="showDelete"
      title="Domain törlése"
      confirm-label="Végleges törlés"
      :busy="deleting"
      :error="deleteError"
      @confirm="removeDomain"
      @cancel="showDelete = false"
    >
      <p>Biztosan törlöd a(z) <strong>{{ host }}</strong> domaint?</p>
      <p>Vele együtt törlődik:</p>
      <ul>
        <li>{{ domain.total }} link ({{ domain.downloaded }} letöltve)</li>
        <li>a domain összes RSS csatornája</li>
        <li>a letöltött HTML fájlok (<code>data/html/{{ domain.slug }}</code>)</li>
      </ul>
      <p class="muted">Ez a művelet nem vonható vissza.</p>
    </ConfirmModal>

    <section class="card">
      <div class="toolbar">
        <label>
          Állapot:
          <select v-model="status">
            <option value="">mind</option>
            <option value="downloaded">letöltve</option>
            <option value="pending">várakozik</option>
            <option value="failed">sikertelen</option>
          </select>
        </label>
        <label>
          Típus:
          <select v-model="type">
            <option value="">mind</option>
            <option v-for="(label, value) in TYPES" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <button class="secondary" @click="load" :disabled="loading">Frissítés</button>
      </div>

      <p v-if="!links.items.length" class="muted">Nincs találat.</p>
      <table v-else>
        <thead>
          <tr>
            <th>URL</th>
            <th>Típus</th>
            <th>Állapot</th>
            <th class="num">Próba</th>
            <th>Letöltve</th>
            <th>Felvéve</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="l in links.items" :key="l.id">
            <td class="url">
              <a :href="l.url" target="_blank" rel="noopener noreferrer">{{ l.url }}</a>
              <div v-if="l.last_error" class="error-text">{{ l.last_error }}</div>
              <RouterLink v-if="l.article_id" :to="{ name: 'article', params: { id: l.article_id } }" class="small">
                cikk megnyitása →
              </RouterLink>
            </td>
            <td><span class="badge" :class="`type-${l.type}`">{{ TYPES[l.type] ?? l.type }}</span></td>
            <td><StatusBadge :status="l.status" /></td>
            <td class="num">{{ l.attempts }}</td>
            <td class="nowrap">{{ formatDate(l.downloaded_at) }}</td>
            <td class="nowrap">{{ formatDate(l.created_at) }}</td>
          </tr>
        </tbody>
      </table>

      <div v-if="pages > 1" class="pager">
        <button class="secondary" :disabled="offset === 0" @click="offset -= PAGE_SIZE">← Előző</button>
        <span>{{ page }} / {{ pages }}</span>
        <button class="secondary" :disabled="page >= pages" @click="offset += PAGE_SIZE">Következő →</button>
      </div>
    </section>
  </template>
</template>
