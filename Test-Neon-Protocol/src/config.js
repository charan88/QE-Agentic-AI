export const CANVAS_WIDTH = 800;
export const CANVAS_HEIGHT = 600;

export const COLORS = {
  background: '#0a0a0a',
  arena: '#111111',
  player: '#00ffea',
  playerEngine: '#00ffea',
  projectile: '#ff00ff',
  enemyChaser: '#ff5555',
  enemyTank: '#ff8800',
  enemyShooter: '#ff00aa',
  enemySwarm: '#ff33ff',
  boss: '#ff0066',
  powerupHealth: '#00ff00',
  powerupRapid: '#ffff00',
  powerupShield: '#00ffff',
  powerupDamage: '#ff00ff',
  hudText: '#ffffff',
  hudAccent: '#00ffea',
};

export const PLAYER = {
  radius: 15,
  maxHealth: 100,
  maxEnergy: 100,
  speed: 300, // pixels per second
  rotationSpeed: Math.PI * 2, // radians per second
  fireRate: 0.2, // seconds between shots
  projectileSpeed: 500,
  projectileRadius: 4,
  shieldDuration: 5, // seconds
};

export const ENEMY = {
  baseSpawnInterval: 2.0, // seconds between spawns, reduced per wave
  spawnIntervalDecrease: 0.1, // per wave
  minSpawnInterval: 0.5,
  chaser: {
    radius: 12,
    speed: 250,
    health: 20,
    damage: 10,
    scoreValue: 50,
  },
  tank: {
    radius: 20,
    speed: 120,
    health: 80,
    damage: 20,
    scoreValue: 150,
  },
  shooter: {
    radius: 14,
    speed: 180,
    health: 30,
    damage: 15,
    fireRate: 1.5,
    projectileSpeed: 350,
    projectileRadius: 5,
    scoreValue: 100,
  },
  swarm: {
    radius: 8,
    speed: 300,
    health: 10,
    damage: 5,
    groupSize: 5,
    scoreValue: 30,
  },
};

export const BOSS = {
  radius: 40,
  maxHealth: 1000,
  phases: [
    { healthThreshold: 0.75, fireRate: 1.2, projectileSpeed: 400 },
    { healthThreshold: 0.5, fireRate: 0.9, projectileSpeed: 500 },
    { healthThreshold: 0.25, fireRate: 0.6, projectileSpeed: 600 },
  ],
  scoreBonus: 5000,
};

export const POWERUP = {
  radius: 10,
  duration: 10, // seconds effect lasts
  spawnChance: 0.15, // chance per enemy death
  types: {
    health: {
      color: COLORS.powerupHealth,
      restoreAmount: 30,
    },
    rapid: {
      color: COLORS.powerupRapid,
      fireRateMultiplier: 0.5,
    },
    shield: {
      color: COLORS.powerupShield,
      shieldAmount: 1,
    },
    damage: {
      color: COLORS.powerupDamage,
      damageMultiplier: 2,
    },
  },
};

export const UI = {
  fontFamily: "'Orbitron', sans-serif",
  fontSize: 18,
  titleFontSize: 48,
  subtitleFontSize: 24,
  hudMargin: 20,
  comboMultiplierDecay: 5, // seconds to lose combo
};

export const GAME = {
  maxWaves: 999,
  waveDuration: 30, // seconds before next wave auto‑advances if arena empty
  comboBase: 1,
  comboIncrement: 0.1,
  scorePerEnemy: {
    chaser: ENEMY.chaser.scoreValue,
    tank: ENEMY.tank.scoreValue,
    shooter: ENEMY.shooter.scoreValue,
    swarm: ENEMY.swarm.scoreValue,
  },
};

export const PARTICLE = {
  maxCount: 200,
  life: 0.5,
  size: 3,
};

export const SETTINGS = {
  enableScreenShake: true,
  screenShakeIntensity: 5,
  screenShakeDuration: 0.2,
};