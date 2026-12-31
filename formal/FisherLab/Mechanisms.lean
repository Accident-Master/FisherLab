/-
  FisherLab V3.0 — Operationalized definitions and local property proofs for the 6 mechanisms
  plus custom sample `serviceDeskHelpDelta`.
  NOTE: Proofs establish local mathematical properties of the model rules under explicit
  assumptions; they DO NOT prove any empirical social theory holds in reality.
-/
import FisherLab.Types
import FisherLab.Eval
import FisherLab.Expr

namespace FisherLab.Mechanisms

open FisherLab

def thresholdDelta (w : Nat) (tau : Nat) (peerSens : Nat) (obsCompleted : Option Nat) : Delta :=
  match obsCompleted with
  | none => ⟨Channel.apply, 0⟩
  | some q =>
      if q >= tau then ⟨Channel.apply, (mulBP w peerSens : Int)⟩
      else ⟨Channel.apply, 0⟩

def spiralDelta (w : Nat) (isoSens : Nat) (ownStanceDir : Int) (obsOppose : Option Nat) : Delta :=
  match obsOppose with
  | none => ⟨Channel.speak, 0⟩
  | some d =>
      if ownStanceDir == 0 then ⟨Channel.speak, 0⟩
      else ⟨Channel.speak, -(mulBP w (mulBP d isoSens) : Int)⟩

def twoStepDelta (w : Nat) (isDirectInst senderIsBroker hasUpstream : Bool) (cred : Nat) : Delta :=
  if !isDirectInst && senderIsBroker && hasUpstream then
    ⟨Channel.reach, (mulBP w cred : Int)⟩
  else
    ⟨Channel.reach, 0⟩

def netBenefitDelta (w : Nat) (pi benefit cost : Nat) : Delta :=
  let ev := mulBP pi benefit
  if ev > cost then ⟨Channel.apply, (w : Int)⟩
  else if ev < cost then ⟨Channel.apply, -(w : Int)⟩
  else ⟨Channel.apply, 0⟩

def lossAversionDelta (w : Nat) (v r lamBp : Nat) : Delta :=
  let g := if v > r then v - r else 0
  let l := if r > v then r - v else 0
  let lossTerm := Nat.min bpsMax ((lamBp * l) / bpsMax)
  ⟨Channel.apply, (mulBP w g : Int) - (mulBP w lossTerm : Int)⟩

def adminBurdenDelta (w : Nat) (bl bc bp costSens : Nat) : Delta :=
  let b := (bl + bc + bp) / 3
  ⟨Channel.apply, -(mulBP w (mulBP b costSens) : Int)⟩

def serviceDeskHelpDelta (hasAssist : Bool) (digitalAccess : Nat) : Delta :=
  if hasAssist && digitalAccess < 4000 then ⟨Channel.apply, 1200⟩
  else ⟨Channel.apply, 0⟩

-- Helper monotonicity lemma for mulBP
private theorem mulBP_mono_left {a1 a2 b : Nat} (hle : a1 ≤ a2) :
    mulBP a1 b ≤ mulBP a2 b := by
  unfold mulBP
  exact Nat.div_le_div_right (Nat.mul_le_mul_right b hle)

private theorem mulBP_mono_right {a b1 b2 : Nat} (hle : b1 ≤ b2) :
    mulBP a b1 ≤ mulBP a b2 := by
  unfold mulBP
  exact Nat.div_le_div_right (Nat.mul_le_mul_left a hle)

-- Local property proofs

theorem threshold_empty_zero (w tau ps : Nat) :
    (thresholdDelta w tau ps none).value = 0 := rfl

theorem threshold_mono_tau {w tau1 tau2 ps q : Nat} (hle : tau1 ≤ tau2) :
    (thresholdDelta w tau2 ps (some q)).value ≤ (thresholdDelta w tau1 ps (some q)).value := by
  by_cases a : q ≥ tau1 <;> by_cases b : q ≥ tau2 <;> simp [thresholdDelta,a,b] <;> omega

theorem spiral_neutral_zero (w iso : Nat) (obs : Option Nat) :
    (spiralDelta w iso 0 obs).value = 0 := by
  cases obs <;> simp [spiralDelta]

theorem spiral_empty_zero (w iso : Nat) (dir : Int) :
    (spiralDelta w iso dir none).value = 0 := rfl

theorem spiral_mono_oppose {w iso d1 d2 : Nat} {dir : Int} (hle : d1 ≤ d2) :
    (spiralDelta w iso dir (some d2)).value ≤ (spiralDelta w iso dir (some d1)).value := by
  unfold spiralDelta
  dsimp only
  split
  · omega
  · have h1 : mulBP d1 iso ≤ mulBP d2 iso := mulBP_mono_left hle
    have h2 : mulBP w (mulBP d1 iso) ≤ mulBP w (mulBP d2 iso) := mulBP_mono_right h1
    simp only
    omega

theorem twoStep_direct_zero (w : Nat) (b u : Bool) (cred : Nat) :
    (twoStepDelta w true b u cred).value = 0 := by
  simp [twoStepDelta]

theorem twoStep_no_upstream_zero (w : Nat) (d b : Bool) (cred : Nat) :
    (twoStepDelta w d b false cred).value = 0 := by
  simp [twoStepDelta]

theorem twoStep_disabled_zero (d b u : Bool) (cred : Nat) :
    (twoStepDelta 0 d b u cred).value = 0 := by
  unfold twoStepDelta
  split <;> simp [mulBP]

theorem netBenefit_mono_cost {w pi b c1 c2 : Nat} (hle : c1 ≤ c2) :
    (netBenefitDelta w pi b c2).value ≤ (netBenefitDelta w pi b c1).value := by
  by_cases a : mulBP pi b > c1 <;> by_cases b1 : mulBP pi b < c1 <;>
    by_cases c : mulBP pi b > c2 <;> by_cases d : mulBP pi b < c2 <;>
    simp [netBenefitDelta,a,b1,c,d] <;> omega

theorem lossAversion_at_ref_zero (w r lam : Nat) :
    (lossAversionDelta w r r lam).value = 0 := by
  simp [lossAversionDelta, mulBP]

theorem lossAversion_mono_lambda_loss {w v r lam1 lam2 : Nat} (hloss : v ≤ r) (hle : lam1 ≤ lam2) :
    (lossAversionDelta w v r lam2).value ≤ (lossAversionDelta w v r lam1).value := by
  unfold lossAversionDelta
  dsimp only
  have hg : (if v > r then v - r else 0) = 0 := by
    split <;> omega
  rw [hg]
  have hmul : (lam1 * (if r > v then r - v else 0)) / bpsMax ≤ (lam2 * (if r > v then r - v else 0)) / bpsMax :=
    Nat.div_le_div_right (Nat.mul_le_mul_right _ hle)
  have hmin : Nat.min bpsMax ((lam1 * (if r > v then r - v else 0)) / bpsMax) ≤
              Nat.min bpsMax ((lam2 * (if r > v then r - v else 0)) / bpsMax) :=
    Nat.le_min.mpr ⟨Nat.min_le_left _ _, Nat.le_trans (Nat.min_le_right _ _) hmul⟩
  have hw : mulBP w (Nat.min bpsMax ((lam1 * (if r > v then r - v else 0)) / bpsMax)) ≤
            mulBP w (Nat.min bpsMax ((lam2 * (if r > v then r - v else 0)) / bpsMax)) :=
    mulBP_mono_right hmin
  omega

theorem adminBurden_zero_zero (w cs : Nat) :
    (adminBurdenDelta w 0 0 0 cs).value = 0 := by
  simp [adminBurdenDelta, mulBP]

theorem adminBurden_mono_learning {w l1 l2 bc bp cs : Nat} (hle : l1 ≤ l2) :
    (adminBurdenDelta w l2 bc bp cs).value ≤ (adminBurdenDelta w l1 bc bp cs).value := by
  unfold adminBurdenDelta
  dsimp only
  have hb : (l1 + bc + bp) / 3 ≤ (l2 + bc + bp) / 3 := Nat.div_le_div_right (by omega)
  have hm : mulBP w (mulBP ((l1 + bc + bp) / 3) cs) ≤ mulBP w (mulBP ((l2 + bc + bp) / 3) cs) :=
    mulBP_mono_right (mulBP_mono_left hb)
  omega

theorem adminBurden_mono_compliance {w bl c1 c2 bp cs : Nat} (hle : c1 ≤ c2) :
    (adminBurdenDelta w bl c2 bp cs).value ≤ (adminBurdenDelta w bl c1 bp cs).value := by
  unfold adminBurdenDelta
  dsimp only
  have hb : (bl + c1 + bp) / 3 ≤ (bl + c2 + bp) / 3 := Nat.div_le_div_right (by omega)
  have hm : mulBP w (mulBP ((bl + c1 + bp) / 3) cs) ≤ mulBP w (mulBP ((bl + c2 + bp) / 3) cs) :=
    mulBP_mono_right (mulBP_mono_left hb)
  omega

theorem adminBurden_mono_psychological {w bl bc p1 p2 cs : Nat} (hle : p1 ≤ p2) :
    (adminBurdenDelta w bl bc p2 cs).value ≤ (adminBurdenDelta w bl bc p1 cs).value := by
  unfold adminBurdenDelta
  dsimp only
  have hb : (bl + bc + p1) / 3 ≤ (bl + bc + p2) / 3 := Nat.div_le_div_right (by omega)
  have hm : mulBP w (mulBP ((bl + bc + p1) / 3) cs) ≤ mulBP w (mulBP ((bl + bc + p2) / 3) cs) :=
    mulBP_mono_right (mulBP_mono_left hb)
  omega

theorem serviceDeskHelp_3999 :
    (serviceDeskHelpDelta true 3999).value = 1200 := by decide

theorem serviceDeskHelp_4000 :
    (serviceDeskHelpDelta true 4000).value = 0 := by decide

theorem serviceDeskHelp_no_assist (d : Nat) :
    (serviceDeskHelpDelta false d).value = 0 := by
  simp [serviceDeskHelpDelta]

theorem serviceDeskHelp_bound (a : Bool) (d : Nat) :
    0 ≤ (serviceDeskHelpDelta a d).value ∧ (serviceDeskHelpDelta a d).value ≤ 1200 := by
  unfold serviceDeskHelpDelta
  split <;> decide

end FisherLab.Mechanisms
