"""₹0 / $0 cloud-only batch video-editing pipeline (stdlib + FFmpeg + gdown)."""

from . import ingest, render, silence_cut

__all__ = ["ingest", "silence_cut", "render"]
__version__ = "0.1.0"
