// usage: layout_check_measure.cjs <url> <width> <height> [screenshot path] [manifest path of a copy of the page]
// Runs inside the Playwright container that layout_check.py starts. Opens the page at width x height, optionally saves a screenshot, and prints
// ONE json line: {viewport_width, viewport_height, span_width, wide_band_share, scroll_height}. The rule that judges the numbers lives in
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
  const [url, w, h, shot, manifestPath] = process.argv.slice(2)
  const width = parseInt(w, 10)
  const height = parseInt(h, 10)
  const { chromium } = loadPlaywright()
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 })
    if (manifestPath) {
      // The container cannot reach the page's address (Docker Desktop on WSL). layout_check.py copied the page and what it loads into the
      // folder of this manifest: answer every request from that copy, and refuse any other (nothing leaves the container).
      const fs = require('fs')
      const path = require('path')
      const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'))
      const dir = path.dirname(manifestPath)
      await page.route('**/*', (route) => {
        const hit = manifest[route.request().url().split('#')[0]]
        if (!hit) return route.abort('blockedbyclient')
        return route.fulfill({ status: hit.status, contentType: hit.type, body: fs.readFileSync(path.join(dir, hit.file)) })
      })
    }
    await page.goto(url, { waitUntil: 'load', timeout: 45000 })
    await page.waitForLoadState('networkidle', { timeout: 8000 }).catch(() => {})
    await page.waitForTimeout(500)
    if (shot) await page.screenshot({ path: shot, fullPage: false })
    const m = await page.evaluate((vw) => {
      const BAND = 40
      const bands = new Map() // band number -> [leftmost, rightmost] of the content in that band
      let minL = Infinity
      let maxR = -Infinity
      const add = (r) => {
        if (r.width < 1 || r.height < 1) return
        const l = Math.max(0, r.left)
        const rt = Math.min(vw, r.right)
        if (rt <= l) return
        minL = Math.min(minL, l)
        maxR = Math.max(maxR, rt)
        const top = r.top + window.scrollY
        const first = Math.floor(top / BAND)
        const last = Math.min(Math.floor((top + r.height - 1) / BAND), first + 400)
        for (let b = Math.max(0, first); b <= last; b++) {
          const cur = bands.get(b)
          if (!cur) bands.set(b, [l, rt])
          else {
            cur[0] = Math.min(cur[0], l)
            cur[1] = Math.max(cur[1], rt)
          }
        }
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
      const span = bands.size ? maxR - minL : 0
      let wide = 0
      for (const [l, r] of bands.values()) if (r - l >= vw / 2) wide++
      const de = document.documentElement
      const scroll = Math.max(de.scrollHeight, document.body ? document.body.scrollHeight : 0)
      return { span_width: Math.round(span), wide_band_share: bands.size ? Math.round((wide / bands.size) * 1000) / 1000 : 0, scroll_height: scroll }
    }, width)
    console.log(JSON.stringify({ viewport_width: width, viewport_height: height, ...m }))
  } finally {
    await browser.close()
  }
})().catch((e) => {
  console.error(String((e && e.message) || e))
  process.exit(1)
})
