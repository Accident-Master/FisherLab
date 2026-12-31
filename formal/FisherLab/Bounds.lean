/-
  FisherLab V3.0 — Core soundness, boundary, feasibility, and counterexample proofs.
  Zero sorry, zero admit, zero native_decide, zero custom axioms.
-/
import FisherLab.Types
import FisherLab.Eval

namespace FisherLab

theorem clipInt_bounds (z : Int) : 0 ≤ clipInt z ∧ clipInt z ≤ bpsMax := by
  unfold clipInt bpsMax
  split
  · decide
  · split
    · decide
    · omega

theorem mulBP_bounds {a b : Nat} (ha : a ≤ bpsMax) (hb : b ≤ bpsMax) :
    mulBP a b ≤ bpsMax := by
  have h := Nat.mul_le_mul ha hb
  unfold mulBP bpsMax at *
  omega

theorem fireGate_zero_false (u : Nat) : fireGate u 0 = false := by
  simp [fireGate]

theorem fireGate_full_true (u : Nat) : fireGate u bpsMax = true := by
  simp [fireGate, bpsMax]

theorem unreached_cannot_apply (svc : ServiceState) : canApply false svc = false := by
  simp [canApply]

theorem completed_cannot_reapply (isAware : Bool) :
    canApply isAware ServiceState.completed = false := by
  simp [canApply]

theorem queue_respects_capacity (q cap : Nat) : settleCompleted q cap ≤ cap := by
  unfold settleCompleted
  exact Nat.min_le_right q cap

theorem sumDeltasFor_nil (ch : Channel) : sumDeltasFor ch [] = 0 := rfl

theorem aggregate_empty_eq_base (base : ChannelProbs)
    (h1 : base.reach ≤ bpsMax) (h2 : base.speak ≤ bpsMax)
    (h3 : base.apply ≤ bpsMax) (h4 : base.relay ≤ bpsMax) :
    aggregateDeltas base [] = base := by
  have clip_id (n : Nat) (h : n ≤ bpsMax) : clipInt (n : Int) = n := by
    unfold clipInt
    split
    · omega
    · split <;> omega
  simp only [aggregateDeltas, sumDeltasFor_nil, Int.add_zero, clip_id _ h1,
    clip_id _ h2, clip_id _ h3, clip_id _ h4]

/-- Explicit counterexample: higher apply probability yields identical completed count when cap = 0. -/
theorem capacity_zero_counterexample :
    ∃ (q1 q2 cap : Nat), q1 < q2 ∧ cap = 0 ∧ settleCompleted q1 cap = settleCompleted q2 cap := by
  exact ⟨1, 5, 0, by decide, rfl, by decide⟩

end FisherLab
