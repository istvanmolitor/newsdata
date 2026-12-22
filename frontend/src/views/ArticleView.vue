<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, formatDate } from '../api'

const props = defineProps({ id: { type: String, required: true } })
const router = useRouter()

const article = ref(null)
const error = ref('')
const loading = ref(false)
const reparsing = ref(false)
const detecting = ref(false)
const analyzing = ref(false)
const similar = ref([])
const findingSimilar = ref(false)

const ENTITY_LABELS = { PER: 'Személyek', ORG: 'Szervezetek', LOC: 'Helyek', MISC: 'Egyéb' }

// Az entitások típusonként, szótári alak szerint összevonva, a gyakoribb elöl
const entityGroups = computed(() => {
  const groups = {}
  // Ha a személyeket már kigyűjtöttük (make persons), azokat linkként külön mutatjuk
  const hasPersons = (article.value?.persons.length ?? 0) > 0
  for (const e of article.value?.entities ?? []) {
    if (hasPersons && e.label === 'PER') continue
    const counts = (groups[e.label] ??= new Map())
    counts.set(e.lemma, (counts.get(e.lemma) ?? 0) + 1)
  }
  const order = Object.keys(ENTITY_LABELS)
  return Object.entries(groups)
    .sort(([a], [b]) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99))
    .map(([label, counts]) => ({
      label,
      name: ENTITY_LABELS[label] ?? label,
      items: [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'hu')),
    }))
})

const mainImage = computed(() => article.value?.images.find((i) => i.is_main))
const bodyImages = computed(() => article.value?.images.filter((i) => !i.is_main) ?? [])
const faces = computed(() => article.value?.images.flatMap((i) => i.faces) ?? [])
const unchecked = computed(() => article.value?.images.filter((i) => !i.faces_checked_at).length ?? 0)
const paragraphs = computed(() => (article.value?.content ?? '').split(/\n{2,}/).filter(Boolean))

async function load() {
  loading.value = true
  error.value = ''
  try {
    article.value = await api.getArticle(props.id)
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function loadSimilar() {
  try {
    similar.value = await api.similarArticles(props.id)
  } catch {
    similar.value = []
  }
}

async function findSimilar() {
  findingSimilar.value = true
  error.value = ''
  try {
    similar.value = await api.findSimilarArticles(article.value.id)
  } catch (e) {
    error.value = e.message
  } finally {
    findingSimilar.value = false
  }
}

async function reparse() {
  reparsing.value = true
  error.value = ''
  try {
    article.value = await api.parseLink(article.value.link_id)
  } catch (e) {
    error.value = e.message
  } finally {
    reparsing.value = false
  }
}

async function detectFaces() {
  detecting.value = true
  error.value = ''
  try {
    article.value = await api.detectFaces(article.value.id)
  } catch (e) {
    error.value = e.message
  } finally {
    detecting.value = false
  }
}

async function analyze() {
  analyzing.value = true
  error.value = ''
  try {
    article.value = await api.analyzeArticle(article.value.id)
  } catch (e) {
    error.value = e.message
  } finally {
    analyzing.value = false
  }
}

function back() {
  // Ha a listáról jöttünk, oda lépünk vissza (megmarad a lapozás és a szűrés)
  if (window.history.state?.back) router.back()
  else router.push({ name: 'articles' })
}

watch(
  () => props.id,
  () => {
    load()
    loadSimilar()
  },
  { immediate: true },
)
</script>

<template>
  <p><a href="#" @click.prevent="back">← Cikkek</a></p>

  <p v-if="error" class="message message-error">{{ error }}</p>
  <p v-if="loading && !article" class="muted">Betöltés…</p>

  <article v-if="article" class="card article-show">
    <p class="meta">
      <RouterLink :to="{ name: 'articles', query: { domain: article.domain } }">{{ article.domain }}</RouterLink>
      <span v-if="article.section">{{ article.section }}</span>
      <span>{{ formatDate(article.published_at) }}</span>
      <span v-if="article.modified_at && article.modified_at !== article.published_at">
        módosítva: {{ formatDate(article.modified_at) }}
      </span>
    </p>
    <h1>{{ article.title }}</h1>
    <p v-if="article.authors.length" class="muted">{{ article.authors.join(', ') }}</p>

    <figure v-if="mainImage" class="main-image">
      <img :src="mainImage.url" :alt="mainImage.alt ?? ''" referrerpolicy="no-referrer" />
      <figcaption v-if="mainImage.caption">{{ mainImage.caption }}</figcaption>
    </figure>

    <p v-if="article.lead" class="article-lead">{{ article.lead }}</p>

    <div class="article-body">
      <p v-for="(p, i) in paragraphs" :key="i">{{ p }}</p>
      <p v-if="!paragraphs.length" class="muted">A parser nem talált szöveget a cikkben.</p>
    </div>

    <section v-if="bodyImages.length">
      <h2>Képek ({{ bodyImages.length }})</h2>
      <div class="image-grid">
        <figure v-for="img in bodyImages" :key="img.url">
          <a :href="img.url" target="_blank" rel="noopener noreferrer">
            <img :src="img.url" :alt="img.alt ?? ''" loading="lazy" referrerpolicy="no-referrer" />
          </a>
          <figcaption v-if="img.caption || img.alt">{{ img.caption || img.alt }}</figcaption>
        </figure>
      </div>
    </section>

    <section v-if="faces.length">
      <h2>Arcok ({{ faces.length }})</h2>
      <div class="face-grid">
        <img
          v-for="f in faces"
          :key="f.id"
          :src="api.faceUrl(f.id)"
          :title="`magabiztosság: ${Math.round(f.score * 100)}%`"
          loading="lazy"
          alt=""
        />
      </div>
    </section>
    <p v-else-if="article.images.length && !unchecked" class="muted">A képeken nincs arc.</p>

    <section v-if="article.nlp_status === 'done'">
      <h2>Szövegelemzés</h2>
      <p class="muted small">
        {{ article.sentence_count }} mondat, {{ article.word_count }} szó, {{ article.entities.length }} entitás
      </p>
      <div v-if="article.persons.length" class="entity-group">
        <h3>Személyek</h3>
        <p class="tags">
          <RouterLink
            v-for="p in article.persons"
            :key="p.id"
            :to="{ name: 'person', params: { id: p.id } }"
            class="badge entity-PER"
          >
            {{ p.name }}<span v-if="p.mentions > 1" class="count">{{ p.mentions }}</span>
          </RouterLink>
        </p>
      </div>
      <div v-for="g in entityGroups" :key="g.label" class="entity-group">
        <h3>{{ g.name }}</h3>
        <p class="tags">
          <span v-for="[lemma, n] in g.items" :key="lemma" :class="['badge', `entity-${g.label}`]">
            {{ lemma }}<span v-if="n > 1" class="count">{{ n }}</span>
          </span>
        </p>
      </div>
      <p v-if="!entityGroups.length" class="muted">A szövegben nincs megnevezett entitás.</p>
    </section>
    <p v-else-if="article.nlp_status === 'error'" class="message message-error">
      Szövegelemzési hiba: {{ article.nlp_error }}
    </p>

    <section v-if="similar.length">
      <h2>Hasonló cikkek ({{ similar.length }})</h2>
      <ul class="similar-list">
        <li v-for="s in similar" :key="s.id">
          <RouterLink :to="{ name: 'article', params: { id: s.id } }">{{ s.title }}</RouterLink>
          <span class="meta">
            <span>{{ s.domain }}</span>
            <span>{{ formatDate(s.published_at) }}</span>
            <span title="Elasticsearch more_like_this pontszám">{{ Math.round(s.score) }}</span>
          </span>
        </li>
      </ul>
    </section>

    <p v-if="article.tags.length" class="tags">
      <span v-for="t in article.tags" :key="t" class="badge">{{ t }}</span>
    </p>

    <dl class="article-info">
      <dt>Eredeti</dt>
      <dd class="url"><a :href="article.url" target="_blank" rel="noopener noreferrer">{{ article.url }}</a></dd>
      <dt>Parser</dt>
      <dd>{{ article.parser }}</dd>
      <dt>Feldolgozva</dt>
      <dd>{{ formatDate(article.parsed_at) }}</dd>
      <dt>Nyelv</dt>
      <dd>{{ article.language ?? '–' }}</dd>
      <dt>Szöveg</dt>
      <dd><a :href="api.articleTextUrl(article.id)" target="_blank">sima szöveg (txt)</a></dd>
      <dt>Szövegelemzés</dt>
      <dd>
        <template v-if="article.nlp_status === 'done'">
          {{ formatDate(article.nlp_at) }}, {{ article.nlp_model }}
        </template>
        <template v-else-if="article.nlp_status === 'skipped'">nem magyar nyelvű cikk, kihagyva</template>
        <template v-else-if="article.nlp_status === 'error'">hiba ({{ formatDate(article.nlp_at) }})</template>
        <template v-else>még nem készült</template>
      </dd>
    </dl>
    <button class="secondary" :disabled="reparsing" @click="reparse">
      {{ reparsing ? 'Feldolgozás…' : 'Újrafeldolgozás' }}
    </button>
    <button v-if="article.images.length" class="secondary" :disabled="detecting" @click="detectFaces">
      {{ detecting ? 'Arcfelismerés…' : unchecked ? 'Arcfelismerés' : 'Arcfelismerés újra' }}
    </button>
    <button class="secondary" :disabled="findingSimilar" @click="findSimilar">
      {{ findingSimilar ? 'Keresés…' : 'Hasonló cikkek keresése' }}
    </button>
    <button class="secondary" :disabled="analyzing" @click="analyze">
      {{ analyzing ? 'Elemzés…' : article.nlp_status ? 'Szövegelemzés újra' : 'Szövegelemzés' }}
    </button>
  </article>
</template>
