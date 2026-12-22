<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, displayUrl } from '../api'

const PAGE_SIZE = 50
const WIKI_STATUS = { not_found: 'nincs szócikk', disambiguation: 'egyértelműsítő lap', not_person: 'nem személy' }
const route = useRoute()
const router = useRouter()

const persons = ref({ items: [], total: 0 })
const error = ref('')
const loading = ref(false)
const search = ref(route.query.q ?? '')

// A keresés és az oldalszám az URL-ben van, így a személyből visszalépve ugyanide jutunk
const q = computed(() => route.query.q ?? '')
const page = computed(() => Math.max(1, parseInt(route.query.page, 10) || 1))
const pages = computed(() => Math.max(1, Math.ceil(persons.value.total / PAGE_SIZE)))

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
    persons.value = await api.listPersons({ q: q.value, limit: PAGE_SIZE, offset: (page.value - 1) * PAGE_SIZE })
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

watch(() => [q.value, page.value], load, { immediate: true })
watch(q, (value) => {
  search.value = value
})
</script>

<template>
  <h1>Személyek</h1>

  <section class="card">
    <form class="toolbar" @submit.prevent="setQuery({ q: search.trim(), page: 1 })">
      <input v-model="search" class="grow" type="search" placeholder="Keresés a névben" />
      <button type="submit" :disabled="loading">Keresés</button>
    </form>

    <p v-if="error" class="message message-error">{{ error }}</p>
    <p class="muted small">{{ persons.total }} személy</p>

    <p v-if="!persons.items.length && !loading" class="muted">
      Nincs találat. A személyeket az elemzett cikkekből a <code>make persons</code> gyűjti ki,
      a Wikipédia-szócikküket a <code>make wiki</code> keresi meg.
    </p>
    <table v-else>
      <thead>
        <tr>
          <th>Név</th>
          <th>Wikipédia</th>
          <th class="num">Cikkek</th>
          <th class="num">Említések</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="p in persons.items" :key="p.id">
          <td>
            <img v-if="p.image_id" :src="api.personImageUrl(p.image_id)" alt="" class="person-thumb" loading="lazy" />
            <RouterLink :to="{ name: 'person', params: { id: p.id } }">{{ p.name }}</RouterLink>
          </td>
          <td class="url">
            <a v-if="p.wikipedia_url" :href="p.wikipedia_url" target="_blank" rel="noopener noreferrer">
              {{ displayUrl(p.wikipedia_url) }}
            </a>
            <span v-else class="muted">{{ WIKI_STATUS[p.wiki_status] ?? '–' }}</span>
          </td>
          <td class="num">{{ p.article_count }}</td>
          <td class="num">{{ p.mention_count }}</td>
        </tr>
      </tbody>
    </table>

    <div v-if="pages > 1" class="pager">
      <button class="secondary" :disabled="page <= 1" @click="setQuery({ page: page - 1 })">← Előző</button>
      <span>{{ page }} / {{ pages }}</span>
      <button class="secondary" :disabled="page >= pages" @click="setQuery({ page: page + 1 })">Következő →</button>
    </div>
  </section>
</template>
