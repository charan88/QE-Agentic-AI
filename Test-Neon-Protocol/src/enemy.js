import { ENEMY, COLORS } from './config.js';
import Projectile from './projectile.js';
import { normalize } from './utils.js';

/**
 * Base Enemy class handling shared behaviour for all enemy types.
 * Specific behaviours (e.g., shooter firing) are driven by the config.
 */
class Enemy {
  /**
   * @param {string} type - One of 'chaser', 'tank', 'shooter', 'swarm'.
   * @param {number} x - Initial x position.
   * @param {number} y - Initial y position.
   * @param {object} player - Reference to the player object (must expose .position).
   */
  constructor(type, x, y, player) {
    this.type = type;
    const cfg = ENEMY[type];
    if (!cfg) throw new Error(`Unknown enemy type: ${type}`);

    this.radius = cfg.radius;
    this.speed = cfg.speed;
    this.maxHealth = cfg.health;
    this.health = cfg.health;
    this.damage = cfg.damage;
    this.scoreValue = cfg.scoreValue;
    this.position = { x, y };
    this.player = player;

    // Shooter specific values
    this.fireRate = cfg.fireRate || null; // seconds between shots
    this.lastFire = 0;
  }

  /** Update movement and actions.
   * @param {number} dt - Delta time in seconds.
   * @returns {Projectile|null} Projectile created this frame (if any).
   */
  update(dt) {
    // Move toward the player (basic AI for all types)
    const dir = {
      x: this.player.position.x - this.position.x,
      y: this.player.position.y - this.position.y,
    };
    const norm = normalize(dir);
    this.position.x += norm.x * this.speed * dt;
    this.position.y += norm.y * this.speed * dt;

    // Shooter firing logic
    if (this.fireRate) {
      this.lastFire += dt;
      if (this.lastFire >= this.fireRate) {
        this.lastFire = 0;
        return this._fireProjectile();
      }
    }
    return null;
  }

  /** Create a projectile aimed at the player.
   * @private
   * @returns {Projectile}
   */
  _fireProjectile() {
    const dir = {
      x: this.player.position.x - this.position.x,
      y: this.player.position.y - this.position.y,
    };
    const norm = normalize(dir);
    const cfg = ENEMY.shooter;
    const speedX = norm.x * cfg.projectileSpeed;
    const speedY = norm.y * cfg.projectileSpeed;
    return new Projectile(
      this.position.x,
      this.position.y,
      speedX,
      speedY,
      cfg.projectileRadius,
      this.damage,
      false // enemy‑owned projectile
    );
  }

  /** Apply damage to the enemy.
   * @param {number} amount
   */
  takeDamage(amount) {
    this.health -= amount;
  }

  /** Check if the enemy is still alive.
   * @returns {boolean}
   */
  isAlive() {
    return this.health > 0;
  }

  /** Render the enemy on a canvas context.
   * @param {CanvasRenderingContext2D} ctx
   */
  render(ctx) {
    ctx.save();
    const colorKey = `enemy${capitalize(this.type)}`;
    ctx.fillStyle = COLORS[colorKey] || COLORS.enemyChaser;
    ctx.beginPath();
    ctx.arc(this.position.x, this.position.y, this.radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  /** Utility to create a swarm group.
   * @param {number} x
   * @param {number} y
   * @param {object} player
   * @returns {Enemy[]}
   */
  static createSwarm(x, y, player) {
    const group = [];
    const count = ENEMY.swarm.groupSize;
    for (let i = 0; i < count; i++) {
      const offsetX = (Math.random() - 0.5) * 30;
      const offsetY = (Math.random() - 0.5) * 30;
      group.push(new Enemy('swarm', x + offsetX, y + offsetY, player));
    }
    return group;
  }
}

function capitalize(str) {
  return str.charAt(0).toUpperCase() + str.slice(1);
}

export { Enemy };
export default Enemy;
