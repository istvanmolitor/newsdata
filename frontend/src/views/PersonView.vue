<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, displayUrl, formatDate } from '../api'

const PAGE_SIZE = 20
const props = defineProps({ id: { type: String, required: true } })
const route = useRoute()
const router = useRouter()

const person = ref(null)
const articles = ref({ items: [], total: 0 })
const error = ref('')
const loading = ref(false)
const editing = ref(false)
const saving = ref(false)
const wikiInput = ref('')
const searching = ref(false)
const WIKI_STATUS = {
  found: 'megtalálva',
  not_found: 'nincs ilyen című szócikk',
  disambiguation: 'egyértelműsítő lap, add meg kézzel',
  not_person: 'a szócikk nem személyről szól',
}

const page = computed(() => Math.max(1, parseInt(route.query.page, 10) || 1))
const pages = computed(() => Math.max(1, Math.ceil(articles.value.total / PAGE_SIZE)))

function setPage(n) {
  const query = { ...route.query, page: n }
  if (n === 1) delete query.page
  router.push({ query })
}

async function loadPerson() {
  error.value = ''
  editing.value = false
  try {
    person.value = await api.getPerson(props.id)
  } catch (e) {
    error.value = e.message
  }
}

async function loadArticles() {
  loading.value = true
  try {
    articles.value = await api.listArticles({
      person: props.id,
      limit: PAGE_SIZE,
      offset: (page.value - 1) * PAGE_SIZE,
    })
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

function startEdit() {
  wikiInput.value = person.value.wikipedia_url ?? ''
  editing.value = true
}

async function save() {
  saving.value = true
  error.value = ''
  try {
    person.value = await api.updatePerson(person.value.id, { wikipedia_url: wikiInput.value.trim() || null })
    editing.value = false
  } catch (e) {
    error.value = e.message
  } finally {
    saving.value = false
  }
}

async function searchWikipedia() {
  searching.value = true
  error.value = ''
  try {
    person.value = await api.linkPersonWikipedia(person.value.id)
  } catch (e) {
    error.value = e.message
  } finally {
    searching.value = false
  }
}

function back() {
  // Ha a listáról jöttünk, oda lépünk vissza (megmarad a lapozás és a keresés)
  if (window.history.state?.back) router.back()
  else router.push({ name: 'persons' })
}

watch(() => props.id, loadPerson, { immediate: true })
watch(() => [props.id, page.value], loadArticles, { immediate: true })
</script>

<template>
  <p><a href="#" @click.prevent="back">← Személyek</a></p>

  <p v-if="error" class="message message-error">{{ error }}</p>

  <section v-if="person" class="card">
    <img v-if="person.image_id" :src="api.personImageUrl(person.image_id)" :alt="person.name" class="person-photo" />
    <h1>{{ person.name }}</h1>
    <dl class="article-info">
      <dt>Wikipédia</dt>
      <dd class="url">
        <form v-if="editing" class="toolbar" @submit.prevent="save">
          <input
            v-model="wikiInput"
            class="grow"
            type="url"
            :placeholder="`https://hu.wikipedia.org/wiki/${person.name.replaceAll(' ', '_')}`"
          />
          <button type="submit" :disabled="saving">{{ saving ? 'Mentés…' : 'Mentés' }}</button>
          <button type="button" class="secondary" @click="editing = false">Mégse</button>
        </form>
        <template v-else>
          <a v-if="person.wikipedia_url" :href="person.wikipedia_url" target="_blank" rel="noopener noreferrer">
            {{ displayUrl(person.wikipedia_url) }}
          </a>
          <span v-else class="muted">nincs megadva</span>
          <a href="#" class="small" style="margin-left: 0.75rem" @click.prevent="startEdit">szerkesztés</a>
          <a href="#" class="small" style="margin-left: 0.75rem" @click.prevent="searching || searchWikipedia()">
            {{ searching ? 'keresés…' : person.wikipedia_url ? 'szócikk és kép frissítése' : 'keresés a Wikipédián' }}
          </a>
          <div v-if="person.wiki_status" class="muted small">
            {{ WIKI_STATUS[person.wiki_status] }}, {{ formatDate(person.wiki_checked_at) }}
          </div>
        </template>
      </dd>
      <dt>Cikkek</dt>
      <dd>{{ person.article_count }}</dd>
      <dt>Említések</dt>
      <dd>{{ person.mention_count }}</dd>
      <dt>Felvéve</dt>
      <dd>{{ formatDate(person.created_at) }}</dd>
    </dl>
  </section>

  <section v-if="person" class="card">
    <h2>Cikkek ({{ articles.total }})</h2>
    <p v-if="!articles.items.length && !loading" class="muted">Nincs cikk.</p>
    <ul v-else class="article-list">
      <li v-for="a in articles.items" :key="a.id">
        <RouterLink :to="{ name: 'article', params: { id: a.id } }" class="thumb">
          <img v-if="a.image_url" :src="a.image_url" alt="" loading="lazy" referrerpolicy="no-referrer" />
        </RouterLink>
        <div>
          <RouterLink :to="{ name: 'article', params: { id: a.id } }" class="article-title">{{ a.title }}</RouterLink>
          <p v-if="a.lead" class="lead-clamp">{{ a.lead }}</p>
          <p class="meta">
            <span>{{ a.domain }}</span>
            <span v-if="a.section">{{ a.section }}</span>
            <span>{{ formatDate(a.published_at) }}</span>
          </p>
        </div>
      </li>
    </ul>

    <div v-if="pages > 1" class="pager">
      <button class="secondary" :disabled="page <= 1" @click="setPage(page - 1)">← Előző</button>
      <span>{{ page }} / {{ pages }}</span>
      <button class="secondary" :disabled="page >= pages" @click="setPage(page + 1)">Következő →</button>
    </div>
  </section>
</template>
