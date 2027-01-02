from pathlib import Path
from secrets import token_hex

from flask import Flask

from .archive import ArchiveConfigError, DEFAULT_UPLOAD_FILES, configured_archive, upload_file_limit
from .resources import Admission, MiB
from .topbar import bp as topbar_bp
from .uploads import ViewerRequest
from .workspaces import Workspaces


def create_app(initial_fits=None, config=None) -> Flask:
    app = Flask(__name__)
    app.request_class = ViewerRequest
    app.config.from_mapping(
        SECRET_KEY=token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
        INITIAL_FITS=tuple(Path(path).resolve() for path in (initial_fits or ())),
        MAX_CONTENT_LENGTH=None,
        MAX_FORM_MEMORY_SIZE=None,
        MAX_FORM_PARTS=None,
        FITS_MAX_FILES=None,
        FITS_MAX_BYTES=None,
        FITS_MAX_SAMPLES=None,
        FITS_CONCURRENT_LOADS=None,
        UPLOAD_CONCURRENCY=None,
        AVR_CONCURRENCY=2,
        SCIENCE_CONCURRENCY=None,
        EXPORT_CONCURRENCY=None,
        RESOURCE_MEMORY_RESERVE=128 * MiB,
        RESOURCE_MEMORY_RESERVE_FRACTION=0.1,
        RESOURCE_TEMP_RESERVE=64 * MiB,
        RESOURCE_ESTIMATE_FACTOR=1.2,
        RESOURCE_MEMORY_BUDGET=None,
        RESOURCE_TEMP_BUDGET=None,
        WORKSPACE_TTL=None,
        WORKSPACE_CAPACITY=None,
        ARCHIVE_ENABLE_ALL=False,
        ARCHIVE_DOWNLOAD_MAX_FILES=10000,
        ARCHIVE_DOWNLOAD_MAX_BYTES=4 * 1024**3,
        ARCHIVE_DOWNLOAD_CONCURRENCY=2,
        ARCHIVE_ALLOW_UPLOADS=False,
        ARCHIVE_ALLOW_REPLACEMENTS=False,
        ARCHIVE_MAX_UPLOAD_FILES=DEFAULT_UPLOAD_FILES,
        ARCHIVE_ALLOW_FLAG_WRITES=False,
        ARCHIVE_FLAG_WRITE_CIDRS=None,
        INTEGRATED=False,
    )
    if config:
        app.config.update(config)
    archive = configured_archive(app.config)
    from .network import flag_networks
    from .archive_live import LiveArchive
    app.config["ARCHIVE_MAX_UPLOAD_FILES"] = upload_file_limit(app.config["ARCHIVE_MAX_UPLOAD_FILES"])
    uploads = app.config["ARCHIVE_ALLOW_UPLOADS"]
    if not isinstance(uploads, bool):
        raise ArchiveConfigError("ARCHIVE_ALLOW_UPLOADS must be a boolean.")
    if uploads and (not app.config["INTEGRATED"] or not isinstance(archive, LiveArchive)):
        raise ArchiveConfigError("Archive uploads require an integrated live archive.")
    replacements = app.config["ARCHIVE_ALLOW_REPLACEMENTS"]
    if not isinstance(replacements, bool) or (replacements and not uploads):
        raise ArchiveConfigError("ARCHIVE_ALLOW_REPLACEMENTS must be a boolean and requires archive uploads.")
    writes = app.config["ARCHIVE_ALLOW_FLAG_WRITES"]
    if not isinstance(writes, bool):
        raise ArchiveConfigError("ARCHIVE_ALLOW_FLAG_WRITES must be a boolean.")
    if writes and (not app.config["INTEGRATED"] or not isinstance(archive, LiveArchive)):
        raise ArchiveConfigError("Flag writes require an integrated live archive.")
    app.extensions["flag_networks"] = flag_networks(app.config["ARCHIVE_FLAG_WRITE_CIDRS"])
    if archive:
        from .archive_index import PinnedIndex
        app.extensions["archive"] = archive
        app.extensions["archive_index"] = PinnedIndex(archive) if isinstance(archive, dict) else archive
    app.extensions["workspaces"] = Workspaces()
    app.extensions["resources"] = Admission(app.config)

    from .main.routes import archive_catalogue, bp as main_bp, index
    from .api.routes import bp as api_bp
    from .main.tools import bp as tools_bp

    app.register_blueprint(topbar_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(tools_bp)
    integrated = app.config["INTEGRATED"]
    if not isinstance(integrated, bool):
        raise ArchiveConfigError("INTEGRATED must be a boolean.")
    app.add_url_rule("/viewer" if integrated else "/", "main.index", index)
    if integrated:
        if archive is None:
            raise ArchiveConfigError("--integrated requires a live or pinned archive.")
        from werkzeug.middleware.dispatcher import DispatcherMiddleware
        from .network import Listener
        from .operations import observe
        from .ssddr import create_app as create_reducer

        listener = app.config.get("INTEGRATED_LISTENER") or Listener(
            "127.0.0.1", None, ("localhost", "127.0.0.1", "::1"), ())
        app.config["TRUSTED_HOSTS"] = [f"[{host}]" if ":" in host else host for host in listener.hosts]
        # Cookies are shared across ports. Keep standalone sessions independent.
        if not config or "SESSION_COOKIE_NAME" not in config:
            app.config["SESSION_COOKIE_NAME"] = "rt4_integrated_viewer"
        settings = {key: value for key, value in app.config.items() if key.startswith("SSDDR_")}
        reducer = create_reducer(
            viewer=app,
            astronomy_dir=settings.pop("SSDDR_ASTRONOMY_DIR", None),
            config={**settings, "TRUSTED_HOSTS": app.config["TRUSTED_HOSTS"],
                    "SESSION_COOKIE_NAME": "rt4_integrated_ssddr", "SESSION_COOKIE_PATH": "/ssddr"},
        )
        app.extensions["ssddr"] = reducer
        if uploads:
            from .archive_staging import Imports
            from .main.imports import bp as imports_bp
            app.extensions["imports"] = Imports(
                archive, app.extensions["resources"], app.config["ARCHIVE_MAX_UPLOAD_FILES"],
                replacements=replacements)
            app.register_blueprint(imports_bp)
        app.add_url_rule("/", "main.archive_catalogue", archive_catalogue)
        observe(app)
        observe(reducer)
        app.wsgi_app = listener.protect(DispatcherMiddleware(app.wsgi_app, {"/ssddr": reducer}))
    return app
