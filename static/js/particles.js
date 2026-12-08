(function () {
  const canvas = document.getElementById('sm-particle-canvas') || document.querySelector('[data-sm-particles]');
  if (!canvas) return;

  const hero = document.getElementById('sm-hero-section') || canvas.parentElement;
  const reducedQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  if (reducedQuery && reducedQuery.matches) {
    return;
  }

  const hasFinePointer =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(hover: hover) and (pointer: fine)').matches;

  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  let width = 0;
  let height = 0;
  let dpr = Math.min(window.devicePixelRatio || 1, 2);
  let rafId = null;
  let isVisible = true;
  const particles = [];
  const mouse = { x: -9999, y: -9999, active: false };
  const orbCurrent = { x: 0, y: 0 };
  const orbTarget = { x: 0, y: 0 };

  function resize() {
    if (!canvas.parentElement) return;
    const rect = canvas.parentElement.getBoundingClientRect();
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    width = Math.max(1, rect.width);
    height = Math.max(1, rect.height);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function init() {
    resize();
    particles.length = 0;
    const count = width >= 1024 ? 50 : 30;
    for (let i = 0; i < count; i++) {
      particles.push({
        x: Math.random() * width,
        y: Math.random() * height,
        vx: (Math.random() - 0.5) * 0.42,
        vy: (Math.random() - 0.5) * 0.42,
        r: Math.random() * 1.9 + 1.4,
      });
    }
  }

  if (hero && hasFinePointer) {
    hero.addEventListener('mousemove', function (e) {
      const rect = hero.getBoundingClientRect();
      mouse.x = e.clientX - rect.left;
      mouse.y = e.clientY - rect.top;
      mouse.active = true;

      orbTarget.x = (mouse.x / width - 0.5) * 40;
      orbTarget.y = (mouse.y / height - 0.5) * 32;
    }, { passive: true });

    hero.addEventListener('mouseleave', function () {
      mouse.active = false;
      orbTarget.x = 0;
      orbTarget.y = 0;
    }, { passive: true });
  }

  function draw() {
    if (!isVisible || document.hidden) {
      rafId = null;
      return;
    }

    ctx.clearRect(0, 0, width, height);
    const styles = getComputedStyle(document.documentElement);
    const accent = styles.getPropertyValue('--sm-accent').trim() || '#20BFAE';
    const primary = styles.getPropertyValue('--sm-primary-light').trim() || '#7267EC';
    const spotlightPrimary = styles.getPropertyValue('--sm-spotlight-color').trim() || 'rgba(81, 69, 217, 0.14)';
    const spotlightAccent = styles.getPropertyValue('--sm-spotlight-accent').trim() || 'rgba(32, 191, 174, 0.07)';

    if (hero) {
      orbCurrent.x += (orbTarget.x - orbCurrent.x) * 0.08;
      orbCurrent.y += (orbTarget.y - orbCurrent.y) * 0.08;
      hero.style.setProperty('--sm-orb-x', orbCurrent.x.toFixed(1) + 'px');
      hero.style.setProperty('--sm-orb-y', orbCurrent.y.toFixed(1) + 'px');
    }

    if (mouse.active) {
      const glow = ctx.createRadialGradient(mouse.x, mouse.y, 0, mouse.x, mouse.y, 210);
      glow.addColorStop(0, spotlightPrimary);
      glow.addColorStop(0.55, spotlightAccent);
      glow.addColorStop(1, 'transparent');
      ctx.globalAlpha = 1;
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(mouse.x, mouse.y, 210, 0, Math.PI * 2);
      ctx.fill();
    }

    for (let i = 0; i < particles.length; i++) {
      const p = particles[i];

      if (mouse.active) {
        const mdx = mouse.x - p.x;
        const mdy = mouse.y - p.y;
        const mdist = Math.hypot(mdx, mdy);
        if (mdist > 18 && mdist < 185) {
          const pull = (1 - mdist / 185) * 0.8;
          p.x += (mdx / mdist) * pull;
          p.y += (mdy / mdist) * pull;
        }
      }

      p.x += p.vx;
      p.y += p.vy;
      if (p.x < 0 || p.x > width) p.vx *= -1;
      if (p.y < 0 || p.y > height) p.vy *= -1;

      const nearMouse = mouse.active && Math.hypot(mouse.x - p.x, mouse.y - p.y) < 175;
      ctx.fillStyle = nearMouse ? primary : accent;
      ctx.globalAlpha = nearMouse ? 0.68 : 0.44;
      ctx.beginPath();
      ctx.arc(p.x, p.y, nearMouse ? p.r + 0.5 : p.r, 0, Math.PI * 2);
      ctx.fill();

      if (mouse.active) {
        const cdx = p.x - mouse.x;
        const cdy = p.y - mouse.y;
        const cdist = Math.hypot(cdx, cdy);
        if (cdist < 175) {
          ctx.strokeStyle = primary;
          ctx.lineWidth = 1.05;
          ctx.globalAlpha = 0.32 * (1 - cdist / 175);
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(mouse.x, mouse.y);
          ctx.stroke();
        }
      }

      ctx.strokeStyle = accent;
      ctx.lineWidth = 0.95;
      for (let j = i + 1; j < particles.length; j++) {
        const q = particles[j];
        const dx = p.x - q.x;
        const dy = p.y - q.y;
        const dist = Math.hypot(dx, dy);
        if (dist < 135) {
          ctx.globalAlpha = 0.18 * (1 - dist / 135);
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(q.x, q.y);
          ctx.stroke();
        }
      }
    }
    rafId = requestAnimationFrame(draw);
  }

  function startLoop() {
    if (!rafId && isVisible && !document.hidden) {
      rafId = requestAnimationFrame(draw);
    }
  }

  if (typeof IntersectionObserver === 'function' && hero) {
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        isVisible = entry.isIntersecting;
        if (isVisible) startLoop();
      });
    }, { threshold: 0.05 });
    observer.observe(hero);
  }

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) startLoop();
  });

  if (reducedQuery && reducedQuery.addEventListener) {
    reducedQuery.addEventListener('change', function (e) {
      if (e.matches && rafId) {
        cancelAnimationFrame(rafId);
        rafId = null;
        ctx.clearRect(0, 0, width, height);
      }
    });
  }

  window.addEventListener('resize', resize, { passive: true });
  init();
  startLoop();
})();
