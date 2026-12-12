"""Commander: recognised command -> action. Withdraw/retreat executes at once (player 2026-12-10: "needs no
confirmation. Just execute"); the "armed"/"cancelled" actions below are no longer produced.

handle(cmd) returns (action, detail):
  ("send", cmd)        send cmd to the bridge now
  ("armed", cmd)       withdraw armed: say "confirm" within CONFIRM_S, or "cancel"
  ("cancelled", cmd)   pending withdraw dropped (cancel, timeout, or another command)
  ("local", cmd)       handled outside the bridge (radio on/off: tw3vc.radio). "group n" goes to the bridge: the mod
                       selects the control group itself (P1.4 part 2, BattleRoot.GroupList)
  ("ignored", None)    nothing to do (confirm/cancel with nothing pending, unrecognised text)
"""
import time

CONFIRM_S = 10.0          # battle 4: a confirm 7 s after the retreat missed the 5 s window


class Commander:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.pending = None     # (cmd, armed_at)

    def _expire(self):
        if self.pending and self.clock() - self.pending[1] > CONFIRM_S:
            self.pending = None

    def handle(self, cmd):
        self._expire()
        if not cmd:
            return "ignored", None
        verb = cmd["verb"]
        if verb == "confirm":
            if self.pending is None:
                return "ignored", None
            p, self.pending = self.pending[0], None
            return "send", p
        if verb == "cancel":
            if self.pending is None:
                return "ignored", None
            p, self.pending = self.pending[0], None
            return "cancelled", p
        self.pending = None                 # any other command drops a pending withdraw
        if verb == "withdraw":     # player 2026-12-10: "withdraw or retreat needs no confirmation. Just execute"
            return "send", dict(cmd, target=None)
        if verb == "radio":
            return "local", cmd
        return "send", cmd
