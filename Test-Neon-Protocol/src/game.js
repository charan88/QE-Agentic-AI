// src/game.js – Core game loop & state management
import { CANVAS_WIDTH, CANVAS_HEIGHT, ENEMY, BOSS } from './config.js';
import Player from './player.js';
import EnemyFactory from './enemy.js'; // factory returning Enemy instances
import Boss from './boss.js';
import Projectile from './projectile.js';
import PowerUp from './powerup.js';
import UI from './ui.js';
import Input from './input.js';
import { clamp } from './utils.js';

/**
 * Game – orchestrates update/render cycles, wave logic, spawning, scoring,
 * pause/restart handling. All heavy‑lifting (physics, drawing, AI) lives in
 * dedicated modules.
 */
export default class Game {
  /** @param {HTMLCanvasElement} canvas */
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.input = new Input();
    this.ui = new UI(this);

    // Core entities
    this.player = new Player(CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2);
    this.enemies = [];
    this.projectiles = [];
    this.powerUps = [];
    this.boss = null;

    // Game state
    this.score = 0;
    this.combo = 1;
    this.wave = 1;
    this.spawnTimer = ENEMY.baseSpawnInterval;
    this.paused = false;
    this.gameOver = false;
    this.highScore = Number(localStorage.getItem('neonHighScore')) || 0;

    // Bind loop for requestAnimationFrame
    this._loop = this._loop.bind(this);
  }

  /** Start the main loop */
  start() {
    this.lastTime = performance.now();
    requestAnimationFrame(this._loop);
  }

  /** Main animation frame */
  _loop(timestamp) {
    const dt = (timestamp - this.lastTime) / 1000; // seconds
    this.lastTime = timestamp;

    if (!this.paused && !this.gameOver) this.update(dt);
    this.render();
    requestAnimationFrame(this._loop);
  }

  /** Update all game objects */
  update(dt) {
    // ----- Input & Player -----
    this.player.update(dt, this.input);

    // ----- Spawn logic -----
    this._handleSpawning(dt);

    // ----- Enemies -----
    this.enemies.forEach(e => e.update(dt, this.player));
    this.enemies = this.enemies.filter(e => !e.isDead);

    // ----- Boss -----
    if (this.boss) {
      this.boss.update(dt, this.player);
      if (this.boss.isDead) this._defeatBoss();
    }

    // ----- Projectiles -----
    this.projectiles.forEach(p => p.update(dt));
    this.projectiles = this.projectiles.filter(p => !p.isDead);

    // ----- Power‑ups -----
    this.powerUps.forEach(pu => pu.update(dt));
    this.powerUps = this.powerUps.filter(pu => !pu.isExpired);

    // ----- Collisions -----
    this._handleCollisions();

    // ----- Wave progression -----
    this._checkWaveProgress();

    // ----- Game‑over check -----
    if (this.player.health <= 0) this._triggerGameOver();
  }

  /** Render everything */
  render() {
    const ctx = this.ctx;
    // Clear background
    ctx.fillStyle = '#0a0a0a';
    ctx.fillRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);

    // Arena (simple rectangle for now)
    ctx.strokeStyle = '#111111';
    ctx.strokeRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);

    // Entities
    this.player.render(ctx);
    this.enemies.forEach(e => e.render(ctx));
    if (this.boss) this.boss.render(ctx);
    this.projectiles.forEach(p => p.render(ctx));
    this.powerUps.forEach(pu => pu.render(ctx));

    // UI overlay
    this.ui.render(ctx);
  }

  /** Spawn enemies / boss based on timers and wave */
  _handleSpawning(dt) {
    if (this.boss) return; // no regular spawns during boss fight
    this.spawnTimer -= dt;
    if (this.spawnTimer <= 0) {
      // Simple random type selection weighted by wave difficulty
      const types = ['chaser', 'tank', 'shooter', 'swarm'];
      const choice = types[Math.floor(Math.random() * types.length)];
      const enemy = EnemyFactory.create(choice, CANVAS_WIDTH, CANVAS_HEIGHT);
      this.enemies.push(enemy);
      // Decrease interval for next spawn
      const interval = ENEMY.baseSpawnInterval - (this.wave - 1) * ENEMY.spawnIntervalDecrease;
      this.spawnTimer = clamp(interval, ENEMY.minSpawnInterval, ENEMY.baseSpawnInterval);
    }
  }

  /** Collision handling (player ↔ enemies/projectiles, power‑ups) */
  _handleCollisions() {
    // Player projectiles vs enemies
    this.projectiles.forEach(p => {
      if (!p.isPlayer) return;
      this.enemies.forEach(e => {
        if (p.collidesWith(e)) {
          e.takeDamage(p.damage);
          p.isDead = true;
          if (e.isDead) this._onEnemyKilled(e);
        }
      });
      if (this.boss && p.collidesWith(this.boss)) {
        this.boss.takeDamage(p.damage);
        p.isDead = true;
      }
    });

    // Enemy projectiles vs player
    this.projectiles.forEach(p => {
      if (p.isPlayer) return;
      if (p.collidesWith(this.player)) {
        this.player.takeDamage(p.damage);
        p.isDead = true;
      }
    });

    // Enemy ↔ player (contact damage)
    this.enemies.forEach(e => {
      if (e.collidesWith(this.player)) {
        this.player.takeDamage(e.damage);
        e.takeDamage(this.player.collisionDamage);
        if (e.isDead) this._onEnemyKilled(e);
      }
    });

    // Power‑up collection
    this.powerUps.forEach(pu => {
      if (pu.collidesWith(this.player)) {
        this.player.applyPowerUp(pu);
        pu.consume();
      }
    });
  }

  /** Called when an enemy dies – score, combo, power‑up chance */
  _onEnemyKilled(enemy) {
    this.score += Math.floor(enemy.scoreValue * this.combo);
    this.combo = Math.min(this.combo + 0.1, 5);
    // Chance to drop a power‑up
    if (Math.random() < POWERUP.spawnChance) {
      const pu = PowerUp.randomAt(enemy.x, enemy.y);
      this.powerUps.push(pu);
    }
    // Update high score
    if (this.score > this.highScore) {
      this.highScore = this.score;
      localStorage.setItem('neonHighScore', this.highScore);
    }
  }

  /** Wave progression logic */
  _checkWaveProgress() {
    if (this.enemies.length === 0 && !this.boss) {
      // Advance wave
      this.wave += 1;
      this.combo = 1; // reset combo each wave
      // Boss every 5 waves
      if (this.wave % 5 === 0) {
        this.boss = new Boss(CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2);
      }
    }
  }

  /** Boss defeat handling */
  _defeatBoss() {
    this.score += BOSS.scoreBonus;
    this.boss = null;
    this.wave += 1; // skip to next wave after boss
    this.combo = 1;
  }

  /** Trigger game‑over state */
  _triggerGameOver() {
    this.gameOver = true;
    this.ui.showGameOver();
  }

  /** Public API – pause / resume */
  togglePause() {
    this.paused = !this.paused;
    this.ui.showPause(this.paused);
  }

  /** Restart the entire session */
  restart() {
    this.player.reset();
    this.enemies = [];
    this.projectiles = [];
    this.powerUps = [];
    this.boss = null;
    this.score = 0;
    this.combo = 1;
    this.wave = 1;
    this.spawnTimer = ENEMY.baseSpawnInterval;
    this.gameOver = false;
    this.paused = false;
    this.ui.reset();
  }
}

// Helper to expose a quick start when script is loaded directly
if (typeof document !== 'undefined') {
  const canvas = document.getElementById('gameCanvas');
  if (canvas) {
    const game = new Game(canvas);
    // Simple key bindings for pause/restart
    window.addEventListener('keydown', e => {
      if (e.code === 'Escape') game.togglePause();
      if (e.code === 'KeyR' && game.gameOver) game.restart();
    });
    game.start();
  }
}
