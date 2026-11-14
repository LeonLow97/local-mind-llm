from starlette.datastructures import Headers
from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class UploadBodyLimitMiddleware:
    """Bound upload bodies before the multipart parser can spool them to disk."""

    def __init__(self, app: ASGIApp, max_file_bytes: int) -> None:
        self.app = app
        # Allow the multipart envelope. DocumentService enforces the exact file limit.
        self.max_body_bytes = max_file_bytes + 64 * 1024

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http' or scope['method'] != 'POST' or scope['path'].rstrip('/') != '/documents':
            await self.app(scope, receive, send)
            return
        rejection_response = JSONResponse(status_code=413, content={'detail': 'The file exceeds the upload size limit.'})
        try:
            declared_bytes = int(Headers(scope=scope).get('content-length', '0'))
        except ValueError:
            declared_bytes = 0
        if declared_bytes > self.max_body_bytes:
            await rejection_response(scope, receive, send)
            return

        received_bytes = 0
        limit_exceeded = False

        async def limited_receive() -> Message:
            nonlocal received_bytes, limit_exceeded
            message = await receive()
            if message['type'] == 'http.request':
                received_bytes += len(message.get('body', b''))
                if received_bytes > self.max_body_bytes:
                    limit_exceeded = True
                    # Starlette closes all partially spooled files on this error.
                    raise MultiPartException('Upload body exceeds the size limit.')
            return message

        async def limited_send(message: Message) -> None:
            # The multipart parser normally maps its error to 400. Return 413 instead.
            if not limit_exceeded:
                await send(message)

        try:
            await self.app(scope, limited_receive, limited_send)
        except MultiPartException:
            if not limit_exceeded:
                raise
        if limit_exceeded:
            await rejection_response(scope, receive, send)
