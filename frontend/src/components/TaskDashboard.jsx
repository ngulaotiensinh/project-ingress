import { useState, useEffect, useCallback, useRef } from 'react'
import {
    CheckCircle, Circle, Clock, AlertCircle, RefreshCw, MessageSquare, Send, X,
    LogOut, User, Users, Layers, Paperclip, Download, FileText, Search, Eye, MessagesSquare
} from 'lucide-react'
import { apiClient } from '../api/auth'
import TelegramHealthBanner from './TelegramHealthBanner'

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

function formatFileSize(bytes) {
    if (!bytes && bytes !== 0) return ''
    if (bytes < 1024) return `${bytes} B`
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function isPreviewable(mimeType, fileName = '') {
    if (!mimeType) {
        return /\.(pdf|png|jpe?g|gif|webp|txt)$/i.test(fileName)
    }
    return mimeType.startsWith('image/') || mimeType === 'application/pdf' || mimeType.startsWith('text/')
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

function AttachmentChip({ att, compact = false }) {
    const downloadUrl = `/api/tasks/attachments/${att.id}`
    const previewUrl = `/api/tasks/attachments/${att.id}?inline=1`
    const canPreview = isPreviewable(att.mime_type, att.file_name)

    return (
        <div
            className={`inline-flex items-center gap-1.5 bg-amber-50 border border-amber-200 text-amber-900 rounded-md ${compact ? 'px-2 py-0.5 text-xs' : 'px-2.5 py-1 text-xs'}`}
            onClick={(e) => e.stopPropagation()}
        >
            <Paperclip className="w-3.5 h-3.5 flex-shrink-0 text-amber-600" />
            <span className="max-w-[14rem] truncate font-medium" title={att.file_name}>{att.file_name}</span>
            {att.file_size != null && !compact && (
                <span className="text-[11px] text-amber-700/80">({formatFileSize(att.file_size)})</span>
            )}
            {canPreview && (
                <a
                    href={previewUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="p-0.5 hover:bg-amber-100 rounded text-amber-700"
                    title="Xem trước"
                >
                    <Eye className="w-3.5 h-3.5" />
                </a>
            )}
            <a
                href={downloadUrl}
                download={att.file_name}
                className="p-0.5 hover:bg-amber-100 rounded text-amber-700"
                title="Tải xuống"
            >
                <Download className="w-3.5 h-3.5" />
            </a>
        </div>
    )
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

export default function TaskDashboard({ user, onLogout, telegramStatus, onRefreshTelegramStatus }) {
    const [activeView, setActiveView] = useState('tasks') // 'tasks' | 'files'
    const [tasks, setTasks] = useState([])
    const [groups, setGroups] = useState([])
    const [files, setFiles] = useState([])
    const [fileSearch, setFileSearch] = useState('')
    const [selectedGroup, setSelectedGroup] = useState(readSavedGroup)
    const [loading, setLoading] = useState(true)
    const [filesLoading, setFilesLoading] = useState(false)
    const [error, setError] = useState(null)

    const [selectedTask, setSelectedTask] = useState(null)
    const [drawerTab, setDrawerTab] = useState('context') // 'context' | 'comments'
    const [contextData, setContextData] = useState(null)
    const [contextLoading, setContextLoading] = useState(false)
    const [contextWindow, setContextWindow] = useState(5)
    const [commentText, setCommentText] = useState("")
    const requestId = useRef(0)

    const fetchTasks = useCallback(async () => {
        const id = ++requestId.current
        try {
            const params = selectedGroup === 'all' ? { limit: 500 } : { chat_id: selectedGroup, limit: 500 }
            const [tasksRes, groupsRes] = await Promise.all([
                apiClient.get('/tasks/', { params }),
                apiClient.get('/tasks/groups'),
            ])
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

    const fetchFiles = useCallback(async () => {
        setFilesLoading(true)
        try {
            const params = {}
            if (selectedGroup !== 'all') params.chat_id = selectedGroup
            if (fileSearch.trim()) params.q = fileSearch.trim()
            const res = await apiClient.get('/tasks/files', { params })
            setFiles(res.data)
        } catch (err) {
            console.error('Failed to fetch files', err)
        } finally {
            setFilesLoading(false)
        }
    }, [selectedGroup, fileSearch])

    const fetchTaskContext = useCallback(async (taskId, windowSize = 5) => {
        if (!taskId) return
        setContextLoading(true)
        try {
            const res = await apiClient.get(`/tasks/${taskId}/context`, {
                params: { before: windowSize, after: windowSize },
            })
            setContextData(res.data)
        } catch (err) {
            console.error('Failed to load context', err)
            setContextData(null)
        } finally {
            setContextLoading(false)
        }
    }, [])

    useEffect(() => {
        fetchTasks()
        const interval = setInterval(fetchTasks, 5000)
        return () => clearInterval(interval)
    }, [fetchTasks])

    useEffect(() => {
        if (activeView === 'files') {
            fetchFiles()
        }
    }, [activeView, fetchFiles])

    useEffect(() => {
        if (selectedTask) {
            fetchTaskContext(selectedTask.id, contextWindow)
        } else {
            setContextData(null)
        }
    }, [selectedTask?.id, contextWindow, fetchTaskContext])

    const openTaskDrawer = (task, initialTab = 'context') => {
        setSelectedTask(task)
        setDrawerTab(initialTab)
        setContextWindow(5)
    }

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
                    <div className="flex items-center gap-4 min-w-0">
                        <div className="flex items-center gap-2 min-w-0">
                            <div className="bg-blue-600 p-2 rounded-lg flex-shrink-0">
                                <MessageSquare className="w-6 h-6 text-white" />
                            </div>
                            <h1 className="text-xl font-bold text-gray-900 truncate">Telegram Tasks Ingress</h1>
                        </div>

                        {/* View switcher: Tasks vs Files */}
                        <div className="hidden sm:flex items-center bg-gray-100 p-1 rounded-lg">
                            <button
                                onClick={() => setActiveView('tasks')}
                                className={`px-3 py-1.5 rounded-md text-sm font-medium transition-colors flex items-center gap-1.5 ${activeView === 'tasks'
                                    ? 'bg-white text-blue-700 shadow-sm'
                                    : 'text-gray-600 hover:text-gray-900'
                                    }`}
                            >
                                <CheckCircle className="w-4 h-4" />
                                Tasks
                            </button>
                            <button
                                onClick={() => setActiveView('files')}
                                className={`px-3 py-1.5 rounded-md text-sm font-medium transition-colors flex items-center gap-1.5 ${activeView === 'files'
                                    ? 'bg-white text-blue-700 shadow-sm'
                                    : 'text-gray-600 hover:text-gray-900'
                                    }`}
                            >
                                <FileText className="w-4 h-4" />
                                Tài liệu
                            </button>
                        </div>
                    </div>

                    <div className="flex items-center gap-4 text-sm text-gray-500 flex-shrink-0">
                        <div className="hidden sm:flex items-center gap-1">
                            <span className={`w-2 h-2 rounded-full ${error ? 'bg-red-500' : 'bg-green-500'}`}></span>
                            {error ? "Disconnected" : "Connected"}
                        </div>
                        <button
                            onClick={() => activeView === 'files' ? fetchFiles() : fetchTasks()}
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

            <TelegramHealthBanner
                telegramStatus={telegramStatus}
                onRefreshTelegramStatus={onRefreshTelegramStatus}
            />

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
                    {/* Mobile view switcher & group picker */}
                    <div className="lg:hidden mb-4 space-y-2">
                        <div className="sm:hidden flex bg-gray-100 p-1 rounded-lg">
                            <button
                                onClick={() => setActiveView('tasks')}
                                className={`flex-1 py-1.5 rounded-md text-sm font-medium ${activeView === 'tasks' ? 'bg-white text-blue-700 shadow-sm' : 'text-gray-600'}`}
                            >
                                Tasks
                            </button>
                            <button
                                onClick={() => setActiveView('files')}
                                className={`flex-1 py-1.5 rounded-md text-sm font-medium ${activeView === 'files' ? 'bg-white text-blue-700 shadow-sm' : 'text-gray-600'}`}
                            >
                                Tài liệu
                            </button>
                        </div>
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

                    {activeView === 'tasks' ? (
                        /* Task Table */
                        <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-x-auto">
                            <table className="w-full min-w-[56rem] table-fixed text-left border-collapse">
                                <colgroup>
                                    <col className="w-12" />
                                    <col className="w-[20%]" />
                                    <col />
                                    <col className="w-24" />
                                    <col className="w-28" />
                                    {selectedGroup === 'all' && <col className="w-32" />}
                                    <col className="w-36" />
                                    <col className="w-24" />
                                </colgroup>
                                <thead>
                                    <tr className="bg-gray-50 border-b border-gray-200 text-xs uppercase text-gray-500 font-semibold">
                                        <th className="p-4 text-center">✓</th>
                                        <th className="p-4">Title</th>
                                        <th className="p-4">Description &amp; Files</th>
                                        <th className="p-4">Assignee</th>
                                        <th className="p-4">Due Date</th>
                                        {selectedGroup === 'all' && <th className="p-4">Group</th>}
                                        <th className="p-4">Sender · Time</th>
                                        <th className="p-4 text-center">Ngữ cảnh</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-gray-100">
                                    {tasks.map(task => (
                                        <tr
                                            key={task.id}
                                            className={`align-top hover:bg-gray-50 transition-colors ${task.status === 'DONE' ? 'bg-gray-50/50' : ''}`}
                                        >
                                            <td className="p-4 text-center">
                                                <button
                                                    onClick={() => toggleStatus(task)}
                                                    className={`transition-colors ${task.status === 'DONE' ? 'text-green-500' : 'text-gray-300 hover:text-gray-400'}`}
                                                >
                                                    {task.status === 'DONE' ? <CheckCircle className="w-6 h-6" /> : <Circle className="w-6 h-6" />}
                                                </button>
                                            </td>
                                            <td className={`p-4 font-medium [overflow-wrap:anywhere] ${task.status === 'DONE' ? 'text-gray-400 line-through' : 'text-gray-900'}`}>
                                                <button
                                                    onClick={() => openTaskDrawer(task, 'context')}
                                                    className="text-left w-full hover:text-blue-700"
                                                    title="Xem ngữ cảnh hội thoại"
                                                >
                                                    <div className="line-clamp-3">{task.title}</div>
                                                </button>
                                            </td>
                                            <td className={`p-4 text-sm [overflow-wrap:anywhere] ${task.status === 'DONE' ? 'text-gray-400' : 'text-gray-600'}`}>
                                                {task.description ? (
                                                    <button
                                                        onClick={() => openTaskDrawer(task, 'context')}
                                                        className="text-left w-full hover:text-gray-900"
                                                        title="Xem chi tiết & tin nhắn xung quanh"
                                                    >
                                                        <span className="line-clamp-3 whitespace-pre-line">{task.description}</span>
                                                    </button>
                                                ) : "-"}
                                                {task.attachments && task.attachments.length > 0 && (
                                                    <div className="mt-2 flex flex-wrap gap-1.5">
                                                        {task.attachments.map(att => (
                                                            <AttachmentChip key={att.id} att={att} compact />
                                                        ))}
                                                    </div>
                                                )}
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
                                                <div className="inline-flex items-center gap-1">
                                                    <button
                                                        onClick={() => openTaskDrawer(task, 'context')}
                                                        className="text-blue-600 hover:bg-blue-50 p-2 rounded-lg"
                                                        title="Xem tin nhắn trước/sau (Ngữ cảnh)"
                                                    >
                                                        <MessagesSquare className="w-5 h-5" />
                                                    </button>
                                                    <button
                                                        onClick={() => openTaskDrawer(task, 'comments')}
                                                        className="text-gray-500 hover:bg-gray-100 p-2 rounded-lg relative"
                                                        title="Bình luận"
                                                    >
                                                        <MessageSquare className="w-5 h-5" />
                                                        {task.comments && task.comments.length > 0 && (
                                                            <span className="absolute -top-0.5 -right-0.5 bg-red-500 text-white text-[10px] w-4 h-4 rounded-full flex items-center justify-center">
                                                                {task.comments.length}
                                                            </span>
                                                        )}
                                                    </button>
                                                </div>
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
                    ) : (
                        /* Saved Files / Attachments Library */
                        <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-hidden">
                            <div className="p-4 border-b border-gray-200 flex flex-col sm:flex-row gap-3 sm:items-center sm:justify-between bg-gray-50/70">
                                <div>
                                    <h3 className="font-semibold text-gray-900">Kho tài liệu từ Telegram</h3>
                                    <p className="text-xs text-gray-500">Tự động lưu file đính kèm từ các nhóm để tra cứu &amp; tải lại bất cứ lúc nào.</p>
                                </div>
                                <div className="relative sm:w-72">
                                    <Search className="w-4 h-4 text-gray-400 absolute left-3 top-1/2 -translate-y-1/2" />
                                    <input
                                        type="text"
                                        value={fileSearch}
                                        onChange={(e) => setFileSearch(e.target.value)}
                                        placeholder="Tìm theo tên file, người gửi..."
                                        className="w-full pl-9 pr-3 py-2 text-sm border border-gray-300 rounded-lg bg-white focus:outline-none focus:ring-2 focus:ring-blue-500"
                                    />
                                </div>
                            </div>

                            {filesLoading ? (
                                <div className="p-10 text-center text-gray-400 text-sm">Đang tải danh sách tài liệu...</div>
                            ) : files.length === 0 ? (
                                <div className="p-10 text-center text-gray-400">
                                    <FileText className="w-10 h-10 mx-auto mb-3 opacity-20" />
                                    <p className="text-sm">Chưa có file nào được lưu{fileSearch ? ' khớp từ khóa' : ''}.</p>
                                </div>
                            ) : (
                                <div className="divide-y divide-gray-100">
                                    {files.map(file => {
                                        const canPreview = isPreviewable(file.mime_type, file.file_name)
                                        return (
                                            <div key={file.id} className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-gray-50">
                                                <div className="min-w-0 flex-1">
                                                    <div className="flex items-center gap-2">
                                                        <Paperclip className="w-4 h-4 text-amber-600 flex-shrink-0" />
                                                        <span className="font-medium text-gray-900 truncate" title={file.file_name}>{file.file_name}</span>
                                                        {file.file_size != null && (
                                                            <span className="text-xs text-gray-400 flex-shrink-0">{formatFileSize(file.file_size)}</span>
                                                        )}
                                                    </div>
                                                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-500">
                                                        {file.chat_title && <span className="border border-gray-200 px-1.5 py-0.5 rounded">{file.chat_title}</span>}
                                                        {file.sender && <span>{file.sender}</span>}
                                                        {file.created_at && <span>{formatFullTime(file.created_at)}</span>}
                                                    </div>
                                                    {file.message_content && !file.message_content.startsWith('[File:') && (
                                                        <p className="mt-1 text-xs text-gray-600 line-clamp-2">{file.message_content}</p>
                                                    )}
                                                </div>
                                                <div className="flex items-center gap-2 flex-shrink-0">
                                                    {canPreview && (
                                                        <a
                                                            href={`/api/tasks/attachments/${file.id}?inline=1`}
                                                            target="_blank"
                                                            rel="noreferrer"
                                                            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-gray-700 bg-gray-100 hover:bg-gray-200 rounded-lg"
                                                        >
                                                            <Eye className="w-3.5 h-3.5" />
                                                            Xem
                                                        </a>
                                                    )}
                                                    <a
                                                        href={`/api/tasks/attachments/${file.id}`}
                                                        download={file.file_name}
                                                        className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-white bg-blue-600 hover:bg-blue-700 rounded-lg"
                                                    >
                                                        <Download className="w-3.5 h-3.5" />
                                                        Tải về
                                                    </a>
                                                </div>
                                            </div>
                                        )
                                    })}
                                </div>
                            )}
                        </div>
                    )}
                </main>
            </div>

            {/* Task Details, Chat Context & Comments Slide-over Drawer */}
            {selectedTask && (
                <div className="fixed inset-0 bg-black/25 backdrop-blur-sm z-50 flex justify-end" onClick={() => setSelectedTask(null)}>
                    <div className="bg-white w-full max-w-xl h-full shadow-2xl flex flex-col animate-slide-in" onClick={(e) => e.stopPropagation()}>
                        {/* Drawer Header */}
                        <div className="p-4 border-b flex justify-between items-center bg-gray-50">
                            <h2 className="font-bold text-lg text-gray-800">Chi tiết công việc</h2>
                            <button onClick={() => setSelectedTask(null)} className="text-gray-400 hover:text-gray-600">
                                <X className="w-6 h-6" />
                            </button>
                        </div>

                        {/* Task Summary */}
                        <div className="p-4 bg-blue-50 border-b border-blue-100 max-h-[32vh] overflow-y-auto [overflow-wrap:anywhere]">
                            <h3 className="font-semibold text-blue-950 mb-1">{selectedTask.title}</h3>
                            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mb-2 text-xs text-blue-700">
                                {selectedTask.chat_title && <span className="font-medium">{selectedTask.chat_title}</span>}
                                {selectedTask.sender && <span>· {selectedTask.sender}</span>}
                                {selectedTask.message_time && <span>· {formatFullTime(selectedTask.message_time)}</span>}
                                {selectedTask.assignee && <span>· Giao: <strong>{selectedTask.assignee}</strong></span>}
                                {selectedTask.due_date && <span>· Hạn: <strong>{selectedTask.due_date}</strong></span>}
                            </div>
                            {selectedTask.description && (
                                <p className="text-sm text-blue-900 whitespace-pre-wrap">{selectedTask.description}</p>
                            )}
                            {selectedTask.attachments && selectedTask.attachments.length > 0 && (
                                <div className="mt-2.5 flex flex-wrap gap-2">
                                    {selectedTask.attachments.map(att => (
                                        <AttachmentChip key={att.id} att={att} />
                                    ))}
                                </div>
                            )}
                        </div>

                        {/* Drawer Tabs */}
                        <div className="flex border-b border-gray-200 bg-white px-4">
                            <button
                                onClick={() => setDrawerTab('context')}
                                className={`py-2.5 px-3 text-sm font-medium border-b-2 transition-colors flex items-center gap-1.5 ${drawerTab === 'context'
                                    ? 'border-blue-600 text-blue-700'
                                    : 'border-transparent text-gray-500 hover:text-gray-800'
                                    }`}
                            >
                                <MessagesSquare className="w-4 h-4" />
                                Ngữ cảnh hội thoại
                            </button>
                            <button
                                onClick={() => setDrawerTab('comments')}
                                className={`py-2.5 px-3 text-sm font-medium border-b-2 transition-colors flex items-center gap-1.5 ${drawerTab === 'comments'
                                    ? 'border-blue-600 text-blue-700'
                                    : 'border-transparent text-gray-500 hover:text-gray-800'
                                    }`}
                            >
                                <MessageSquare className="w-4 h-4" />
                                Bình luận ({selectedTask.comments?.length || 0})
                            </button>
                        </div>

                        {/* Drawer Body */}
                        {drawerTab === 'context' ? (
                            <div className="flex-1 overflow-y-auto p-4 space-y-3 bg-gray-50/50">
                                {contextLoading ? (
                                    <div className="text-center text-gray-400 py-10 text-sm">Đang tải tin nhắn xung quanh...</div>
                                ) : !contextData || contextData.messages.length === 0 ? (
                                    <div className="text-center text-gray-400 py-10 text-sm">
                                        Không tìm thấy tin nhắn ngữ cảnh cho task này.
                                    </div>
                                ) : (
                                    <>
                                        {contextData.messages.map(msg => (
                                            <div
                                                key={msg.id}
                                                className={`p-3 rounded-xl border text-sm [overflow-wrap:anywhere] ${msg.is_source
                                                    ? 'bg-blue-50 border-blue-300 shadow-sm ring-1 ring-blue-200'
                                                    : 'bg-white border-gray-200'
                                                    }`}
                                            >
                                                <div className="flex items-center justify-between gap-2 mb-1">
                                                    <div className="flex items-center gap-2 min-w-0">
                                                        <span className={`font-semibold text-xs truncate ${msg.is_source ? 'text-blue-900' : 'text-gray-800'}`}>
                                                            {msg.sender || 'Unknown'}
                                                        </span>
                                                        {msg.is_source && (
                                                            <span className="px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide bg-blue-600 text-white rounded">
                                                                Tin nhắn gốc
                                                            </span>
                                                        )}
                                                    </div>
                                                    <span className="text-[11px] text-gray-400 flex-shrink-0">
                                                        {formatFullTime(msg.created_at)}
                                                    </span>
                                                </div>
                                                <p className="whitespace-pre-wrap text-gray-800">{msg.content || '(Không có nội dung văn bản)'}</p>
                                                {msg.attachments && msg.attachments.length > 0 && (
                                                    <div className="mt-2 flex flex-wrap gap-1.5">
                                                        {msg.attachments.map(att => (
                                                            <AttachmentChip key={att.id} att={att} />
                                                        ))}
                                                    </div>
                                                )}
                                            </div>
                                        ))}

                                        {contextWindow < 15 && (
                                            <div className="pt-2 text-center">
                                                <button
                                                    onClick={() => setContextWindow(15)}
                                                    className="text-xs font-medium text-blue-600 hover:text-blue-800 hover:underline"
                                                >
                                                    Tải thêm tin nhắn trước / sau (±15 tin)
                                                </button>
                                            </div>
                                        )}
                                    </>
                                )}
                            </div>
                        ) : (
                            <>
                                <div className="flex-1 overflow-y-auto p-4 space-y-4">
                                    {(!selectedTask.comments || selectedTask.comments.length === 0) && (
                                        <div className="text-center text-gray-400 py-10 text-sm">
                                            Chưa có bình luận nào.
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
                                            placeholder="Viết bình luận..."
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
                            </>
                        )}
                    </div>
                </div>
            )}
        </div>
    )
}
