(function (global) {
  'use strict';

  function clampEyeOffset(dx, dy, maxRx, maxRy, saturationDist) {
    var rx = Math.max(0.1, Number(maxRx) || 3.6);
    var ry = Math.max(0.1, Number(maxRy) || 2.3);
    var falloff = Math.max(1, Number(saturationDist) || 140);
    var dist = Math.hypot(dx, dy);
    if (!Number.isFinite(dist) || dist < 0.001) {
      return { x: 0, y: 0 };
    }
    var nx = dx / dist;
    var ny = dy / dist;
    // Smooth saturation curve so eye travel accelerates naturally near center and saturates smoothly
    var intensity = dist / (dist + falloff * 0.45);
    var rawX = nx * rx * intensity;
    var rawY = ny * ry * intensity;

    // Enforce strict elliptical boundary inside natural eye socket
    var ellipseNorm = (rawX * rawX) / (rx * rx) + (rawY * rawY) / (ry * ry);
    if (ellipseNorm > 1) {
      var scale = 1 / Math.sqrt(ellipseNorm);
      rawX *= scale;
      rawY *= scale;
    }

    return {
      x: Math.round(rawX * 100) / 100,
      y: Math.round(rawY * 100) / 100,
    };
  }

  function initHeroMascot(options) {
    if (typeof document === 'undefined') return null;

    var opts = options || {};
    var root = opts.root || document.getElementById('sm-hero-mascot');
    var hero = opts.hero || document.getElementById('sm-hero-section');
    if (!root || !hero) return null;

    // Prevent duplicate initialization on the same DOM node
    if (typeof root._smMascotDestroy === 'function') {
      root._smMascotDestroy();
    }

    var svg = root.querySelector('svg');
    var leftEye = root.querySelector('#sm-eye-left-pupil');
    var rightEye = root.querySelector('#sm-eye-right-pupil');
    var headGroup = root.querySelector('#sm-mascot-head');
    var leftLid = root.querySelector('#sm-eyelid-left');
    var rightLid = root.querySelector('#sm-eyelid-right');

    var reducedQuery =
      typeof window !== 'undefined' && typeof window.matchMedia === 'function'
        ? window.matchMedia('(prefers-reduced-motion: reduce)')
        : null;
    var finePointerQuery =
      typeof window !== 'undefined' && typeof window.matchMedia === 'function'
        ? window.matchMedia('(hover: hover) and (pointer: fine)')
        : null;

    var isReducedMotion = function () {
      return Boolean(reducedQuery && reducedQuery.matches);
    };
    var hasFinePointer = function () {
      return !finePointerQuery || finePointerQuery.matches;
    };

    var eyeSockets = [leftEye, rightEye]
      .filter(Boolean)
      .map(function (el) {
        return {
          el: el,
          cx: parseFloat(el.getAttribute('data-eye-cx') || '0') || 0,
          cy: parseFloat(el.getAttribute('data-eye-cy') || '0') || 0,
          maxRx: parseFloat(el.getAttribute('data-max-rx') || '3.6') || 3.6,
          maxRy: parseFloat(el.getAttribute('data-max-ry') || '2.3') || 2.3,
          curX: 0,
          curY: 0,
          targetX: 0,
          targetY: 0,
        };
      });

    var headState = { curRot: 0, targetRot: 0, curX: 0, targetX: 0, curY: 0, targetY: 0 };
    var rafId = null;
    var blinkTimer = null;
    var blinkCloseTimer = null;
    var destroyed = false;

    function applyTransforms() {
      for (var i = 0; i < eyeSockets.length; i++) {
        var eye = eyeSockets[i];
        eye.el.style.transform =
          'translate3d(' + eye.curX.toFixed(2) + 'px, ' + eye.curY.toFixed(2) + 'px, 0)';
      }
      if (headGroup) {
        headGroup.style.transform =
          'translate3d(' +
          headState.curX.toFixed(2) +
          'px, ' +
          headState.curY.toFixed(2) +
          'px, 0) rotate(' +
          headState.curRot.toFixed(2) +
          'deg)';
      }
    }

    function resetPositionsImmediate() {
      for (var i = 0; i < eyeSockets.length; i++) {
        eyeSockets[i].curX = 0;
        eyeSockets[i].curY = 0;
        eyeSockets[i].targetX = 0;
        eyeSockets[i].targetY = 0;
      }
      headState.curRot = 0;
      headState.targetRot = 0;
      headState.curX = 0;
      headState.targetX = 0;
      headState.curY = 0;
      headState.targetY = 0;
      applyTransforms();
    }

    function tick() {
      if (destroyed) {
        rafId = null;
        return;
      }

      var settled = true;
      var ease = 0.16;

      for (var i = 0; i < eyeSockets.length; i++) {
        var eye = eyeSockets[i];
        var dx = eye.targetX - eye.curX;
        var dy = eye.targetY - eye.curY;
        if (Math.abs(dx) > 0.02 || Math.abs(dy) > 0.02) {
          eye.curX += dx * ease;
          eye.curY += dy * ease;
          settled = false;
        } else {
          eye.curX = eye.targetX;
          eye.curY = eye.targetY;
        }
      }

      if (headGroup) {
        var dr = headState.targetRot - headState.curRot;
        var dhx = headState.targetX - headState.curX;
        var dhy = headState.targetY - headState.curY;
        if (Math.abs(dr) > 0.01 || Math.abs(dhx) > 0.02 || Math.abs(dhy) > 0.02) {
          headState.curRot += dr * 0.1;
          headState.curX += dhx * 0.1;
          headState.curY += dhy * 0.1;
          settled = false;
        } else {
          headState.curRot = headState.targetRot;
          headState.curX = headState.targetX;
          headState.curY = headState.targetY;
        }
      }

      applyTransforms();

      if (!settled) {
        rafId = requestAnimationFrame(tick);
      } else {
        rafId = null;
      }
    }

    function ensureTick() {
      if (!rafId && !destroyed) {
        rafId = requestAnimationFrame(tick);
      }
    }

    function handlePointerMove(e) {
      if (destroyed || isReducedMotion() || !hasFinePointer()) return;
      if (e.pointerType && e.pointerType !== 'mouse') return;
      if (!svg) return;

      var svgRect = svg.getBoundingClientRect();
      if (!svgRect.width || !svgRect.height) return;

      var vb = svg.viewBox && svg.viewBox.baseVal ? svg.viewBox.baseVal : { width: 520, height: 460 };
      var vbWidth = vb.width || 520;
      var vbHeight = vb.height || 460;

      // Map viewport cursor into SVG coordinate space
      var cursorSvgX = ((e.clientX - svgRect.left) / svgRect.width) * vbWidth;
      var cursorSvgY = ((e.clientY - svgRect.top) / svgRect.height) * vbHeight;

      for (var i = 0; i < eyeSockets.length; i++) {
        var eye = eyeSockets[i];
        var offset = clampEyeOffset(
          cursorSvgX - eye.cx,
          cursorSvgY - eye.cy,
          eye.maxRx,
          eye.maxRy,
          145
        );
        eye.targetX = offset.x;
        eye.targetY = offset.y;
      }

      // Very subtle, restrained head tilt (max ~2 deg, 2.5px shift)
      var heroRect = hero.getBoundingClientRect();
      if (heroRect.width && heroRect.height) {
        var normX = Math.max(-1, Math.min(1, ((e.clientX - heroRect.left) / heroRect.width - 0.5) * 2));
        var normY = Math.max(-1, Math.min(1, ((e.clientY - heroRect.top) / heroRect.height - 0.5) * 2));
        headState.targetRot = normX * 1.9;
        headState.targetX = normX * 2.4;
        headState.targetY = normY * 1.8;
      }

      ensureTick();
    }

    function handlePointerLeave() {
      if (destroyed) return;
      for (var i = 0; i < eyeSockets.length; i++) {
        eyeSockets[i].targetX = 0;
        eyeSockets[i].targetY = 0;
      }
      headState.targetRot = 0;
      headState.targetX = 0;
      headState.targetY = 0;
      ensureTick();
    }

    function triggerBlink() {
      if (destroyed || isReducedMotion() || document.hidden) {
        scheduleBlink();
        return;
      }
      if (leftLid) leftLid.style.transform = 'scaleY(1)';
      if (rightLid) rightLid.style.transform = 'scaleY(1)';

      blinkCloseTimer = setTimeout(function () {
        if (leftLid) leftLid.style.transform = 'scaleY(0)';
        if (rightLid) rightLid.style.transform = 'scaleY(0)';
        scheduleBlink();
      }, 135);
    }

    function scheduleBlink() {
      if (destroyed || isReducedMotion()) return;
      var delay = 3600 + Math.random() * 2800;
      blinkTimer = setTimeout(triggerBlink, delay);
    }

    function handleReducedMotionChange(e) {
      if (e.matches) {
        if (rafId) {
          cancelAnimationFrame(rafId);
          rafId = null;
        }
        if (blinkTimer) {
          clearTimeout(blinkTimer);
          blinkTimer = null;
        }
        if (blinkCloseTimer) {
          clearTimeout(blinkCloseTimer);
          blinkCloseTimer = null;
        }
        if (leftLid) leftLid.style.transform = 'scaleY(0)';
        if (rightLid) rightLid.style.transform = 'scaleY(0)';
        resetPositionsImmediate();
      } else if (hasFinePointer()) {
        scheduleBlink();
      }
    }

    var moveEventName = typeof window !== 'undefined' && 'PointerEvent' in window ? 'pointermove' : 'mousemove';
    var leaveEventName = typeof window !== 'undefined' && 'PointerEvent' in window ? 'pointerleave' : 'mouseleave';

    if (!isReducedMotion() && hasFinePointer()) {
      hero.addEventListener(moveEventName, handlePointerMove, { passive: true });
      hero.addEventListener(leaveEventName, handlePointerLeave, { passive: true });
      scheduleBlink();
    }

    if (reducedQuery && typeof reducedQuery.addEventListener === 'function') {
      reducedQuery.addEventListener('change', handleReducedMotionChange);
    }

    var observer = null;
    if (typeof MutationObserver === 'function' && document.body) {
      observer = new MutationObserver(function () {
        if (!document.body.contains(root)) {
          destroy();
        }
      });
      observer.observe(document.body, { childList: true, subtree: true });
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      hero.removeEventListener(moveEventName, handlePointerMove);
      hero.removeEventListener(leaveEventName, handlePointerLeave);
      if (reducedQuery && typeof reducedQuery.removeEventListener === 'function') {
        reducedQuery.removeEventListener('change', handleReducedMotionChange);
      }
      if (typeof window !== 'undefined') {
        window.removeEventListener('pagehide', destroy);
      }
      if (observer) {
        observer.disconnect();
        observer = null;
      }
      if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      if (blinkTimer) {
        clearTimeout(blinkTimer);
        blinkTimer = null;
      }
      if (blinkCloseTimer) {
        clearTimeout(blinkCloseTimer);
        blinkCloseTimer = null;
      }
      resetPositionsImmediate();
    }

    if (typeof window !== 'undefined') {
      window.addEventListener('pagehide', destroy, { once: true });
    }

    root._smMascotDestroy = destroy;
    return {
      destroy: destroy,
      handlePointerMove: handlePointerMove,
      handlePointerLeave: handlePointerLeave,
    };
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () {
        initHeroMascot();
      });
    } else {
      initHeroMascot();
    }
  }

  global.SkillMatchHeroMascot = {
    clampEyeOffset: clampEyeOffset,
    initHeroMascot: initHeroMascot,
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = global.SkillMatchHeroMascot;
  }
})(typeof window !== 'undefined' ? window : globalThis);
