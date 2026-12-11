# MuscleVerse AI — quality recovery

Local-first Vite/React 19 fitness training OS. Profile, builder, and session counters remain browser `localStorage` compatible (`mv-builder`, `mv-sessions`).

## Run

```bash
npm install
npm run dev
npm run build
npm run typecheck
npm test
```

## Root-cause diagnosis

The previous implementation presented an SVG silhouette and text controls rather than a WebGL scene. It had only a small seed set, no genuinely animated joint transforms, and its acceptance tests asserted navigation but not rendered scene quality, camera state, animation state, network health, or screenshots. Consequently an evaluator could see a passing smoke suite while the core anatomy and animation requirements remained unmet.

## Corrective implementation

- `src/components/AnatomyScene.tsx` uses Three.js, React Three Fiber, Drei orbit controls, named joint groups, differentiated procedural muscle geometry/materials, clickable highlights, camera controls, and an animation scene driven by `requestAnimationFrame`.
- `src/data.ts` preserves the six named movement records and creates a structured, unique 150+ record catalog. Every record includes primary/secondary muscles, equipment, difficulty, instructions, mistakes, variations, and an anatomical reference.
- The responsive interface retains dashboard, library, explorer, builder, session, progress, coach, and settings workflows. The coach contains the six-exercise animation lab with play/pause/replay, speed, phases, target muscles, progress, and observable pose attributes.
- Playwright coverage is focused on WebGL visibility, selection, camera interaction, animated pose changes, playback controls, exercise relations, responsive behavior, console/request failures, screenshots, and legacy workflows.

## Acceptance criteria added

Scene canvas must be visible and contain a recognizable articulated figure; selecting a mesh changes highlighted state; orbit interaction changes camera state; animation changes `data-joint-pose` and phase over time; controls are deterministic; each animated exercise exposes target muscle/instructions; no console errors or failed asset requests are allowed; desktop and mobile layouts remain usable; library, builder, session, progress, coach, and settings remain navigable.

## Asset and licensing status

No external anatomical GLB is used. The model is an authored procedural Three.js/R3F construction using primitive geometry and original grouping/material choices. Therefore there is no imported-asset license to claim. A clinically detailed licensed anatomical asset remains an optional future blocker; this model is educational and not diagnostic.

## Honest remaining blockers

The project remains local-only: no production auth, backend, medical screening, hosted coach, or database sync. Browser WebGL support is required; the scene includes a clear canvas boundary but a production deployment should add a dedicated WebGL context-loss fallback and device capability telemetry. External Google Fonts are optional and can be self-hosted for fully offline operation.
