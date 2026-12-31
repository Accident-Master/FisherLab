/-
  FisherLab V3.0 — Exact integer basis-point calculus (mirrors wfl_engine/fisherlab/contracts.py).
-/
import FisherLab.Types

namespace FisherLab

def bpsMax : Nat := 10000

def clipInt (z : Int) : Nat :=
  if z < 0 then 0
  else if z > (bpsMax : Int) then bpsMax
  else z.toNat

def mulBP (a b : Nat) : Nat :=
  (a * b) / bpsMax

def shareBP (k n : Nat) : Option Nat :=
  if n == 0 then none
  else if k >= n then some bpsMax
  else some ((bpsMax * k) / n)

def fireGate (u p : Nat) : Bool :=
  if p == 0 then false
  else if p >= bpsMax then true
  else u < p

def baseProbs (o : Obs) : ChannelProbs :=
  { reach := clipInt (o.channelFit : Int)
  , speak := clipInt ((bpsMax : Int) - (o.expressionThreshold : Int))
  , apply := clipInt (((o.need + o.timeAccess + o.trustBp) / 3 : Nat) : Int)
  , relay := clipInt (((o.channelFit + o.peerSensitivity) / 2 : Nat) : Int) }

def sumDeltasFor (ch : Channel) (ds : List Delta) : Int :=
  match ds with
  | [] => 0
  | d :: rest =>
      (if d.channel == ch then d.value else 0) + sumDeltasFor ch rest

/-- Aggregate additive channel deltas with exactly ONE final clip per channel. -/
def aggregateDeltas (base : ChannelProbs) (ds : List Delta) : ChannelProbs :=
  { reach := clipInt ((base.reach : Int) + sumDeltasFor Channel.reach ds)
  , speak := clipInt ((base.speak : Int) + sumDeltasFor Channel.speak ds)
  , apply := clipInt ((base.apply : Int) + sumDeltasFor Channel.apply ds)
  , relay := clipInt ((base.relay : Int) + sumDeltasFor Channel.relay ds) }

def canApply (isAware : Bool) (svc : ServiceState) : Bool :=
  isAware && (svc == ServiceState.none)

def settleCompleted (queuedCount capacity : Nat) : Nat :=
  Nat.min queuedCount capacity

end FisherLab
