import { useState, useEffect, useCallback } from 'react'
import { useParams, useNavigate, Link } from 'react-router-dom'
import dayjs from 'dayjs'
import { Check, Pencil, X, ArrowLeft, FileText, Trash2, RotateCw } from 'lucide-react'
import api from '../api'
import { Button, ErrorNote, Eyebrow, Loading, Panel, Tag } from '../components/ui'
import { fieldClass, hairline, urgencyTone, triageState } from '../components/tokens'
import MessageThread from '../components/MessageThread'

function Block({ label, children, className = '' }) {
    return (
        <div className={className}>
            <p className="mb-3 font-mono text-[10px] uppercase tracking-[0.18em] text-ink-faint">{label}</p>
            {children}
        </div>
    )
}

function Quote({ children, tone = 'neutral' }) {
    return (
        <p className={`whitespace-pre-wrap rounded-2xl p-5 text-[14.5px] leading-relaxed ring-1 ring-inset
            ${tone === 'accent'
                ? 'bg-accent/[0.055] text-ink ring-accent/15'
                : 'bg-shell text-ink-dim ring-hairline/70'}`}>
            {children}
        </p>
    )
}

// An escalation has no drafted reply: its proposed_action is an internal note,
// so staff start from a blank reply instead of editing that note.
const draftOf = d => d.reply_drafted ? d.proposed_action : ''

function DecisionDetail() {
    const { id } = useParams()
    const navigate = useNavigate()
    const [decision, setDecision] = useState(null)
    const [isLoading, setIsLoading] = useState(true)
    const [error, setError] = useState(null)
    const [isEditing, setIsEditing] = useState(false)
    const [editedText, setEditedText] = useState('')
    const [isSubmitting, setIsSubmitting] = useState(false)
    const [pendingDecision, setPendingDecision] = useState(null)
    const [isDeleting, setIsDeleting] = useState(false)
    const [isRetrying, setIsRetrying] = useState(false)

    const load = useCallback(() => api
        .get(`/decisions/${id}/`)
        .then(res => {
            setDecision(res.data)
            setEditedText(draftOf(res.data))
        })
        .catch(err => setError(err.message))
        .finally(() => setIsLoading(false)), [id])

    useEffect(() => { load() }, [load])

    // The agent may still be running when staff open the row — poll until it
    // has either produced a proposal or recorded why it failed.
    const state = decision ? triageState(decision) : null
    useEffect(() => {
        if (state !== 'running') return
        const timer = setInterval(load, 5000)
        return () => clearInterval(timer)
    }, [state, load])

    const retryTriage = async () => {
        setIsRetrying(true)
        setError(null)
        try {
            // Retry is durable and asynchronous; polling below reports the
            // worker's result without tying up an API process.
            await api.post(`/tickets/${decision.ticket.id}/triage/`)
            await load()
        } catch (err) {
            setError(err.response?.data?.error || err.message)
        } finally {
            setIsRetrying(false)
        }
    }

    const submitDecision = useCallback(async (decisionType) => {
        setIsSubmitting(true)
        setError(null)
        try {
            const payload = { decision: decisionType }
            if (decisionType === 'edited') payload.edited_action = editedText
            await api.post(`/decisions/${id}/decide/`, payload)
            const label = decisionType === 'edited' ? 'Edited response approved' : decisionType === 'approved' ? 'Response approved' : 'Proposal rejected'
            const message = decisionType === 'rejected'
                ? `${label}. The customer will not receive the proposed response.`
                : `${label}. The customer can now see the response.`
            navigate('/triage', { state: { notice: { decisionId: id, message } } })
        } catch (err) {
            setError(err.response?.data?.detail
                || (err.response?.data ? JSON.stringify(err.response.data) : err.message))
        } finally {
            setIsSubmitting(false)
        }
    }, [editedText, id, navigate])

    const deleteTicket = async () => {
        if (!window.confirm('Delete this ticket? This cannot be undone.')) return
        setIsDeleting(true)
        setError(null)
        try {
            await api.delete(`/tickets/${decision.ticket.id}/`)
            navigate('/triage')
        } catch (err) {
            setError(err.response?.data ? JSON.stringify(err.response.data) : err.message)
            setIsDeleting(false)
        }
    }

    useEffect(() => {
        if (!decision || decision.human_decision || triageState(decision) !== 'ready') return

        const onKeyDown = (event) => {
            if (isEditing) {
                if (event.key === 'Escape') {
                    setIsEditing(false)
                    setEditedText(draftOf(decision))
                }
                return
            }

            if (pendingDecision && event.key === 'Escape') setPendingDecision(null)
        }

        document.addEventListener('keydown', onKeyDown)
        return () => document.removeEventListener('keydown', onKeyDown)
    }, [decision, isEditing, pendingDecision])

    if (isLoading) return <Loading />
    if (error && !decision) return <ErrorNote>{error}</ErrorNote>
    if (!decision) return null

    const { ticket } = decision
    const alreadyDecided = Boolean(decision.human_decision)

    const sources = Array.isArray(decision.source_details)
        ? decision.source_details
        : (Array.isArray(decision.sources_used) ? decision.sources_used : decision.sources_used ? [decision.sources_used] : [])

    return (
        <div className="pb-28">
            <Link
                to="/triage"
                className="group inline-flex items-center gap-2.5 text-sm text-ink-faint transition-colors duration-500 ease-fluid hover:text-ink"
            >
                <span className="flex size-8 items-center justify-center rounded-full bg-shell transition-transform duration-500 ease-fluid group-hover:-translate-x-0.5">
                    <ArrowLeft size={14} {...hairline} />
                </span>
                Back to queue
            </Link>

            <div className="mt-10 mb-10 max-w-4xl">
                <div className="flex flex-wrap items-center justify-between gap-2.5">
                    <div className="flex flex-wrap items-center gap-2.5">
                        <Eyebrow>{alreadyDecided ? `Decided · ${decision.human_decision}` : 'Awaiting review'}</Eyebrow>
                        <Tag tone={urgencyTone[ticket.urgency] || 'neutral'}>{ticket.urgency || 'unset'}</Tag>
                        <Tag>{ticket.category || 'uncategorized'}</Tag>
                    </div>
                    {ticket.status === 'closed' && (
                        <Button variant="danger" icon={Trash2} disabled={isDeleting} loading={isDeleting} onClick={deleteTicket}>
                            Delete ticket
                        </Button>
                    )}
                </div>
                <h1 className="mt-7 text-[clamp(1.9rem,5vw,3.25rem)]">{ticket.subject}</h1>
                <p className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-ink-faint">
                    <span>Submitted by {ticket.created_by_username || 'an unknown user'}</span>
                    <span aria-hidden="true">·</span>
                    <span className="tabular-nums">{dayjs(ticket.created_at).format('MMM D, YYYY · h:mm A')}</span>
                    <span aria-hidden="true">·</span>
                    <span className="font-mono text-[11px]">ticket {String(ticket.id).slice(0, 8)}</span>
                </p>
            </div>

            {error && <div className="mb-8"><ErrorNote>{error}</ErrorNote></div>}

            {!alreadyDecided && state === 'ready' && (
                <div className="mb-4 flex items-center justify-between gap-5 rounded-2xl bg-accent/[0.055] px-5 py-4 text-sm ring-1 ring-inset ring-accent/15">
                    <span className="text-ink">Review the evidence before choosing an outcome.</span>
                    <span className="hidden shrink-0 text-ink-faint sm:block">Nothing is sent until you decide.</span>
                </div>
            )}

            <div className="grid gap-4 md:grid-cols-12">
                <Panel className="md:col-span-4" innerClassName="flex h-full flex-col gap-8 p-7 sm:p-8">
                    <Block label="What the customer wrote">
                        <Quote>{ticket.body}</Quote>
                    </Block>

                    <Block label={`Sources cited · ${sources.length}`} className="mt-auto">
                        {sources.length > 0 ? (
                            <ul className="flex flex-col gap-2">
                                {sources.map((source, i) => (
                                    <li key={source.id || i} className="flex items-start gap-3 rounded-2xl bg-shell px-4 py-3 ring-1 ring-inset ring-hairline/70">
                                        <FileText size={14} {...hairline} className="mt-0.5 shrink-0 text-accent" />
                                        <span className="min-w-0">
                                            <span className="block text-[13px] font-medium text-ink">{typeof source === 'string' ? source : source.title}</span>
                                            {typeof source !== 'string' && <span className="mt-0.5 block font-mono text-[10px] uppercase tracking-[0.08em] text-ink-faint">{source.location}</span>}
                                            {typeof source !== 'string' && <span className="mt-2 block text-[12px] leading-relaxed text-ink-dim">{source.excerpt}</span>}
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        ) : (
                            <p className="text-sm text-ink-faint">
                                {state === 'ready'
                                    ? 'No sources cited — the agent escalated instead.'
                                    : 'Nothing cited yet.'}
                            </p>
                        )}
                    </Block>
                </Panel>

                <Panel className="md:col-span-8" innerClassName="flex h-full flex-col gap-8 p-7 sm:p-9">
                    {state === 'ready' ? (
                        <>
                            <Block label="Agent reasoning">
                                <Quote>{decision.agent_reasoning}</Quote>
                            </Block>

                            <Block label={!decision.reply_drafted && !decision.edited_action
                                ? 'Escalation note — internal, never sent to the customer'
                                : isEditing ? 'Proposed action — editing' : 'Proposed action'}>
                                {isEditing ? (
                                    <>
                                        {!decision.reply_drafted && <Quote>{decision.proposed_action}</Quote>}
                                        <textarea
                                            aria-label="Reply to the customer"
                                            placeholder="Write the reply to the customer"
                                            value={editedText}
                                            onChange={e => setEditedText(e.target.value)}
                                            rows={10}
                                            className={`${fieldClass} mt-3 resize-y p-5 leading-relaxed`}
                                        />
                                    </>
                                ) : (
                                    <Quote tone="accent">{decision.edited_action || decision.proposed_action}</Quote>
                                )}
                            </Block>
                        </>
                    ) : (
                        <Block label={state === 'running'
                            ? 'Triage in progress'
                            : state === 'cancelled' ? 'Triage cancelled' : 'Triage failed'}>
                            <Quote>
                                {state === 'running'
                                    ? 'The agent is reading this ticket and searching the knowledge base. This page updates itself when it finishes.'
                                    : state === 'cancelled'
                                        ? 'This ticket was closed before triage completed.'
                                        : decision.triage_error}
                            </Quote>
                            {state !== 'cancelled' && (
                                <Button
                                    icon={RotateCw}
                                    className="mt-5"
                                    disabled={isRetrying}
                                    loading={isRetrying}
                                    onClick={retryTriage}
                                >
                                    {isRetrying ? 'Running triage' : 'Run triage now'}
                                </Button>
                            )}
                        </Block>
                    )}
                </Panel>
            </div>

            {alreadyDecided && decision.human_decision !== 'rejected' && (
                <MessageThread ticketId={ticket.id} />
            )}

            {!alreadyDecided && state === 'ready' && (
                /* Decision island — floats over the content, never welded to the edge. */
                <div className="pointer-events-none fixed inset-x-0 bottom-0 z-20 flex justify-center px-4 pb-6">
                    <div className="pointer-events-auto flex max-w-full flex-wrap items-center justify-center gap-2 rounded-[1.5rem] bg-core/85 p-2 ring-1 ring-inset ring-hairline/70 backdrop-blur-2xl sm:rounded-full">
                        {pendingDecision ? (
                            <>
                                <span className="max-w-sm px-3 text-sm text-ink">
                                    {pendingDecision === 'rejected'
                                        ? 'Reject this proposal? The customer will not receive this response.'
                                        : 'Approve this response and make it visible to the customer?'}
                                </span>
                                <Button
                                    icon={Check}
                                    variant={pendingDecision === 'rejected' ? 'danger' : 'accent'}
                                    disabled={isSubmitting}
                                    loading={isSubmitting}
                                    onClick={() => submitDecision(pendingDecision)}
                                >
                                    {pendingDecision === 'rejected' ? 'Yes, reject proposal' : 'Yes, approve response'}
                                </Button>
                                <Button variant="ghost" icon={X} disabled={isSubmitting} onClick={() => setPendingDecision(null)}>
                                    Cancel
                                </Button>
                            </>
                        ) : isEditing ? (
                            <>
                                <Button
                                    icon={Check}
                                    disabled={isSubmitting}
                                    loading={isSubmitting}
                                    onClick={() => {
                                        if (!editedText.trim()) return setError('Write the reply to the customer first.')
                                        setError(null)
                                        setPendingDecision('edited')
                                    }}
                                >
                                    Save &amp; approve
                                </Button>
                                <Button
                                    variant="ghost"
                                    icon={X}
                                    disabled={isSubmitting}
                                    onClick={() => { setIsEditing(false); setEditedText(draftOf(decision)) }}
                                >
                                    Cancel
                                </Button>
                            </>
                        ) : (
                            <>
                                <span className="hidden px-3 text-xs text-ink-faint lg:inline">Human decision</span>
                                {decision.reply_drafted && (
                                    <Button
                                        icon={Check}
                                        disabled={isSubmitting}
                                        loading={isSubmitting}
                                        onClick={() => setPendingDecision('approved')}
                                    >
                                        Approve
                                    </Button>
                                )}
                                <Button variant="ghost" icon={Pencil} disabled={isSubmitting} onClick={() => setIsEditing(true)}>
                                    Edit
                                </Button>
                                <Button variant="danger" icon={X} disabled={isSubmitting} onClick={() => setPendingDecision('rejected')}>
                                    Reject
                                </Button>
                            </>
                        )}
                    </div>
                </div>
            )}
        </div>
    )
}

export default DecisionDetail
