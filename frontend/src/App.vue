<template>
  <header class="topbar">
    <span class="brand">newsdata</span>
    <nav>
      <RouterLink to="/" exact-active-class="active">Domainek</RouterLink>
      <RouterLink to="/articles" active-class="active">Cikkek</RouterLink>
      <RouterLink to="/images" active-class="active">Képek</RouterLink>
      <RouterLink to="/persons" active-class="active">Személyek</RouterLink>
      <RouterLink to="/links/new" active-class="active">Linkek beküldése</RouterLink>
      <RouterLink to="/feeds" active-class="active">RSS csatornák</RouterLink>
    </nav>
  </header>
  <main class="container">
    <RouterView />
  </main>
</template>
