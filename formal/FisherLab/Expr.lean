/-
  FisherLab V3.0 — Bounded typed finite expression AST for custom mechanisms.
  Limits: depth ≤ 8, nodes ≤ 64, no recursion/loops/IO/arbitrary code/future fields.
-/
import FisherLab.Types
import FisherLab.Eval

namespace FisherLab

inductive ObsField where
  | need
  | timeAccess
  | costSensitivity
  | trustBp
  | digitalAccess
  | verifyTendency
  | expressionThreshold
  | peerSensitivity
  | channelFit
  | hasAssistance
  | hasDocs
  | isDirectInst
  | senderIsBroker
  | hasUpstreamReceipt
  | sourceCredibility
  | isolationSensitivity
  | thresholdTau
  deriving DecidableEq, Repr

inductive Expr where
  | constInt (v : Int)
  | constBool (b : Bool)
  | fieldNat (f : ObsField)
  | fieldBool (f : ObsField)
  | ge (l r : Expr)
  | lt (l r : Expr)
  | andB (l r : Expr)
  | orB (l r : Expr)
  | notB (e : Expr)
  | iteB (c t e : Expr)
  | mul (l r : Expr)
  | minI (l r : Expr)
  | maxI (l r : Expr)
  | negI (e : Expr)
  | boundedAdd (l r : Expr)
  deriving Repr

def Expr.nodes : Expr → Nat
  | .constInt _ | .constBool _ | .fieldNat _ | .fieldBool _ => 1
  | .notB e | .negI e => 1 + e.nodes
  | .ge l r | .lt l r | .andB l r | .orB l r | .mul l r | .minI l r | .maxI l r | .boundedAdd l r =>
      1 + l.nodes + r.nodes
  | .iteB c t e => 1 + c.nodes + t.nodes + e.nodes

def Expr.depth : Expr → Nat
  | .constInt _ | .constBool _ | .fieldNat _ | .fieldBool _ => 1
  | .notB e | .negI e => 1 + e.depth
  | .ge l r | .lt l r | .andB l r | .orB l r | .mul l r | .minI l r | .maxI l r | .boundedAdd l r =>
      1 + Nat.max l.depth r.depth
  | .iteB c t e => 1 + Nat.max c.depth (Nat.max t.depth e.depth)

def readNatField (o : Obs) : ObsField → Nat
  | .need => o.need
  | .timeAccess => o.timeAccess
  | .costSensitivity => o.costSensitivity
  | .trustBp => o.trustBp
  | .digitalAccess => o.digitalAccess
  | .verifyTendency => o.verifyTendency
  | .expressionThreshold => o.expressionThreshold
  | .peerSensitivity => o.peerSensitivity
  | .channelFit => o.channelFit
  | .sourceCredibility => o.sourceCredibility
  | .isolationSensitivity => o.isolationSensitivity
  | .thresholdTau => o.thresholdTau
  | .hasAssistance => if o.hasAssistance then 1 else 0
  | .hasDocs => if o.hasDocs then 1 else 0
  | .isDirectInst => if o.isDirectInst then 1 else 0
  | .senderIsBroker => if o.senderIsBroker then 1 else 0
  | .hasUpstreamReceipt => if o.hasUpstreamReceipt then 1 else 0

def readBoolField (o : Obs) : ObsField → Bool
  | .hasAssistance => o.hasAssistance
  | .hasDocs => o.hasDocs
  | .isDirectInst => o.isDirectInst
  | .senderIsBroker => o.senderIsBroker
  | .hasUpstreamReceipt => o.hasUpstreamReceipt
  | _ => false

def clampSignedBps (z : Int) : Int :=
  if z < -(bpsMax : Int) then -(bpsMax : Int)
  else if z > (bpsMax : Int) then (bpsMax : Int)
  else z

def evalInt (o : Obs) : Expr → Int
  | .constInt v => clampSignedBps v
  | .constBool b => if b then 1 else 0
  | .fieldNat f => (readNatField o f : Int)
  | .fieldBool f => if readBoolField o f then 1 else 0
  | .iteB c t e => if evalBool o c then evalInt o t else evalInt o e
  | .mul l r =>
      let a := evalInt o l
      let b := evalInt o r
      let mag := (mulBP a.natAbs b.natAbs : Int)
      if (a < 0) != (b < 0) then -mag else mag
  | .minI l r => min (evalInt o l) (evalInt o r)
  | .maxI l r => max (evalInt o l) (evalInt o r)
  | .negI e => clampSignedBps (-(evalInt o e))
  | .boundedAdd l r => clampSignedBps (evalInt o l + evalInt o r)
  | .ge l r => if evalInt o l >= evalInt o r then 1 else 0
  | .lt l r => if evalInt o l < evalInt o r then 1 else 0
  | .andB l r => if evalBool o l && evalBool o r then 1 else 0
  | .orB l r => if evalBool o l || evalBool o r then 1 else 0
  | .notB e => if !evalBool o e then 1 else 0
where
  evalBool (o : Obs) : Expr → Bool
    | .constBool b => b
    | .fieldBool f => readBoolField o f
    | .ge l r => evalInt o l >= evalInt o r
    | .lt l r => evalInt o l < evalInt o r
    | .andB l r => evalBool o l && evalBool o r
    | .orB l r => evalBool o l || evalBool o r
    | .notB e => !evalBool o e
    | .iteB c t e => if evalBool o c then evalBool o t else evalBool o e
    | other => evalInt o other != 0

def wellFormed (e : Expr) : Bool :=
  e.depth <= 8 && e.nodes <= 64

/-- Required custom sample: service desk help (+1200 apply iff hasAssistance && digitalAccess < 4000). -/
def serviceDeskHelpExpr : Expr :=
  .iteB
    (.andB (.fieldBool .hasAssistance) (.lt (.fieldNat .digitalAccess) (.constInt 4000)))
    (.constInt 1200)
    (.constInt 0)

/-- The finite ObsField enumeration excludes foreign and future fields. -/
def booleanField : ObsField → Bool
  | .hasAssistance | .hasDocs | .isDirectInst | .senderIsBroker | .hasUpstreamReceipt => true
  | _ => false

inductive UnitTy where
  | flag | bp | invalid
  deriving DecidableEq, Repr

def inferUnit : Expr → UnitTy
  | .constInt n => if n.natAbs ≤ 10000 then .bp else .invalid
  | .constBool _ => .flag
  | .fieldNat f => if booleanField f then .invalid else .bp
  | .fieldBool f => if booleanField f then .flag else .invalid
  | .iteB c a b => if inferUnit c == .flag && inferUnit a == inferUnit b then inferUnit a else .invalid
  | .ge a b | .lt a b => if inferUnit a == .bp && inferUnit b == .bp then .flag else .invalid
  | .andB a b | .orB a b => if inferUnit a == .flag && inferUnit b == .flag then .flag else .invalid
  | .negI a => if inferUnit a == .bp then .bp else .invalid
  | .notB a => if inferUnit a == .flag then .flag else .invalid
  | .mul a b | .maxI a b | .minI a b | .boundedAdd a b =>
      if inferUnit a == .bp && inferUnit b == .bp then .bp else .invalid

def checked (e : Expr) := wellFormed e && inferUnit e == .bp
def checkedDelta (o : Obs) (e : Expr) : Int := clampSignedBps (evalInt o e)
theorem delta_bounds (o : Obs) (e : Expr) :
    -10000 ≤ checkedDelta o e ∧ checkedDelta o e ≤ 10000 := by
  unfold checkedDelta clampSignedBps bpsMax
  split
  · decide
  · split
    · decide
    · omega

theorem checked_inputs (e : Expr) (h : checked e = true) :
    e.depth ≤ 8 ∧ e.nodes ≤ 64 ∧ inferUnit e = UnitTy.bp := by
  simp [checked, wellFormed] at h
  exact ⟨h.1.1,h.1.2,h.2⟩

theorem eval_deterministic {x y : Obs} (h : x = y) (e : Expr) :
    checkedDelta x e = checkedDelta y e := by rw [h]

def quietExpr : Expr :=
  .iteB (.ge (.fieldNat .costSensitivity) (.constInt 7000))
    (.negI (.mul (.fieldNat .expressionThreshold) (.constInt 3000))) (.constInt 0)

theorem quiet_checked : checked quietExpr = true := by decide
theorem desk_checked : checked serviceDeskHelpExpr = true := by decide
theorem quiet_low (o : Obs) (h : o.costSensitivity < 7000) :
    checkedDelta o quietExpr = 0 := by
  have h' : ¬ ((o.costSensitivity : Int) ≥ 7000) := by omega
  simp [quietExpr,checkedDelta,evalInt,evalInt.evalBool,readNatField,clampSignedBps,bpsMax,h',h]

end FisherLab
