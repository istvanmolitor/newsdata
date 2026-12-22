<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, formatDate } from '../api'

const PAGE_SIZE = 24
const FACE_FILTERS = [
  { value: '', label: 'mind' },
  { value: 'yes', label: 'van rajta arc' },
  { value: 'no', label: 'nincs rajta arc' },
  { value: 'unchecked', label: 'még nem vizsgált' },
  { value: 'error', label: 'hibás vizsgálat' },
]
const MAX_FACES_SHOWN = 4

const route = useRoute()
const router = useRouter()

const domains = ref([])
const images = ref({ items: [], total: 0 })
const error = ref('')
const loading = ref(false)
const search = ref(route.query.q ?? '')

// A szűrők és az oldalszám az URL-ben vannak, így a cikkből visszalépve ugyanide jutunk
const domain = computed(() => route.query.domain ?? '')
const q = computed(() => route.query.q ?? '')
const face = computed(() => route.query.face ?? '')
const page = computed(() => Math.max(1, parseInt(route.query.page, 10) || 1))
const pages = computed(() => Math.max(1, Math.ceil(images.value.total / PAGE_SIZE)))

function setQuery(changes) {
  const query = { ...route.query, ...changes }
  for (const key of Object.keys(query)) {
    if (query[key] === '' || query[key] == null || (key === 'page' && query[key] === 1)) delete query[key]
  }
  router.push({ query })
}

function faceBadge(img) {
  if (img.face_error) return { cls: 'face-error', text: 'hiba', title: img.face_error }
  if (img.has_face) return { cls: 'face-yes', text: `${img.face_ids.length} arc`, title: '' }
  if (img.has_face === false) return { cls: 'face-no', text: 'nincs arc', title: '' }
  return null
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    images.value = await api.listImages({
      domain: domain.value,
      q: q.value,
      face: face.value,
      limit: PAGE_SIZE,
      offset: (page.value - 1) * PAGE_SIZE,
    })
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  try {
    domains.value = await api.listDomains()
  } catch (e) {
    error.value = e.message
  }
})

watch(() => [domain.value, q.value, face.value, page.value], load, { immediate: true })
watch(q, (value) => {
  search.value = value
})
</script>

<template>
  <h1>Képek</h1>

  <section class="card">
    <form class="toolbar" @submit.prevent="setQuery({ q: search.trim(), page: 1 })">
      <label>
        Domain:
        <select :value="domain" @change="setQuery({ domain: $event.target.value, page: 1 })">
          <option value="">mind</option>
          <option v-for="d in domains" :key="d.id" :value="d.domain">{{ d.domain }}</option>
        </select>
      </label>
      <label>
        Arc:
        <select :value="face" @change="setQuery({ face: $event.target.value, page: 1 })">
          <option v-for="f in FACE_FILTERS" :key="f.value" :value="f.value">{{ f.label }}</option>
        </select>
      </label>
      <input
        v-model="search"
        class="grow"
        type="search"
        placeholder="Keresés a képaláírásban, az alt szövegben és a cikk címében"
      />
      <button type="submit" :disabled="loading">Keresés</button>
    </form>

    <p v-if="error" class="message message-error">{{ error }}</p>
    <p class="muted small">{{ images.total }} kép</p>

    <p v-if="!images.items.length && !loading" class="muted">Nincs találat.</p>
    <ul v-else class="image-cards">
      <li v-for="img in images.items" :key="img.id">
        <a :href="img.url" target="_blank" rel="noopener noreferrer" class="thumb">
          <img :src="img.url" :alt="img.alt ?? ''" loading="lazy" referrerpolicy="no-referrer" />
          <span v-if="img.is_main" class="badge">fő kép</span>
        </a>
        <div v-if="img.face_ids.length" class="face-strip">
          <img
            v-for="id in img.face_ids.slice(0, MAX_FACES_SHOWN)"
            :key="id"
            :src="api.faceUrl(id)"
            alt=""
            loading="lazy"
          />
          <span v-if="img.face_ids.length > MAX_FACES_SHOWN" class="muted small">
            +{{ img.face_ids.length - MAX_FACES_SHOWN }}
          </span>
        </div>
        <p v-if="img.caption || img.alt" class="caption">{{ img.caption || img.alt }}</p>
        <RouterLink :to="{ name: 'article', params: { id: img.article_id } }" class="article-link" :title="img.article_title">
          {{ img.article_title }}
        </RouterLink>
        <p class="meta">
          <span>{{ img.domain }}</span>
          <span>{{ formatDate(img.published_at) }}</span>
          <span v-if="faceBadge(img)" class="badge" :class="faceBadge(img).cls" :title="faceBadge(img).title">
            {{ faceBadge(img).text }}
          </span>
        </p>
      </li>
    </ul>

    <div v-if="pages > 1" class="pager">
      <button class="secondary" :disabled="page <= 1" @click="setQuery({ page: page - 1 })">← Előző</button>
      <span>{{ page }} / {{ pages }}</span>
      <button class="secondary" :disabled="page >= pages" @click="setQuery({ page: page + 1 })">Következő →</button>
    </div>
  </section>
</template>
