/**
 * Input handling module.
 * Provides keyboard and mouse state for the game.
 * Usage:
 *   import { Input } from './input.js';
 *   Input.init(canvasElement);
 *   // In game loop:
 *   //   if (Input.isKey('KeyW') || Input.isKey('ArrowUp')) { ... }
 *   //   if (Input.mouse.left) { ... }
 *   //   Input.update(); // reset per‑frame flags like mouse.clicked
 */

export const Input = {
  // Set of currently pressed keys (use event.code values)
  keys: new Set(),

  // Mouse state relative to the canvas
  mouse: {
    x: 0,
    y: 0,
    left: false,
    right: false,
    clicked: false, // true only on the frame the button was pressed
  },

  /**
   * Initialise listeners on the given canvas element.
   * @param {HTMLCanvasElement} canvas
   */
  init(canvas) {
    // Keyboard events
    window.addEventListener('keydown', this._onKeyDown);
    window.addEventListener('keyup', this._onKeyUp);
    window.addEventListener('blur', this._onBlur);

    // Mouse events – bound to the canvas to get correct coordinates
    canvas.addEventListener('mousemove', (e) => this._onMouseMove(e, canvas));
    canvas.addEventListener('mousedown', (e) => this._onMouseDown(e));
    canvas.addEventListener('mouseup', (e) => this._onMouseUp(e));
    canvas.addEventListener('mouseleave', () => this._onMouseLeave());
  },

  /** Check if a specific key (event.code) is currently pressed. */
  isKey(code) {
    return this.keys.has(code);
  },

  /** Reset per‑frame transient flags (e.g., mouse.clicked). Call once per game tick. */
  update() {
    this.mouse.clicked = false;
  },

  // ----- internal handlers -----
  _onKeyDown(e) {
    // Prevent default scrolling for arrow keys / space
    if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Space'].includes(e.code)) {
      e.preventDefault();
    }
    Input.keys.add(e.code);
  },

  _onKeyUp(e) {
    Input.keys.delete(e.code);
  },

  _onBlur() {
    // Clear all keys when the window loses focus
    Input.keys.clear();
    Input.mouse.left = false;
    Input.mouse.right = false;
  },

  _onMouseMove(e, canvas) {
    const rect = canvas.getBoundingClientRect();
    Input.mouse.x = (e.clientX - rect.left) * (canvas.width / rect.width);
    Input.mouse.y = (e.clientY - rect.top) * (canvas.height / rect.height);
  },

  _onMouseDown(e) {
    if (e.button === 0) {
      Input.mouse.left = true;
      Input.mouse.clicked = true;
    } else if (e.button === 2) {
      Input.mouse.right = true;
    }
    // Prevent context menu on right‑click
    if (e.button === 2) e.preventDefault();
  },

  _onMouseUp(e) {
    if (e.button === 0) {
      Input.mouse.left = false;
    } else if (e.button === 2) {
      Input.mouse.right = false;
    }
  },

  _onMouseLeave() {
    Input.mouse.left = false;
    Input.mouse.right = false;
  },
};