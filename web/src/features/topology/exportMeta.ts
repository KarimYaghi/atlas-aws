/** Export title block (Phase 6 spec Section 7): a diagram in a client deck
 *  that cannot tell you when it was true is a liability. Both exports carry
 *  account, collection timestamp, counts, and region — margin annotation,
 *  cartographic style. */

export interface ExportMeta {
  alias: string
  accountId: string
  collectedAt: string // ISO
  nodeCount: number
  edgeCount: number
  regions: string[]
}

export function titleLines(meta: ExportMeta): [string, string] {
  const when = meta.collectedAt ? meta.collectedAt.replace('T', ' ').slice(0, 16) + ' UTC' : '?'
  return [
    `ATLAS — ${meta.alias} (${meta.accountId})`,
    `collected ${when} · ${meta.nodeCount} nodes · ${meta.edgeCount} edges · ${
      meta.regions.join(', ') || '—'
    }`,
  ]
}

export function exportFilename(meta: ExportMeta, ext: string): string {
  const stamp = (meta.collectedAt || new Date().toISOString()).slice(0, 10)
  return `atlas-${meta.alias}-topology-${stamp}.${ext}`
}

export function download(filename: string, href: string): void {
  const a = document.createElement('a')
  a.href = href
  a.download = filename
  a.click()
}
