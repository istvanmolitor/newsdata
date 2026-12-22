<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'

const domains = ref([])
const loading = ref(true)
const error = ref('')

const newHost = ref('')
const saving = ref(false)
const formMessage = ref(null)

async function load() {
  loading.value = true
  error.value = ''
  try {
    domains.value = await api.listDomains()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function addDomain() {
  if (!newHost.value.trim()) return
  saving.value = true
  formMessage.value = null
  try {
    const d = await api.createDomain(newHost.value)
    formMessage.value = d.created
      ? { type: 'ok', text: `Felvéve: ${d.domain}` }
      : { type: 'info', text: `${d.domain} már szerepel` }
    newHost.value = ''
    await load()
  } catch (e) {
    formMessage.value = { type: 'error', text: e.message }
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <h1>Domainek</h1>

  <section class="card">
    <h2>Új domain</h2>
    <form class="inline-form" @submit.prevent="addDomain">
      <input v-model="newHost" placeholder="pl. index.hu vagy https://www.index.hu/" :disabled="saving" />
      <button type="submit" :disabled="saving || !newHost.trim()">Felvétel</button>
    </form>
    <p v-if="formMessage" class="message" :class="`message-${formMessage.type}`">{{ formMessage.text }}</p>
  </section>

  <section class="card">
    <p v-if="error" class="message message-error">{{ error }}</p>
    <p v-else-if="loading" class="muted">Betöltés…</p>
    <p v-else-if="!domains.length" class="muted">Még nincs domain.</p>
    <table v-else>
      <thead>
        <tr>
          <th>Domain</th>
          <th class="num">Összes</th>
          <th class="num">Letöltve</th>
          <th class="num">Várakozik</th>
          <th class="num">Sikertelen</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="d in domains" :key="d.id">
          <td><RouterLink :to="{ name: 'domain', params: { host: d.domain } }">{{ d.domain }}</RouterLink></td>
          <td class="num">{{ d.total }}</td>
          <td class="num ok">{{ d.downloaded }}</td>
          <td class="num warn">{{ d.pending }}</td>
          <td class="num err">{{ d.failed }}</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>
