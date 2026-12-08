(function (global) {
  'use strict';

  var VALID_THEMES = ['signature', 'warm_beige', 'midnight_dark', 'graphite_minimal'];

  function getCsrfToken() {
    if (typeof document === 'undefined') return '';
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') || '' : '';
  }

  function applyThemeToDocument(theme) {
    if (typeof document !== 'undefined' && document.documentElement) {
      document.documentElement.setAttribute('data-theme', theme);
    }
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem('skillmatch_theme', theme);
      }
    } catch (err) {
      // Ignore storage errors in restricted browsing modes
    }
  }

  function themeManager(initialTheme, endpoint) {
    var normalized = VALID_THEMES.indexOf(initialTheme) !== -1 ? initialTheme : 'signature';
    var themeEndpoint = endpoint || '/accounts/theme/';

    return {
      currentTheme: normalized,
      themeSaving: false,

      setTheme: function (nextTheme) {
        if (VALID_THEMES.indexOf(nextTheme) === -1) {
          return Promise.resolve(false);
        }

        this.currentTheme = nextTheme;
        applyThemeToDocument(nextTheme);

        if (typeof fetch !== 'function') {
          return Promise.resolve(true);
        }

        var self = this;
        self.themeSaving = true;

        return fetch(themeEndpoint, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCsrfToken(),
            'X-Requested-With': 'XMLHttpRequest',
          },
          body: JSON.stringify({ theme: nextTheme }),
        })
          .then(function (res) {
            if (!res.ok) {
              throw new Error('Theme persistence failed with HTTP ' + res.status);
            }
            return res.json();
          })
          .then(function (data) {
            if (data && VALID_THEMES.indexOf(data.theme) !== -1) {
              self.currentTheme = data.theme;
              applyThemeToDocument(data.theme);
            }
            return true;
          })
          .catch(function (err) {
            if (typeof console !== 'undefined' && typeof console.error === 'function') {
              console.error('[SkillMatch Theme]', err);
            }
            return false;
          })
          .finally(function () {
            self.themeSaving = false;
          });
      },

      toggleMoon: function () {
        var next = this.currentTheme === 'midnight_dark' ? 'signature' : 'midnight_dark';
        return this.setTheme(next);
      },
    };
  }

  global.themeManager = themeManager;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      VALID_THEMES: VALID_THEMES,
      applyThemeToDocument: applyThemeToDocument,
      getCsrfToken: getCsrfToken,
      themeManager: themeManager,
    };
  }
})(typeof window !== 'undefined' ? window : globalThis);
