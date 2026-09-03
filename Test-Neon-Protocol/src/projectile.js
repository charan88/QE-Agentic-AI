import { PLAYER, ENEMY, COLORS } from './config.js';
import { distance } from './utils.js';

/**
 * Projectile class used by player, enemies and the boss.
 * Handles movement, rendering and simple circle‑based collision detection.
 */
export class Projectile {
  /**
   * @param {Object} opts
   * @param {number} opts.x          Starting x coordinate
   * @param {number} opts.y          Starting y coordinate
   * @param {number} opts.targetX    Target x (used to compute direction)
   * @param {number} opts.targetY    Target y (used to compute direction)
   * @param {number} [opts.speed]   Pixels per second. Defaults to player projectile speed.
   * @param {number} [opts.radius]  Visual radius. Defaults to player projectile radius.
   * @param {string} [opts.color]   Stroke/fill colour. Defaults to PLAYER colour.
   * @param {number} [opts.damage]  Damage dealt on hit. Defaults to 10.
   * @param {string} opts.owner      "player", "enemy" or "boss"
   */
  constructor({ x, y, targetX, targetY, speed, radius, color, damage, owner }) {
    this.x = x;
    this.y = y;
    this.owner = owner;
    this.speed = speed ?? PLAYER.projectileSpeed;
    this.radius = radius ?? PLAYER.projectileRadius;
    this.color = color ?? (owner === 'player' ? COLORS.projectile : COLORS.enemyChaser);
    this.damage = damage ?? 10;

    // Normalise direction vector
    const dx = targetX - x;
    const dy = targetY - y;
    const len = Math.hypot(dx, dy) || 1;
    this.vx = (dx / len) * this.speed;
    this.vy = (dy / len) * this.speed;
  }

  /** Update position based on elapsed time (seconds) */
  update(dt) {
    this.x += this.vx * dt;
    this.y += this.vy * dt;
  }

  /** Render the projectile on a 2D canvas context */
  draw(ctx) {
    ctx.save();
    ctx.fillStyle = this.color;
    ctx.beginPath();
    ctx.arc(this.x, this.y, this.radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  /** Simple off‑screen check for cleanup */
  isOffScreen(width = 800, height = 600) {
    return (
      this.x < -this.radius ||
      this.x > width + this.radius ||
      this.y < -this.radius ||
      this.y > height + this.radius
    );
  }

  /**
   * Circle‑collision test against another entity that provides x, y and radius.
   * Returns true if a collision occurs.
   */
  collidesWith(entity) {
    return distance(this.x, this.y, entity.x, entity.y) < this.radius + entity.radius;
  }
}

/** Helper to create a player projectile aimed at the mouse cursor */
export function createPlayerProjectile({ x, y, targetX, targetY }) {
  return new Projectile({
    x,
    y,
    targetX,
    targetY,
    speed: PLAYER.projectileSpeed,
    radius: PLAYER.projectileRadius,
    color: COLORS.projectile,
    damage: 10,
    owner: 'player',
  });
}

/** Helper to create an enemy projectile (used by shooters and the boss) */
export function createEnemyProjectile({ x, y, targetX, targetY, type = 'chaser' }) {
  const cfg = ENEMY[type] ?? {};
  return new Projectile({
    x,
    y,
    targetX,
    targetY,
    speed: cfg.projectileSpeed ?? 300,
    radius: cfg.projectileRadius ?? 4,
    color: COLORS[`enemy${type.charAt(0).toUpperCase() + type.slice(1)}`] ?? COLORS.enemyChaser,
    damage: cfg.damage ?? 10,
    owner: 'enemy',
  });
}
