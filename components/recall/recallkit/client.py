"""File IPC client: one request, one deadline, no hidden retry or start."""
from pathlib import Path
import time
from .common import RecallError,atomic_json,canonical,check_deadline,load_json


class Client:
    def __init__(self,directory,server_id):self.directory=Path(directory);self.server_id=server_id
    def request(self,envelope):
        rid=envelope['id'];deadline=envelope['deadline_at']
        check_deadline(deadline)
        if len(canonical(envelope).encode())>16384:raise RecallError('invalid_request')
        self.directory.mkdir(parents=True,exist_ok=True)
        if len(list(self.directory.glob('req_*.json')))>=128:raise RecallError('queue_full')
        target=self.directory/('req_'+rid+'.json');reply=self.directory/('res_'+rid+'.json')
        try:
            atomic_json(target,envelope)
            while True:
                check_deadline(deadline)
                if reply.exists():
                    if reply.is_symlink():raise RecallError('invalid_request')
                    if reply.stat().st_size>131072:raise RecallError('response_too_large')
                    value=load_json(reply)
                    check_deadline(deadline)
                    if not isinstance(value,dict) or value.get('id')!=rid or value.get('server_id')!=self.server_id or type(value.get('version')) is not int or value['version']!=3:
                        raise RecallError('response_id_mismatch')
                    return value
                time.sleep(min(.02,max(0,deadline-time.time())))
        finally:
            target.unlink(missing_ok=True);reply.unlink(missing_ok=True)
    def close(self):return None
