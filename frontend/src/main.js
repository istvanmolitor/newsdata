import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import DomainsView from './views/DomainsView.vue'
import DomainDetailView from './views/DomainDetailView.vue'
import LinksSubmitView from './views/LinksSubmitView.vue'
import FeedsView from './views/FeedsView.vue'
import ArticlesView from './views/ArticlesView.vue'
import ArticleView from './views/ArticleView.vue'
import ImagesView from './views/ImagesView.vue'
import './style.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'domains', component: DomainsView },
    { path: '/domains/:host', name: 'domain', component: DomainDetailView, props: true },
    { path: '/links/new', name: 'links-new', component: LinksSubmitView },
    { path: '/feeds', name: 'feeds', component: FeedsView },
    { path: '/articles', name: 'articles', component: ArticlesView },
    { path: '/articles/:id', name: 'article', component: ArticleView, props: true },
    { path: '/images', name: 'images', component: ImagesView },
  ],
})

createApp(App).use(router).mount('#app')
