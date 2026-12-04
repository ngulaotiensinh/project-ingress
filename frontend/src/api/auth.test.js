// E04-REQ-09: logout ends the Cloudflare Access session on the built dashboard.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

function fakeBrowser() {
    const store = new Map([['dev_user', 'owner@example.com']])
    return {
        location: { hostname: 'ingress.example.com', origin: 'https://ingress.example.com', href: 'https://ingress.example.com/', reload: vi.fn() },
        localStorage: {
            getItem: (k) => (store.has(k) ? store.get(k) : null),
            setItem: (k, v) => store.set(k, String(v)),
            removeItem: (k) => store.delete(k),
        },
    }
}

async function loadLogout() {
    vi.resetModules()
    const { logout } = await import('./auth.js')
    return logout
}

describe('logout', () => {
    let browser

    beforeEach(() => {
        browser = fakeBrowser()
        vi.stubGlobal('window', browser)
        vi.stubGlobal('localStorage', browser.localStorage)
    })

    afterEach(() => {
        vi.unstubAllGlobals()
        vi.unstubAllEnvs()
    })

    it('sends the built dashboard to the Cloudflare Access logout path', async () => {
        vi.stubEnv('DEV', false)
        const logout = await loadLogout()

        await logout()

        expect(browser.location.href).toBe('/cdn-cgi/access/logout')
        expect(browser.location.reload).not.toHaveBeenCalled()
        expect(browser.localStorage.getItem('dev_user')).toBeNull()
    })

    it('only reloads under the Vite dev server', async () => {
        vi.stubEnv('DEV', true)
        const logout = await loadLogout()

        await logout()

        expect(browser.location.reload).toHaveBeenCalledOnce()
        expect(browser.location.href).toBe('https://ingress.example.com/')
        expect(browser.localStorage.getItem('dev_user')).toBeNull()
    })
})
