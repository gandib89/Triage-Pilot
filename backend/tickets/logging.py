import json
import logging
import traceback
from contextvars import ContextVar
from datetime import datetime, timezone


request_id_context = ContextVar('request_id', default='-')


class RequestIDFilter(logging.Filter):
    def filter(self, record):
        record.request_id = request_id_context.get()
        return True


class JSONFormatter(logging.Formatter):
    """One JSON object per line for container log collectors."""

    def format(self, record):
        payload = {
            'timestamp': datetime.fromtimestamp(
                record.created, tz=timezone.utc).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'message': record.getMessage(),
            'request_id': getattr(record, 'request_id', '-'),
        }
        if record.exc_info:
            # Model/provider/DB exception values can contain ticket contents,
            # credentials, or echoed prompts. Keep stack locations for diagnosis
            # without rendering values, chained messages, source text or locals.
            error_type, _, error_traceback = record.exc_info
            payload['exception'] = {
                'type': error_type.__name__ if error_type else 'UnknownError',
                'frames': [
                    {'file': frame.f_code.co_filename, 'line': line,
                     'function': frame.f_code.co_name}
                    for frame, line in traceback.walk_tb(error_traceback)
                ],
            }
        return json.dumps(payload, ensure_ascii=False)
