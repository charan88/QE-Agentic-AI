import { CANVAS_WIDTH, CANVAS_HEIGHT, COLORS, PLAYER, POWERUP } from './config.js';
import { drawText } from './utils.js';

export class UI {
  constructor() {
    this.highScore = parseInt(localStorage.getItem('neonProtocolHighScore') || '0');
    this.activePowerUps = new Map();
    this.screenShake = 0;
    this.damageFlash = 0;
  }

  reset() {
    this.highScore = parseInt(localStorage.getItem('neonProtocolHighScore') || '0');
    this.activePowerUps.clear();
    this.screenShake = 0;
    this.damageFlash = 0;
  }

  saveHighScore(score) {
    if (score > this.highScore) {
      this.highScore = score;
      localStorage.setItem('neonProtocolHighScore', String(this.highScore));
    }
  }

  addPowerUp(type, duration) {
    this.activePowerUps.set(type, duration);
  }

  updatePowerUps(dt) {
    for (const [type, dur] of this.activePowerUps) {
      const next = dur - dt;
      if (next <= 0) this.activePowerUps.delete(type);
      else this.activePowerUps.set(type, next);
    }
  }

  triggerScreenShake(intensity) {
    this.screenShake = intensity;
  }

  triggerDamageFlash() {
    this.damageFlash = 0.3;
  }

  renderHUD(ctx, state) {
    const { score, wave, health, energy, combo, boss } = state;
    ctx.save();
    if (this.screenShake > 0) {
      ctx.translate((Math.random() - 0.5) * this.screenShake * 2, (Math.random() - 0.5) * this.screenShake * 2);
      this.screenShake *= 0.9;
      if (this.screenShake < 0.5) this.screenShake = 0;
    }
    if (this.damageFlash > 0) {
      ctx.fillStyle = `rgba(255,0,50,${this.damageFlash})`;
      ctx.fillRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);
      this.damageFlash -= 0.016;
    }
    ctx.shadowColor = COLORS.hudAccent;
    ctx.shadowBlur = 10;
    drawText(ctx, `SCORE ${score}`, 20, 30, COLORS.hudText, '16px monospace');
    drawText(ctx, `WAVE ${wave}`, 20, 55, COLORS.hudAccent, '14px monospace');
    ctx.shadowBlur = 0;
    drawText(ctx, `BEST ${this.highScore}`, CANVAS_WIDTH - 20, 30, COLORS.hudText, '14px monospace');
    ctx.textAlign = 'right';
    if (combo > 1) {
      ctx.shadowColor = COLORS.projectile;
      ctx.shadowBlur = 15;
      drawText(ctx, `x${combo} COMBO`, CANVAS_WIDTH - 20, 55, COLORS.projectile, '16px monospace');
      ctx.shadowBlur = 0;
    }
    ctx.textAlign = 'left';
    this.drawBar(ctx, 20, CANVAS_HEIGHT - 30, health, PLAYER.maxHealth, COLORS.player);
    this.drawBar(ctx, 20, CANVAS_HEIGHT - 12, energy, PLAYER.maxEnergy, '#00aaff');
    let py = CANVAS_HEIGHT - 55;
    for (const [type, dur] of this.activePowerUps) {
      const color = POWERUP.types[type]?.color || COLORS.hudText;
      drawText(ctx, `${type.toUpperCase()} ${dur.toFixed(1)}s`, 20, py, color, '12px monospace');
      py -= 18;
    }
    if (boss && boss.active) this.drawBossBar(ctx, boss);
    ctx.restore();
  }

  drawBar(ctx, x, y, current, max, color) {
    const w = 200, h = 12;
    const r = Math.max(0, current / max);
    ctx.fillStyle = 'rgba(0,0,0,0.7)';
    ctx.fillRect(x, y, w, h);
    ctx.fillStyle = color;
    ctx.shadowColor = color;
    ctx.shadowBlur = 8;
    ctx.fillRect(x, y, w * r, h);
    ctx.shadowBlur = 0;
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.strokeRect(x, y, w, h);
    drawText(ctx, `${Math.ceil(current)}/${max}`, x + w + 10, y + 10, COLORS.hudText, '11px monospace');
  }

  drawBossBar(ctx, boss) {
    const w = 300, h = 16;
    const x = (CANVAS_WIDTH - w) / 2;
    const y = 40;
    const r = Math.max(0, boss.health / boss.maxHealth);
    drawText(ctx, 'BOSS', x + w / 2 - 30, y - 5, COLORS.boss, '14px monospace');
    ctx.fillStyle = 'rgba(0,0,0,0.8)';
    ctx.fillRect(x, y, w, h);
    const grad = ctx.createLinearGradient(x, y, x + w * r, y);
    grad.addColorStop(0, COLORS.boss);
    grad.addColorStop(1, '#ff3388');
    ctx.fillStyle = grad;
    ctx.shadowColor = COLORS.boss;
    ctx.shadowBlur = 12;
    ctx.fillRect(x, y, w * r, h);
    ctx.shadowBlur = 0;
    ctx.strokeStyle = COLORS.boss;
    ctx.lineWidth = 1;
    ctx.strokeRect(x, y, w, h);
  }

  renderStartScreen(ctx) {
    ctx.fillStyle = COLORS.background;
    ctx.fillRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);
    const t = Date.now() * 0.001;
    for (let i = 0; i < 20; i++) {
      const x = (Math.sin(t + i * 0.5) * 0.5 + 0.5) * CANVAS_WIDTH;
      const y = (Math.cos(t * 0.7 + i * 0.3) * 0.5 + 0.5) * CANVAS_HEIGHT;
      ctx.fillStyle = COLORS.hudAccent;
      ctx.globalAlpha = 0.3;
      ctx.beginPath();
      ctx.arc(x, y, 2, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
    ctx.shadowColor = COLORS.player;
    ctx.shadowBlur = 30;
    drawText(ctx, 'NEON PROTOCOL', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 - 60, COLORS.player, '48px monospace', 'center');
    ctx.shadowBlur = 0;
    drawText(ctx, 'CYBER SURVIVAL ARENA', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 - 20, COLORS.hudAccent, '18px monospace', 'center');
    drawText(ctx, 'WASD / Arrows: Move  |  Mouse: Aim  |  Click / Space: Fire', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 + 30, COLORS.hudText, '14px monospace', 'center');
    drawText(ctx, 'Press ENTER or CLICK to Start', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 + 80, COLORS.projectile, '20px monospace', 'center');
    drawText(ctx, `High Score: ${this.highScore}`, CANVAS_WIDTH / 2, CANVAS_HEIGHT - 40, COLORS.hudText, '14px monospace', 'center');
  }

  renderPauseScreen(ctx) {
    ctx.fillStyle = 'rgba(0,0,0,0.7)';
    ctx.fillRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);
    ctx.shadowColor = COLORS.hudAccent;
    ctx.shadowBlur = 20;
    drawText(ctx, 'PAUSED', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 - 20, COLORS.hudAccent, '42px monospace', 'center');
    ctx.shadowBlur = 0;
    drawText(ctx, 'Press ESC or P to Resume', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 + 20, COLORS.hudText, '18px monospace', 'center');
  }

  renderGameOverScreen(ctx, score, wave) {
    ctx.fillStyle = 'rgba(10,0,0,0.85)';
    ctx.fillRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);
    this.saveHighScore(score);
    ctx.shadowColor = '#ff0033';
    ctx.shadowBlur = 30;
    drawText(ctx, 'GAME OVER', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 - 60, '#ff0033', '52px monospace', 'center');
    ctx.shadowBlur = 0;
    drawText(ctx, `Score: ${score}`, CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2, COLORS.hudText, '24px monospace', 'center');
    drawText(ctx, `Wave: ${wave}`, CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 + 40, COLORS.hudAccent, '20px monospace', 'center');
    if (score >= this.highScore && score > 0) {
      ctx.shadowColor = COLORS.powerupRapid;
      ctx.shadowBlur = 15;
      drawText(ctx, 'NEW HIGH SCORE!', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 + 80, COLORS.powerupRapid, '20px monospace', 'center');
      ctx.shadowBlur = 0;
    }
    drawText(ctx, 'Press ENTER or CLICK to Restart', CANVAS_WIDTH / 2, CANVAS_HEIGHT / 2 + 130, COLORS.projectile, '18px monospace', 'center');
  }
}

export const ui = new UI();
