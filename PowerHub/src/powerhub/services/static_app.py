"""Static file service alias module for LoopPlay and DebugER."""

from . import StaticAppService, content_type_for, serve_hub_page, serve_safe_file

__all__ = ["StaticAppService", "content_type_for", "serve_hub_page", "serve_safe_file"]
