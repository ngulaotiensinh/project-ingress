import { useState } from 'react'
import { MessageSquare, Zap, Shield, ArrowRight } from 'lucide-react'
import { getLoginUrl, setDevUser } from '../api/auth'

export default function LandingPage({ error, onDevLogin }) {
    const [devEmail, setDevEmail] = useState('')
    const [showDevLogin, setShowDevLogin] = useState(false)

    const loginUrl = getLoginUrl()
    const isLocalDev = !loginUrl

    const handleDevLogin = (e) => {
        e.preventDefault()
        if (devEmail.trim()) {
            setDevUser(devEmail.trim())
            window.location.reload()
        }
    }

    return (
        <div className="min-h-screen bg-gradient-to-br from-blue-50 via-white to-indigo-50">
            {/* Hero Section */}
            <div className="max-w-6xl mx-auto px-4 py-20">
                <div className="text-center">
                    <div className="inline-flex items-center justify-center w-20 h-20 bg-gradient-to-br from-blue-600 to-indigo-600 rounded-2xl shadow-lg mb-8">
                        <MessageSquare className="w-10 h-10 text-white" />
                    </div>

                    <h1 className="text-5xl font-bold text-gray-900 mb-6">
                        Telegram Tasks Ingress
                    </h1>

                    <p className="text-xl text-gray-600 max-w-2xl mx-auto mb-10">
                        Automatically extract and manage tasks from your Telegram groups.
                        Powered by AI to help you stay organized and never miss a deadline.
                    </p>

                    {error && (
                        <div className="mb-8 max-w-md mx-auto bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg">
                            {error}
                        </div>
                    )}

                    {/* Azure Login Button */}
                    {loginUrl && (
                        <a
                            href={loginUrl}
                            className="inline-flex items-center gap-3 bg-gradient-to-r from-blue-600 to-indigo-600 text-white px-8 py-4 rounded-xl text-lg font-semibold shadow-lg hover:shadow-xl transform hover:-translate-y-0.5 transition-all"
                        >
                            <svg className="w-6 h-6" viewBox="0 0 21 21" fill="none">
                                <rect x="1" y="1" width="9" height="9" fill="#f25022" />
                                <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
                                <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
                                <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
                            </svg>
                            Sign in with Microsoft
                            <ArrowRight className="w-5 h-5" />
                        </a>
                    )}

                    {/* Local Dev Login */}
                    {isLocalDev && (
                        <div className="max-w-md mx-auto">
                            {!showDevLogin ? (
                                <button
                                    onClick={() => setShowDevLogin(true)}
                                    className="inline-flex items-center gap-3 bg-gradient-to-r from-gray-600 to-gray-700 text-white px-8 py-4 rounded-xl text-lg font-semibold shadow-lg hover:shadow-xl transform hover:-translate-y-0.5 transition-all"
                                >
                                    🔧 Dev Login (Local Only)
                                    <ArrowRight className="w-5 h-5" />
                                </button>
                            ) : (
                                <form onSubmit={handleDevLogin} className="bg-white p-6 rounded-xl shadow-lg border">
                                    <p className="text-sm text-gray-500 mb-4">
                                        Enter your email to simulate login (must exist in users table)
                                    </p>
                                    <input
                                        type="email"
                                        value={devEmail}
                                        onChange={(e) => setDevEmail(e.target.value)}
                                        placeholder="your-email@example.com"
                                        className="w-full px-4 py-3 border rounded-lg mb-4 focus:outline-none focus:ring-2 focus:ring-blue-500"
                                        autoFocus
                                    />
                                    <button
                                        type="submit"
                                        className="w-full bg-blue-600 text-white py-3 rounded-lg font-semibold hover:bg-blue-700 transition-colors"
                                    >
                                        Login as Dev User
                                    </button>
                                </form>
                            )}
                        </div>
                    )}
                </div>

                {/* Features */}
                <div className="grid md:grid-cols-3 gap-8 mt-24">
                    <div className="bg-white p-8 rounded-2xl shadow-sm border border-gray-100 hover:shadow-md transition-shadow">
                        <div className="w-14 h-14 bg-blue-100 rounded-xl flex items-center justify-center mb-6">
                            <MessageSquare className="w-7 h-7 text-blue-600" />
                        </div>
                        <h3 className="text-xl font-semibold text-gray-900 mb-3">
                            Telegram Integration
                        </h3>
                        <p className="text-gray-600">
                            Connect your Telegram account and automatically capture tasks from group conversations.
                        </p>
                    </div>

                    <div className="bg-white p-8 rounded-2xl shadow-sm border border-gray-100 hover:shadow-md transition-shadow">
                        <div className="w-14 h-14 bg-indigo-100 rounded-xl flex items-center justify-center mb-6">
                            <Zap className="w-7 h-7 text-indigo-600" />
                        </div>
                        <h3 className="text-xl font-semibold text-gray-900 mb-3">
                            AI-Powered Extraction
                        </h3>
                        <p className="text-gray-600">
                            Our AI analyzes messages to extract tasks, deadlines, and assignees automatically.
                        </p>
                    </div>

                    <div className="bg-white p-8 rounded-2xl shadow-sm border border-gray-100 hover:shadow-md transition-shadow">
                        <div className="w-14 h-14 bg-green-100 rounded-xl flex items-center justify-center mb-6">
                            <Shield className="w-7 h-7 text-green-600" />
                        </div>
                        <h3 className="text-xl font-semibold text-gray-900 mb-3">
                            Secure & Private
                        </h3>
                        <p className="text-gray-600">
                            Enterprise-grade security with Microsoft authentication. Your data stays protected.
                        </p>
                    </div>
                </div>
            </div>

            {/* Footer */}
            <footer className="border-t border-gray-200 py-8 mt-20">
                <div className="max-w-6xl mx-auto px-4 text-center text-gray-500 text-sm">
                    © 2026 Telegram Tasks Ingress. Built with ❤️
                </div>
            </footer>
        </div>
    )
}
