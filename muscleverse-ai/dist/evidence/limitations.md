# Recovery limitations and evidence gaps

- No candidate was downloaded. The license gap and missing binary-write capability mean commercial permission is not sufficiently verified, so no model file is claimed or added.
- The three best candidates are web-anatomy-3d, edusim, and CGTrader. Their source URLs, pricing state, license status, formats, separate-mesh findings, rig findings, and non-selection are recorded in `candidate-comparison.md`.
- `web-anatomy-3d` exposes a free/public raw GLB URL at https://raw.githubusercontent.com/dohunjeon51-design/web-anatomy-3d/main/public/models/body.glb (8,249,484 bytes), but its repository has no license metadata/file and no explicit commercial grant.
- `edusim` exposes a free/public raw GLB URL at https://raw.githubusercontent.com/deepgori/edusim/main/models/body.glb (8,249,484 bytes). Its README says Z-Anatomy CC BY-SA 4.0 plus an MIT code notice, but asset-specific coverage and attribution mapping are incomplete. Code evidence supports separate anatomy mesh collections and visibility controls; no animation rig evidence was found.
- CGTrader was inaccessible, so its price, license, format, mesh structure, and rig status remain unknown.
- **Selected candidate:** none. **Selected path:** none. No fabricated model or unverified binary is present; the app is preserved.
- Browser-loaded front/back screenshots are blocked because no sufficiently licensed asset is available and browser/binary capability is unavailable. Existing screenshots are not evidence of an authentic loaded candidate.
- Final mesh and animation validation remain blocked by the license, binary-write, and browser capability constraints.

No host validation was run.

REQUIREMENTS_AUDIT: FAIL; REQUIREMENTS_CHECKED: 9; MISSING_REQUIREMENTS: actual asset download, browser-loaded front/back screenshots, and final mesh/animation validation blocked by license/binary/browser capability.

SKILLS_USED: None
