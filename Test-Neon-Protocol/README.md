# Neon Protocol

**Neon Protocol** is a fast‑paced, cyber‑punk arcade shooter where you pilot a combat drone in a neon‑lit arena, battling waves of increasingly dangerous enemies and epic bosses. Survive, rack up combos, collect power‑ups, and chase the high score.

---

## Table of Contents
- [Architecture Overview](#architecture-overview)
- [Controls](#controls)
- [Installation & Running](#installation--running)
- [Project Structure](#project-structure)
- [Gameplay Features](#gameplay-features)
- [Persistence](#persistence)
- [Development Notes](#development-notes)

---

## Architecture Overview
The game is built with **plain ES6 modules** and rendered on an **HTML5 Canvas**. No heavy frameworks are used; the only development dependency is `http-server` for local hosting.

Key design points:
- **Modular code** – each major responsibility lives in its own file under `src/`.
- **Separation of concerns** – input handling, game logic, entities, UI, and utilities are isolated.
- **Responsive canvas** – the canvas resizes with the window while preserving aspect ratio.
- **Local persistence** – high scores are stored in `localStorage`.
- **Performance‑focused** – entities are pooled/cleaned each frame to avoid memory leaks.

---

## Controls
| Action                | Keyboard / Mouse |
|-----------------------|------------------|
| Move                  | **W / A / S / D** or **Arrow Keys** |
| Aim                  | **Mouse movement** |
| Fire                  | **Left Click** or **Space** |
| Pause / Unpause       | **Esc** |
| Restart (Game Over)   | **Enter** |
| Toggle Fullscreen     | **F** |

---

## Installation & Running

1. **Clone / copy the project** to `D:\QE Accelerator\Test-Neon-Protocol`.
2. Open a terminal in the project root.
3. Install the development server (only after approval):
   ```bash
   npm install
   ```
4. Start the local server:
   ```bash
   npm start
   ```
5. Open the displayed URL (usually `http://127.0.0.1:8080`) in a modern browser (Chrome, Edge, Firefox).

The game will load automatically. High scores persist across refreshes.

---

## Project Structure

```
D:\QE Accelerator\Test-Neon-Protocol
│
├─ index.html               # Entry HTML page, loads canvas and main script
├─ style.css                # Global styles, HUD, screens, animations
├─ README.md                # ← This file
├─ package.json             # NPM manifest, dev dependency (http-server)
├─ .gitignore               # Excludes node_modules, build artefacts
│
├─ assets/                  # Visual & audio assets (sprites, particles, bg)
│   ├─ images/
│   └─ sounds/
│
└─ src/                     # Source code (ES6 modules)
    ├─ main.js              # Game bootstrap, resize handling
    ├─ config.js            # Constants (sizes, speeds, colors, spawn rates)
    ├─ input.js             # Keyboard & mouse state manager
    ├─ utils.js             # Helper functions (random, clamp, vectors, collisions)
    ├─ game.js              # Core Game class – loop, wave logic, scoring, pause/restart
    ├─ player.js            # Player entity – movement, firing, health/energy, power‑ups
    ├─ enemy.js             # Base Enemy class
    ├─ enemies/
    │   ├─ chaser.js        # Fast pursuer
    │   ├─ tank.js          # High‑health slow enemy
    │   ├─ shooter.js       # Ranged attacker
    │   └─ swarm.js         # Small fast group spawner
    ├─ boss.js              # Boss entity with phases & health bar
    ├─ projectile.js        # Projectile logic for player, enemies, boss
    ├─ powerup.js           # Power‑up types and apply logic
    └─ ui.js                # HUD rendering, start/pause/game‑over screens
```

---

## Gameplay Features
- **Smooth movement** with WASD / Arrow keys and mouse aiming.
- **Four enemy types** (Chaser, Tank, Shooter, Swarm) with distinct AI.
- **Boss battles** every 5 waves, featuring multiple attack patterns and a health bar.
- **Power‑ups** (Health, Rapid Fire, Shield, Damage Boost) dropped by enemies.
- **Combo multiplier** that rewards rapid kills.
- **Dynamic difficulty** – spawn rates, enemy speed, and boss aggression scale with wave.
- **Particle effects**, screen shake, glowing projectiles, and a neon‑styled arena.
- **Professional HUD** showing score, high score, wave, health, energy, combo, active power‑up, and boss health when applicable.
- **Start, pause, and game‑over screens** with clear UI and control hints.
- **Responsive design** – the canvas adapts to window size while keeping gameplay area fixed.

---

## Persistence
High scores are saved in the browser’s `localStorage` under the key `neonProtocolHighScore`. The value survives page reloads and browser restarts.

---

## Development Notes
- All modules use **named exports** and are imported via relative paths (`import { Game } from './game.js'`).
- The game loop runs at `requestAnimationFrame` for smooth 60 fps rendering.
- Entity cleanup is performed each frame: off‑screen projectiles, dead enemies, and expired power‑ups are removed from their respective arrays.
- The `config.js` file centralises tunable parameters, making difficulty tweaking straightforward.
- No external graphics libraries are required; all drawing is done with Canvas 2D API.
- Audio placeholders exist in `assets/sounds/`; they can be swapped with royalty‑free cyber‑punk tracks.

Enjoy the neon showdown!  