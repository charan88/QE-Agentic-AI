import { POWERUP, COLORS } from './config.js';
import { circleCollision } from './utils.js';

export const POWERUP_TYPES = ['health', 'rapid', 'shield', 'damage'];

export class PowerUp {
  constructor(x, y, type = null) {
    this.x = x;
    this.y = y;
    this.type = type || POWERUP_TYPES[Math.floor(Math.random() * POWERUP_TYPES.length)];
    this.radius = POWERUP.radius || 12;
    this.lifetime = 12.0; // Seconds on field before despawning
    this.pulse = 0;
    this.active = true;
    this.color = this.getColorForType(this.type);
  }

  getColorForType(type) {
    switch (type) {
      case 'health':
        return COLORS.powerupHealth || '#00ff00';
      case 'rapid':
        return COLORS.powerupRapid || '#ffff00';
      case 'shield':
        return COLORS.powerupShield || '#00ffff';
      case 'damage':
        return COLORS.powerupDamage || '#ff00ff';
      default:
        return '#ffffff';
    }
  }

  update(dt) {
    if (!this.active) return;
    this.pulse += dt * 4;
    this.lifetime -= dt;
    if (this.lifetime <= 0) {
      this.active = false;
    }
  }

  checkCollision(player) {
    if (!this.active || !player || !player.active) return false;
    return circleCollision(this.x, this.y, this.radius, player.x, player.y, player.radius);
  }

  apply(player) {
    if (!this.active) return;
    this.active = false;

    const duration = POWERUP.duration || 10;

    switch (this.type) {
      case 'health': {
        const amount = POWERUP.types?.health?.restoreAmount || 30;
        if (typeof player.heal === 'function') {
          player.heal(amount);
        } else {
          player.health = Math.min(player.maxHealth, player.health + amount);
        }
        break;
      }
      case 'rapid':
      case 'shield':
      case 'damage':
        if (typeof player.applyPowerUp === 'function') {
          player.applyPowerUp(this.type, duration);
        }
        break;
    }
  }

  draw(ctx) {
    if (!this.active) return;

    // Blink rapidly when close to despawning
    if (this.lifetime < 3 && Math.floor(this.lifetime * 8) % 2 === 0) {
      return;
    }

    const scale = 1 + Math.sin(this.pulse) * 0.15;
    const currentRadius = this.radius * scale;

    ctx.save();
    ctx.translate(this.x, this.y);

    // Outer glow circle
    ctx.shadowBlur = 15;
    ctx.shadowColor = this.color;
    ctx.strokeStyle = this.color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(0, 0, currentRadius, 0, Math.PI * 2);
    ctx.stroke();

    // Inner subtle fill
    ctx.fillStyle = this.color;
    ctx.globalAlpha = 0.25;
    ctx.beginPath();
    ctx.arc(0, 0, currentRadius, 0, Math.PI * 2);
    ctx.fill();

    // Center type icon/letter
    ctx.globalAlpha = 1.0;
    ctx.font = '900 11px sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#ffffff';

    let symbol = 'P';
    if (this.type === 'health') symbol = '+';
    else if (this.type === 'rapid') symbol = 'R';
    else if (this.type === 'shield') symbol = 'S';
    else if (this.type === 'damage') symbol = 'D';

    ctx.fillText(symbol, 0, 0);

    ctx.restore();
  }
}
