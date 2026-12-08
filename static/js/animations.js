(function () {
  const prefersReducedMotion =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const hasFinePointer =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(hover: hover) and (pointer: fine)').matches;

  function initSpotlights() {
    if (prefersReducedMotion || !hasFinePointer) return;

    const nodes = document.querySelectorAll('[data-sm-spotlight]');
    nodes.forEach((el) => {
      if (el.dataset.smSpotlightBound === '1') return;
      el.dataset.smSpotlightBound = '1';

      let pending = false;
      let nextX = 0;
      let nextY = 0;

      el.addEventListener('pointermove', (e) => {
        if (e.pointerType && e.pointerType !== 'mouse') return;
        const rect = el.getBoundingClientRect();
        nextX = e.clientX - rect.left;
        nextY = e.clientY - rect.top;
        el.classList.add('is-spot-active');
        if (!pending) {
          pending = true;
          requestAnimationFrame(() => {
            el.style.setProperty('--sm-spot-x', nextX.toFixed(1) + 'px');
            el.style.setProperty('--sm-spot-y', nextY.toFixed(1) + 'px');
            pending = false;
          });
        }
      }, { passive: true });

      el.addEventListener('pointerleave', () => {
        el.classList.remove('is-spot-active');
      }, { passive: true });
    });
  }

  function initProgressVisuals() {
    const bars = document.querySelectorAll('[data-sm-progress]');
    bars.forEach((bar) => {
      const target = Math.max(0, Math.min(100, parseFloat(bar.dataset.smProgress || '0') || 0));
      if (prefersReducedMotion) {
        bar.style.width = target + '%';
        return;
      }
      bar.style.width = '0%';
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          bar.style.width = target + '%';
        });
      });
    });

    const rings = document.querySelectorAll('[data-sm-ring]');
    rings.forEach((circle) => {
      const pct = Math.max(0, Math.min(100, parseFloat(circle.dataset.smRing || '0') || 0));
      const r = parseFloat(circle.getAttribute('r') || '36') || 36;
      const circumference = 2 * Math.PI * r;
      circle.style.strokeDasharray = circumference.toFixed(2);
      const targetOffset = circumference * (1 - pct / 100);
      if (prefersReducedMotion) {
        circle.style.strokeDashoffset = targetOffset.toFixed(2);
        return;
      }
      circle.style.strokeDashoffset = circumference.toFixed(2);
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          circle.style.strokeDashoffset = targetOffset.toFixed(2);
        });
      });
    });
  }

  function initStatCounters() {
    if (prefersReducedMotion) return;
    const counters = document.querySelectorAll('[data-sm-count]');
    counters.forEach((el) => {
      if (el.dataset.smCountDone === '1') return;
      el.dataset.smCountDone = '1';
      const raw = el.dataset.smCount;
      const target = parseFloat(raw);
      if (!Number.isFinite(target) || target === 0) return;

      const decimals = (raw.split('.')[1] || '').length;
      const suffix = el.dataset.smCountSuffix || '';
      const duration = 520;
      const start = performance.now();

      function tick(now) {
        const progress = Math.min(1, (now - start) / duration);
        const eased = 1 - Math.pow(1 - progress, 3);
        const val = target * eased;
        el.textContent = (decimals > 0 ? val.toFixed(decimals) : Math.round(val)) + suffix;
        if (progress < 1) {
          requestAnimationFrame(tick);
        } else {
          el.textContent = (decimals > 0 ? target.toFixed(decimals) : Math.round(target)) + suffix;
        }
      }

      requestAnimationFrame(tick);
    });
  }

  function initAll() {
    initSpotlights();
    initProgressVisuals();
    initStatCounters();
  }

  window.SkillMatchAnimations = {
    initAll,
    initSpotlights,
    initProgressVisuals,
    initStatCounters,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAll);
  } else {
    initAll();
  }
})();
