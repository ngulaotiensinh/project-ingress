import { useState, useEffect } from 'react'
import axios from 'axios'
import { CheckCircle, Circle, Clock, AlertCircle, RefreshCw, MessageSquare, Send, X, LogOut, User } from 'lucide-react'

const API_URL = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000/api/tasks"

export default function TaskDashboard({ user, onLogout }) {
    const [tasks, setTasks] = useState([])
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState(null)
    const [selectedTask, setSelectedTask] = useState(null)
    const [commentText, setCommentText] = useState("")

    // Get auth token
    const getAuthHeaders = () => {
        const token = localStorage.getItem('auth_token')
        return token ? { Authorization: `Bearer ${token}` } : {}
    }

    const fetchTasks = async () => {
        try {
            setError(null)
            const response = await axios.get(API_URL, { headers: getAuthHeaders() })
            setTasks(response.data)

            if (selectedTask) {
                const updated = response.data.find(t => t.id === selectedTask.id)
                if (updated) setSelectedTask(updated)
            }
        } catch (err) {
            console.error(err)
            if (err.response?.status === 401) {
                setError("Session expired. Please login again.")
            } else {
                setError("Failed to connect to backend. Is it running?")
            }
        } finally {
            setLoading(false)
        }
    }

    useEffect(() => {
        fetchTasks()
        const interval = setInterval(fetchTasks, 5000)
        return () => clearInterval(interval)
    }, [])

    const toggleStatus = async (task) => {
        const newStatus = task.status === 'DONE' ? 'PENDING' : 'DONE'
        try {
            const updatedTasks = tasks.map(t => t.id === task.id ? { ...t, status: newStatus } : t)
            setTasks(updatedTasks)

            await axios.put(`${API_URL}/${task.id}/status?status=${newStatus}`, null, { headers: getAuthHeaders() })
            fetchTasks()
        } catch (err) {
            console.error("Failed to update status", err)
            fetchTasks()
        }
    }

    const handleAddComment = async (e) => {
        e.preventDefault()
        if (!commentText.trim() || !selectedTask) return

        try {
            await axios.post(`${API_URL}/${selectedTask.id}/comments`, { content: commentText }, { headers: getAuthHeaders() })
            setCommentText("")
            fetchTasks()
        } catch (err) {
            console.error("Failed to add comment", err)
            alert("Failed to add comment")
        }
    }

    return (
        <div className="min-h-screen bg-gray-50 text-gray-800 font-sans relative">
            {/* Header */}
            <header className="bg-white shadow-sm sticky top-0 z-10">
                <div className="max-w-6xl mx-auto px-4 py-4 flex justify-between items-center">
                    <div className="flex items-center gap-2">
                        <div className="bg-blue-600 p-2 rounded-lg">
                            <MessageSquare className="w-6 h-6 text-white" />
                        </div>
                        <h1 className="text-xl font-bold text-gray-900">Telegram Tasks Ingress</h1>
                    </div>
                    <div className="flex items-center gap-4 text-sm text-gray-500">
                        <div className="flex items-center gap-1">
                            <span className={`w-2 h-2 rounded-full ${error ? 'bg-red-500' : 'bg-green-500'}`}></span>
                            {error ? "Disconnected" : "Connected"}
                        </div>
                        <button
                            onClick={fetchTasks}
                            className="p-2 hover:bg-gray-100 rounded-full transition-colors"
                            title="Refresh"
                        >
                            <RefreshCw className="w-4 h-4" />
                        </button>

                        {/* User Info */}
                        <div className="flex items-center gap-2 px-3 py-1.5 bg-gray-100 rounded-full">
                            <User className="w-4 h-4" />
                            <span className="text-sm font-medium">{user?.full_name || user?.email}</span>
                        </div>

                        <button
                            onClick={onLogout}
                            className="p-2 hover:bg-red-50 text-red-600 rounded-full transition-colors"
                            title="Logout"
                        >
                            <LogOut className="w-4 h-4" />
                        </button>
                    </div>
                </div>
            </header>

            {/* Main Content */}
            <main className="max-w-6xl mx-auto px-4 py-8">

                {error && (
                    <div className="mb-6 bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg flex items-center gap-2">
                        <AlertCircle className="w-5 h-5 flex-shrink-0" />
                        <p>{error}</p>
                    </div>
                )}

                {/* Task Table */}
                <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-hidden">
                    <table className="w-full text-left border-collapse">
                        <thead>
                            <tr className="bg-gray-50 border-b border-gray-200 text-xs uppercase text-gray-500 font-semibold">
                                <th className="p-4 w-12 text-center">✓</th>
                                <th className="p-4 w-1/5">Title</th>
                                <th className="p-4 w-1/4">Description</th>
                                <th className="p-4 w-24">Assignee</th>
                                <th className="p-4 w-24">Due Date</th>
                                <th className="p-4 w-32">Group</th>
                                <th className="p-4 w-24">Sender</th>
                                <th className="p-4 w-16 text-center">Msg</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-gray-100">
                            {tasks.map(task => (
                                <tr key={task.id} className={`hover:bg-gray-50 transition-colors ${task.status === 'DONE' ? 'bg-gray-50/50' : ''}`}>
                                    <td className="p-4 text-center">
                                        <button
                                            onClick={() => toggleStatus(task)}
                                            className={`transition-colors ${task.status === 'DONE' ? 'text-green-500' : 'text-gray-300 hover:text-gray-400'}`}
                                        >
                                            {task.status === 'DONE' ? <CheckCircle className="w-6 h-6" /> : <Circle className="w-6 h-6" />}
                                        </button>
                                    </td>
                                    <td className={`p-4 font-medium ${task.status === 'DONE' ? 'text-gray-400 line-through' : 'text-gray-900'}`}>
                                        {task.title}
                                    </td>
                                    <td className={`p-4 text-sm ${task.status === 'DONE' ? 'text-gray-400' : 'text-gray-600'}`}>
                                        <div className="line-clamp-2">{task.description || "-"}</div>
                                    </td>
                                    <td className="p-4 text-sm text-gray-500">
                                        {task.assignee ? (
                                            <span className="inline-block bg-blue-50 text-blue-700 px-2 py-1 rounded text-xs font-medium">
                                                {task.assignee}
                                            </span>
                                        ) : "-"}
                                    </td>
                                    <td className={`p-4 text-sm font-mono text-xs ${task.due_date && new Date().toLocaleDateString('en-CA') === task.due_date
                                        ? 'text-red-600 font-bold'
                                        : 'text-gray-500'
                                        }`}>
                                        {task.due_date || "-"}
                                    </td>
                                    <td className="p-4 text-sm text-gray-500">
                                        <span className="inline-block border border-gray-200 px-2 py-1 rounded text-xs">
                                            {task.chat_title || "N/A"}
                                        </span>
                                    </td>
                                    <td className="p-4 text-sm text-gray-500">
                                        <span className="inline-block bg-gray-100 px-2 py-1 rounded text-xs font-medium">
                                            {task.sender || "Unknown"}
                                        </span>
                                    </td>
                                    <td className="p-4 text-center">
                                        <button
                                            onClick={() => setSelectedTask(task)}
                                            className="text-blue-600 hover:bg-blue-50 p-2 rounded-lg relative"
                                            title="View Comments"
                                        >
                                            <MessageSquare className="w-5 h-5" />
                                            {task.comments && task.comments.length > 0 && (
                                                <span className="absolute -top-1 -right-1 bg-red-500 text-white text-[10px] w-4 h-4 rounded-full flex items-center justify-center">
                                                    {task.comments.length}
                                                </span>
                                            )}
                                        </button>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>

                    {!loading && tasks.length === 0 && (
                        <div className="p-10 text-center text-gray-400">
                            <Clock className="w-10 h-10 mx-auto mb-3 opacity-20" />
                            <p>No tasks yet.</p>
                        </div>
                    )}
                </div>
            </main>

            {/* Comment Modal */}
            {selectedTask && (
                <div className="fixed inset-0 bg-black/20 backdrop-blur-sm z-50 flex justify-end">
                    <div className="bg-white w-full max-w-md h-full shadow-2xl flex flex-col animate-slide-in">
                        <div className="p-4 border-b flex justify-between items-center bg-gray-50">
                            <h2 className="font-bold text-lg text-gray-800">Comments</h2>
                            <button onClick={() => setSelectedTask(null)} className="text-gray-400 hover:text-gray-600">
                                <X className="w-6 h-6" />
                            </button>
                        </div>

                        <div className="p-4 bg-blue-50 border-b border-blue-100">
                            <h3 className="font-semibold text-blue-900 mb-1">{selectedTask.title}</h3>
                            <p className="text-xs text-blue-700 line-clamp-2">{selectedTask.description}</p>
                        </div>

                        <div className="flex-1 overflow-y-auto p-4 space-y-4">
                            {(!selectedTask.comments || selectedTask.comments.length === 0) && (
                                <div className="text-center text-gray-400 py-10 text-sm">
                                    No comments yet. Be the first to add one!
                                </div>
                            )}

                            {selectedTask.comments?.map(comment => (
                                <div key={comment.id} className="flex gap-3">
                                    <div className="w-8 h-8 rounded-full bg-gray-200 flex items-center justify-center text-xs font-bold text-gray-500 flex-shrink-0">
                                        U
                                    </div>
                                    <div className="bg-gray-100 p-3 rounded-lg rounded-tl-none text-sm text-gray-800">
                                        <p>{comment.content}</p>
                                        <div className="text-[10px] text-gray-400 mt-1 text-right">
                                            {new Date(comment.created_at).toLocaleString()}
                                        </div>
                                    </div>
                                </div>
                            ))}
                        </div>

                        <div className="p-4 border-t bg-white">
                            <form onSubmit={handleAddComment} className="flex gap-2">
                                <input
                                    type="text"
                                    value={commentText}
                                    onChange={(e) => setCommentText(e.target.value)}
                                    placeholder="Write a comment..."
                                    className="flex-1 border border-gray-300 rounded-lg px-4 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
                                />
                                <button
                                    type="submit"
                                    disabled={!commentText.trim()}
                                    className="bg-blue-600 text-white p-2 rounded-lg hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
                                >
                                    <Send className="w-5 h-5" />
                                </button>
                            </form>
                        </div>
                    </div>
                </div>
            )}
        </div>
    )
}
