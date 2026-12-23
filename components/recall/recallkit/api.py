"""Public entrance. profile -> validate_request -> backend.dispatch -> Response."""
import time
from .common import RecallError, error_response, fingerprint
from .profile import Profile
from .registry import Registry
from .request import validate_request


def check_local(profile, registry):
    context, client_id = profile.context(), profile.value('client_id')
    client = registry.clients.get(client_id)
    if client is None:
        raise RecallError('config_mismatch', 'client_id')
    for key in ('profile_id', 'user_id', 'self_owner'):
        if client[key] != context[key]:
            raise RecallError('config_mismatch', key)
    if set(context['search_scope']) - set(client['search_scope']):
        raise RecallError('scope_denied', 'search_scope')
    if set(profile.value('owners')) - registry.owners - profile._no_records:
        raise RecallError('config_mismatch', 'record_sources')
    if fingerprint(registry.policies[client_id]) != context['policy_fingerprint']:
        raise RecallError('config_mismatch', 'query_policy')


class Recall:
    def __init__(self, settings, *, encoder=None, reporter=None, observer=None):
        self.profile = Profile(settings)
        self.encoder, self.reporter = encoder, reporter
        self.registry = None
        endpoint = self.profile.value('endpoint')
        if endpoint['kind'] == 'local':
            self.registry = Registry(endpoint['registry'])
            check_local(self.profile, self.registry)
        from .backends import LocalBackend, IPCBackend
        self.backend = LocalBackend(self.registry, encoder, reporter) if self.registry else IPCBackend(endpoint)
        self.closed = False
        self.observer = observer

    def search(self, request, *, timeout_ms=None):
        """Optionally shorten this call within the selected mode's existing limit."""
        if timeout_ms is None:
            return self._call('search', request)
        started = time.time()
        if not isinstance(request, dict):
            return error_response('invalid_request', started)
        mode = request.get('mode', 'manual')
        maximum = self.profile.value('limits')['auto_ms' if mode == 'auto' else 'manual_ms']
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= maximum:
            return error_response('invalid_request', started)
        return self._call('search', request, deadline=started + timeout_ms / 1000)

    def read(self, request):
        return self._call('read', request)

    def _call(self, op, request, deadline=None):
        started = time.time()
        wire = failure = None
        try:
            if self.closed:
                raise RecallError('invalid_request', 'closed')
            if not isinstance(request, dict) or request.get('op', op) != op:
                raise RecallError('invalid_request', 'op')
            checked = validate_request(dict(request, op=op), self.profile, started)
            if self.backend is None:
                raise RecallError('feature_not_enabled', 'backend')
            from .backends import envelope
            wire = envelope(self.profile, self.registry, dict(request, op=op), checked, started, deadline)
            result = self.backend.dispatch(wire)
        except RecallError as error:
            result = error_response(error.code, started)
            failure = error
        if getattr(self, "observer", None):
            try:
                from .rcodes import reasons
                library = self.profile.value("endpoint")["kind"]
                observed = request
                if getattr(self, "_stats_auto", False) and isinstance(request,dict):
                    observed = dict(request, mode="auto")
                extra = {}
                if failure is not None and getattr(self.observer, "client_errors", False) is True:
                    extra["failure"] = failure
                self.observer(library, wire["id"] if wire else None, op, observed, result,
                              (time.time()-started)*1000, reasons, **extra)
            except Exception:
                pass  # A failed diagnostic must not alter the original response.
        return result

    def close(self):
        self.backend.close()
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
