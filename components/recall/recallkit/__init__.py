"""Lossless Recall: explicit profiles, shared retrieval, unchanged sources."""
__version__ = '3.3.0'


def open_recall(settings, *, encoder=None, reporter=None):
    from .api import Recall
    return Recall(settings, encoder=encoder, reporter=reporter)
