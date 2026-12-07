"""Minimal operational opt-out/dedup metadata, separate from candidate records.

Only HMAC identifiers, lifecycle status and message high-water marks are stored.
No messages, answers, names, raw chat IDs or access hashes are persisted here.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path


class DialogState:
    def __init__(self, path: Path | None = None, key: str = "in-memory-test-state"):
        self.path=path
        self.key=key.encode()
        self.records={}
        if path and path.exists():
            self.records=json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(self.records,dict):
                raise ValueError("Invalid dialog state")

    def peer_key(self, chat_id):
        return hmac.new(self.key,str(chat_id).encode(),hashlib.sha256).hexdigest()

    def get(self,chat_id):
        return self.records.get(self.peer_key(chat_id),{"state":"new","last_message":0})

    def put(self,chat_id,*,state=None,message_id=None):
        record=dict(self.get(chat_id))
        if state is not None:
            record["state"]=state
        if message_id is not None:
            record["last_message"]=message_id
        updated={**self.records,self.peer_key(chat_id):record}
        if self.path:
            temporary=self.path.with_suffix(".tmp")
            with temporary.open("w",encoding="utf-8") as output:
                json.dump(updated,output,ensure_ascii=True)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary,self.path)
        self.records=updated
