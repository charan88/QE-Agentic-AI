import { PLAYER, COLORS } from './config.js';
import Projectile from './projectile.js';
import { clamp } from './utils.js';

/**
 * Player entity handling movement, rotation, firing, health/energy and power‑ups.
 * Relies on an external input module that provides:
 *   - getMovementVector(): {x, y} normalized direction based on WASD/arrow keys
 *   - isFiring(): boolean (mouse click or Space)
 *   - getMouseAngle(): radians pointing from player to cursor
 */
export default class Player {
  constructor(x = PLAYER.radius + 10, y = PLAYER.radius + 10) {
    this.x = x;
    this.y = y;
    this.radius = PLAYER.radius;
    this.health = PLAYER.maxHealth;
    this.energy = PLAYER.maxEnergy;
    this.angle = 0; // facing direction in radians
    this.fireCooldown = 0;
    this.shieldTimer = 0;
    this.activePowerUps = {
      rapid: false,
      shield: false,
      damage: false,
    };
    this.powerUpTimers = {
      rapid: 0,
      shield: 0,
      damage: 0,
    };
  }

  /** Update player state each frame */
  update(dt, input) {
    // --- Movement ---
    const move = input.getMovementVector(); // {x, y} normalized or zero
    const speed = PLAYER.speed * (this.activePowerUps.rapid ? 1.5 : 1);
    this.x += move.x * speed * dt;
    this.y += move.y * speed * dt;
    // Keep inside canvas bounds
    this.x = clamp(this.x, this.radius, PLAYER.canvasWidth - this.radius);
    this.y = clamp(this.y, this.radius, PLAYER.canvasHeight - this.radius);

    // --- Rotation (mouse aim) ---
    if (typeof input.getMouseAngle === 'function') {
      this.angle = input.getMouseAngle(this.x, this.y);
    }

    // --- Power‑up timers ---
    for (const key of Object.keys(this.powerUpTimers)) {
      if (this.activePowerUps[key]) {
        this.powerUpTimers[key] -= dt;
        if (this.powerUpTimers[key] <= 0) {
          this.activePowerUps[key] = false;
          this.powerUpTimers[key] = 0;
        }
      }
    }
    // Shield timer separate for visual feedback
    if (this.shieldTimer > 0) this.shieldTimer -= dt;

    // --- Firing ---
    this.fireCooldown -= dt;
    if (input.isFiring() && this.fireCooldown <= 0) {
      this.fire();
      const baseRate = PLAYER.fireRate;
      const rate = this.activePowerUps.rapid ? baseRate * 0.5 : baseRate;
      this.fireCooldown = rate;
    }
  }

  /** Create a projectile heading in current angle */
  fire() {
    const speed = PLAYER.projectileSpeed;
    const vx = Math.cos(this.angle) * speed;
    const vy = Math.sin(this.angle) * speed;
    const proj = new Projectile({
      x: this.x + Math.cos(this.angle) * this.radius,
      y: this.y + Math.sin(this.angle) * this.radius,
      vx,
      vy,
      radius: PLAYER.projectileRadius,
      color: COLORS.projectile,
      damage: this.activePowerUps.damage ? 20 : 10,
      owner: 'player',
    });
    // Assume a global game object or event system will collect this projectile.
    if (typeof window.dispatchEvent === 'function') {
      window.dispatchEvent(new CustomEvent('playerProjectile', { detail: proj }));
    }
  }

  /** Apply damage, respecting shield */
  takeDamage(amount) {
    if (this.shieldTimer > 0) return; // shield absorbs all damage
    this.health = clamp(this.health - amount, 0, PLAYER.maxHealth);
    if (this.health === 0) {
      // Notify game over
      window.dispatchEvent(new Event('playerDeath'));
    }
  }

  /** Restore health, not exceeding max */
  heal(amount) {
    this.health = clamp(this.health + amount, 0, PLAYER.maxHealth);
  }

  /** Activate a power‑up */
  addPowerUp(type) {
    switch (type) {
      case 'health':
        this.heal(30);
        break;
      case 'rapid':
        this.activePowerUps.rapid = true;
        this.powerUpTimers.rapid = PLAYER.powerupDuration || 10;
        break;
      case 'shield':
        this.shieldTimer = PLAYER.shieldDuration;
        this.activePowerUps.shield = true;
        this.powerUpTimers.shield = PLAYER.shieldDuration;
        break;
      case 'damage':
        this.activePowerUps.damage = true;
        this.powerUpTimers.damage = PLAYER.powerupDuration || 10;
        break;
      default:
        break;
    }
  }

  /** Render player and optional shield */
  draw(ctx) {
    // Ship body
    ctx.save();
    ctx.translate(this.x, this.y);
    ctx.rotate(this.angle);
    ctx.fillStyle = COLORS.player;
    ctx.beginPath();
    ctx.moveTo(this.radius, 0);
    ctx.lineTo(-this.radius * 0.6, this.radius * 0.8);
    ctx.lineTo(-this.radius * 0.6, -this.radius * 0.8);
    ctx.closePath();
    ctx.fill();

    // Engine thrust (simple glow)
    ctx.fillStyle = COLORS.playerEngine;
    ctx.globalAlpha = 0.6;
    ctx.beginPath();
    ctx.arc(-this.radius * 0.7, 0, this.radius * 0.4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Shield visual
    if (this.shieldTimer > 0) {
      ctx.save();
      ctx.strokeStyle = COLORS.playerEngine;
      ctx.lineWidth = 3;
      ctx.globalAlpha = 0.5 + 0.5 * Math.sin(Date.now() / 100);
      ctx.beginPath();
      ctx.arc(this.x, this.y, this.radius + 5, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
  }
}
