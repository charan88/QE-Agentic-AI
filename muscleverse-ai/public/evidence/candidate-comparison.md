# Anatomy asset recovery — candidate comparison

Execute findings below are evidence only. No candidate was downloaded or added to the app: the license gap and missing binary-write capability mean commercial permission is not sufficiently verified.

## Exactly three best candidates

| Candidate / source URL | Pricing | License status | Format / size | Separate-mesh finding | Rig / animation finding | Status |
|---|---|---|---|---|---|---|
| [web-anatomy-3d](https://github.com/dohunjeon51-design/web-anatomy-3d) — [raw `public/models/body.glb`](https://raw.githubusercontent.com/dohunjeon51-design/web-anatomy-3d/main/public/models/body.glb) | Free/public download URL | Repository has no license metadata/file and no explicit commercial grant; commercial use not verified | GLB, 8,249,484 bytes | Not verified from the execute evidence | Not verified; no rig evidence | Candidate, not selected |
| [edusim](https://github.com/deepgori/edusim) — [raw `models/body.glb`](https://raw.githubusercontent.com/deepgori/edusim/main/models/body.glb) | Free/public download URL | README says Z-Anatomy CC BY-SA 4.0 plus an MIT code notice; asset-specific coverage and attribution mapping remain incomplete, so commercial permission is not sufficiently verified | GLB, 8,249,484 bytes | Code evidence supports separate anatomy mesh collections and visibility controls | No animation rig evidence | Candidate, not selected |
| [CGTrader human muscle anatomy listing](https://www.cgtrader.com/3d-models/character/anatomy/human-muscle-anatomy) | Inaccessible; unknown | Inaccessible; license and commercial terms unknown | Format, size, mesh structure, and rig unknown | Not verifiable | Not verifiable | Candidate lead, not selected |

## Selection and implementation state

- **Selected candidate:** none. No candidate met the required commercial-permission and technical-verification bar.
- **Selected path:** none. No asset was downloaded, fabricated, or copied into `public/models/anatomy/`.
- The app continues to request `/models/anatomy/human-anatomy.glb` and keeps its unavailable state when that file is absent; the app was preserved.
- **Screenshot blocker:** browser-loaded front/back screenshots cannot be produced until a sufficiently licensed binary is available and browser/binary capabilities permit loading it. Final mesh and animation validation is likewise blocked.

The raw URLs, byte count, license observations, and code findings above are execute findings; they do not constitute a commercial license grant.

Checked: execute evidence update; no host validation run.

REQUIREMENTS_AUDIT: FAIL; REQUIREMENTS_CHECKED: 10; MISSING_REQUIREMENTS: actual asset download, browser-loaded front/back screenshots, and final mesh/animation validation blocked by license/binary/browser capability.

SKILLS_USED: None
