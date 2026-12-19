"""Presentation shared by the viewer and the independently mounted reducer."""

from flask import Blueprint

bp = Blueprint("topbar", __name__, template_folder="templates", static_folder="static", url_prefix="/topbar")
