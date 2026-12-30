/** The enablement flow (spec Section 6): Form → Plan → Confirm → Result.
 *
 *  This is the only place in ATLAS that writes to an account, and it should
 *  feel different: the plan step is bordered in accent ("you are about to
 *  change a real account", not "interactive"), and the apply button is the
 *  only danger-filled button in the product. The confirmation string is never
 *  pre-filled and has no copy button — typing it is the point. */

import { AlertTriangle, Check, ChevronLeft, Loader2, X as XIcon } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'

import { useApplyEnablementPlan, useCreateEnablementPlan } from '../../api/queries'
import type {
  ApplyResult,
  EnablementPlan,
  PrerequisiteFailure,
  ServiceEntry,
} from '../../api/types'
import { useToast } from '../../components/Toast'

type Step = 'form' | 'plan' | 'confirm' | 'result'

function parsePrerequisite(message: string): PrerequisiteFailure | null {
  try {
    const parsed = JSON.parse(message) as PrerequisiteFailure & { prerequisite?: boolean }
    return parsed.prerequisite ? parsed : null
  } catch {
    return null
  }
}

export function EnablementFlow({
  alias,
  region,
  entry,
  onClose,
}: {
  alias: string
  region: string
  entry: ServiceEntry
  onClose: () => void
}) {
  const toast = useToast()
  const createPlan = useCreateEnablementPlan(alias)
  const applyPlan = useApplyEnablementPlan(alias)

  const [step, setStep] = useState<Step>('form')
  const [fields, setFields] = useState<Record<string, unknown>>(() =>
    Object.fromEntries(
      entry.fields.map((f) => [f.key, f.default ?? (f.kind === 'checkbox' ? true : '')]),
    ),
  )
  const [plan, setPlan] = useState<EnablementPlan | null>(null)
  const [confirmation, setConfirmation] = useState('')
  const [result, setResult] = useState<ApplyResult | null>(null)

  const expected = `${alias}/${region}`
  const armed = confirmation === expected

  function submitForm() {
    createPlan.mutate(
      { key: entry.key, region, fields },
      {
        onSuccess: (p) => {
          setPlan(p)
          setStep('plan')
        },
      },
    )
  }

  function submitApply() {
    if (!plan || !armed) return
    applyPlan.mutate(
      { planId: plan.id, confirmation },
      {
        onSuccess: (r) => {
          setResult(r)
          setStep('result')
          toast.push(
            r.status === 'applied' ? 'ok' : 'danger',
            r.status === 'applied'
              ? `${entry.display_name} enabled in ${region}`
              : `${entry.display_name} enablement failed — see per-call results`,
          )
        },
      },
    )
  }

  const prereq = createPlan.error ? parsePrerequisite(createPlan.error.message) : null

  return (
    <div className="flex flex-col gap-3 border-t border-line pt-4">
      <div className="flex items-center justify-between">
        <h3 className="font-mono text-2xs tracking-wide text-warn uppercase">
          Enable {entry.display_name} · {region}
        </h3>
        <button
          aria-label="Cancel enablement"
          onClick={onClose}
          className="rounded p-0.5 text-lo transition-colors hover:text-hi"
        >
          <XIcon size={13} />
        </button>
      </div>

      {step === 'form' && (
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            submitForm()
          }}
        >
          {entry.fields.map((f) => (
            <label key={f.key} className="flex flex-col gap-1">
              {f.kind === 'checkbox' ? (
                <span className="flex items-center gap-2 text-sm text-hi">
                  <input
                    type="checkbox"
                    checked={Boolean(fields[f.key])}
                    onChange={(e) => setFields({ ...fields, [f.key]: e.target.checked })}
                    className="accent-accent"
                  />
                  {f.label}
                </span>
              ) : (
                <>
                  <span className="text-sm text-hi">{f.label}</span>
                  {f.kind === 'select' ? (
                    <select
                      value={String(fields[f.key] ?? '')}
                      onChange={(e) => setFields({ ...fields, [f.key]: e.target.value })}
                      className="h-8 rounded-md border border-line bg-ink-2 px-2 font-mono text-xs text-hi"
                    >
                      {f.options.map((o) => (
                        <option key={o} value={o}>
                          {o}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      value={String(fields[f.key] ?? '')}
                      onChange={(e) => setFields({ ...fields, [f.key]: e.target.value })}
                      required={f.required}
                      className="h-8 rounded-md border border-line bg-ink-2 px-2 font-mono text-xs text-hi focus:border-accent"
                    />
                  )}
                </>
              )}
              <span className="text-xs text-lo">{f.help}</span>
            </label>
          ))}

          {createPlan.error && !prereq && (
            <p className="text-xs text-danger">{createPlan.error.message}</p>
          )}
          {prereq && <PrerequisitePanel failure={prereq} />}

          <button
            type="submit"
            disabled={createPlan.isPending}
            className="h-9 rounded-md border border-accent bg-ink-2 text-sm text-accent transition-colors hover:bg-accent/10 disabled:opacity-50"
          >
            {createPlan.isPending ? (
              <Loader2 size={14} className="mx-auto animate-spin" />
            ) : (
              'Build plan'
            )}
          </button>
        </form>
      )}

      {step === 'plan' && plan && (
        <PlanStep
          plan={plan}
          onBack={() => setStep('form')}
          onContinue={() => setStep('confirm')}
        />
      )}

      {step === 'confirm' && plan && (
        <div className="flex flex-col gap-3">
          <p className="text-sm text-hi">
            Type <span className="font-mono text-warn select-none">{expected}</span> to arm
            the apply button. This will make {plan.calls.length} write call
            {plan.calls.length === 1 ? '' : 's'} to the account.
          </p>
          <input
            value={confirmation}
            onChange={(e) => setConfirmation(e.target.value)}
            placeholder="account/region"
            autoComplete="off"
            spellCheck={false}
            className="h-9 rounded-md border border-line bg-ink-2 px-2.5 font-mono text-sm text-hi focus:border-danger"
          />
          {applyPlan.error && (
            <p className="text-xs text-danger">{applyPlan.error.message}</p>
          )}
          <div className="flex gap-2">
            <button
              onClick={() => setStep('plan')}
              className="flex h-9 items-center gap-1 rounded-md border border-line px-3 text-sm text-lo transition-colors hover:text-hi"
            >
              <ChevronLeft size={13} /> Plan
            </button>
            {/* the only danger-FILLED button in the product */}
            <button
              onClick={submitApply}
              disabled={!armed || applyPlan.isPending}
              className="h-9 flex-1 rounded-md bg-danger text-sm font-medium text-white transition-opacity disabled:cursor-not-allowed disabled:opacity-30"
            >
              {applyPlan.isPending ? (
                <Loader2 size={14} className="mx-auto animate-spin" />
              ) : (
                `Apply to ${expected}`
              )}
            </button>
          </div>
        </div>
      )}

      {step === 'result' && result && <ResultStep result={result} onClose={onClose} />}
    </div>
  )
}

function PlanStep({
  plan,
  onBack,
  onContinue,
}: {
  plan: EnablementPlan
  onBack: () => void
  onContinue: () => void
}) {
  const secondsLeft = useCountdown(plan.expires_at)
  const expired = secondsLeft <= 0
  const denied = plan.permission_check.filter((c) => c.result === 'denied')

  return (
    /* accent border: everywhere else accent means interactive — here it means
       "you are about to change a real account" */
    <div className="flex flex-col gap-3 rounded-lg border border-accent p-3">
      <div className="flex items-center justify-between">
        <span className="font-mono text-2xs text-lo uppercase">
          {plan.calls.length} call{plan.calls.length === 1 ? '' : 's'}, in order
        </span>
        <span
          className={`font-mono text-2xs ${expired ? 'text-danger' : 'text-lo'}`}
          aria-live="polite"
        >
          {expired
            ? 'plan expired — rebuild it'
            : `expires in ${Math.floor(secondsLeft / 60)}:${String(secondsLeft % 60).padStart(2, '0')}`}
        </span>
      </div>

      {plan.calls.map((call, i) => (
        <div key={i} className="flex flex-col gap-1 rounded-md border border-line/60 bg-ink-2 p-2">
          <p className="text-xs text-hi">{call.description}</p>
          <p className="font-mono text-2xs text-lo">
            {call.service}.{call.action}
          </p>
          <pre className="overflow-x-auto font-mono text-2xs text-lo">
            {JSON.stringify(call.params, null, 2)}
          </pre>
        </div>
      ))}

      <div className="flex flex-col gap-1">
        {plan.permission_check.map((check) => (
          <span key={check.action} className="flex items-center gap-1.5 font-mono text-xs">
            {check.result === 'allowed' ? (
              <Check size={12} className="text-ok" />
            ) : check.result === 'denied' ? (
              <XIcon size={12} className="text-danger" />
            ) : (
              <AlertTriangle size={12} className="text-warn" />
            )}
            <span className={check.result === 'denied' ? 'text-danger' : 'text-lo'}>
              {check.action}
            </span>
          </span>
        ))}
      </div>

      {plan.warnings.map((w) => (
        <p key={w} className="text-xs text-warn">
          {w}
        </p>
      ))}
      <p className="text-xs text-lo">{plan.cost_note}</p>

      <div className="flex gap-2">
        <button
          onClick={onBack}
          className="flex h-9 items-center gap-1 rounded-md border border-line px-3 text-sm text-lo transition-colors hover:text-hi"
        >
          <ChevronLeft size={13} /> Form
        </button>
        <button
          onClick={onContinue}
          disabled={expired || denied.length > 0}
          title={denied.length > 0 ? `denied: ${denied.map((d) => d.action).join(', ')}` : undefined}
          className="h-9 flex-1 rounded-md border border-accent bg-ink-2 text-sm text-accent transition-colors hover:bg-accent/10 disabled:opacity-40"
        >
          {denied.length > 0 ? 'Permission check failed' : 'Continue to confirm'}
        </button>
      </div>
    </div>
  )
}

function ResultStep({ result, onClose }: { result: ApplyResult; onClose: () => void }) {
  return (
    <div className="flex flex-col gap-2">
      {result.calls.map((call, i) => (
        <span key={i} className="flex items-center gap-1.5 text-xs">
          {call.status === 'ok' ? (
            <Check size={12} className="shrink-0 text-ok" />
          ) : call.status === 'failed' ? (
            <XIcon size={12} className="shrink-0 text-danger" />
          ) : (
            <AlertTriangle size={12} className="shrink-0 text-lo" />
          )}
          <span className="text-hi">{call.description}</span>
          {call.error && <span className="font-mono text-2xs text-lo">{call.error}</span>}
        </span>
      ))}

      {result.remaining_cli.length > 0 && (
        <>
          <p className="text-xs text-warn">
            The apply stopped early. ATLAS holds no destructive permissions and cannot roll
            back — finish (or unwind) by hand:
          </p>
          <pre className="overflow-x-auto rounded-md border border-line bg-ink-2 p-2 font-mono text-2xs text-hi">
            {result.remaining_cli.join('\n')}
          </pre>
        </>
      )}

      {result.probe_after && (
        <p className="text-xs text-lo">
          Fresh probe: <span className="text-hi">{result.probe_after.status}</span> —{' '}
          {result.probe_after.detail}
        </p>
      )}

      <button
        onClick={onClose}
        className="h-9 rounded-md border border-line text-sm text-lo transition-colors hover:text-hi"
      >
        Close
      </button>
    </div>
  )
}

function useCountdown(expiresAt: string): number {
  const expiry = useMemo(() => new Date(expiresAt).getTime(), [expiresAt])
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  return Math.max(0, Math.floor((expiry - now) / 1000))
}

function PrerequisitePanel({ failure }: { failure: PrerequisiteFailure }) {
  return (
    <div className="flex flex-col gap-2 rounded-md border border-warn/40 p-2.5">
      <p className="text-xs text-warn">{failure.message}</p>
      <p className="text-2xs text-lo">
        ATLAS does not create buckets or write bucket policies — run this yourself, then
        rebuild the plan:
      </p>
      <pre className="overflow-x-auto rounded bg-ink-2 p-2 font-mono text-2xs text-hi">
        {failure.fix_cli.join('\n\n')}
      </pre>
      {failure.required_bucket_policy && (
        <pre className="overflow-x-auto rounded bg-ink-2 p-2 font-mono text-2xs text-lo">
          {JSON.stringify(failure.required_bucket_policy, null, 2)}
        </pre>
      )}
    </div>
  )
}
