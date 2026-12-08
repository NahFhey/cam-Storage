"""Bound multipart bodies before parsing, including requests without a length."""
import re

from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse

import config


class _BodyTooLarge(MultiPartException):
    # MultiPartParser closes its in-progress spool files for this exception.
    pass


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
