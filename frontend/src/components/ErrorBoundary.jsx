import { Component } from 'react'


class ErrorBoundary extends Component {
    constructor(props) {
        super(props)
        this.state = { failed: false }
    }

    static getDerivedStateFromError() {
        return { failed: true }
    }

    componentDidCatch(error, info) {
        // Production collection can capture console errors without exposing the
        // exception or component stack in the customer-facing page.
        console.error('Unexpected interface error', error, info)
    }

    render() {
        if (!this.state.failed) return this.props.children
        return (
            <main className="grid min-h-screen place-items-center px-6">
                <div className="max-w-md text-center">
                    <p className="font-mono text-xs uppercase tracking-[0.18em] text-ink-faint">
                        Something went wrong
                    </p>
                    <h1 className="mt-5 text-4xl text-ink">This page could not be displayed.</h1>
                    <p className="mt-4 text-sm leading-relaxed text-ink-dim">
                        Reload the page. If the problem continues, contact support with the request ID shown in the failed network response.
                    </p>
                    <button
                        type="button"
                        onClick={() => window.location.reload()}
                        className="mt-7 rounded-full bg-ink px-5 py-3 text-sm text-core"
                    >
                        Reload page
                    </button>
                </div>
            </main>
        )
    }
}

export default ErrorBoundary
