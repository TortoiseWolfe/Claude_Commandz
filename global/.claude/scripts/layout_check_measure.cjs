// usage: layout_check_measure.cjs <url> <width> <height> [screenshot path]
// Runs inside the Playwright container that layout_check.py starts. Opens the page at width x height, optionally saves a screenshot, and prints
// ONE json line: {viewport_width, viewport_height, span_width, covered_width, scroll_height}. The rule that judges the numbers lives in
// layout_check.py. What counts as content: the lines of every visible text, and every image, canvas, video, svg and frame, clipped to the
// screen's width. Nothing here signs in or clicks.
'use strict'

function loadPlaywright() {
  for (const m of ['playwright-core', 'playwright']) {
    try {
      return require(m)
    } catch (e) {
      if (e.code !== 'MODULE_NOT_FOUND') throw e
    }
  }
  throw new Error('playwright-core is not installed for this container')
}

;(async () => {
  const [url, w, h, shot] = process.argv.slice(2)
  const width = parseInt(w, 10)
  const height = parseInt(h, 10)
  const { chromium } = loadPlaywright()
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 })
    await page.goto(url, { waitUntil: 'load', timeout: 45000 })
    await page.waitForLoadState('networkidle', { timeout: 8000 }).catch(() => {})
    await page.waitForTimeout(500)
    if (shot) await page.screenshot({ path: shot, fullPage: false })
    const m = await page.evaluate((vw) => {
      const spans = []
      const add = (r) => {
        if (r.width < 1 || r.height < 1) return
        const l = Math.max(0, r.left)
        const rt = Math.min(vw, r.right)
        if (rt > l) spans.push([l, rt])
      }
      const shown = (el) => {
        const s = getComputedStyle(el)
        return s.display !== 'none' && s.visibility !== 'hidden' && parseFloat(s.opacity) !== 0
      }
      const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_ALL)
      for (let n = walker.currentNode; n; n = walker.nextNode()) {
        if (n.nodeType === 3) {
          if (!n.nodeValue.trim() || !n.parentElement || !shown(n.parentElement)) continue
          const range = document.createRange()
          range.selectNodeContents(n)
          for (const r of range.getClientRects()) add(r)
        } else if (n.nodeType === 1 && /^(IMG|CANVAS|VIDEO|SVG|IFRAME)$/i.test(n.tagName) && shown(n)) {
          add(n.getBoundingClientRect())
        }
      }
      spans.sort((a, b) => a[0] - b[0])
      let covered = 0
      let curL = null
      let curR = null
      for (const [l, r] of spans) {
        if (curR === null || l > curR) {
          if (curR !== null) covered += curR - curL
          curL = l
          curR = r
        } else if (r > curR) curR = r
      }
      if (curR !== null) covered += curR - curL
      const span = spans.length ? Math.max(...spans.map((s) => s[1])) - Math.min(...spans.map((s) => s[0])) : 0
      const de = document.documentElement
      const scroll = Math.max(de.scrollHeight, document.body ? document.body.scrollHeight : 0)
      return { span_width: Math.round(span), covered_width: Math.round(covered), scroll_height: scroll }
    }, width)
    console.log(JSON.stringify({ viewport_width: width, viewport_height: height, ...m }))
  } finally {
    await browser.close()
  }
})().catch((e) => {
  console.error(String((e && e.message) || e))
  process.exit(1)
})
