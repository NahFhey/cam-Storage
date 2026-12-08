"""Bound multipart bodies before parsing, including requests without a length."""
import re

from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse

import config


class _BodyTooLarge(MultiPartException):
    # MultiPartParser closes its in-progress spool files for this exception.
    pass


async def _admin_refusal(scope):
    """Return a 401/403 response unless the request carries a valid admin session."""
    from app.deps import get_session
    from database import get_db_connection
    auth = next((value for key, value in scope['headers'] if key.lower() == b'authorization'), b'')
    token = auth[7:].decode('latin-1') if auth.startswith(b'Bearer ') else ''
    if not token:
        return JSONResponse({'detail': 'Not authenticated'}, status_code=401)
    async with get_db_connection() as db:
        session = await get_session(db, token)
        if not session:
            return JSONResponse({'detail': 'Session expired or invalid'}, status_code=401)
        cursor = await db.execute('SELECT must_change_pin FROM users WHERE id = ?', (session['user_id'],))
        row = await cursor.fetchone()
    if row and row['must_change_pin']:
        return JSONResponse({'detail': 'PIN change required'}, status_code=403)
    if session['role'] != 'admin':
        return JSONResponse({'detail': 'Admin access required'}, status_code=403)
    return None


class UploadBodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        method, path = scope['method'], scope['path']
        if method == 'PUT' and re.fullmatch(r'/api/jobs/[^/]+/drawings/[^/]+/?', path):
            limit = config.MAX_DRAWING_BYTES + config.MULTIPART_OVERHEAD_BYTES
        elif method == 'POST' and path.rstrip('/') == '/api/import/database':
            limit = max(config.MAX_ZIP_IMPORT_BYTES, config.MAX_DB_IMPORT_BYTES) + config.MULTIPART_OVERHEAD_BYTES
        else:
            return await self.app(scope, receive, send)
        if config.DEMO_MODE:
            limit = config.DEMO_MAX_UPLOAD_BODY_BYTES
        too_large = JSONResponse(
            {'detail': f'Request body too large (limit {limit / (1024 * 1024):g} MB)'}, status_code=413)
        lengths = [value for key, value in scope['headers'] if key.lower() == b'content-length']
        for length in lengths:
            if not re.fullmatch(rb'[0-9]+', length):
                return await JSONResponse({'detail': 'Invalid Content-Length'}, status_code=400)(scope, receive, send)
        # Compare decimal strings too, avoiding integer conversion limits on hostile headers.
        if any((len(value.lstrip(b'0')), value.lstrip(b'0')) >
               (len(str(limit)), str(limit).encode()) for value in lengths):
            return await too_large(scope, receive, send)
        # Both routes are admin-only: refuse before any body byte is read, so an
        # unauthenticated caller cannot make the server spool a large upload.
        refusal = await _admin_refusal(scope)
        if refusal is not None:
            return await refusal(scope, receive, send)

        received = 0
        exceeded = False
        response_started = False

        async def limited_receive():
            nonlocal received, exceeded
            if exceeded:
                raise _BodyTooLarge('Request body too large')
            message = await receive()
            if message['type'] == 'http.request':
                received += len(message.get('body', b''))
                if received > limit:
                    exceeded = True
                    raise _BodyTooLarge('Request body too large')
            return message

        async def guarded_send(message):
            nonlocal response_started
            # Starlette converts the parser exception to 400 after closing files.
            # Suppress that response so the outer boundary can return 413.
            if exceeded and not response_started:
                return
            if message['type'] == 'http.response.start':
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BodyTooLarge:
            if response_started:
                raise
        if exceeded and not response_started:
            await too_large(scope, receive, send)
