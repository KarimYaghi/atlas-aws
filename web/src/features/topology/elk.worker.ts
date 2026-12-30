/// <reference lib="webworker" />
/**
 * ELK layered layout, off the main thread (spec Section 4). The page posts an
 * ELK graph; we post back the same graph with x/y/width/height filled in.
 */
import ELK from 'elkjs/lib/elk.bundled.js'

const elk = new ELK()

self.onmessage = async (event: MessageEvent) => {
  const { id, graph } = event.data
  try {
    const layout = await elk.layout(graph)
    ;(self as unknown as Worker).postMessage({ id, ok: true, layout })
  } catch (err) {
    ;(self as unknown as Worker).postMessage({ id, ok: false, error: String(err) })
  }
}
