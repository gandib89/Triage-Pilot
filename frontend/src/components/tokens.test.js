import { describe, expect, it } from 'vitest'

import { triageState } from './tokens'


describe('triageState', () => {
    it('keeps a retry in progress even when a previous attempt recorded an error', () => {
        expect(triageState({
            triage_job_state: 'queued',
            triage_error: 'A previous attempt failed.',
        })).toBe('running')
    })

    it('shows only exhausted jobs as failed', () => {
        expect(triageState({ triage_job_state: 'failed' })).toBe('failed')
    })

    it('shows a completed proposal as ready', () => {
        expect(triageState({
            triage_job_state: 'succeeded',
            proposed_action: 'A reviewed draft.',
        })).toBe('ready')
    })
})
