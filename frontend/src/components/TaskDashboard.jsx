import { useState, useEffect, useCallback, useRef } from 'react'
import { CheckCircle, Circle, Clock, AlertCircle, RefreshCw, MessageSquare, Send, X, LogOut, User, Users, Layers } from 'lucide-react'
import { apiClient } from '../api/auth'

const GROUP_KEY = 'dashboard_group'

// The API sends naive UTC timestamps ("2026-12-04T03:15:00"): without a zone,
// the browser would read them as local time.
function parseServerDate(value) {
    if (!value) return null
    const hasZone = /([zZ]|[+-]\d{2}:?\d{2})$/.test(value)
    const date = new Date(hasZone ? value : `${value}Z`)
    return Number.isNaN(date.getTime()) ? null : date
}

function formatTime(value) {
    const date = parseServerDate(value)
    if (!date) return null
    const now = new Date()
    const sameDay = date.toDateString() === now.toDateString()
    const time = date.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })
    if (sameDay) return time
    if (date.getFullYear() !== now.getFullYear()) {
        return date.toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit', year: 'numeric' })
    }
    const day = date.toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit' })
    return `${time} ${day}`
}

function formatFullTime(value) {
    const date = parseServerDate(value)
    return date ? date.toLocaleString('vi-VN') : ''
}

function readSavedGroup() {
    try {
        return localStorage.getItem(GROUP_KEY) || 'all'
    } catch {
        return 'all'
    }
}

function saveGroup(value) {
    try {
        localStorage.setItem(GROUP_KEY, value)
    } catch {
        // Storage blocked: the filter just won't be remembered.
    }
}

function GroupButton({ active, onClick, icon, label, count, pending }) {
    return (
        <button
            onClick={onClick}
            title={label}
            className={`w-full flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-left transition-colors ${active
                ? 'bg-blue-50 text-blue-700 font-semibold'
                : 'text-gray-600 hover:bg-gray-100'
                }`}
        >
            {icon}
            <span className="flex-1 min-w-0 truncate">{label}</span>
            {count !== undefined && (
                <span className={`text-xs tabular-nums ${active ? 'text-blue-600' : 'text-gray-400'}`}
                    title={`${pending} pending / ${count} total`}>
                    {pending > 0 ? `${pending}/${count}` : count}
                </span>
            )}
        </button>
    )
}

export default function TaskDashboard({ user, onLogout }) {
    const [tasks, setTasks] = useState([])
    const [groups, setGroups] = useState([])
    const [selectedGroup, setSelectedGroup] = useState(readSavedGroup)
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState(null)
    const [selectedTask, setSelectedTask] = useState(null)
    const [commentText, setCommentText] = useState("")
    const requestId = useRef(0)

    const fetchTasks = useCallback(async () => {
        const id = ++requestId.current
        try {
            const params = selectedGroup === 'all' ? {} : { chat_id: selectedGroup }
            const [tasksRes, groupsRes] = await Promise.all([
                apiClient.get('/tasks/', { params }),
                apiClient.get('/tasks/groups'),
            ])
            // A newer request (e.g. after switching group) already answered.
            if (id !== requestId.current) return
            setError(null)
            setTasks(tasksRes.data)
            setGroups(groupsRes.data)
            setSelectedTask(prev => prev ? (tasksRes.data.find(t => t.id === prev.id) || prev) : prev)
        } catch (err) {
            if (id !== requestId.current) return
            console.error(err)
            if (err.response?.status === 401) {
                setError("Session expired. Please login again.")
            } else {
                setError("Failed to connect to backend. Is it running?")
            }
        } finally {
            if (id === requestId.current) setLoading(false)
        }
    }, [selectedGroup])

    useEffect(() => {
        fetchTasks()
        const interval = setInterval(fetchTasks, 5000)
        return () => clearInterval(interval)
    }, [fetchTasks])

    const selectGroup = (value) => {
        const next = String(value)
        setSelectedGroup(next)
        saveGroup(next)
        setLoading(true)
    }

    const toggleStatus = async (task) => {
        const newStatus = task.status === 'DONE' ? 'PENDING' : 'DONE'
        try {
            setTasks(prev => prev.map(t => t.id === task.id ? { ...t, status: newStatus } : t))
            await apiClient.put(`/tasks/${task.id}/status`, null, { params: { status: newStatus } })
        } catch (err) {
            console.error("Failed to update status", err)
        } finally {
            fetchTasks()
        }
    }

    const handleAddComment = async (e) => {
        e.preventDefault()
        if (!commentText.trim() || !selectedTask) return

        try {
            await apiClient.post(`/tasks/${selectedTask.id}/comments`, { content: commentText })
            setCommentText("")
            fetchTasks()
        } catch (err) {
            console.error("Failed to add comment", err)
            alert("Failed to add comment")
        }
    }

    const totalTasks = groups.reduce((sum, g) => sum + g.task_count, 0)
    const totalPending = groups.reduce((sum, g) => sum + g.pending_count, 0)
    const activeGroup = groups.find(g => String(g.chat_id) === selectedGroup)

    return (
        <div className="min-h-screen bg-gray-50 text-gray-800 font-sans relative">
            {/* Header */}
            <header className="bg-white shadow-sm sticky top-0 z-20">
                <div className="max-w-7xl mx-auto px-4 py-4 flex justify-between items-center gap-4">
                    <div className="flex items-center gap-2 min-w-0">
                        <div className="bg-blue-600 p-2 rounded-lg flex-shrink-0">
                            <MessageSquare className="w-6 h-6 text-white" />
                        </div>
                        <h1 className="text-xl font-bold text-gray-900 truncate">Telegram Tasks Ingress</h1>
                    </div>
                    <div className="flex items-center gap-4 text-sm text-gray-500 flex-shrink-0">
                        <div className="hidden sm:flex items-center gap-1">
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
                        <div className="hidden md:flex items-center gap-2 px-3 py-1.5 bg-gray-100 rounded-full max-w-[16rem]">
                            <User className="w-4 h-4 flex-shrink-0" />
                            <span className="text-sm font-medium truncate">{user?.full_name || user?.email}</span>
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

            <div className="max-w-7xl mx-auto px-4 py-8 flex gap-6 items-start">
                {/* Group sidebar */}
                <aside className="hidden lg:block w-64 flex-shrink-0 sticky top-24">
                    <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-3">
                        <h2 className="px-3 pt-1 pb-2 text-xs uppercase font-semibold text-gray-400">Groups</h2>
                        <nav className="space-y-1 max-h-[calc(100vh-11rem)] overflow-y-auto">
                            <GroupButton
                                active={selectedGroup === 'all'}
                                onClick={() => selectGroup('all')}
                                icon={<Layers className="w-4 h-4 flex-shrink-0" />}
                                label="All groups"
                                count={totalTasks}
                                pending={totalPending}
                            />
                            {groups.map(group => (
                                <GroupButton
                                    key={group.chat_id}
                                    active={String(group.chat_id) === selectedGroup}
                                    onClick={() => selectGroup(group.chat_id)}
                                    icon={<Users className="w-4 h-4 flex-shrink-0" />}
                                    label={group.chat_title || String(group.chat_id)}
                                    count={group.task_count}
                                    pending={group.pending_count}
                                />
                            ))}
                            {groups.length === 0 && !loading && (
                                <p className="px-3 py-2 text-xs text-gray-400">No groups yet.</p>
                            )}
                        </nav>
                    </div>
                </aside>

                {/* Main Content */}
                <main className="flex-1 min-w-0">
                    {/* Group picker on small screens */}
                    <div className="lg:hidden mb-4">
                        <select
                            value={selectedGroup}
                            onChange={(e) => selectGroup(e.target.value)}
                            className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm bg-white"
                        >
                            <option value="all">All groups ({totalTasks})</option>
                            {groups.map(group => (
                                <option key={group.chat_id} value={String(group.chat_id)}>
                                    {group.chat_title || group.chat_id} ({group.task_count})
                                </option>
                            ))}
                        </select>
                    </div>

                    {selectedGroup !== 'all' && (
                        <h2 className="mb-4 text-lg font-semibold text-gray-900 break-words">
                            {activeGroup?.chat_title || 'Group'}
                        </h2>
                    )}

                    {error && (
                        <div className="mb-6 bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg flex items-center gap-2">
                            <AlertCircle className="w-5 h-5 flex-shrink-0" />
                            <p>{error}</p>
                        </div>
                    )}

                    {/* Task Table */}
                    <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-x-auto">
                        <table className="w-full min-w-[56rem] table-fixed text-left border-collapse">
                            <colgroup>
                                <col className="w-12" />
                                <col className="w-[20%]" />
                                <col />
                                <col className="w-24" />
                                <col className="w-32" />
                                {selectedGroup === 'all' && <col className="w-32" />}
                                <col className="w-36" />
                                <col className="w-16" />
                            </colgroup>
                            <thead>
                                <tr className="bg-gray-50 border-b border-gray-200 text-xs uppercase text-gray-500 font-semibold">
                                    <th className="p-4 text-center">✓</th>
                                    <th className="p-4">Title</th>
                                    <th className="p-4">Description</th>
                                    <th className="p-4">Assignee</th>
                                    <th className="p-4">Due Date</th>
                                    {selectedGroup === 'all' && <th className="p-4">Group</th>}
                                    <th className="p-4">Sender · Time</th>
                                    <th className="p-4 text-center">Msg</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-gray-100">
                                {tasks.map(task => (
                                    <tr key={task.id} className={`align-top hover:bg-gray-50 transition-colors ${task.status === 'DONE' ? 'bg-gray-50/50' : ''}`}>
                                        <td className="p-4 text-center">
                                            <button
                                                onClick={() => toggleStatus(task)}
                                                className={`transition-colors ${task.status === 'DONE' ? 'text-green-500' : 'text-gray-300 hover:text-gray-400'}`}
                                            >
                                                {task.status === 'DONE' ? <CheckCircle className="w-6 h-6" /> : <Circle className="w-6 h-6" />}
                                            </button>
                                        </td>
                                        <td className={`p-4 font-medium [overflow-wrap:anywhere] ${task.status === 'DONE' ? 'text-gray-400 line-through' : 'text-gray-900'}`}>
                                            <div className="line-clamp-3" title={task.title}>{task.title}</div>
                                        </td>
                                        <td className={`p-4 text-sm [overflow-wrap:anywhere] ${task.status === 'DONE' ? 'text-gray-400' : 'text-gray-600'}`}>
                                            {task.description ? (
                                                <button
                                                    onClick={() => setSelectedTask(task)}
                                                    className="text-left w-full hover:text-gray-900"
                                                    title="View full description"
                                                >
                                                    <span className="line-clamp-3 whitespace-pre-line">{task.description}</span>
                                                </button>
                                            ) : "-"}
                                        </td>
                                        <td className="p-4 text-sm text-gray-500">
                                            {task.assignee ? (
                                                <span className="inline-block max-w-full truncate align-top bg-blue-50 text-blue-700 px-2 py-1 rounded text-xs font-medium" title={task.assignee}>
                                                    {task.assignee}
                                                </span>
                                            ) : "-"}
                                        </td>
                                        <td className={`p-4 font-mono text-xs whitespace-nowrap ${task.due_date && new Date().toLocaleDateString('en-CA') === task.due_date
                                            ? 'text-red-600 font-bold'
                                            : 'text-gray-500'
                                            }`}>
                                            {task.due_date || "-"}
                                        </td>
                                        {selectedGroup === 'all' && (
                                            <td className="p-4 text-sm text-gray-500">
                                                <button
                                                    onClick={() => task.chat_id != null && selectGroup(task.chat_id)}
                                                    className="inline-block max-w-full truncate align-top border border-gray-200 px-2 py-1 rounded text-xs hover:border-blue-300 hover:text-blue-700"
                                                    title={task.chat_title || "N/A"}
                                                >
                                                    {task.chat_title || "N/A"}
                                                </button>
                                            </td>
                                        )}
                                        <td className="p-4 text-sm text-gray-500">
                                            <span className="inline-block max-w-full truncate align-top bg-gray-100 px-2 py-1 rounded text-xs font-medium" title={task.sender || "Unknown"}>
                                                {task.sender || "Unknown"}
                                            </span>
                                            {task.message_time && (
                                                <div className="mt-1 flex items-center gap-1 text-xs text-gray-400" title={formatFullTime(task.message_time)}>
                                                    <Clock className="w-3 h-3 flex-shrink-0" />
                                                    <span className="truncate">{formatTime(task.message_time)}</span>
                                                </div>
                                            )}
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
            </div>

            {/* Comment Modal */}
            {selectedTask && (
                <div className="fixed inset-0 bg-black/20 backdrop-blur-sm z-50 flex justify-end" onClick={() => setSelectedTask(null)}>
                    <div className="bg-white w-full max-w-md h-full shadow-2xl flex flex-col animate-slide-in" onClick={(e) => e.stopPropagation()}>
                        <div className="p-4 border-b flex justify-between items-center bg-gray-50">
                            <h2 className="font-bold text-lg text-gray-800">Task details</h2>
                            <button onClick={() => setSelectedTask(null)} className="text-gray-400 hover:text-gray-600">
                                <X className="w-6 h-6" />
                            </button>
                        </div>

                        <div className="p-4 bg-blue-50 border-b border-blue-100 max-h-[45vh] overflow-y-auto [overflow-wrap:anywhere]">
                            <h3 className="font-semibold text-blue-900 mb-1">{selectedTask.title}</h3>
                            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mb-2 text-xs text-blue-600">
                                {selectedTask.chat_title && <span>{selectedTask.chat_title}</span>}
                                {selectedTask.sender && <span>· {selectedTask.sender}</span>}
                                {selectedTask.message_time && <span>· {formatFullTime(selectedTask.message_time)}</span>}
                            </div>
                            {selectedTask.description && (
                                <p className="text-sm text-blue-800 whitespace-pre-wrap">{selectedTask.description}</p>
                            )}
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
                                    <div className="min-w-0 bg-gray-100 p-3 rounded-lg rounded-tl-none text-sm text-gray-800 [overflow-wrap:anywhere]">
                                        <p className="whitespace-pre-wrap">{comment.content}</p>
                                        <div className="text-[10px] text-gray-400 mt-1 text-right">
                                            {formatFullTime(comment.created_at)}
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
                                    className="flex-1 min-w-0 border border-gray-300 rounded-lg px-4 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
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
