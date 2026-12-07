// E01-REQ-12, E01-REQ-15, E01-REQ-16, OKR-4:
// Session health staleness rules, 30s polling, request-code API call, and TelegramHealthBanner rendering.
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
    HEARTBEAT_STALE_MS,
    getOutageReason,
    isHeartbeatStale,
    isTelegramOutage,
} from './telegramHealth.js'
import { TELEGRAM_STATUS_POLL_MS, startTelegramStatusPolling } from '../hooks/useAuth.js'
import TelegramHealthBanner from '../components/TelegramHealthBanner.jsx'

const NOW_MS = Date.parse('2026-12-07T12:10:00.000Z')
const FRESH_HB = '2026-12-07T12:08:00+00:00' // 2 min ago
const EXACT_LIMIT_HB = '2026-12-07T12:05:00+00:00' // exactly 5 min ago
const STALE_HB = '2026-12-07T12:04:00+00:00' // 6 min ago

afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
})

describe('telegramHealth staleness & outage evaluation', () => {
    it('treats CONNECTED with heartbeat <= 5 min old as healthy', () => {
        expect(HEARTBEAT_STALE_MS).toBe(5 * 60 * 1000)

        const freshStatus = {
            status: 'CONNECTED',
            connected: true,
            can_submit_code: true,
            error: null,
            last_heartbeat_at: FRESH_HB,
        }
        expect(isHeartbeatStale(FRESH_HB, NOW_MS)).toBe(false)
        expect(isTelegramOutage(freshStatus, NOW_MS)).toBe(false)
        expect(getOutageReason(freshStatus, NOW_MS)).toBeNull()

        const boundaryStatus = { ...freshStatus, last_heartbeat_at: EXACT_LIMIT_HB }
        expect(isTelegramOutage(boundaryStatus, NOW_MS)).toBe(false)
    })

    it('flags CONNECTED with missing or > 5 min old heartbeat as an outage', () => {
        const staleStatus = {
            status: 'CONNECTED',
            connected: true,
            can_submit_code: true,
            error: null,
            last_heartbeat_at: STALE_HB,
        }
        expect(isHeartbeatStale(STALE_HB, NOW_MS)).toBe(true)
        expect(isTelegramOutage(staleStatus, NOW_MS)).toBe(true)
        expect(getOutageReason(staleStatus, NOW_MS)).toContain('stale')

        const missingHbStatus = { ...staleStatus, last_heartbeat_at: null }
        expect(isTelegramOutage(missingHbStatus, NOW_MS)).toBe(true)
        expect(getOutageReason(missingHbStatus, NOW_MS)).toContain('heartbeat')
    })

    it.each([
        ['DISCONNECTED', { status: 'DISCONNECTED', connected: false, error: 'Session revoked', last_heartbeat_at: FRESH_HB }, 'Session revoked'],
        ['CODE_REQUIRED', { status: 'CODE_REQUIRED', connected: false, error: null, last_heartbeat_at: null }, 'login code required'],
        ['2FA_REQUIRED', { status: '2FA_REQUIRED', connected: false, error: '2FA', last_heartbeat_at: null }, '2FA is not supported'],
        ['connected=false', { status: 'CONNECTED', connected: false, error: null, last_heartbeat_at: FRESH_HB }, 'disconnected'],
        ['null status', null, 'unavailable'],
    ])('flags %s as an outage', (_label, status, expectedSnippet) => {
        expect(isTelegramOutage(status, NOW_MS)).toBe(true)
        expect(getOutageReason(status, NOW_MS).toLowerCase()).toContain(expectedSnippet.toLowerCase())
    })
})

describe('Telegram status 30-second polling', () => {
    it('polls every 30 seconds and stops cleanly when unsubscribed', () => {
        vi.useFakeTimers()
        expect(TELEGRAM_STATUS_POLL_MS).toBe(30_000)

        const refreshFn = vi.fn()
        const stop = startTelegramStatusPolling(refreshFn)

        vi.advanceTimersByTime(29_999)
        expect(refreshFn).not.toHaveBeenCalled()

        vi.advanceTimersByTime(1)
        expect(refreshFn).toHaveBeenCalledTimes(1)

        vi.advanceTimersByTime(60_000)
        expect(refreshFn).toHaveBeenCalledTimes(3)

        stop()
        vi.advanceTimersByTime(60_000)
        expect(refreshFn).toHaveBeenCalledTimes(3)
    })
})

describe('Telegram auth API helpers', () => {
    it('requestTelegramCode posts to /auth/telegram/request-code', async () => {
        vi.stubGlobal('window', {
            location: { hostname: 'localhost', origin: 'http://localhost:5173', href: 'http://localhost:5173/', reload: vi.fn() },
            sessionStorage: { getItem: () => null, setItem: () => {} },
        })
        vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })

        vi.resetModules()
        const { apiClient, requestTelegramCode, getTelegramStatus } = await import('../api/auth.js')

        const captured = []
        apiClient.defaults.adapter = async (config) => {
            captured.push({ method: config.method, url: config.url })
            if (config.url === '/auth/telegram/request-code') {
                return { data: { status: 'code_sent', message: 'Login code sent' }, status: 200, statusText: 'OK', headers: {}, config }
            }
            throw new Error('Network Error')
        }

        const res = await requestTelegramCode()
        expect(res).toEqual({ status: 'code_sent', message: 'Login code sent' })
        expect(captured[0]).toEqual({ method: 'post', url: '/auth/telegram/request-code' })

        // Network error from getTelegramStatus falls back to DISCONNECTED
        const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
        const fallback = await getTelegramStatus()
        expect(fallback.status).toBe('DISCONNECTED')
        expect(fallback.connected).toBe(false)
        errSpy.mockRestore()
    })
})

describe('TelegramHealthBanner rendering', () => {
    const renderBanner = (telegramStatus) =>
        renderToStaticMarkup(
            React.createElement(TelegramHealthBanner, {
                telegramStatus,
                onRefreshTelegramStatus: () => {},
                nowMs: NOW_MS,
            })
        )

    it('renders nothing when CONNECTED with a fresh heartbeat', () => {
        const html = renderBanner({
            status: 'CONNECTED',
            connected: true,
            can_submit_code: true,
            error: null,
            last_heartbeat_at: FRESH_HB,
        })
        expect(html).toBe('')
    })

    it('renders red outage banner with Request Login Code for ADMIN when DISCONNECTED', () => {
        const html = renderBanner({
            status: 'DISCONNECTED',
            connected: false,
            can_submit_code: true,
            error: 'Session revoked',
            last_heartbeat_at: FRESH_HB,
        })
        expect(html).toContain('role="alert"')
        expect(html).toContain('bg-red-600')
        expect(html).toContain('Telegram Ingestion Outage')
        expect(html).toContain('Session revoked')
        expect(html).toContain('Request Login Code')
        expect(html).not.toContain('Submit Code')
    })

    it('renders inline code input and Submit Code for ADMIN when CODE_REQUIRED', () => {
        const html = renderBanner({
            status: 'CODE_REQUIRED',
            connected: false,
            can_submit_code: true,
            error: null,
            last_heartbeat_at: null,
        })
        expect(html).toContain('role="alert"')
        expect(html).toContain('Resend Code')
        expect(html).toContain('Enter Telegram code')
        expect(html).toContain('Submit Code')
    })

    it('renders red outage banner with Request Login Code for ADMIN when heartbeat is stale', () => {
        const html = renderBanner({
            status: 'CONNECTED',
            connected: true,
            can_submit_code: true,
            error: null,
            last_heartbeat_at: STALE_HB,
        })
        expect(html).toContain('role="alert"')
        expect(html).toContain('stale')
        expect(html).toContain('Request Login Code')
    })

    it('hides re-login controls for non-ADMIN USER during DISCONNECTED or CODE_REQUIRED', () => {
        for (const status of ['DISCONNECTED', 'CODE_REQUIRED']) {
            const html = renderBanner({
                status,
                connected: false,
                can_submit_code: false,
                error: 'Offline',
                last_heartbeat_at: null,
            })
            expect(html).toContain('role="alert"')
            expect(html).toContain('Telegram Ingestion Outage')
            expect(html).not.toContain('Request Login Code')
            expect(html).not.toContain('Resend Code')
            expect(html).not.toContain('Submit Code')
            expect(html).not.toContain('Enter Telegram code')
        }
    })
})
