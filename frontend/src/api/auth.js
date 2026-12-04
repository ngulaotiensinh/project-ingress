import axios from 'axios'

const API_BASE = import.meta.env.VITE_API_URL?.includes('/tasks')
    ? import.meta.env.VITE_API_URL.replace('/tasks', '')
    : (import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000/api')

// For Azure Easy Auth, we can also check /.auth/me directly
const isAzure = window.location.hostname.includes('azurestaticapps.net') ||
    window.location.hostname.includes('azure')

// Create axios instance
const authApi = axios.create({
    baseURL: API_BASE,
    withCredentials: true, // Important for Azure Easy Auth cookies
})

// Add dev header for local development
authApi.interceptors.request.use((config) => {
    const devUser = localStorage.getItem('dev_user')
    if (devUser && !isAzure) {
        config.headers['X-Dev-User'] = devUser
    }
    return config
})

export const checkAuth = async () => {
    try {
        // On Azure, try /.auth/me first (Azure Easy Auth endpoint)
        if (isAzure) {
            try {
                const azureAuth = await axios.get('/.auth/me', { withCredentials: true })
                if (azureAuth.data && azureAuth.data.length > 0) {
                    const principal = azureAuth.data[0]
                    const email = principal.user_claims?.find(c => c.typ === 'preferred_username')?.val ||
                        principal.user_claims?.find(c => c.typ === 'http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress')?.val ||
                        principal.user_id
                    return {
                        email: email,
                        full_name: principal.user_claims?.find(c => c.typ === 'name')?.val || email,
                        role: 'USER' // Default role, actual role comes from DB check
                    }
                }
            } catch (e) {
                // Not authenticated on Azure
                return null
            }
        }

        // Fallback to backend /auth/me
        const response = await authApi.get('/auth/me')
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
        const response = await authApi.get('/auth/telegram/status')
        return response.data
    } catch (error) {
        console.error('Failed to get telegram status:', error)
        return { status: 'DISCONNECTED', connected: false, error: error.message }
    }
}

export const submitTelegramCode = async (code) => {
    const response = await authApi.post('/auth/telegram/code', { code })
    return response.data
}

export const logout = async () => {
    localStorage.removeItem('dev_user')

    if (import.meta.env.DEV) {
        // Vite dev server: no Cloudflare in front, just clear state
        window.location.reload()
        return
    }

    // Built dashboard behind Cloudflare Access: end the Access session
    window.location.href = '/cdn-cgi/access/logout'
}

export const getLoginUrl = () => {
    if (isAzure) {
        // Azure Easy Auth login endpoint
        return '/.auth/login/aad?post_login_redirect_uri=' + window.location.origin
    }
    // For local dev, we don't have OAuth - use dev user prompt
    return null
}

export const setDevUser = (email) => {
    localStorage.setItem('dev_user', email)
}

export const getDevUser = () => {
    return localStorage.getItem('dev_user')
}
