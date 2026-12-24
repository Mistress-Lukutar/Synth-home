import { ref, type Ref } from 'vue'

export type RouteName = 'dashboard' | 'devices' | 'settings'

function parseHash(hash: string): RouteName {
  const name = hash.replace(/^#\//, '')
  if (name === 'dashboard' || name === 'devices' || name === 'settings') return name
  return 'dashboard'
}

/* Module-level singleton: one reactive route shared by the whole app, kept in
 * sync with the browser hash. Pure browser app, so window access at module
 * level is fine. */
const route: Ref<RouteName> = ref(parseHash(window.location.hash))

window.addEventListener('hashchange', () => {
  route.value = parseHash(window.location.hash)
})

export function useHashRoute(): { route: Ref<RouteName>; navigate: (r: RouteName) => void } {
  function navigate(r: RouteName) {
    window.location.hash = '#/' + r
  }
  return { route, navigate }
}