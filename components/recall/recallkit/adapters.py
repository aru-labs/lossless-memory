"""Explicit injected bridges only. No private home or arbitrary module import."""
from .common import RecallError


def legacy_encoder(encoder,query_prefix,passage_prefix):
    """Bridge to an old encoder which adds its own prefix once."""
    def adapted(texts,*,query=False,deadline=None,batch_size=None):
        prefix=query_prefix if query else passage_prefix
        if any(not t.startswith(prefix) for t in texts):raise RecallError('index_model_mismatch')
        return encoder([t[len(prefix):] for t in texts],query=query,deadline=deadline)
    return adapted


def legacy_dispatch(service):
    """Keep the v2 request/result untouched, including its defaults and ordering."""
    return service.dispatch
