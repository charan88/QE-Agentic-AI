import Enemy from '../enemy.js';

/**
 * Tank enemy – a slow, high‑health adversary.
 *
 * The base {@link Enemy} class already handles movement toward the player,
 * health tracking, and generic collision logic. The tank only needs to
 * specify its type so the configuration from `config.js` supplies the
 * appropriate radius, speed, health, damage and score value.
 *
 * By extending the base class we keep the implementation minimal while
 * allowing future custom behaviour (e.g., armor regeneration) without
 * touching the shared logic.
 */
export default class Tank extends Enemy {
  /**
   * @param {number} x - Initial x coordinate in the arena.
   * @param {number} y - Initial y coordinate in the arena.
   * @param {object} player - Reference to the player instance.
   */
  constructor(x, y, player) {
    // The string 'tank' matches the key in ENEMY config.
    super('tank', x, y, player);
  }

  /**
   * Tanks share the generic update behaviour (move toward player, no firing).
   * If a special tank AI is required later, override this method and call
   * `super.update(dt)` to retain the movement.
   *
   * @param {number} dt - Time delta in seconds.
   * @returns {null} No projectile is produced by a tank.
   */
  update(dt) {
    // Base movement and health handling.
    return super.update(dt);
  }
}
