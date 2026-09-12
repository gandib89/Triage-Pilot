import { useState, useEffect, useCallback } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { motion, useReducedMotion } from 'framer-motion'
import { ListChecks, ArrowUpRight, ChevronLeft, ChevronRight } from 'lucide-react'
import dayjs from 'dayjs'
import api from '../api'
import { EmptyState, ErrorState, Eyebrow, Loading, Panel, Tag } from '../components/ui'
import { hairline, urgencyTone, triageState, triageTone } from '../components/tokens'

function TriageQueue() {
    const location = useLocation()
    const reduce = useReducedMotion()
    const [showAll, setShowAll] = useState(false)
    const [page, setPage] = useState(1)
    const [decisions, setDecisions] = useState([])
    const [pagination, setPagination] = useState({ count: 0, next: null, previous: null })
    const [isLoading, setIsLoading] = useState(true)
    const [error, setError] = useState(null)
    const [notice, setNotice] = useState(location.state?.notice || null)

    const load = useCallback(() => {
        const query = new URLSearchParams({ page: String(page) })
        if (!showAll) query.set('status', 'pending')
        return api
        .get(`/decisions/?${query.toString()}`)
        .then(res => {
            const data = res.data
            setDecisions(data.results || data)
            setPagination({
                count: data.count ?? data.length,
                next: data.next ?? null,
                previous: data.previous ?? null,
            })
        })
        .catch(err => setError(err.message))
        .finally(() => setIsLoading(false))
    }, [showAll, page])

    useEffect(() => { load() }, [load])

    // Triage runs in the background, so rows land in the queue before the
    // agent has filled them in. Poll only while something is still running.
    const isRunning = decisions.some(d => triageState(d) === 'running')
    useEffect(() => {
        if (!isRunning) return
        const id = setInterval(load, 5000)
        return () => clearInterval(id)
    }, [isRunning, load])

    const setTab = value => {
        setError(null)
        setIsLoading(true)
        setPage(1)
        setShowAll(value)
    }

    if (isLoading) return <Loading label="Loading queue" />
    if (error) return <ErrorState title="The queue could not be loaded" onRetry={() => { setError(null); setIsLoading(true); load() }}>{error}</ErrorState>

    return (
        <div>
            <div className="mb-12 flex flex-wrap items-end justify-between gap-7">
                <div>
                    <Eyebrow>
                        <span className="size-1 rounded-full bg-accent" />
                        {showAll ? `${pagination.count} total` : `${pagination.count} awaiting review`}
                    </Eyebrow>
                    <h1 className="mt-6 text-[clamp(2.25rem,6vw,3.5rem)]">Triage queue</h1>
                    <p className="mt-4 max-w-xl text-[15px] leading-relaxed text-ink-dim">
                        Review the customer’s request, the agent’s reasoning, and the evidence before anything is sent.
                    </p>
                </div>
                <div className="flex rounded-full bg-shell p-1 ring-1 ring-inset ring-hairline/70" role="group" aria-label="Queue view">
                    <button
                        type="button"
                        onClick={() => setTab(false)}
                        aria-pressed={!showAll}
                        className={`cursor-pointer rounded-full px-4 py-2 text-sm transition-all duration-300 ease-fluid ${!showAll ? 'bg-core text-ink shadow-sm ring-1 ring-inset ring-hairline/60' : 'text-ink-dim hover:text-ink'}`}
                    >
                        Pending
                    </button>
                    <button
                        type="button"
                        onClick={() => setTab(true)}
                        aria-pressed={showAll}
                        className={`cursor-pointer rounded-full px-4 py-2 text-sm transition-all duration-300 ease-fluid ${showAll ? 'bg-core text-ink shadow-sm ring-1 ring-inset ring-hairline/60' : 'text-ink-dim hover:text-ink'}`}
                    >
                        All
                    </button>
                </div>
            </div>

            {notice && (
                <div className="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-success/[0.08] px-5 py-4 text-sm text-ink ring-1 ring-inset ring-success/20" role="status">
                    <span>{notice.message}</span>
                    <span className="flex items-center gap-4">
                        <Link to={`/triage/${notice.decisionId}`} className="font-medium text-success underline underline-offset-4">View decision</Link>
                        <button type="button" onClick={() => setNotice(null)} className="cursor-pointer text-ink-dim hover:text-ink" aria-label="Dismiss confirmation">Dismiss</button>
                    </span>
                </div>
            )}

            {decisions.length === 0 ? (
                <EmptyState
                    icon={ListChecks}
                    title={showAll ? 'No decisions yet' : 'Queue clear'}
                    body={showAll
                        ? 'Decisions will appear here when customers submit tickets.'
                        : 'Every current proposal has been reviewed. You can look through the decision history while you wait.'}
                    actionLabel={!showAll ? 'View decision history' : undefined}
                    onAction={!showAll ? () => setTab(true) : undefined}
                />
            ) : (
                <>
                <Panel innerClassName="overflow-hidden">
                    <div className="hidden grid-cols-[minmax(0,1fr)_7rem_8rem_5rem_2rem] gap-4 border-b border-hairline/70 px-6 py-3 font-mono text-[10px] uppercase tracking-[0.16em] text-ink-faint lg:grid">
                        <span>Ticket</span>
                        <span>Urgency</span>
                        <span>Decision</span>
                        <span>Received</span>
                        <span className="sr-only">Review</span>
                    </div>
                    <ul className="divide-y divide-hairline/70">
                        {decisions.map((decision, i) => {
                            const state = triageState(decision)
                            const decisionLabel = decision.human_decision
                                || (state === 'running' ? 'triaging'
                                    : state === 'failed' ? 'failed'
                                        : state === 'cancelled' ? 'cancelled' : 'review')
                            const decisionTone = decision.human_decision
                                ? decision.human_decision === 'rejected' ? 'danger' : 'success'
                                : state === 'ready' ? 'accent' : triageTone[state]
                            return (
                                <motion.li
                                    key={decision.id}
                                    initial={reduce ? false : { opacity: 0, y: 12 }}
                                    animate={{ opacity: 1, y: 0 }}
                                    transition={{ duration: 0.45, delay: i * 0.035, ease: [0.32, 0.72, 0, 1] }}
                                >
                                    <Link
                                        to={`/triage/${decision.id}`}
                                        className="group grid gap-4 px-5 py-5 transition-colors duration-300 hover:bg-shell/75 lg:grid-cols-[minmax(0,1fr)_7rem_8rem_5rem_2rem] lg:items-center lg:gap-4 lg:px-6"
                                    >
                                        <span className="min-w-0">
                                            <span className="flex min-w-0 items-center gap-2">
                                                <span className="truncate text-[15px] font-medium text-ink">{decision.ticket.subject}</span>
                                                <Tag className="hidden shrink-0 sm:inline-flex">{decision.ticket.category || 'uncategorized'}</Tag>
                                            </span>
                                            <span className="mt-1 block truncate text-[13px] text-ink-faint">
                                                {decision.proposed_action || decision.triage_error || 'Agent is reading the ticket and searching the knowledge base…'}
                                            </span>
                                        </span>
                                        <span className="flex flex-wrap items-center gap-2 lg:contents">
                                            <Tag tone={urgencyTone[decision.ticket.urgency] || 'neutral'}>
                                                {decision.ticket.urgency || 'unset'}
                                            </Tag>
                                            <Tag tone={decisionTone}>{decisionLabel}</Tag>
                                            <span className="ml-auto text-[12px] tabular-nums text-ink-faint lg:ml-0">
                                                {dayjs(decision.ticket.created_at).format('MMM D')}
                                            </span>
                                            <span className="hidden size-8 items-center justify-center rounded-full bg-shell text-ink-dim transition-transform duration-300 group-hover:translate-x-0.5 group-hover:-translate-y-px lg:flex">
                                                <ArrowUpRight size={14} {...hairline} />
                                            </span>
                                        </span>
                                    </Link>
                                </motion.li>
                            )
                        })}
                    </ul>
                </Panel>
                {(pagination.previous || pagination.next) && (
                    <nav className="mt-5 flex items-center justify-between" aria-label="Triage queue pages">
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

export default TriageQueue
