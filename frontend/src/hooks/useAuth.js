import { useState, useEffect, useCallback } from 'react'
import { checkAuth, getTelegramStatus, logout as apiLogout, getDevUser } from '../api/auth'

export function useAuth() {
    const [user, setUser] = useState(null)
    const [telegramStatus, setTelegramStatus] = useState(null)
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState(null)

    const refreshAuth = useCallback(async () => {
        try {
            setLoading(true)

            // Check for dev user first (local development)
            const devUser = getDevUser()
            if (devUser) {
                // For dev mode, we trust the email and fetch user info from backend
                try {
                    const userData = await checkAuth()
                    setUser(userData)

                    if (userData) {
                        const tgStatus = await getTelegramStatus()
                        setTelegramStatus(tgStatus)
                    }
                } catch (e) {
                    // If backend fails with 401, dev user not in DB
                    if (e.response?.status === 401) {
                        setError(`User ${devUser} not found in database`)
                    } else {
                        setError(e.message)
                    }
                }
            } else {
                // Normal auth check (Cloudflare Access at the edge, or the local dev header)
                const userData = await checkAuth()
                setUser(userData)

                if (userData) {
                    const tgStatus = await getTelegramStatus()
                    setTelegramStatus(tgStatus)
                }
            }
        } catch (e) {
            setError(e.message)
        } finally {
            setLoading(false)
        }
    }, [])

    const refreshTelegramStatus = useCallback(async () => {
        const tgStatus = await getTelegramStatus()
        setTelegramStatus(tgStatus)
        return tgStatus
    }, [])

    const logout = useCallback(async () => {
        await apiLogout()
        setUser(null)
        setTelegramStatus(null)
    }, [])

    // Check for error in URL on mount (from a login redirect)
    useEffect(() => {
        const params = new URLSearchParams(window.location.search)
        const errorParam = params.get('error')

        if (errorParam) {
            setError(errorParam === 'access_denied' ? 'Access denied. You are not authorized.' : errorParam)
            window.history.replaceState({}, '', window.location.pathname)
            setLoading(false)
            return
        }

        refreshAuth()
    }, [refreshAuth])

    return {
        user,
        telegramStatus,
        loading,
        error,
        isLoggedIn: !!user,
        isTelegramConnected: telegramStatus?.connected === true,
        // Only ADMINs may submit the code; the backend decides from the DB role.
        needsTelegramCode: telegramStatus?.status === 'CODE_REQUIRED' && telegramStatus?.can_submit_code === true,
        refreshAuth,
        refreshTelegramStatus,
        logout
    }
}
