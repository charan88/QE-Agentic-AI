// src/enemies/chaser.js
// Fast enemy that directly pursues the player.
// Relies on the generic Enemy class for movement and collision handling.

import Enemy from "../enemy.js";

/**
 * Chaser enemy – simple AI that constantly moves toward the player.
 * All behaviour (speed, health, damage, etc.) is defined in config.js under ENEMY.chaser.
 */
export default class Chaser extends Enemy {
  /**
   * @param {number} x - Spawn X coordinate.
   * @param {number} y - Spawn Y coordinate.
   * @param {object} player - Reference to the player instance.
   */
  constructor(x, y, player) {
    // The base Enemy constructor expects the enemy type string as the first argument.
    super("chaser", x, y, player);
  }

  // No additional logic required – the base class already moves the enemy toward the player.
  // If future custom behaviour is needed (e.g., dash, trail effects), override update(dt) here.
}
