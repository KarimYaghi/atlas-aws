/** Floating toolbar: overlay switch + path-check mini-form (spec Section 4)
 *  + Phase 6 exports (PNG for decks, editable .drawio for clients). */

import { Crosshair, FileDown, ImageDown, Play, X } from 'lucide-react'

import type { Protocol } from '../../api/types'
import { Button } from '../../components/Button'

export type Overlay = 'network' | 'exposure'

const OVERLAYS: { key: Overlay | 'cost'; label: string; soon?: boolean }[] = [
  { key: 'network', label: 'Network' },
  { key: 'exposure', label: 'Exposure' },
  { key: 'cost', label: 'Cost', soon: true },
]

interface Props {
  overlay: Overlay
  onOverlay: (o: Overlay) => void
  pathMode: boolean
  onStartPath: () => void
  onCancelPath: () => void
  source: string | null
  dest: string | null
  sourceLabel: string | null
  destLabel: string | null
  protocol: Protocol
  port: string
  onProtocol: (p: Protocol) => void
  onPort: (p: string) => void
  onRun: () => void
  running: boolean
  onExportPng: () => void
  onExportDrawio: () => void
  exporting: boolean
  canExport: boolean
}

export function TopologyToolbar(props: Props) {
  const canRun =
    !!props.source && !!props.dest && (props.protocol === 'icmp' || props.port.trim() !== '')

  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 z-10 flex flex-wrap items-center gap-2 p-3">
      <div className="pointer-events-auto flex rounded-md border border-line bg-ink-1 p-0.5">
        {OVERLAYS.map((o) => (
          <button
            key={o.key}
            disabled={o.soon}
            title={o.soon ? 'Cost overlay — coming in Phase 4' : undefined}
            onClick={() => !o.soon && props.onOverlay(o.key as Overlay)}
            className={`flex items-center gap-1.5 rounded px-2.5 py-1 text-xs transition-colors duration-150 ${
              props.overlay === o.key && !o.soon
                ? 'bg-ink-2 text-hi'
                : 'text-lo hover:text-hi disabled:cursor-not-allowed disabled:opacity-45 disabled:hover:text-lo'
            }`}
          >
            {o.label}
            {o.soon && <span className="font-mono text-2xs">soon</span>}
          </button>
        ))}
      </div>

      {!props.pathMode ? (
        <>
          <Button
            size="sm"
            variant="outline"
            className="pointer-events-auto"
            onClick={props.onStartPath}
          >
            <Crosshair size={13} />
            Check path
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="pointer-events-auto"
            title="Export the canvas as a 2x PNG with a title block"
            onClick={props.onExportPng}
            disabled={!props.canExport || props.exporting}
          >
            <ImageDown size={13} />
            PNG
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="pointer-events-auto"
            title="Export as editable draw.io — VPC/subnet grouping survives the round trip"
            onClick={props.onExportDrawio}
            disabled={!props.canExport || props.exporting}
          >
            <FileDown size={13} />
            .drawio
          </Button>
        </>
      ) : (
        <div className="pointer-events-auto flex flex-wrap items-center gap-2 rounded-md border border-accent bg-ink-1 px-2 py-1.5">
          <Endpoint label="Source" value={props.sourceLabel} hint="click a node" />
          <span className="text-lo">→</span>
          <Endpoint label="Dest" value={props.destLabel} hint="click a node" />
          <select
            aria-label="Protocol"
            value={props.protocol}
            onChange={(e) => props.onProtocol(e.target.value as Protocol)}
            className="h-7 rounded border border-line bg-ink-2 px-1.5 font-mono text-xs text-hi"
          >
            <option value="tcp">tcp</option>
            <option value="udp">udp</option>
            <option value="icmp">icmp</option>
          </select>
          {props.protocol !== 'icmp' && (
            <input
              aria-label="Port"
              value={props.port}
              onChange={(e) => props.onPort(e.target.value.replace(/[^0-9]/g, ''))}
              placeholder="port"
              inputMode="numeric"
              className="h-7 w-16 rounded border border-line bg-ink-2 px-1.5 font-mono text-xs text-hi placeholder:text-lo"
            />
          )}
          <Button size="sm" variant="primary" onClick={props.onRun} disabled={!canRun || props.running}>
            <Play size={12} />
            Run
          </Button>
          <button
            aria-label="Cancel path check"
            onClick={props.onCancelPath}
            className="rounded p-1 text-lo transition-colors duration-150 hover:text-hi"
          >
            <X size={14} />
          </button>
        </div>
      )}
    </div>
  )
}

function Endpoint({ label, value, hint }: { label: string; value: string | null; hint: string }) {
  return (
    <span className="flex items-center gap-1.5 text-xs">
      <span className="font-mono text-2xs text-lo uppercase">{label}</span>
      <span className={`max-w-[140px] truncate ${value ? 'text-hi' : 'text-lo italic'}`}>
        {value ?? hint}
      </span>
    </span>
  )
}
