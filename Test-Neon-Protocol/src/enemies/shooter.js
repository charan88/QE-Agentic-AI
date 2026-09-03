import Enemy from '../enemy.js';
import { ENEMY } from '../config.js';
import { normalize } from '../utils.js';

/**
 * Shooter enemy – keeps a preferred distance from the player and fires
 * projectiles at a configurable rate.
 *
 * Configuration (src/config.js) should provide:
 *   ENEMY.shooter = {
 *     radius, speed, health, damage, scoreValue,
 *     fireRate,   // seconds between shots
 *     range       // preferred distance from player
 *   };
 */
class Shooter extends Enemy {
  /**
   * @param {number} x - Spawn X coordinate.
   * @param {number} y - Spawn Y coordinate.
   * @param {object} player - Reference to the player instance.
   */
  constructor(x, y, player) {
    super('shooter', x, y, player);
    const cfg = ENEMY.shooter;
    // Desired distance from the player; fallback to 200px if not set.
    this.preferredRange = cfg.range ?? 200;
  }

  /**
   * Update movement (maintain distance) and fire when ready.
   * @param {number} dt - Delta time in seconds.
   * @returns {Projectile|null} Projectile created this frame, if any.
   */
  update(dt) {
    // Vector to player.
    const toPlayer = {
      x: this.player.position.x - this.position.x,
      y: this.player.position.y - this.position.y,
    };
    const distance = Math.hypot(toPlayer.x, toPlayer.y);

    // Determine movement direction: retreat if too close, otherwise approach.
    const moveVec = distance < this.preferredRange
      ? { x: -toPlayer.x, y: -toPlayer.y } // move away
      : toPlayer; // move toward or hold position

    const norm = normalize(moveVec);
    this.position.x += norm.x * this.speed * dt;
    this.position.y += norm.y * this.speed * dt;

    // Handle firing logic inherited from Enemy (uses this.fireRate).
    let projectile = null;
    if (this.fireRate) {
      this.lastFire += dt;
      if (this.lastFire >= this.fireRate) {
        this.lastFire = 0;
        projectile = this._fireProjectile();
      }
    }
    return projectile;
  }
}

export default Shooter;
