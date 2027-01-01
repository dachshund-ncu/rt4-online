"""Session-owned archive staging, independent of the viewer revision."""

from secrets import compare_digest
from urllib.parse import unquote
from zipfile import BadZipFile

from flask import Blueprint, current_app, request, session

from ..archive_staging import MAX_LISTS
from ..datasets import ViewerError
from ..operations import events

bp = Blueprint("imports", __name__, url_prefix="/archive/imports")


@bp.before_request
def authorize():
    token = request.headers.get("X-CSRF-Token", "")
    if (not session.get("workspace") or not token or not token.isascii()
            or not compare_digest(session.get("csrf", ""), token)):
        raise ViewerError("invalid_session", "Reload Archive to renew your session.", 403)
    # Each selected ID is 32 ASCII characters plus quotes, separator and whitespace.
    limit = 16384
    if request.endpoint in ("imports.confirm", "imports.check_names"):
        # A selection can additionally carry one dataset ID and Galactic name per group.
        limit = 1024 + 144 * imports().max_files + 112 * min(imports().max_files, MAX_LISTS)
    if request.endpoint != "imports.upload" and (request.content_length or 0) > limit:
        raise ViewerError("import_length", "Import request too large.", 413)


@bp.after_request
def private(response):
    response.cache_control.no_store = True
    return response


@bp.errorhandler(ViewerError)
def rejected(error):
    return {"error": str(error), "code": error.code}, error.status


@bp.errorhandler(OSError)
@bp.errorhandler(ValueError)
@bp.errorhandler(BadZipFile)
def unavailable(error):
    events.warning("Import unavailable peer=%s error=%s", request.remote_addr, type(error).__name__)
    return {"error": "Check staging space, permissions and the live archive index with the operator."}, 503


def imports():
    return current_app.extensions["imports"]


@bp.post("")
def start():
    return {"batch": imports().start(session["workspace"])}


@bp.post("/<batch>/files")
def upload(batch):
    if request.mimetype != "application/octet-stream" or request.content_encoding:
        raise ViewerError("import_type", "Send one original FITS file or flagged_obs.dat.", 415)
    try:
        name = unquote(request.headers.get("X-FITS-Name", ""), errors="strict")
    except UnicodeError:
        raise ViewerError("filename", "Use a valid UTF-8 filename.", 400) from None
    return imports().upload(session["workspace"], batch, name, request.stream, request.content_length)


@bp.delete("/<batch>")
@bp.delete("/<batch>/files/<key>")
def remove(batch, key=None):
    imports().remove(session["workspace"], batch, key)
    return "", 204


@bp.get("/<batch>/duplicates")
def duplicates(batch):
    return imports().duplicates(session["workspace"], batch)


@bp.get("/<batch>/files/<key>")
def detail(batch, key):
    return imports().detail(session["workspace"], batch, key)


@bp.get("/<batch>")
def review(batch):
    return imports().review(session["workspace"], batch, request.remote_addr)


@bp.post("/<batch>/names")
def check_names(batch):
    names = request.get_json(silent=True) if request.content_length else None
    if not isinstance(names, dict):
        raise ViewerError("source_name", "Provide the proposed names by group.", 400)
    return imports().review(session["workspace"], batch, request.remote_addr, names)


@bp.get("/<batch>/progress")
def progress(batch):
    return imports().progress(session["workspace"], batch)


@bp.post("/<batch>/confirm")
def confirm(batch):
    data = request.get_json(silent=True) if request.content_length else None
    if not current_app.config["ARCHIVE_ALLOW_UPLOADS"]:
        raise ViewerError("read_only", "Archive uploads are disabled.", 403)
    if isinstance(data, dict) and data.get("confirm") == "replace":
        if not current_app.config["ARCHIVE_ALLOW_REPLACEMENTS"]:
            raise ViewerError("read_only", "Observation replacement is disabled.", 403)
        if set(data) != {"revision", "selected", "confirm"}:
            raise ViewerError("confirmation", "Confirm replacements separately from additions and lists.", 400)
        return imports().replace(session["workspace"], batch, request.remote_addr, data["revision"], data["selected"])
    if (not isinstance(data, dict) or set(data) - {"sources", "flags"} != {"revision", "selected", "confirm"}
            or data["confirm"] != "import"):
        raise ViewerError("confirmation", "Confirm the reviewed selection before importing.", 400)
    result = imports().confirm(session["workspace"], batch, request.remote_addr, data["revision"], data["selected"],
                               data.get("sources"), data.get("flags"))
    return result, 503 if "error" in result else 200
