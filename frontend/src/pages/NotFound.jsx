import { ArrowLeft, Compass } from 'lucide-react'
import { Button, Eyebrow, Panel } from '../components/ui'

function NotFound() {
    return (
        <main className="relative z-10 flex min-h-[100dvh] items-center justify-center px-4 py-12">
            <Panel className="w-full max-w-xl" innerClassName="flex flex-col items-start p-9 sm:p-14">
                <span className="mb-8 flex size-12 items-center justify-center rounded-2xl bg-shell text-accent ring-1 ring-inset ring-hairline/70">
                    <Compass size={21} strokeWidth={1.25} />
                </span>
                <Eyebrow>404 · page not found</Eyebrow>
                <h1 className="mt-6 text-[clamp(2rem,7vw,3.5rem)]">This route went off queue.</h1>
                <p className="mt-5 max-w-md text-[15px] leading-relaxed text-ink-dim">
                    The page may have moved, or the address may be incomplete. Return to TriagePilot and pick up where you left off.
                </p>
                <Button to="/" icon={ArrowLeft} className="mt-9">Back to TriagePilot</Button>
            </Panel>
        </main>
    )
}

export default NotFound
