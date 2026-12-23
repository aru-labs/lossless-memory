"""One shared verified service path for local and file IPC callers."""
import copy
import uuid
from .client import Client
from .library_ipc import Service


def envelope(profile,registry,original,checked,started,deadline=None):
    request=copy.deepcopy(original)
    if 'cursor' in checked and checked['cursor']:
        if 'owner' in original:request['owner']=checked['explicit']['owner']
    else:
        request['owner']=checked['owner']
        if checked.get('session') is not None:request['session']=checked['session']
    mode=original.get('mode','manual');limits=profile.value('limits')
    maximum=started+limits['auto_ms' if mode=='auto' else 'manual_ms']/1000
    endpoint=profile.value('endpoint')
    return dict(version=3,id=uuid.uuid4().hex,deadline_at=min(deadline,maximum) if deadline is not None else maximum,
        client_id=profile.value('client_id'),profile_id=profile.value('profile_id'),profile_context=profile.context(),
        profile_fingerprint=profile.profile_fingerprint,policy_fingerprint=profile.policy_fingerprint,
        registry_fingerprint=registry.digest if registry else endpoint['registry_fingerprint'],request=request)


class LocalBackend:
    def __init__(self,registry,encoder=None,reporter=None):self.service=Service(registry,encoder,reporter,local=True)
    def dispatch(self,value):return self.service.dispatch(value)
    def close(self):self.service.close()


class IPCBackend:
    def __init__(self,endpoint):self.client=Client(endpoint['directory'],endpoint['server_id'])
    def dispatch(self,value):return self.client.request(value)
    def close(self):self.client.close()
