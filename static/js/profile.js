// Schematic placeholders only; proportions are not manufacturing dimensions.
(function (global) {
    'use strict';
    function svg(cam, options) {
        cam = cam || {}; options = options || {};
        var params = {};
        if (cam.profile_params) {
            try {
                params = typeof cam.profile_params === 'string' ? JSON.parse(cam.profile_params) : cam.profile_params;
                if (!params || typeof params !== 'object' || Array.isArray(params)) params = {};
            } catch (e) { console.warn('Ignoring invalid cam profile JSON', cam.id); }
        }
        function value(key, fallback, min, max) {
            var n = params[key];
            return typeof n === 'number' && Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : fallback;
        }
        function dimension(n, fallback) { return Number.isFinite(n) && n > 0 ? n : fallback; }
        var length = value('length', 120, 65, 140), height = value('height', 42, 20, 60);
        var bevel = Math.min(length / 3, height / Math.tan(value('bevel_deg', 45, 15, 75) * Math.PI / 180));
        var x = (160-length)/2, y = 40;
        var shape = 'M '+x+' '+(y+height)+' L '+x+' '+(y+height/2)+' L '+(x+bevel)+' '+y+' L '+(x+length*.65)+' '+y+' L '+(x+length*.78)+' '+(y+height*.25)+' L '+(x+length)+' '+(y+height*.25)+' L '+(x+length)+' '+(y+height)+' Z';
        var exit = (cam.enter_die_steel || cam.exit_die_steel || '').toLowerCase() === 'exit';
        var transform = (cam.die_position === 'lower' ? 'translate(0 120) scale(1 -1) ' : '') + (exit ? 'translate(160 0) scale(-1 1)' : '');
        return '<svg xmlns="http://www.w3.org/2000/svg" class="cam-profile" role="img" aria-label="Placeholder cam profile" viewBox="0 0 160 120" width="'+dimension(options.width,160)+'" height="'+dimension(options.height,120)+'">' +
            '<rect width="160" height="120" fill="var(--surface-2)"/>' +
            '<path d="'+shape+'" transform="'+transform+'" fill="var(--surface-3)" stroke="var(--text-2)" stroke-width="2" stroke-linejoin="round"/>' +
            '<text x="6" y="12" font-size="9" fill="var(--muted)" font-family="var(--font)">Placeholder profile</text></svg>';
    }
    global.CamProfile = {svg:svg};
})(window);
