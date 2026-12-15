"""Dialog read route, separated from legacy resource write handlers."""

from __future__ import annotations

from fastapi import APIRouter

from creditshield.api.resources import get_dialog
from creditshield.api.schemas import ApiErrorResponse, DialogResponse

router = APIRouter(prefix="/v1", tags=["client resources"])
router.add_api_route(
    "/dialogs/{dialog_id}",
    get_dialog,
    methods=["GET"],
    response_model=DialogResponse,
    responses={
        409: {"model": ApiErrorResponse, "description": "The dialog is no longer active."},
        410: {"model": ApiErrorResponse, "description": "The dialog has expired."},
    },
    operation_id="getDialog",
    openapi_extra={"x-required-permission": "dialogs:read"},
)
