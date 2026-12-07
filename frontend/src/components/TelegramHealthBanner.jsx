import { useEffect, useState } from 'react'
import { AlertTriangle, KeyRound, Loader2, Send } from 'lucide-react'
import { requestTelegramCode, submitTelegramCode } from '../api/auth'
import { getOutageReason, isTelegramOutage } from '../utils/telegramHealth'

export default function TelegramHealthBanner({
    telegramStatus,
    onRefreshTelegramStatus,
    nowMs,
}) {
    const [code, setCode] = useState('')
    const [codeRequested, setCodeRequested] = useState(false)
    const [requesting, setRequesting] = useState(false)
    const [submitting, setSubmitting] = useState(false)
    const [actionError, setActionError] = useState(null)
    const [feedback, setFeedback] = useState(null)

    const isOutage = isTelegramOutage(telegramStatus, nowMs)

    useEffect(() => {
        if (!isOutage) {
            setCode('')
            setCodeRequested(false)
            setActionError(null)
            setFeedback(null)
        }
    }, [isOutage])

    if (!isOutage) {
        return null
    }

    const reason = getOutageReason(telegramStatus, nowMs)
    const canSubmitCode = telegramStatus?.can_submit_code === true
    const showCodeForm = canSubmitCode && (telegramStatus?.status === 'CODE_REQUIRED' || codeRequested)

    const handleRequestCode = async () => {
        setRequesting(true)
        setActionError(null)
        setFeedback(null)
        try {
            const result = await requestTelegramCode()
            if (result?.status === 'error') {
                setActionError(result.message || 'Failed to request Telegram login code.')
            } else if (result?.status === 'success') {
                setFeedback(null)
                setCodeRequested(false)
                setCode('')
            } else {
                setCodeRequested(true)
                setFeedback(result?.message || 'Login code sent to Telegram. Enter it below.')
            }
            if (onRefreshTelegramStatus) {
                await onRefreshTelegramStatus()
            }
        } catch (err) {
            setActionError(err.response?.data?.detail || err.message || 'Failed to request Telegram login code.')
        } finally {
            setRequesting(false)
        }
    }

    const handleSubmitCode = async (e) => {
        e.preventDefault()
        if (!code.trim()) return

        setSubmitting(true)
        setActionError(null)
        setFeedback(null)
        try {
            const result = await submitTelegramCode(code.trim())
            if (result?.status === 'success') {
                setCode('')
                setCodeRequested(false)
                setFeedback(null)
            } else {
                setActionError(result?.message || 'Invalid verification code.')
            }
            if (onRefreshTelegramStatus) {
                await onRefreshTelegramStatus()
            }
        } catch (err) {
            setActionError(err.response?.data?.detail || err.message || 'Failed to verify Telegram code.')
        } finally {
            setSubmitting(false)
        }
    }

    return (
        <div
            role="alert"
            data-testid="telegram-health-banner"
            className="bg-red-600 text-white border-b border-red-700"
        >
            <div className="max-w-7xl mx-auto px-4 py-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-3 min-w-0">
                    <AlertTriangle className="w-5 h-5 flex-shrink-0 mt-0.5 text-red-100" />
                    <div className="min-w-0">
                        <p className="font-semibold text-sm">Telegram Ingestion Outage</p>
                        <p className="text-sm text-red-100 break-words">{reason}</p>
                        {feedback && <p className="text-xs text-red-100 mt-1">{feedback}</p>}
                        {actionError && (
                            <p role="status" className="text-xs font-medium bg-red-800/80 text-white px-2.5 py-1 rounded mt-1.5 inline-block">
                                {actionError}
                            </p>
                        )}
                    </div>
                </div>

                {canSubmitCode && (
                    <div className="flex flex-wrap items-center gap-2 flex-shrink-0">
                        <button
                            type="button"
                            onClick={handleRequestCode}
                            disabled={requesting || submitting}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium bg-white text-red-700 hover:bg-red-50 disabled:opacity-60 transition-colors"
                        >
                            {requesting ? (
                                <Loader2 className="w-4 h-4 animate-spin" />
                            ) : (
                                <KeyRound className="w-4 h-4" />
                            )}
                            {showCodeForm ? 'Resend Code' : 'Request Login Code'}
                        </button>

                        {showCodeForm && (
                            <form onSubmit={handleSubmitCode} className="flex items-center gap-2">
                                <input
                                    type="text"
                                    inputMode="numeric"
                                    value={code}
                                    onChange={(e) => setCode(e.target.value)}
                                    placeholder="Enter Telegram code"
                                    aria-label="Telegram login code"
                                    disabled={submitting}
                                    className="w-40 px-3 py-1.5 rounded-lg text-sm text-gray-900 bg-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-red-200"
                                />
                                <button
                                    type="submit"
                                    disabled={submitting || !code.trim()}
                                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium bg-red-800 hover:bg-red-900 text-white disabled:opacity-60 transition-colors"
                                >
                                    {submitting ? (
                                        <Loader2 className="w-4 h-4 animate-spin" />
                                    ) : (
                                        <Send className="w-4 h-4" />
                                    )}
                                    Submit Code
                                </button>
                            </form>
                        )}
                    </div>
                )}
            </div>
        </div>
    )
}
