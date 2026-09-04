(() => {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const qs = (s, p = document) => p.querySelector(s);
  const qsa = (s, p = document) => [...p.querySelectorAll(s)];

  const menuButton = qs('.menu-toggle');
  const mobileMenu = qs('.mobile-menu');
  const toggleMenu = (open) => {
    menuButton.setAttribute('aria-expanded', String(open));
    mobileMenu.setAttribute('aria-hidden', String(!open));
    mobileMenu.classList.toggle('open', open);
    document.body.classList.toggle('menu-open', open);
  };
  menuButton.addEventListener('click', () => toggleMenu(menuButton.getAttribute('aria-expanded') !== 'true'));
  qsa('.mobile-menu a').forEach(link => link.addEventListener('click', () => toggleMenu(false)));
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') toggleMenu(false);
  });

  qsa('a[href^="#"]').forEach(link => {
    link.addEventListener('click', e => {
      const target = qs(link.getAttribute('href'));
      if (!target) return;
      e.preventDefault();
      target.scrollIntoView({behavior: reduceMotion ? 'auto' : 'smooth', block: 'start'});
    });
  });

  const revealItems = qsa('.reveal');
  if (reduceMotion) revealItems.forEach(el => el.classList.add('visible'));
  else {
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          entry.target.classList.add('visible');
          observer.unobserve(entry.target);
        }
      });
    }, {threshold: .12});
    revealItems.forEach((el, i) => {
      el.style.transitionDelay = `${Math.min((i % 5) * 70, 280)}ms`;
      observer.observe(el);
    });
  }

  const counters = qsa('[data-count]');
  const countUp = el => {
    const target = Number(el.dataset.count);
    const decimals = Number(el.dataset.decimals || 0);
    const suffix = el.dataset.suffix || '';
    if (reduceMotion) {
      el.textContent = target.toFixed(decimals) + suffix;
      return;
    }
    const start = performance.now();
    const duration = 1400;
    const tick = now => {
      const progress = Math.min((now - start) / duration, 1);
      const eased = 1 - Math.pow(1 - progress, 3);
      el.textContent = (target * eased).toFixed(decimals) + suffix;
      if (progress < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  };
  const counterObserver = new IntersectionObserver(entries => {
    entries.forEach(entry => {
      if (entry.isIntersecting) {
        countUp(entry.target);
        counterObserver.unobserve(entry.target);
      }
    });
  }, {threshold: .7});
  counters.forEach(el => counterObserver.observe(el));

  const cards = qsa('.agent-card');
  cards.forEach(card => {
    card.addEventListener('pointermove', e => {
      if (reduceMotion || window.innerWidth < 800) return;
      const r = card.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width - .5;
      const y = (e.clientY - r.top) / r.height - .5;
      card.style.transform = `perspective(800px) rotateX(${y * -3}deg) rotateY(${x * 3}deg) translateY(-5px)`;
    });
    card.addEventListener('pointerleave', () => card.style.transform = '');
  });

  const nodes = qsa('.orbit-node');
  const detail = qs('.node-detail');
  nodes.forEach(node => {
    const activate = () => {
      nodes.forEach(n => n.classList.remove('active'));
      node.classList.add('active');
      qs('span', detail).textContent = 'ACTIVE NODE';
      qs('strong', detail).textContent = node.dataset.node;
      qs('p', detail).textContent = node.dataset.copy;
    };
    node.addEventListener('click', activate);
    node.addEventListener('keydown', e => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); activate(); }
    });
  });

  const canvas = qs('#network-canvas');
  const ctx = canvas.getContext('2d');
  let points = [];
  const resizeCanvas = () => {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    canvas.width = canvas.clientWidth * dpr;
    canvas.height = canvas.clientHeight * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    points = Array.from({length: window.innerWidth < 700 ? 26 : 55}, (_, i) => ({
      x: Math.random() * canvas.clientWidth, y: Math.random() * canvas.clientHeight,
      vx: (Math.random() - .5) * .22, vy: (Math.random() - .5) * .22,
      r: i % 7 === 0 ? 2 : 1
    }));
  };
  let pointer = {x: -1000, y: -1000};
  canvas.addEventListener('pointermove', e => {
    const r = canvas.getBoundingClientRect();
    pointer = {x: e.clientX - r.left, y: e.clientY - r.top};
  });
  canvas.addEventListener('pointerleave', () => pointer = {x: -1000, y: -1000});
  const drawNetwork = () => {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    ctx.clearRect(0, 0, w, h);
    points.forEach(p => {
      p.x += p.vx; p.y += p.vy;
      if (p.x < 0 || p.x > w) p.vx *= -1;
      if (p.y < 0 || p.y > h) p.vy *= -1;
      const dx = pointer.x - p.x, dy = pointer.y - p.y;
      if (dx * dx + dy * dy < 18000) { p.x -= dx * .0008; p.y -= dy * .0008; }
      ctx.fillStyle = '#c8ff35'; ctx.globalAlpha = .5; ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2); ctx.fill();
    });
    ctx.lineWidth = .5;
    for (let i = 0; i < points.length; i++) for (let j = i + 1; j < points.length; j++) {
      const dx = points[i].x - points[j].x, dy = points[i].y - points[j].y, d = Math.sqrt(dx * dx + dy * dy);
      if (d < 145) {
        ctx.strokeStyle = `rgba(200,255,53,${(1 - d / 145) * .18})`;
        ctx.beginPath(); ctx.moveTo(points[i].x, points[i].y); ctx.lineTo(points[j].x, points[j].y); ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
    if (!reduceMotion) requestAnimationFrame(drawNetwork);
  };
  resizeCanvas();
  window.addEventListener('resize', resizeCanvas);
  drawNetwork();

  const magnetic = qsa('.magnetic');
  magnetic.forEach(el => {
    el.addEventListener('pointermove', e => {
      if (reduceMotion || innerWidth < 800) return;
      const r = el.getBoundingClientRect();
      el.style.transform = `translate(${(e.clientX - (r.left + r.width / 2)) * .12}px,${(e.clientY - (r.top + r.height / 2)) * .12}px)`;
    });
    el.addEventListener('pointerleave', () => el.style.transform = '');
  });

  if (innerWidth >= 900) {
    document.body.classList.add('has-cursor');
    const dot = qs('.cursor-dot'), ring = qs('.cursor-ring');
    let mouse = {x: innerWidth / 2, y: innerHeight / 2}, ringPos = {...mouse};
    document.addEventListener('pointermove', e => {
      mouse = {x: e.clientX, y: e.clientY};
      dot.style.left = `${mouse.x}px`; dot.style.top = `${mouse.y}px`;
    });
    const moveRing = () => {
      ringPos.x += (mouse.x - ringPos.x) * .16; ringPos.y += (mouse.y - ringPos.y) * .16;
      ring.style.left = `${ringPos.x}px`; ring.style.top = `${ringPos.y}px`;
      requestAnimationFrame(moveRing);
    };
    moveRing();
    qsa('a,button,.agent-card').forEach(el => {
      el.addEventListener('mouseenter', () => ring.classList.add('hover'));
      el.addEventListener('mouseleave', () => ring.classList.remove('hover'));
    });
  }

  const terminal = qs('#terminal-output');
  const replay = qs('#replay-terminal');
  const lines = [
    ['dim', '$ nexus observe --release 8f3a1c'],
    ['accent', '◉  Change detected: checkout / payment intent'],
    ['dim', '  14 surfaces mapped · 03 dependencies crossed'],
    ['accent', '✦  ORACLE  risk model updated'],
    ['dim', '  High probability: currency fallback on mobile'],
    ['accent', '◇  FORGE  synthesizing intent test...'],
    ['dim', '  ✓  test/payment-currency-fallback.spec.js'],
    ['accent', '⌁  SENTINEL  running against live preview'],
    ['dim', '  18 assertions · 18 passed · 0 regressions'],
    ['accent', '↻  NEXUS  evidence committed to release graph'],
    ['dim', '  Confidence score: 98.4%  /  release ready']
  ];
  let run = 0;
  const runTerminal = () => {
    run++;
    terminal.innerHTML = '';
    if (reduceMotion) {
      lines.forEach(line => { const p = document.createElement('p'); p.className = line[0]; p.textContent = line[1]; terminal.appendChild(p); });
      return;
    }
    lines.forEach((line, i) => setTimeout(() => {
      const p = document.createElement('p');
      p.className = line[0]; p.textContent = line[1]; terminal.appendChild(p);
      terminal.parentElement.scrollTop = terminal.parentElement.scrollHeight;
    }, i * 420));
  };
  replay.addEventListener('click', runTerminal);
})(); 