"""Idle native workers request one eligible ticket from the single writer."""


class TicketWorker:
    def __init__(self, actor, stages, pick=None):
        self.actor = actor
        self.stages = stages
        self.pick = pick

    def pull(self, refs, take):
        """No ticket contents, transport, credentials or write authority here."""
        available = tuple(dict(ref) for ref in refs if ref["stage"] in self.stages)
        if not available:
            return None
        try:
            issue = self.pick(self.actor, available) if self.pick is not None else available[0]["issue"]
        except (TimeoutError, ConnectionError):
            return None
        if type(issue) is str and any(r["issue"] == issue and r["stage"] in self.stages for r in refs):
            return take(issue)
        return None
