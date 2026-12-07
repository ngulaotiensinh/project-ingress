// E04-REQ-09: logout ends the Cloudflare Access session off localhost.
// E04-REQ-12: the dashboard calls the backend at the relative path /api.
import { afterEach, describe, expect, it, vi } from 'vitest'

function fakeStorage(entries = []) {
    const store = new Map(entries)
    return {
        getItem: (k) => (store.has(k) ? store.get(k) : null),
        setItem: (k, v) => store.set(k, String(v)),
        removeItem: (k) => store.delete(k),
    }
}

function fakeBrowser(hostname) {
    const origin = hostname === 'localhost' ? 'http://localhost:5173' : `https://${hostname}`
    return {
        location: { hostname, origin, href: `${origin}/`, reload: vi.fn() },
        localStorage: fakeStorage([['dev_user', 'owner@example.com']]),
        sessionStorage: fakeStorage(),
    }
}

function useBrowser(hostname) {
    const browser = fakeBrowser(hostname)
    vi.stubGlobal('window', browser)
    vi.stubGlobal('localStorage', browser.localStorage)
    return browser
}

afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
    vi.useRealTimers()
})

async function loadLogout() {
    vi.resetModules()
    const { logout } = await import('./auth.js')
    return logout
}

describe('logout', () => {
    it('sends the Cloudflare-hosted dashboard to the Access logout path', async () => {
        const browser = useBrowser('ingress.example.com')
        const logout = await loadLogout()

        await logout()

        expect(browser.location.href).toBe('/cdn-cgi/access/logout')
        expect(browser.location.reload).not.toHaveBeenCalled()
        expect(browser.localStorage.getItem('dev_user')).toBeNull()
    })

    it.each(['localhost', '127.0.0.1'])('only reloads on %s', async (hostname) => {
        const browser = useBrowser(hostname)
        const logout = await loadLogout()
        const before = browser.location.href

        await logout()

        expect(browser.location.reload).toHaveBeenCalledOnce()
        expect(browser.location.href).toBe(before)
        expect(browser.localStorage.getItem('dev_user')).toBeNull()
    })
})

describe('API base URL', () => {
    it('defaults to the relative /api path on the same origin', async () => {
        vi.stubEnv('VITE_API_URL', '')
        vi.resetModules()
        const { apiClient } = await import('./auth.js')

        expect(apiClient.defaults.baseURL).toBe('/api')
        expect(apiClient.getUri({ url: '/tasks/' })).toBe('/api/tasks/')
    })
})

describe('expired Cloudflare Access session', () => {
    async function loadHandler() {
        vi.resetModules()
        const { reloadOnExpiredAccessSession } = await import('./auth.js')
        return reloadOnExpiredAccessSession
    }

    const networkError = () => Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })

    it('reloads once when a call comes back with no response', async () => {
        const browser = useBrowser('ingress.example.com')
        const handler = await loadHandler()

        await expect(handler(networkError())).rejects.toThrow('Network Error')
        await expect(handler(networkError())).rejects.toThrow('Network Error')

        expect(browser.location.reload).toHaveBeenCalledOnce()
    })

    it('reloads again after the guard window has passed', async () => {
        vi.useFakeTimers()
        const browser = useBrowser('ingress.example.com')
        const handler = await loadHandler()

        await expect(handler(networkError())).rejects.toThrow()
        vi.advanceTimersByTime(61_000)
        await expect(handler(networkError())).rejects.toThrow()

        expect(browser.location.reload).toHaveBeenCalledTimes(2)
    })

    it.each([
        ['an HTTP error response', Object.assign(new Error('401'), { response: { status: 401 } })],
        ['a cancelled request', Object.assign(new Error('canceled'), { code: 'ERR_CANCELED' })],
    ])('does not reload on %s', async (_label, error) => {
        const browser = useBrowser('ingress.example.com')
        const handler = await loadHandler()

        await expect(handler(error)).rejects.toBe(error)

        expect(browser.location.reload).not.toHaveBeenCalled()
    })

    it('does not reload on localhost, where there is no Access', async () => {
        const browser = useBrowser('localhost')
        const handler = await loadHandler()

        await expect(handler(networkError())).rejects.toThrow()

        expect(browser.location.reload).not.toHaveBeenCalled()
    })
})

describe('local dev login and X-Dev-User header', () => {
    async function loadAuth() {
        vi.resetModules()
        return await import('./auth.js')
    }

    async function captureRequestHeaders(apiClient) {
        let capturedHeaders = null
        await apiClient.get('/auth/me', {
            adapter: async (config) => {
                capturedHeaders = config.headers
                return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
            },
        })
        return capturedHeaders
    }

    it.each(['localhost', '127.0.0.1'])(
        'enables dev login and sends X-Dev-User on %s when DEV=true',
        async (hostname) => {
            vi.stubEnv('DEV', true)
            useBrowser(hostname)
            const { apiClient, canUseLocalDevLogin } = await loadAuth()

            expect(canUseLocalDevLogin()).toBe(true)
            const headers = await captureRequestHeaders(apiClient)
            expect(headers['X-Dev-User']).toBe('owner@example.com')
        }
    )

    it('disables dev login and omits X-Dev-User on production hostnames even when DEV=true', async () => {
        vi.stubEnv('DEV', true)
        useBrowser('ingress.example.com')
        const { apiClient, canUseLocalDevLogin } = await loadAuth()

        expect(canUseLocalDevLogin()).toBe(false)
        const headers = await captureRequestHeaders(apiClient)
        expect(headers['X-Dev-User']).toBeUndefined()
    })

    it.each(['localhost', '127.0.0.1', 'ingress.example.com'])(
        'disables dev login and omits X-Dev-User on %s when DEV=false (production build)',
        async (hostname) => {
            vi.stubEnv('DEV', false)
            useBrowser(hostname)
            const { apiClient, canUseLocalDevLogin } = await loadAuth()

            expect(canUseLocalDevLogin()).toBe(false)
            const headers = await captureRequestHeaders(apiClient)
            expect(headers['X-Dev-User']).toBeUndefined()
        }
    )
})
