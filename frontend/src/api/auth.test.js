// E04-REQ-09: logout ends the Cloudflare Access session off localhost.
import { afterEach, describe, expect, it, vi } from 'vitest'

function fakeBrowser(hostname) {
    const store = new Map([['dev_user', 'owner@example.com']])
    const origin = hostname === 'localhost' ? 'http://localhost:5173' : `https://${hostname}`
    return {
        location: { hostname, origin, href: `${origin}/`, reload: vi.fn() },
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

    function useBrowser(hostname) {
        browser = fakeBrowser(hostname)
        vi.stubGlobal('window', browser)
        vi.stubGlobal('localStorage', browser.localStorage)
    }

    afterEach(() => {
        vi.unstubAllGlobals()
    })

    it('sends the Cloudflare-hosted dashboard to the Access logout path', async () => {
        useBrowser('ingress.example.com')
        const logout = await loadLogout()

        await logout()

        expect(browser.location.href).toBe('/cdn-cgi/access/logout')
        expect(browser.location.reload).not.toHaveBeenCalled()
        expect(browser.localStorage.getItem('dev_user')).toBeNull()
    })

    it.each(['localhost', '127.0.0.1'])('only reloads on %s', async (hostname) => {
        useBrowser(hostname)
        const logout = await loadLogout()
        const before = browser.location.href

        await logout()

        expect(browser.location.reload).toHaveBeenCalledOnce()
        expect(browser.location.href).toBe(before)
        expect(browser.localStorage.getItem('dev_user')).toBeNull()
    })
})
