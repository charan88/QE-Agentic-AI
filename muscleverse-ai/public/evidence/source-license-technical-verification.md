# Source, license, and technical verification

## Scope and trust boundary

These are execute findings, not a commercial permission grant. No candidate was downloaded or written to the app because the license gap and missing binary-write capability prevent sufficient commercial verification. CGTrader was inaccessible. The app was preserved.

## Exactly three candidate records

### 1. web-anatomy-3d

- Repository: https://github.com/dohunjeon51-design/web-anatomy-3d
- Raw source URL: https://raw.githubusercontent.com/dohunjeon51-design/web-anatomy-3d/main/public/models/body.glb
- Pricing: free/public download URL.
- Observed size and format: GLB, 8,249,484 bytes.
- License: repository has no license metadata/file and no explicit commercial grant; commercial permission is not verified.
- Separate meshes: not verified by the execute evidence.
- Rig/animation: not verified; no rig evidence.
- Selection: not selected.

### 2. edusim

- Repository: https://github.com/deepgori/edusim
- Raw source URL: https://raw.githubusercontent.com/deepgori/edusim/main/models/body.glb
- Pricing: free/public download URL.
- Observed size and format: GLB, 8,249,484 bytes.
- License: README says Z-Anatomy CC BY-SA 4.0 plus an MIT code notice. Asset-specific coverage and attribution mapping are incomplete; commercial permission is therefore not sufficiently verified.
- Separate meshes: code evidence supports separate anatomy mesh collections and visibility controls.
- Rig/animation: no animation rig evidence.
- Selection: not selected.

### 3. CGTrader

- Listing: https://www.cgtrader.com/3d-models/character/anatomy/human-muscle-anatomy
- Pricing: inaccessible/unknown.
- License: inaccessible/unknown; commercial terms not verified.
- Format and size: inaccessible/unknown.
- Separate meshes: not verifiable.
- Rig/animation: not verifiable.
- Selection: not selected.

## Selected state and app evidence

- **Selected candidate:** none.
- **Selected path:** none. No actual asset download occurred and no binary was written to `public/models/anatomy/`.
- `src/components/AnatomyScene.tsx` still requests `/models/anatomy/human-anatomy.glb`; the unavailable state is retained when it is absent. No app code was changed.
- **Screenshot blocker:** browser-loaded front/back screenshots cannot be captured without a sufficiently licensed asset and the required browser/binary capability.
- Final mesh and animation validation is blocked by license, binary-write, and browser capability; no validation result is claimed.

No host validation was run.

REQUIREMENTS_AUDIT: FAIL; REQUIREMENTS_CHECKED: 12; MISSING_REQUIREMENTS: actual asset download, browser-loaded front/back screenshots, and final mesh/animation validation blocked by license/binary/browser capability.

SKILLS_USED: None
