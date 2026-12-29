"""Internal process-only verified-history attestation, never caller supplied."""
from dataclasses import dataclass,asdict
from .api import data,sha

@dataclass(frozen=True)
class Anchor:
    key:tuple
    revision:str
    sequence:int
    board_sha:str
    runtime_sha:str
    root:str
    chain_sha:str
    receipts:tuple
    origins:tuple
    seal:str
    @staticmethod
    def make(key,revision,sequence,board_sha,runtime_sha,root,chain_sha,receipts=(),origins=()):
        values=dict(key=key,revision=revision,sequence=sequence,board_sha=board_sha,
                    runtime_sha=runtime_sha,root=root,chain_sha=chain_sha,receipts=tuple(sorted(receipts)),origins=tuple(sorted(origins)))
        return Anchor(**values,seal=sha(data(values)))
    def intact(self):
        values=asdict(self);seal=values.pop("seal")
        return seal==sha(data(values))

class ProofCache:
    """No deserialization, file persistence, or action input path to this state."""
    def __init__(self):self.anchor=None
