"""
routes/bulk_import/bulk_import_routes.py
-----------------------------------------
Bulk import for the manage area. <kind> is vocabulary, lesson, grammar,
grammar_context or translation; each needs the :write permission of its resource (Importer.permission).

    GET  /api/admin/import/<kind>/template   -> .xlsx with the columns, an example and a guide
    POST /api/admin/import/<kind>            -> upload (multipart "file"); starts the check
    GET  /api/admin/import/jobs/<job_id>     -> progress and result
    POST /api/admin/import/jobs/<job_id>/save -> save the checked rows in the background
"""
import io

from flask import Blueprint, jsonify, request, send_file
from flask_login import current_user

from routes.auth.permissions import check_permission
from service.bulk_import.jobs import (
    IMPORTERS, ImportJobError, create_job, find_job, save_job,
)
from service.bulk_import.parser import MAX_FILE_BYTES, ImportFileError, build_template
from service.rate_limit import HEAVY_LIMIT, limiter

bulk_import_bp = Blueprint("bulk_import", __name__, url_prefix="/api/admin/import")

_MULTIPART_OVERHEAD = 10_000
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _ok(data, status_code: int = 200):
    return jsonify({"success": True, "data": data}), status_code


def _error(message: str, status_code: int):
    return jsonify({"success": False, "error": message}), status_code


@bulk_import_bp.before_request
def _require_permission():
    if request.method == "OPTIONS":
        return None
    args = request.view_args or {}
    kind = args.get("kind")
    if "job_id" in args and current_user.is_authenticated:
        try:
            kind = find_job(args["job_id"], current_user.id).kind
        except ImportJobError as exc:
            return _error(exc.message, exc.status_code)
    if kind is not None and kind not in IMPORTERS:
        return _error("Unknown import type.", 404)
    # Signed-out callers get the same 401 whatever they ask for.
    return check_permission(f"{IMPORTERS[kind].permission if kind else 'vocab'}:write")


@bulk_import_bp.route("/<kind>/template", methods=["GET"])
def template_endpoint(kind: str):
    importer = IMPORTERS[kind]
    return send_file(
        io.BytesIO(build_template(importer.columns, importer.sheet_name)),
        mimetype=_XLSX, as_attachment=True, download_name=f"{kind}_import_template.xlsx")


@bulk_import_bp.route("/<kind>", methods=["POST"])
@limiter.limit(HEAVY_LIMIT)
def upload_endpoint(kind: str):
    too_large = f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB. Split it up."
    if (request.content_length or 0) > MAX_FILE_BYTES + _MULTIPART_OVERHEAD:
        return _error(too_large, 413)
    upload = request.files.get("file")
    if not upload or not upload.filename:
        return _error("Choose a file to import.", 400)
    data = upload.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        return _error(too_large, 413)
    try:
        return _ok(create_job(kind, current_user.id, upload.filename, data), 202)
    except ImportFileError as exc:
        return _error(str(exc), 400)
    except ImportJobError as exc:
        return _error(exc.message, exc.status_code)


@bulk_import_bp.route("/jobs/<job_id>", methods=["GET"])
def job_endpoint(job_id: str):
    try:
        return _ok(find_job(job_id, current_user.id).to_dict())
    except ImportJobError as exc:
        return _error(exc.message, exc.status_code)


@bulk_import_bp.route("/jobs/<job_id>/save", methods=["POST"])
def save_endpoint(job_id: str):
    try:
        return _ok(save_job(find_job(job_id, current_user.id)), 202)
    except ImportJobError as exc:
        return _error(exc.message, exc.status_code)
