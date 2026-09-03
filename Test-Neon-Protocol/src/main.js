import Game from './game.js';
import Input from './input.js';
import UI from './ui.js';
import Config from './config.js';

let canvas;
let ctx;
let input;
let ui;
let game;
let lastTimestamp = 0;

/**
 * Adjust canvas size to fill the window while preserving the configured aspect ratio.
 */
function resizeCanvas() {
    const { width, height } = Config.canvas;
    const windowRatio = window.innerWidth / window.innerHeight;
    const targetRatio = width / height;

    if (windowRatio > targetRatio) {
        // Window is wider than target – fit height
        canvas.height = height;
        canvas.width = Math.round(height * targetRatio);
    } else {
        // Window is taller – fit width
        canvas.width = width;
        canvas.height = Math.round(width / targetRatio);
    }

    // Scale the drawing context to map logical coordinates to physical pixels
    ctx.setTransform(canvas.width / width, 0, 0, canvas.height / height, 0, 0);
}

/**
 * Main game loop driven by requestAnimationFrame.
 */
function gameLoop(timestamp) {
    if (!game || !game.isRunning) return;

    const delta = (timestamp - lastTimestamp) / 1000; // seconds
    lastTimestamp = timestamp;

    game.update(delta);
    game.render(ctx);

    requestAnimationFrame(gameLoop);
}

/**
 * Initialise the application once the DOM is ready.
 */
function init() {
    canvas = document.getElementById('gameCanvas');
    if (!canvas) {
        console.error('Canvas element with id "gameCanvas" not found.');
        return;
    }
    ctx = canvas.getContext('2d');

    // Initialise core subsystems
    input = new Input();
    ui = new UI();
    game = new Game(canvas, Config, input, ui);

    // Wire UI callbacks
    ui.onStart = () => {
        if (!game.isRunning) {
            game.start();
            lastTimestamp = performance.now();
            requestAnimationFrame(gameLoop);
        }
    };

    ui.onRestart = () => {
        game.restart();
        lastTimestamp = performance.now();
        requestAnimationFrame(gameLoop);
    };

    ui.onPauseToggle = () => {
        game.togglePause();
    };

    // Global pause on visibility change
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) {
            game.pause();
        } else if (game.isPaused) {
            game.resume();
        }
    });

    // Resize handling
    window.addEventListener('resize', resizeCanvas);
    resizeCanvas();

    // Show the start screen
    ui.showStartScreen();
}

// Kick off when the page finishes loading
window.addEventListener('load', init);