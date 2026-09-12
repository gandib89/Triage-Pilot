import { useState, useEffect, useRef } from 'react'
import { Check, Send } from 'lucide-react'
import dayjs from 'dayjs'
import api from '../api'
import { isStaff } from '../auth'
import { Button, ErrorNote, Panel, Skeleton } from './ui'
import { fieldClass } from './tokens'

const FOLLOW_UP_LIMIT = 3

function consecutiveCustomerMessages(messages) {
    let count = 0
    for (let i = messages.length - 1; i >= 0; i--) {
        if (messages[i].sender_role !== 'customer') break
        count++
    }
    return count
}

/** Follow-up thread on a ticket, shared by the customer and staff views. */
function MessageThread({ ticketId }) {
    const [messages, setMessages] = useState([])
    const [isLoading, setIsLoading] = useState(true)
    const [error, setError] = useState(null)
    const [draft, setDraft] = useState('')
    const [isSending, setIsSending] = useState(false)
    const [justSent, setJustSent] = useState(false)
    const sentTimeout = useRef(null)

    useEffect(() => {
        api.get(`/tickets/${ticketId}/messages/`)
            .then(res => setMessages(res.data))
            .catch(err => setError(err.message))
            .finally(() => setIsLoading(false))
    }, [ticketId])

    useEffect(() => () => clearTimeout(sentTimeout.current), [])

    const send = async () => {
        if (!draft.trim()) return
        setIsSending(true)
        setError(null)
        try {
            const res = await api.post(`/tickets/${ticketId}/messages/`, { body: draft })
            setMessages(prev => [...prev, res.data])
            setDraft('')
            setJustSent(true)
            sentTimeout.current = setTimeout(() => setJustSent(false), 1500)
        } catch (err) {
            const data = err.response?.data
            setError(data?.detail || (data ? JSON.stringify(data) : err.message))
        } finally {
            setIsSending(false)
        }
    }

    const waitingForStaff = !isStaff() && consecutiveCustomerMessages(messages) >= FOLLOW_UP_LIMIT
    const staffViewer = isStaff()

    return (
        <Panel className="mt-4" innerClassName="flex flex-col gap-7 p-7 sm:p-10">
            <div className="flex items-end justify-between gap-4">
                <div>
                    <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-ink-faint">Follow-up</p>
                    <h2 className="mt-3 text-xl">Conversation</h2>
                </div>
                {!isLoading && <span className="text-xs tabular-nums text-ink-faint">{messages.length} {messages.length === 1 ? 'message' : 'messages'}</span>}
            </div>

            {isLoading ? (
                <div className="space-y-4" role="status" aria-label="Loading messages">
                    <Skeleton className="h-20 w-[72%] rounded-2xl" />
                    <Skeleton className="ml-auto h-20 w-[64%] rounded-2xl" />
                </div>
            ) : messages.length === 0 ? (
                <div className="rounded-2xl bg-shell/70 px-5 py-8 text-center ring-1 ring-inset ring-hairline/60">
                    <p className="text-sm text-ink-dim">No follow-up messages yet.</p>
                    <p className="mt-1 text-xs text-ink-faint">Use this thread if the resolution needs clarification.</p>
                </div>
            ) : (
                <ul className="flex flex-col gap-4">
                    {messages.map(message => {
                        const own = staffViewer
                            ? message.sender_role !== 'customer'
                            : message.sender_role === 'customer'
                        return (
                            <li key={message.id} className={`flex ${own ? 'justify-end' : 'justify-start'}`}>
                                <article className={`w-fit max-w-[88%] rounded-2xl px-5 py-4 ring-1 ring-inset sm:max-w-[76%]
                                    ${own ? 'bg-accent/[0.07] ring-accent/15' : 'bg-shell ring-hairline/70'}`}>
                                    <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
                                        <span className="text-[13px] font-medium text-ink">
                                            {own ? 'You' : message.sender_username}
                                        </span>
                                        {message.sender_role !== 'customer' && (
                                            <span className="font-mono text-[10px] tracking-[0.1em] text-accent">staff</span>
                                        )}
                                        <time className="text-[11px] tabular-nums text-ink-faint" dateTime={message.created_at}>
                                            {dayjs(message.created_at).format('MMM D · h:mm A')}
                                        </time>
                                    </div>
                                    <p className="whitespace-pre-wrap text-[14px] leading-relaxed text-ink-dim">{message.body}</p>
                                </article>
                            </li>
                        )
                    })}
                </ul>
            )}

            {error && <ErrorNote>{error}</ErrorNote>}

            {waitingForStaff ? (
                <p className="text-sm text-ink-faint">
                    You've sent {FOLLOW_UP_LIMIT} follow-ups in a row — please wait for a staff reply before sending more.
                </p>
            ) : (
                <div className="flex flex-col items-stretch gap-3 sm:flex-row sm:items-end">
                    <textarea
                        aria-label="Follow-up message"
                        value={draft}
                        onChange={e => setDraft(e.target.value)}
                        placeholder="Write a follow-up…"
                        rows={2}
                        className={`${fieldClass} resize-none`}
                    />
                    <Button
                        icon={justSent ? Check : Send}
                        disabled={isSending || !draft.trim()}
                        loading={isSending}
                        onClick={send}
                    >
                        {justSent ? 'Sent' : 'Send'}
                    </Button>
                </div>
            )}
        </Panel>
    )
}

export default MessageThread
