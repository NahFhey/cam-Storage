(function () {
    'use strict';
    async function enter(target) {
        try {
            await API.demoLogin();
            location.href = typeof target === 'string' ? target : '/static/index.html';
        } catch (e) { document.getElementById('landingError').innerHTML = UI.inlineAlert(e.message, 'error'); }
    }
    document.getElementById('tryDemo').onclick = enter;
    document.getElementById('priorityHelp').onclick = function () { enter('/static/priority-help.html'); };
    document.getElementById('takeTour').onclick = function () { if (window.CamTour) CamTour.start(); };
})();
