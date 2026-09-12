import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowLeft, ArrowUpRight } from 'lucide-react'
import api from '../api'
import { Button, ErrorNote, Eyebrow, Field, Panel } from '../components/ui'
import { fieldClass, hairline } from '../components/tokens'

function NewTicket() {
    const [subject, setSubject] = useState('')
    const [body, setBody] = useState('')
    const [error, setError] = useState(null)
    const [isSubmitting, setIsSubmitting] = useState(false)
    const navigate = useNavigate()

    const errorMessage = (err) => {
        const data = err.response?.data
        if (!data || typeof data !== 'object') return err.message
        return Object.entries(data)
            .map(([field, messages]) => `${field === 'detail' ? '' : `${field}: `}${[].concat(messages).join(' ')}`)
            .join(' ')
    }

    // Triage is kicked off server-side on create and runs in the background,
    // so submitting is one request and the customer never waits on the agent.
    const handleSubmit = async (e) => {
        e.preventDefault()
        setError(null)
        setIsSubmitting(true)
        try {
            const res = await api.post('/tickets/', { subject, body })
            navigate(`/tickets/${res.data.id}`)
        } catch (err) {
            setError(errorMessage(err))
            setIsSubmitting(false)
        }
    }

    return (
        <div>
            <Link
                to="/tickets"
                className="group inline-flex items-center gap-2.5 text-sm text-ink-faint transition-colors duration-500 ease-fluid hover:text-ink"
            >
                <span className="flex size-8 items-center justify-center rounded-full bg-shell transition-transform duration-500 ease-fluid group-hover:-translate-x-0.5">
                    <ArrowLeft size={14} {...hairline} />
                </span>
                Back to tickets
            </Link>

            <div className="mx-auto mt-12 max-w-4xl">
                <Eyebrow>New ticket</Eyebrow>
                <h1 className="mt-6 text-[clamp(2rem,5vw,3.25rem)]">What can we help with?</h1>
                <p className="mt-5 max-w-lg text-[15px] leading-relaxed text-ink-dim">
                    Share the details once. We’ll organize the request and a person will review the proposed response before you receive it.
                </p>

                <div className="mt-12 grid gap-4 md:grid-cols-12">
                    <aside className="md:col-span-4">
                        <Panel innerClassName="p-7 sm:p-8">
                            <p className="font-mono text-[10px] uppercase tracking-[0.17em] text-ink-faint">What happens next</p>
                            <ol className="mt-7 space-y-6">
                                {[
                                    ['01', 'We read and categorize your request.'],
                                    ['02', 'The knowledge base is checked for a supported answer.'],
                                    ['03', 'A person reviews the response before it reaches you.'],
                                ].map(([step, copy]) => (
                                    <li key={step} className="flex gap-4">
                                        <span className="font-mono text-[11px] tabular-nums text-accent">{step}</span>
                                        <p className="text-[13px] leading-relaxed text-ink-dim">{copy}</p>
                                    </li>
                                ))}
                            </ol>
                        </Panel>
                    </aside>

                    <Panel className="md:col-span-8" innerClassName="p-7 sm:p-10">
                    <form onSubmit={handleSubmit} className="flex flex-col gap-7">
                        <Field label="Subject">
                            <input
                                type="text"
                                value={subject}
                                onChange={(e) => setSubject(e.target.value)}
                                required
                                placeholder="Short summary of the issue"
                                autoFocus
                                className={fieldClass}
                            />
                        </Field>
                        <Field label="Details" hint={body.length > 0 ? `${body.length} characters` : 'Include steps and error messages'}>
                            <textarea
                                value={body}
                                onChange={(e) => setBody(e.target.value)}
                                required
                                rows={9}
                                placeholder="Steps to reproduce, error messages, order or account references — anything that pins down the issue."
                                className={`${fieldClass} resize-y leading-relaxed`}
                            />
                        </Field>

                        {error && <ErrorNote>{error}</ErrorNote>}

                        <Button
                            type="submit"
                            icon={ArrowUpRight}
                            loading={isSubmitting}
                            disabled={isSubmitting}
                            className="mt-1 w-full justify-between sm:w-auto sm:self-start"
                        >
                            {isSubmitting ? 'Submitting' : 'Submit ticket'}
                        </Button>
                    </form>
                    </Panel>
                </div>
            </div>
        </div>
    )
}

export default NewTicket
