/**
 * Bottom panel for path-check mode (spec Section 4): the verdict, the ordered
 * check trace as a vertical step list, and Fix cards with a copyable CLI and a
 * "Verify with Reachability Analyzer" escalation button.
 */

import {
  CheckCircle2,
  CircleHelp,
  CircleSlash,
  Loader2,
  ShieldAlert,
  X,
  XCircle,
  type LucideIcon,
} from 'lucide-react'

import type { CheckResult, CheckStatus, ReachabilityVerdict, Verdict } from '../../api/types'
import { Button } from '../../components/Button'
import { CopyableMono } from '../../components/CopyableMono'

const STATUS_ICON: Record<CheckStatus, LucideIcon> = {
  pass: CheckCircle2,
  fail: XCircle,
  unknown: CircleHelp,
  skipped: CircleSlash,
}
const STATUS_COLOR: Record<CheckStatus, string> = {
  pass: 'text-ok',
  fail: 'text-danger',
  unknown: 'text-lo',
  skipped: 'text-lo',
}
const VERDICT_STYLE: Record<Verdict, string> = {
  reachable: 'border-ok text-ok',
  blocked: 'border-danger text-danger',
  unknown: 'border-line text-lo',
}

function Step({ check }: { check: CheckResult }) {
  const Icon = STATUS_ICON[check.status]
  return (
    <li className="flex gap-2.5">
      <Icon size={15} className={`mt-0.5 shrink-0 ${STATUS_COLOR[check.status]}`} />
      <div className="min-w-0">
        <p className="font-mono text-2xs text-lo uppercase">{check.check}</p>
        <p className="text-xs text-hi">{check.detail}</p>
      </div>
    </li>
  )
}

function FixCard({
  fix,
}: {
  fix: ReachabilityVerdict['fixes'][number]
}) {
  return (
    <div className="rounded-md border border-line bg-ink-0 p-3">
      <p className="mb-2 text-xs text-hi">{fix.summary}</p>
      <CopyableMono value={fix.cli} />
      {fix.risk_note && (
        <p className="mt-2 flex items-start gap-1.5 text-2xs text-warn">
          <ShieldAlert size={12} className="mt-0.5 shrink-0" />
          {fix.risk_note}
        </p>
      )}
    </div>
  )
}

interface Props {
  verdict: ReachabilityVerdict
  onClose: () => void
  onVerify: () => void
  verifying: boolean
  verifyError?: string | null
}

export function PathCheckPanel({ verdict, onClose, onVerify, verifying, verifyError }: Props) {
  const portText =
    verdict.protocol === 'icmp' ? 'icmp' : `${verdict.protocol}/${verdict.port ?? '—'}`

  return (
    <div className="drawer-in flex max-h-[42%] shrink-0 flex-col border-t border-line bg-ink-1">
      <div className="flex items-center gap-3 border-b border-line px-4 py-2.5">
        <span
          className={`rounded border px-2 py-0.5 font-mono text-2xs uppercase ${VERDICT_STYLE[verdict.verdict]}`}
        >
          {verdict.verdict}
        </span>
        <span className="min-w-0 truncate text-sm text-hi">
          {verdict.source.name || verdict.source.id}
          <span className="text-lo"> → </span>
          {verdict.destination.name || verdict.destination.id}
        </span>
        <span className="font-mono text-2xs text-lo">{portText}</span>
        <div className="ml-auto flex items-center gap-2">
          <Button size="sm" variant="outline" onClick={onVerify} disabled={verifying}>
            {verifying && <Loader2 size={13} className="animate-spin" />}
            Verify with Reachability Analyzer · ~$0.10
          </Button>
          <button
            aria-label="Close path check"
            onClick={onClose}
            className="rounded p-1 text-lo transition-colors duration-150 hover:text-hi"
          >
            <X size={16} />
          </button>
        </div>
      </div>

      {verifyError && <p className="px-4 pt-2 text-2xs text-danger">{verifyError}</p>}

      <div className="grid min-h-0 flex-1 grid-cols-[1fr_1fr] gap-4 overflow-y-auto p-4">
        <section aria-label="Check trace">
          <h3 className="eyebrow mb-2">Trace</h3>
          <ol className="flex flex-col gap-2">
            {verdict.checks.map((check, i) => (
              <Step key={`${check.check}-${i}`} check={check} />
            ))}
          </ol>
          {verdict.unknowns.length > 0 && (
            <p className="mt-3 font-mono text-2xs text-lo">
              unknowns: {verdict.unknowns.join(', ')}
            </p>
          )}
        </section>

        <section aria-label="Fixes">
          <h3 className="eyebrow mb-2">
            {verdict.fixes.length > 0 ? 'Fixes' : 'No automatic fix'}
          </h3>
          <div className="flex flex-col gap-2.5">
            {verdict.fixes.map((fix, i) => (
              <FixCard key={i} fix={fix} />
            ))}
          </div>
        </section>
      </div>
    </div>
  )
}
