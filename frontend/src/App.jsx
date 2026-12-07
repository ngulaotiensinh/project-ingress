import { Loader2 } from 'lucide-react'
import { useAuth } from './hooks/useAuth'
import LandingPage from './components/LandingPage'
import TaskDashboard from './components/TaskDashboard'

function App() {
  const {
    user,
    telegramStatus,
    loading,
    error,
    isLoggedIn,
    refreshTelegramStatus,
    logout
  } = useAuth()

  // Loading state
  if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <Loader2 className="w-12 h-12 text-blue-600 animate-spin mx-auto mb-4" />
          <p className="text-gray-500">Loading...</p>
        </div>
      </div>
    )
  }

  // Not logged in -> Landing Page
  if (!isLoggedIn) {
    return <LandingPage error={error} />
  }

  // Authenticated -> Task Dashboard (outage banner + inline ADMIN re-login live on the dashboard)
  return (
    <TaskDashboard
      user={user}
      onLogout={logout}
      telegramStatus={telegramStatus}
      onRefreshTelegramStatus={refreshTelegramStatus}
    />
  )
}

export default App
