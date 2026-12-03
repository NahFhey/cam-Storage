(function () {
    'use strict';
    async function enter() {
        try {
            await API.demoLogin();
            location.href = '/static/index.html';
        } catch (e) { document.getElementById('landingError').innerHTML = UI.inlineAlert(e.message, 'error'); }
    }
    document.getElementById('tryDemo').onclick = enter;
    document.getElementById('takeTour').onclick = function () { if (window.CamTour) CamTour.start(); };
})();
