# Free Video Generation Pipeline for scroll-world

**Status: Research only — not implemented**

This document mirrors the Higgsfield-based `pipeline.md` but swaps the video generation step for free/local alternatives. All other steps (stills via Codex, ffmpeg frame extraction/encoding, scrub engine wiring) remain unchanged.

## Why this is feasible

The scroll-world skill is ~90% provider-agnostic. Only the video generation box (`prompt + start-image [+ end-image] + duration + aspect → .mp4`) is Higgsfield-specific. Everything else:
- Stills: already free via Codex CLI `image_gen` (gpt-image-2 model, billed to ChatGPT subscription)
- ffmpeg frame extraction + encoding: provider-agnostic
- `scrub-engine.js` runtime: consumes only `.webp` stills + `.mp4` clips via fixed config contract
- Filename handoff convention: `dive_<name>.mp4`, `conn_<i>.mp4`, `first_<name>.png`, `last_<name>.png` → `assets/vid/<name>.mp4`, `assets/vid/conn<i>.mp4`

**Task: Replace the three Higgsfield call sites with a free generator that honors locked start frame (and end frame for connectors).**

## Higgsfield call sites to replace (from pipeline.md)

1. **Stills**: `higgsfield generate create gpt_image_2 ...` → Already swappable via Codex (free)
2. **Dives/legs**: `higgsfield generate create $VMODEL --start-image still_$n.png ...`
3. **Connectors (Style B only)**: `... --start-image last_$prev.png --end-image first_$n.png ...`

## Free video-generation options (for 8 GB RTX 3070 Ti)

### Camera styles (per-project choice — support both)
- **A — Continuous forward walkthrough**: One camera glides forward; **start-frame only**, no connectors. Simplest/cheapest.
- **B — Diorama dive + aerial connector** (Emons miniature world look): Needs **start AND end frame** conditioning for connectors.

### Local (free forever, unlimited, no watermark, commercial-OK)

| Model | Style A (start-only) | Style B (start+end) | 8 GB practical | Notes |
|-------|---------------------|---------------------|----------------|-------|
| **LTX-Video** 0.9.7 / 2.3 GGUF | ✅ | ✅ (`LTXVAddGuide` keyframes) | ✅ (2.3 Q5 → **720p**) | **Best all-rounder**; fastest; does both |
| **FramePack / F1** | ✅ | ❌ | ✅ (runs on 6 GB) | Best for continuous forward take (A) |
| **Wan 2.2 5B** FLF2V | ✅ | ✅ | ✅ (~480p) | Best motion quality that fits 8 GB |
| Wan 2.1/2.2 **14B** FLF2V | ✅ | ✅ | ⚠️ 480p, 20+ min/clip | Quality king, impractical on 8 GB |
| CogVideoX-5B I2V | ✅ | fork only | ✅ (offload) | Dated/slower |
| SVD / SVD-XT | ✅ | ❌ | ✅ | No prompt/end-frame; coarse |
| Mochi 1 / Hunyuan I2V | — | — | ❌ (needs 12–24 GB) | Skip on 8 GB |

### Cloud free tiers (faster/nicer now, but watermarked + non-commercial + small quota + manual)

| Service | Start+end on free? | Rough free limit |
|---------|-------------------|------------------|
| **Kling** ("Frames") | ✅ | ~66 credits/day, 5 s/720p, watermark |
| **Luma** (Keyframes) | ✅ (+ text camera moves) | ~30 gens/mo |
| **Vidu** (First & Last Frame) | ✅ | 80 credits/mo + off-peak free gens |
| Hailuo/MiniMax | newer vers | ~2–3/day |
| Google Veo 3.1 | ✅ (best quality) | ~10/mo |
| Runway | keyframes | One-time 125 credits only — not recurring |

## Recommended approach (when picked up)

**Local ComfyUI + LTX-Video** = "free forever, no strings, commercial-OK" answer supporting **both** camera styles at up to 720p on 3070 Ti. Cost = one-time setup + a few min/clip render time.

**Cloud free tier (Kling/Luma)** = fast-prototype / lower-effort path, but watermarked and non-commercial — fine for a look-test, not a client deliverable.

### Suggested first step
A **2–3 scene proof-of-concept** (measure look + render time) before wiring a full multi-scene build. Build this `pipeline-free.md` that mirrors the skill's steps but swaps the video box; keep Codex stills + all ffmpeg/engine steps unchanged.

## Open decisions to revisit

1. Video route: **local LTX-Video** (recommended) vs cloud free-tier vs hybrid
2. Camera style is **per-project** (A or B) — pipeline must support both
3. Scope: PoC (2–3 scenes) first, then full build
4. Whether this becomes a reusable ScriptHammer-family tool/skill or stays a one-off

## Key sources
- Skill: https://github.com/oso95/scroll-world · Higgsfield pricing: https://higgsfield.ai/pricing
- LTX-Video keyframes: https://docs.comfy.org/built-in-nodes/LTXVAddGuide · FramePack: https://framepackai.org/framepack-f1
- Wan 2.2 FLF2V: https://comfy.org/workflows/video_wan2_2_14B_flf2v-7016f027bcf1/

---

*Logged from research in TranScripts repo: `Claude/Skills/scroll_world_3d_brand_skill_hyperautomation.{txt,md}`. Camera-style choice (A vs B) is per-project, so a future pipeline must support both.*