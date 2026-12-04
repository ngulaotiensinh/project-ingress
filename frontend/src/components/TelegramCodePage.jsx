import { useState } from 'react'
import { MessageSquare, Send, Loader2 } from 'lucide-react'
import { submitTelegramCode } from '../api/auth'

export default function TelegramCodePage({ onSuccess, onError }) {
    const [code, setCode] = useState('')
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState(null)

    const handleSubmit = async (e) => {
        e.preventDefault()
        if (!code.trim()) return

        setLoading(true)
        setError(null)

        try {
            const result = await submitTelegramCode(code.trim())
            if (result.status === 'success') {
                onSuccess?.()
            } else {
                setError(result.message || 'Failed to verify code')
                onError?.(result.message)
            }
        } catch (err) {
            const message = err.response?.data?.detail || err.message || 'Failed to submit code'
            setError(message)
            onError?.(message)
        } finally {
            setLoading(false)
        }
    }

    return (
        <div className="min-h-screen bg-gradient-to-br from-blue-50 via-white to-indigo-50 flex items-center justify-center p-4">
            <div className="bg-white rounded-2xl shadow-xl p-8 max-w-md w-full">
                <div className="text-center mb-8">
                    <div className="inline-flex items-center justify-center w-16 h-16 bg-gradient-to-br from-blue-500 to-cyan-500 rounded-2xl shadow-lg mb-6">
                        <MessageSquare className="w-8 h-8 text-white" />
                    </div>

                    <h2 className="text-2xl font-bold text-gray-900 mb-2">
                        Telegram Verification
                    </h2>

                    <p className="text-gray-600">
                        We've sent a verification code to your Telegram app.
                        Please enter it below to connect your account.
                    </p>
                </div>

                {error && (
                    <div className="mb-6 bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg text-sm">
                        {error}
                    </div>
                )}

                <form onSubmit={handleSubmit} className="space-y-6">
                    <div>
                        <label htmlFor="code" className="block text-sm font-medium text-gray-700 mb-2">
                            Verification Code
                        </label>
                        <input
                            id="code"
                            type="text"
                            value={code}
                            onChange={(e) => setCode(e.target.value)}
                            placeholder="Enter the code from Telegram"
                            className="w-full px-4 py-3 border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-lg tracking-widest text-center font-mono"
                            disabled={loading}
                            autoFocus
                            maxLength={10}
                        />
                    </div>

                    <button
                        type="submit"
                        disabled={loading || !code.trim()}
                        className="w-full flex items-center justify-center gap-2 bg-gradient-to-r from-blue-600 to-indigo-600 text-white py-3 px-6 rounded-xl font-semibold hover:shadow-lg transform hover:-translate-y-0.5 transition-all disabled:opacity-50 disabled:cursor-not-allowed disabled:transform-none"
                    >
                        {loading ? (
                            <>
                                <Loader2 className="w-5 h-5 animate-spin" />
                                Verifying...
                            </>
                        ) : (
                            <>
                                <Send className="w-5 h-5" />
                                Verify & Connect
                            </>
                        )}
                    </button>
                </form>

                <p className="mt-6 text-center text-sm text-gray-500">
                    Didn't receive the code? Check your Telegram app or try again in a few moments.
                </p>
            </div>
        </div>
    )
}
