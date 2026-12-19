// Shared frontend helpers — Phase 1B/1C XSS escape
// Safe for HTML text nodes and double-quoted data-* attributes: browsers decode
// entities back into literal strings on el.dataset.*, never executing JS.
(function(global) {
    function escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }
    global.escapeHtml = escapeHtml;
})(window);
