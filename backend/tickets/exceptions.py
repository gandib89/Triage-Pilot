import logging
import uuid

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


logger = logging.getLogger(__name__)


def api_exception_handler(exc, context):
    """Return stable, safe API errors and a supportable correlation id."""
    response = exception_handler(exc, context)
    request = context.get('request')
    request_id = getattr(request, 'request_id', None) or uuid.uuid4().hex

    if response is None:
        logger.error(
            'Unhandled API exception request_id=%s', request_id,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        return Response(
            {'detail': 'An unexpected error occurred.', 'code': 'internal_error',
             'request_id': request_id},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if isinstance(response.data, dict):
        response.data.setdefault('request_id', request_id)
    else:
        response.data = {'detail': response.data, 'request_id': request_id}
    return response
