/-
  FisherLab V3.0 — Core discrete integer basis-point types.
  All probabilities are integer basis points in 0..10000 (`Bps`).
  All random draws are in 0..9999 (`Draw`).
  Strict gate rule: `u < p` (0 never fires, 10000 always fires).
-/
namespace FisherLab

abbrev Bps := { n : Nat // n ≤ 10000 }
abbrev Draw := { n : Nat // n < 10000 }

inductive Channel where
  | reach
  | speak
  | apply
  | relay
  deriving DecidableEq, Repr

inductive ServiceState where
  | none
  | applied
  | blocked
  | completed
  deriving DecidableEq, Repr

inductive CommAction where
  | silent
  | ask
  | explain
  | challenge
  | relay
  deriving DecidableEq, Repr

inductive ServiceAction where
  | none
  | apply
  | defer
  | retry
  deriving DecidableEq, Repr

inductive Stage where
  | deliver
  | decide
  deriving DecidableEq, Repr

structure ChannelProbs where
  reach : Nat
  speak : Nat
  apply : Nat
  relay : Nat
  deriving DecidableEq, Repr

structure Delta where
  channel : Channel
  value : Int
  deriving DecidableEq, Repr

structure Obs where
  need : Nat
  timeAccess : Nat
  costSensitivity : Nat
  trustBp : Nat
  digitalAccess : Nat
  verifyTendency : Nat
  expressionThreshold : Nat
  peerSensitivity : Nat
  channelFit : Nat
  hasAssistance : Bool
  hasDocs : Bool
  isDirectInst : Bool
  senderIsBroker : Bool
  hasUpstreamReceipt : Bool
  sourceCredibility : Nat
  isolationSensitivity : Nat
  thresholdTau : Nat
  ownStanceDir : Int       -- -1, 0, or 1
  obsCompletedShare : Option Nat
  obsOpposeShare : Option Nat
  deriving DecidableEq, Repr

end FisherLab
