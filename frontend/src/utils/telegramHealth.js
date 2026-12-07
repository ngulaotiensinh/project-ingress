export const HEARTBEAT_STALE_MS = 5 * 60 * 1000

export function parseHeartbeatDate(value) {
    if (!value || typeof value !== 'string') return null
    const hasZone = /([zZ]|[+-]\d{2}:?\d{2})$/.test(value)
    const date = new Date(hasZone ? value : `${value}Z`)
    return Number.isNaN(date.getTime()) ? null : date
}

export function isHeartbeatStale(lastHeartbeatAt, nowMs = Date.now(), staleMs = HEARTBEAT_STALE_MS) {
    const parsed = parseHeartbeatDate(lastHeartbeatAt)
    if (!parsed) return true
    return nowMs - parsed.getTime() > staleMs
}

export function isTelegramOutage(telegramStatus, nowMs = Date.now()) {
    if (!telegramStatus) return true
    if (telegramStatus.status !== 'CONNECTED' || telegramStatus.connected !== true) {
        return true
    }
    return isHeartbeatStale(telegramStatus.last_heartbeat_at, nowMs)
}

export function getOutageReason(telegramStatus, nowMs = Date.now()) {
    if (!telegramStatus) {
        return 'Telegram connection status is unavailable.'
    }
    if (telegramStatus.status === 'CODE_REQUIRED') {
        return 'Telegram login code required to resume message ingestion.'
    }
    if (telegramStatus.status === '2FA_REQUIRED') {
        return 'Telegram 2FA is not supported. Disable 2FA on the ingestion account and reconnect.'
    }
    if (telegramStatus.status !== 'CONNECTED' || telegramStatus.connected !== true) {
        return telegramStatus.error
            ? `Telegram listener is disconnected: ${telegramStatus.error}`
            : 'Telegram listener is disconnected.'
    }
    const parsed = parseHeartbeatDate(telegramStatus.last_heartbeat_at)
    if (!parsed) {
        return 'No Telegram heartbeat has been recorded yet.'
    }
    const ageMs = nowMs - parsed.getTime()
    if (ageMs > HEARTBEAT_STALE_MS) {
        const ageMinutes = Math.max(5, Math.floor(ageMs / 60_000))
        return `Telegram heartbeat is stale (last check ${ageMinutes} min ago).`
    }
    return null
}
