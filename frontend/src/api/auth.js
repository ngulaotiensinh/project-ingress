import axios from 'axios'

const API_BASE = import.meta.env.VITE_API_URL?.includes('/tasks')
    ? import.meta.env.VITE_API_URL.replace('/tasks', '')
    : (import.meta.env.VITE_API_URL || '/api')

const isLocalHost = () =>
    window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1'

// Shared axios instance for both auth and task endpoints
export const apiClient = axios.create({
    baseURL: API_BASE,
    withCredentials: true, // Sends Cloudflare Access CF_Authorization cookie on same-origin
})

// Add X-Dev-User header only on localhost when dev_user is set
apiClient.interceptors.request.use((config) => {
    const devUser = localStorage.getItem('dev_user')
    if (devUser && isLocalHost()) {
        config.headers['X-Dev-User'] = devUser
    }
    return config
})

export const checkAuth = async () => {
    try {
        const response = await apiClient.get('/auth/me')
        return response.data.user
    } catch (error) {
        if (error.response?.status === 401) {
            return null
        }
        throw error
    }
}

export const getTelegramStatus = async () => {
    try {
        const response = await apiClient.get('/auth/telegram/status')
        return response.data
    } catch (error) {
        console.error('Failed to get telegram status:', error)
        return { status: 'DISCONNECTED', connected: false, error: error.message }
    }
}

export const submitTelegramCode = async (code) => {
    const response = await apiClient.post('/auth/telegram/code', { code })
    return response.data
}

export const logout = async () => {
    localStorage.removeItem('dev_user')

    if (!isLocalHost()) {
        window.location.href = '/cdn-cgi/access/logout'
        return
    }

    window.location.reload()
}

export const getLoginUrl = () => {
    // Cloudflare Access authenticates at the edge before traffic reaches the app.
    // On localhost, return null so LandingPage displays the local Dev Login option.
    return null
}

export const canUseLocalDevLogin = () => {
    return isLocalHost()
}

export const setDevUser = (email) => {
    localStorage.setItem('dev_user', email)
}

export const getDevUser = () => {
    return localStorage.getItem('dev_user')
}
