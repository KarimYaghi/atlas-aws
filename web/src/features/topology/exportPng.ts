/** PNG export (Phase 6 spec Section 7): client-side via html-to-image on the
 *  React Flow pane, at 2x pixel ratio for deck use. The title block is a
 *  temporary DOM overlay that exists only for the duration of the capture. */

import { toPng } from 'html-to-image'

import { download, exportFilename, titleLines, type ExportMeta } from './exportMeta'

const INK_0 = '#0d1321'

export async function exportPng(meta: ExportMeta): Promise<void> {
  const pane = document.querySelector<HTMLElement>('.react-flow')
  if (!pane) throw new Error('topology canvas not found')

  const block = document.createElement('div')
  const [title, detail] = titleLines(meta)
  block.style.cssText =
    'position:absolute;top:12px;left:12px;z-index:50;padding:10px 14px;' +
    `background:${INK_0}cc;border:1px solid #26314f;border-radius:6px;` +
    "font-family:'JetBrains Mono',monospace;pointer-events:none;"
  const h = document.createElement('div')
  h.style.cssText = 'color:#eaeef7;font-size:13px;font-weight:600;'
  h.textContent = title
  const d = document.createElement('div')
  d.style.cssText = 'color:#8b97b1;font-size:11px;margin-top:2px;'
  d.textContent = detail
  block.append(h, d)

  pane.appendChild(block)
  try {
    const dataUrl = await toPng(pane, {
      pixelRatio: 2,
      backgroundColor: INK_0,
      filter: (node) => {
        // keep the map, drop the chrome: toolbar/controls/attribution
        const cls = (node as HTMLElement).classList
        if (!cls) return true
        return !(
          cls.contains('react-flow__controls') ||
          cls.contains('react-flow__attribution') ||
          cls.contains('react-flow__panel')
        )
      },
    })
    download(exportFilename(meta, 'png'), dataUrl)
  } finally {
    block.remove()
  }
}
