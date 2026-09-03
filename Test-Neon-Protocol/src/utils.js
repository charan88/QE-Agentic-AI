/**
 * Utility functions and helpers for the Neon Protocol game.
 * All functions are pure and side‑effect free.
 * Exported as ES6 module members.
 */

/**
 * Returns a random floating point number in the range [min, max).
 * @param {number} min
 * @param {number} max
 * @returns {number}
 */
export function random(min = 0, max = 1) {
    return Math.random() * (max - min) + min;
}

/**
 * Returns a random integer in the inclusive range [min, max].
 * @param {number} min
 * @param {number} max
 * @returns {number}
 */
export function randomInt(min, max) {
    return Math.floor(random(min, max + 1));
}

/**
 * Clamp a value between a minimum and a maximum.
 * @param {number} value
 * @param {number} min
 * @param {number} max
 * @returns {number}
 */
export function clamp(value, min, max) {
    return Math.min(Math.max(value, min), max);
}

/**
 * Linear interpolation between a and b.
 * @param {number} a
 * @param {number} b
 * @param {number} t - interpolation factor (0‑1)
 * @returns {number}
 */
export function lerp(a, b, t) {
    return a + (b - a) * t;
}

/**
 * Convert degrees to radians.
 * @param {number} deg
 * @returns {number}
 */
export function degToRad(deg) {
    return (deg * Math.PI) / 180;
}

/**
 * Convert radians to degrees.
 * @param {number} rad
 * @returns {number}
 */
export function radToDeg(rad) {
    return (rad * 180) / Math.PI;
}

/**
 * 2‑D vector utilities.
 * Represented as plain objects { x, y }.
 */

/**
 * Create a new vector.
 * @param {number} x
 * @param {number} y
 * @returns {{x:number, y:number}}
 */
export function vec(x = 0, y = 0) {
    return { x, y };
}

/**
 * Add two vectors.
 * @param {{x:number, y:number}} a
 * @param {{x:number, y:number}} b
 * @returns {{x:number, y:number}}
 */
export function vecAdd(a, b) {
    return { x: a.x + b.x, y: a.y + b.y };
}

/**
 * Subtract vector b from a.
 * @param {{x:number, y:number}} a
 * @param {{x:number, y:number}} b
 * @returns {{x:number, y:number}}
 */
export function vecSub(a, b) {
    return { x: a.x - b.x, y: a.y - b.y };
}

/**
 * Multiply vector by scalar.
 * @param {{x:number, y:number}} v
 * @param {number} s
 * @returns {{x:number, y:number}}
 */
export function vecMul(v, s) {
    return { x: v.x * s, y: v.y * s };
}

/**
 * Divide vector by scalar.
 * @param {{x:number, y:number}} v
 * @param {number} s
 * @returns {{x:number, y:number}}
 */
export function vecDiv(v, s) {
    return { x: v.x / s, y: v.y / s };
}

/**
 * Get vector length (magnitude).
 * @param {{x:number, y:number}} v
 * @returns {number}
 */
export function vecLen(v) {
    return Math.hypot(v.x, v.y);
}

/**
 * Normalize a vector (make length 1). Returns zero vector if length is 0.
 * @param {{x:number, y:number}} v
 * @returns {{x:number, y:number}}
 */
export function vecNorm(v) {
    const len = vecLen(v);
    return len === 0 ? vec(0, 0) : vecDiv(v, len);
}

/**
 * Calculate distance between two points.
 * @param {{x:number, y:number}} a
 * @param {{x:number, y:number}} b
 * @returns {number}
 */
export function distance(a, b) {
    return Math.hypot(a.x - b.x, a.y - b.y);
}

/**
 * Angle (in radians) from a to b.
 * @param {{x:number, y:number}} a
 * @param {{x:number, y:number}} b
 * @returns {number}
 */
export function angleBetween(a, b) {
    return Math.atan2(b.y - a.y, b.x - a.x);
}

/**
 * Rotate a vector by a given angle (radians) around the origin.
 * @param {{x:number, y:number}} v
 * @param {number} angle
 * @returns {{x:number, y:number}}
 */
export function vecRotate(v, angle) {
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    return {
        x: v.x * cos - v.y * sin,
        y: v.x * sin + v.y * cos,
    };
}

/**
 * Collision detection helpers.
 */

/**
 * Axis‑aligned rectangle vs rectangle collision.
 * @param {{x:number, y:number, width:number, height:number}} a
 * @param {{x:number, y:number, width:number, height:number}} b
 * @returns {boolean}
 */
export function rectRectCollision(a, b) {
    return (
        a.x < b.x + b.width &&
        a.x + a.width > b.x &&
        a.y < b.y + b.height &&
        a.y + a.height > b.y
    );
}

/**
 * Circle vs circle collision.
 * @param {{x:number, y:number, radius:number}} a
 * @param {{x:number, y:number, radius:number}} b
 * @returns {boolean}
 */
export function circleCircleCollision(a, b) {
    const rSum = a.radius + b.radius;
    return distance(a, b) <= rSum;
}

/**
 * Circle vs axis‑aligned rectangle collision.
 * @param {{x:number, y:number, radius:number}} circle
 * @param {{x:number, y:number, width:number, height:number}} rect
 * @returns {boolean}
 */
export function circleRectCollision(circle, rect) {
    // Find the closest point to the circle within the rectangle
    const closestX = clamp(circle.x, rect.x, rect.x + rect.width);
    const closestY = clamp(circle.y, rect.y, rect.y + rect.height);

    // Calculate the distance between the circle's center and this closest point
    const dx = circle.x - closestX;
    const dy = circle.y - closestY;

    // If the distance is less than the circle's radius, an intersection occurs
    return dx * dx + dy * dy <= circle.radius * circle.radius;
}

/**
 * Simple AABB (axis‑aligned bounding box) helper for entities that expose
 * x, y, width, height.
 * @param {{x:number, y:number, width:number, height:number}} entity
 * @returns {{left:number, right:number, top:number, bottom:number}}
 */
export function getAABB(entity) {
    return {
        left: entity.x,
        right: entity.x + entity.width,
        top: entity.y,
        bottom: entity.y + entity.height,
    };
}

/**
 * Check if a point lies inside a rectangle.
 * @param {{x:number, y:number}} point
 * @param {{x:number, y:number, width:number, height:number}} rect
 * @returns {boolean}
 */
export function pointInRect(point, rect) {
    return (
        point.x >= rect.x &&
        point.x <= rect.x + rect.width &&
        point.y >= rect.y &&
        point.y <= rect.y + rect.height
    );
}