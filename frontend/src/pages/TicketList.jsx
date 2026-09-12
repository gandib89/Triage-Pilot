import { useState, useEffect, useCallback } from 'react'
import { Link } from 'react-router-dom'
import { motion, useReducedMotion } from 'framer-motion'
import { Inbox, ArrowUpRight, Plus, ChevronLeft, ChevronRight } from 'lucide-react'
import dayjs from 'dayjs'
import api from '../api'
import { Button, EmptyState, ErrorState, Eyebrow, Loading, Panel, Tag } from '../components/ui'
import { hairline } from '../components/tokens'

const statusTone = {
    approved: 'success',
    rejected: 'danger',
    pending_review: 'violet',
    in_review: 'violet',
    closed: 'neutral',
}

const statusLabels = { in_review: 'pending', pending_review: 'pending review' }

function TicketList() {
    const reduce = useReducedMotion()
    const [tickets, setTickets] = useState([])
    const [page, setPage] = useState(1)
    const [pagination, setPagination] = useState({ count: 0, next: null, previous: null })
    const [isLoading, setIsLoading] = useState(true)
    const [error, setError] = useState(null)

    const load = useCallback(() => {
        api.get(`/tickets/?page=${page}`)
            .then(res => {
                const data = res.data
                setTickets(data.results || data)
                setPagination({
                    count: data.count ?? data.length,
                    next: data.next ?? null,
                    previous: data.previous ?? null,
                })
            })
            .catch(err => setError(err.message))
            .finally(() => setIsLoading(false))
    }, [page])

    useEffect(() => { load() }, [load])

    if (isLoading) return <Loading label="Loading tickets" />
    if (error) return <ErrorState title="Your tickets could not be loaded" onRetry={() => { setError(null); setIsLoading(true); load() }}>{error}</ErrorState>

    return (
        <div>
            <div className="mb-14 flex flex-col gap-8 sm:flex-row sm:items-end sm:justify-between">
                <div>
                    <Eyebrow>{pagination.count} total</Eyebrow>
                    <h1 className="mt-6 text-[clamp(2.25rem,6vw,3.5rem)]">Your tickets</h1>
                    <p className="mt-4 max-w-lg text-[15px] leading-relaxed text-ink-dim">
                        Follow every request from human review through resolution.
                    </p>
                </div>
                <Button to="/tickets/new" icon={Plus}>New ticket</Button>
            </div>

            {tickets.length === 0 ? (
                <EmptyState
                    icon={Inbox}
                    title="No tickets yet"
                    body="When something needs attention, start here. You’ll be able to follow the review and reply in one place."
                    actionLabel="Create your first ticket"
                    actionTo="/tickets/new"
                />
            ) : (
                <>
                <Panel innerClassName="overflow-hidden">
                    <div className="hidden grid-cols-[minmax(0,1fr)_8rem_6rem_2rem] gap-5 border-b border-hairline/70 px-6 py-3 font-mono text-[10px] uppercase tracking-[0.16em] text-ink-faint sm:grid">
                        <span>Request</span>
                        <span>Status</span>
                        <span>Created</span>
                        <span className="sr-only">Open</span>
                    </div>
                    <ul className="divide-y divide-hairline/70">
                        {tickets.map((ticket, i) => (
                            <motion.li
                                key={ticket.id}
                                initial={reduce ? false : { opacity: 0, y: 12 }}
                                animate={{ opacity: 1, y: 0 }}
                                transition={{ duration: 0.45, delay: i * 0.035, ease: [0.32, 0.72, 0, 1] }}
                            >
                                <Link
                                    to={`/tickets/${ticket.id}`}
                                    className="group grid gap-4 px-5 py-5 transition-colors duration-300 hover:bg-shell/75 sm:grid-cols-[minmax(0,1fr)_8rem_6rem_2rem] sm:items-center sm:gap-5 sm:px-6"
                                >
                                    <span className="min-w-0">
                                        <span className="block truncate text-[15px] font-medium text-ink">{ticket.subject}</span>
                                        <span className="mt-1 block truncate text-[13px] text-ink-faint">{ticket.body}</span>
                                    </span>
                                    <span className="flex items-center justify-between gap-3 sm:block">
                                        <Tag tone={statusTone[ticket.status] || 'neutral'}>
                                            {statusLabels[ticket.status] || ticket.status}
                                        </Tag>
                                        <span className="text-[12px] text-ink-faint sm:hidden">
                                            {dayjs(ticket.created_at).format('MMM D, YYYY')}
                                        </span>
                                    </span>
                                    <span className="hidden text-[12px] tabular-nums text-ink-faint sm:block">
                                        {dayjs(ticket.created_at).format('MMM D')}
                                    </span>
                                    <span className="hidden size-8 items-center justify-center rounded-full bg-shell text-ink-dim transition-transform duration-300 group-hover:translate-x-0.5 group-hover:-translate-y-px sm:flex">
                                        <ArrowUpRight size={14} {...hairline} />
                                    </span>
                                </Link>
                            </motion.li>
                        ))}
                    </ul>
                </Panel>
                {(pagination.previous || pagination.next) && (
                    <nav className="mt-5 flex items-center justify-between" aria-label="Ticket pages">
                        <button
                            type="button"
                            disabled={!pagination.previous}
                            onClick={() => { setIsLoading(true); setPage(p => Math.max(1, p - 1)) }}
                            className="inline-flex items-center gap-2 text-sm text-ink-dim disabled:opacity-35"
                        >
                            <ChevronLeft size={15} {...hairline} /> Previous
                        </button>
                        <span className="font-mono text-[11px] text-ink-faint">Page {page}</span>
                        <button
                            type="button"
                            disabled={!pagination.next}
                            onClick={() => { setIsLoading(true); setPage(p => p + 1) }}
                            className="inline-flex items-center gap-2 text-sm text-ink-dim disabled:opacity-35"
                        >
                            Next <ChevronRight size={15} {...hairline} />
                        </button>
                    </nav>
                )}
                </>
            )}
        </div>
    )
}

export default TicketList
