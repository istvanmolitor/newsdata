<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, formatDate } from '../api'

const PAGE_SIZE = 20
const route = useRoute()
const router = useRouter()

const domains = ref([])
const articles = ref({ items: [], total: 0 })
const error = ref('')
const loading = ref(false)
const search = ref(route.query.q ?? '')

// A szűrők és az oldalszám az URL-ben vannak, így a cikkből visszalépve ugyanide jutunk
const domain = computed(() => route.query.domain ?? '')
const q = computed(() => route.query.q ?? '')
const page = computed(() => Math.max(1, parseInt(route.query.page, 10) || 1))
const pages = computed(() => Math.max(1, Math.ceil(articles.value.total / PAGE_SIZE)))

function setQuery(changes) {
  const query = { ...route.query, ...changes }
  for (const key of Object.keys(query)) {
    if (query[key] === '' || query[key] == null || (key === 'page' && query[key] === 1)) delete query[key]
  }
  router.push({ query })
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const params = { domain: domain.value, q: q.value, limit: PAGE_SIZE, offset: (page.value - 1) * PAGE_SIZE }
    // Szöveges keresésnél az Elasticsearch a cím, a lead és a szöveg alapján, relevancia szerint rendez
    articles.value = q.value ? await api.searchArticles(params) : await api.listArticles(params)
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

watch(() => [domain.value, q.value, page.value], load, { immediate: true })
watch(q, (value) => {
  search.value = value
})
</script>

<template>
  <h1>Cikkek</h1>

  <section class="card">
    <form class="toolbar" @submit.prevent="setQuery({ q: search.trim(), page: 1 })">
      <label>
        Domain:
        <select :value="domain" @change="setQuery({ domain: $event.target.value, page: 1 })">
          <option value="">mind</option>
          <option v-for="d in domains" :key="d.id" :value="d.domain">{{ d.domain }} ({{ d.articles }})</option>
        </select>
      </label>
      <input v-model="search" class="grow" type="search" placeholder="Keresés a cikkekben (cím, lead, szöveg)" />
      <button type="submit" :disabled="loading">Keresés</button>
    </form>

    <p v-if="error" class="message message-error">{{ error }}</p>
    <p class="muted small">{{ articles.total }} cikk</p>

    <p v-if="!articles.items.length && !loading" class="muted">Nincs találat.</p>
    <ul v-else class="article-list">
      <li v-for="a in articles.items" :key="a.id">
        <RouterLink :to="{ name: 'article', params: { id: a.id } }" class="thumb">
          <img v-if="a.image_url" :src="a.image_url" alt="" loading="lazy" referrerpolicy="no-referrer" />
        </RouterLink>
        <div>
          <!-- A kiemelt részletek HTML-kódoltak (encoder: html), csak a <mark> jelölés HTML bennük -->
          <RouterLink v-if="a.highlight?.title" :to="{ name: 'article', params: { id: a.id } }" class="article-title" v-html="a.highlight.title[0]" />
          <RouterLink v-else :to="{ name: 'article', params: { id: a.id } }" class="article-title">{{ a.title }}</RouterLink>
          <p v-if="a.highlight?.content || a.highlight?.lead" class="lead-clamp" v-html="(a.highlight.content ?? a.highlight.lead).join(' … ')" />
          <p v-else-if="a.lead" class="lead-clamp">{{ a.lead }}</p>
          <p class="meta">
            <span>{{ a.domain }}</span>
            <span v-if="a.section">{{ a.section }}</span>
            <span v-if="a.authors.length">{{ a.authors.join(', ') }}</span>
            <span>{{ formatDate(a.published_at) }}</span>
          </p>
        </div>
      </li>
    </ul>

    <div v-if="pages > 1" class="pager">
      <button class="secondary" :disabled="page <= 1" @click="setQuery({ page: page - 1 })">← Előző</button>
      <span>{{ page }} / {{ pages }}</span>
      <button class="secondary" :disabled="page >= pages" @click="setQuery({ page: page + 1 })">Következő →</button>
    </div>
  </section>
</template>
