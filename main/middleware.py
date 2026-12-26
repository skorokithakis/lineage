from collections.abc import Callable

from django.http import HttpRequest, HttpResponse
from django.utils.translation import gettext as _

from .forms import MAX_GEDCOM_UPLOAD_SIZE

IMPORT_PATH_PREFIX = "/import/"
MAX_IMPORT_REQUEST_SIZE = MAX_GEDCOM_UPLOAD_SIZE + 64 * 1024


class ImportRequestSizeMiddleware:
    """Reject oversized import uploads before multipart parsing or CSRF checks."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.path_info.startswith(IMPORT_PATH_PREFIX):
            content_length = request.META.get("CONTENT_LENGTH")
            if content_length:
                try:
                    too_large = int(content_length) > MAX_IMPORT_REQUEST_SIZE
                except ValueError:
                    too_large = False
                if too_large:
                    return HttpResponse(
                        _("Request is too large."),
                        status=413,
                        content_type="text/plain",
                    )
        return self.get_response(request)
