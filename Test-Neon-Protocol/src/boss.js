import { ENEMY, COLORS } from './config.js';
import Enemy from './enemy.js';
import Projectile from './projectile.js';
import { normalize } from './utils.js';

/**
 * Boss entity handling multiple attack phases, health bar, and scaling aggression.
 * Relies on ENEMY.boss configuration for stats and phase definitions.
 */
export default class Boss extends Enemy {
  /**
   * @param {number} x - Initial x position.
   * @param {number} y - Initial y position.
   * @param {object} player - Reference to the player (must expose .position and arena dimensions).
   */
  constructor(x, y, player) {
    super('boss', x, y, player);
    const cfg = ENEMY.boss;
    this.maxHealth = cfg.health;
    this.health = cfg.health;
    this.radius = cfg.radius;
    this.speed = cfg.speed;
    this.orbitRadius = cfg.orbitRadius;
    this.orbitSpeed = cfg.orbitSpeed;
    this.phases = cfg.phases; // [{duration, fireRate, pattern}]
    this.phaseDurations = this.phases.map(p => p.duration);
    this.currentPhase = 0;
    this.phaseTimer = 0;
    this.attackCooldown = 0;
    this.orbitAngle = 0;
  }

  /** Advance to the next phase when time expires. */
  _advancePhase() {
    if (this.currentPhase < this.phases.length - 1) {
      this.currentPhase++;
      this.phaseTimer = 0;
    }
  }

  /** Core update – movement, phase timing, attacks. Returns projectile(s) or null. */
  update(dt) {
    // Simple orbit around arena centre.
    const center = { x: this.player.arenaWidth / 2, y: this.player.arenaHeight / 2 };
    this.orbitAngle += this.orbitSpeed * dt;
    this.position.x = center.x + Math.cos(this.orbitAngle) * this.orbitRadius;
    this.position.y = center.y + Math.sin(this.orbitAngle) * this.orbitRadius;

    // Phase timing.
    this.phaseTimer += dt;
    if (this.phaseTimer >= this.phaseDurations[this.currentPhase]) {
      this._advancePhase();
    }

    // Attack handling based on current phase.
    const phase = this.phases[this.currentPhase];
    this.attackCooldown += dt;
    if (this.attackCooldown >= phase.fireRate) {
      this.attackCooldown = 0;
      const result = this._runPattern(phase.pattern);
      if (result) return result; // could be a Projectile or an array of them.
    }
    return null;
  }

  /** Dispatch to a named attack pattern. */
  _runPattern(name) {
    switch (name) {
      case 'radial':
        return this._radialBurst();
      case 'spiral':
        return this._spiralShot();
      case 'targeted':
        return this._targetedShot();
      default:
        return null;
    }
  }

  /** Emit a ring of projectiles. */
  _radialBurst() {
    const count = 12;
    const projCfg = ENEMY.boss.projectile;
    const projectiles = [];
    for (let i = 0; i < count; i++) {
      const angle = (Math.PI * 2 * i) / count;
      const dir = { x: Math.cos(angle), y: Math.sin(angle) };
      projectiles.push(new Projectile(this.position.x, this.position.y, dir, projCfg));
    }
    return projectiles;
  }

  /** Emit a single projectile rotating over time (spiral). */
  _spiralShot() {
    const angle = (performance.now() / 1000) % (Math.PI * 2);
    const dir = { x: Math.cos(angle), y: Math.sin(angle) };
    return new Projectile(this.position.x, this.position.y, dir, ENEMY.boss.projectile);
  }

  /** Fire directly at the player. */
  _targetedShot() {
    const dir = {
      x: this.player.position.x - this.position.x,
      y: this.player.position.y - this.position.y,
    };
    const norm = normalize(dir);
    return new Projectile(this.position.x, this.position.y, norm, ENEMY.boss.projectile);
  }

  /** Render the boss and its health bar. */
  render(ctx) {
    // Boss body.
    ctx.save();
    ctx.fillStyle = COLORS.boss;
    ctx.beginPath();
    ctx.arc(this.position.x, this.position.y, this.radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Health bar (center‑top of canvas).
    const barWidth = 200;
    const barHeight = 12;
    const x = ctx.canvas.width / 2 - barWidth / 2;
    const y = 20;
    const hpRatio = this.health / this.maxHealth;
    ctx.save();
    ctx.fillStyle = '#222';
    ctx.fillRect(x, y, barWidth, barHeight);
    ctx.fillStyle = COLORS.bossHealth;
    ctx.fillRect(x, y, barWidth * hpRatio, barHeight);
    ctx.strokeStyle = '#fff';
    ctx.strokeRect(x, y, barWidth, barHeight);
    ctx.restore();
  }

  /** Apply damage and increase aggression when health drops. */
  takeDamage(amount) {
    this.health = Math.max(this.health - amount, 0);
    const healthPct = this.health / this.maxHealth;
    if (healthPct < 0.5) {
      const phase = this.phases[this.currentPhase];
      // Reduce fireRate to fire faster, but keep a sensible lower bound.
      phase.fireRate = Math.max(phase.fireRate * 0.8, 0.2);
    }
  }

  /** Helper to check defeat. */
  isDefeated() {
    return this.health <= 0;
  }
}
