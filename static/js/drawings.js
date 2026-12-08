// Shared drawing thumbnails and a full-viewport touchscreen viewer.
(function (global) {
    'use strict';
    var U = UI;
    var records = new Map();

    function thumbnail(cam, small) {
        var drawing = cam.drawing;
        if (!drawing || drawing.file_missing) {
            return '<div class="drawing-empty muted">' + (drawing ? 'Drawing file missing' : small ? 'No drawing' : 'No drawing uploaded') +
                (Session.isAdmin() ? '<a class="drawing-upload-link" href="/static/admin.html#tools?job=' + encodeURIComponent(cam.job_id) + '">Upload drawing</a>' : '') + '</div>';
        }
        var key = drawing.url;
        records.set(key, drawing);
        var contents;
        if (['png', 'jpeg', 'svg'].indexOf(drawing.kind) >= 0) {
            contents = '<img src="' + U.esc(drawing.url) + '" alt="' + U.esc(drawing.original_filename) + '" draggable="false">';
        } else {
            contents = U.icon(drawing.kind === 'pdf' ? 'list' : 'download') +
                (drawing.kind === 'pdf' ? '<strong>PDF drawing</strong>' : '') + '<span>' + U.esc(drawing.original_filename) + '</span>' +
                (drawing.kind === 'other' ? '<span>Download</span>' : '');
        }
        return '<button type="button" class="btn drawing-thumb' + (small ? ' drawing-small' : '') + '" data-drawing="' + key + '" aria-label="Open drawing: ' + U.esc(drawing.original_filename) + '">' + contents + '</button>';
    }

    function gestures(stage, image, dialog) {
        var scale = 1, x = 0, y = 0;
        var pointers = new Map();
        function render() { image.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + scale + ')'; }
        function zoom(value) { scale = Math.max(1, Math.min(8, value)); render(); }
        dialog.querySelector('[data-zoom="in"]').onclick = function () { zoom(scale * 1.3); };
        dialog.querySelector('[data-zoom="out"]').onclick = function () { zoom(scale / 1.3); };
        dialog.querySelector('[data-zoom="reset"]').onclick = function () { scale = 1; x = y = 0; render(); };
        stage.addEventListener('pointerdown', function (e) {
            e.preventDefault();
            pointers.set(e.pointerId, {x:e.clientX, y:e.clientY});
            stage.setPointerCapture(e.pointerId);
        });
        stage.addEventListener('pointermove', function (e) {
            if (!pointers.has(e.pointerId)) return;
            var before = Array.from(pointers.values());
            var previous = pointers.get(e.pointerId);
            pointers.set(e.pointerId, {x:e.clientX, y:e.clientY});
            var after = Array.from(pointers.values());
            if (before.length === 2) {
                var distance = function (p) { return Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y); };
                var center = function (p) { return {x:(p[0].x+p[1].x)/2, y:(p[0].y+p[1].y)/2}; };
                var oldCenter = center(before), newCenter = center(after);
                var oldScale = scale;
                scale = Math.max(1, Math.min(8, scale * distance(after) / (distance(before) || 1)));
                var rect = stage.getBoundingClientRect();
                x = newCenter.x - rect.left - rect.width/2 - (oldCenter.x - rect.left - rect.width/2 - x) * scale / oldScale;
                y = newCenter.y - rect.top - rect.height/2 - (oldCenter.y - rect.top - rect.height/2 - y) * scale / oldScale;
            } else if (before.length === 1) {
                x += e.clientX - previous.x;
                y += e.clientY - previous.y;
            }
            render();
        });
        ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(function (name) {
            stage.addEventListener(name, function (e) { pointers.delete(e.pointerId); });
        });
    }

    function open(drawing) {
        var url = U.esc(drawing.url), filename = U.esc(drawing.original_filename);
        var image = ['png', 'jpeg', 'svg'].indexOf(drawing.kind) >= 0;
        var body = image ? '<div class="drawing-controls"><button type="button" class="btn btn-lg" data-zoom="in">Zoom in</button><button type="button" class="btn btn-lg" data-zoom="out">Zoom out</button><button type="button" class="btn btn-lg" data-zoom="reset">Reset</button></div><div class="drawing-stage"><img src="' + url + '" alt="' + filename + '" draggable="false"></div>' :
            drawing.kind === 'pdf' ? '<a class="btn btn-lg" href="' + url + '" target="_blank" rel="noopener">Open in new tab</a><iframe class="drawing-pdf" src="' + url + '" title="' + filename + '"></iframe>' :
                '<div class="drawing-empty"><p>' + filename + '</p><a class="btn btn-primary btn-lg" href="' + url + '" download="' + filename + '">' + U.icon('download') + 'Download</a></div>';
        U.openDialog({title:drawing.original_filename, body:body, cancelLabel:false, confirmLabel:'Close',
            onOpen:function (dialog) {
                dialog.classList.add('drawing-dialog');
                if (image) gestures(dialog.querySelector('.drawing-stage'), dialog.querySelector('.drawing-stage img'), dialog);
            }});
    }

    document.addEventListener('click', function (e) {
        var button = e.target.closest('[data-drawing]');
        if (button) open(records.get(button.dataset.drawing));
    });
    global.CamDrawing = {thumbnail:thumbnail, open:open};
})(window);
