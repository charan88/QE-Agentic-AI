// src/enemies/swarm.js
// Swarm enemy – small, fast units that appear in groups.
// Extends the generic Enemy class, adding a slight jitter to movement
// for a more chaotic feel.

import Enemy from "../enemy.js";

/**
 * Swarm enemy implementation.
 * Uses the base Enemy logic (chasing the player) and adds a tiny random
 * offset each frame to simulate erratic motion typical of swarm units.
 */
class Swarm extends Enemy {
  /**
   * @param {number} x - Spawn X coordinate.
   * @param {number} y - Spawn Y coordinate.
   * @param {object} player - Reference to the player object.
   */
  constructor(x, y, player) {
    super("swarm", x, y, player);
  }

  /**
   * Update position and optionally fire (swarm does not fire).
   * @param {number} dt - Delta time in seconds.
   * @returns {null} No projectile is produced by swarm enemies.
   */
  update(dt) {
    // Apply base chase logic.
    const projectile = super.update(dt);

    // Add a subtle random jitter to make movement less linear.
    const jitterStrength = 0.15; // pixels per frame, scaled by dt
    this.position.x += (Math.random() - 0.5) * jitterStrength * dt * 60;
    this.position.y += (Math.random() - 0.5) * jitterStrength * dt * 60;

    // Swarm enemies never fire, so always return null.
    return null;
  }
}

export default Swarm;
