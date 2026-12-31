/-
  FisherLab V3.0 — Proof Root & Axiom Audit Module.
  CI executes `lake env lean FisherLab/Tests.lean` and rejects any `sorryAx` or custom axiom.
-/
import FisherLab.Private
import FisherLab.Types
import FisherLab.Eval
import FisherLab.Expr
import FisherLab.Bounds
import FisherLab.Mechanisms
import FisherLab.Compose

#print axioms FisherLab.clipInt_bounds
#print axioms FisherLab.mulBP_bounds
#print axioms FisherLab.fireGate_zero_false
#print axioms FisherLab.fireGate_full_true
#print axioms FisherLab.unreached_cannot_apply
#print axioms FisherLab.completed_cannot_reapply
#print axioms FisherLab.queue_respects_capacity
#print axioms FisherLab.aggregate_empty_eq_base
#print axioms FisherLab.capacity_zero_counterexample
#print axioms FisherLab.aggregate_perm_invariant
#print axioms FisherLab.Mechanisms.threshold_empty_zero
#print axioms FisherLab.Mechanisms.threshold_mono_tau
#print axioms FisherLab.Mechanisms.spiral_neutral_zero
#print axioms FisherLab.Mechanisms.spiral_empty_zero
#print axioms FisherLab.Mechanisms.spiral_mono_oppose
#print axioms FisherLab.Mechanisms.twoStep_direct_zero
#print axioms FisherLab.Mechanisms.twoStep_no_upstream_zero
#print axioms FisherLab.Mechanisms.twoStep_disabled_zero
#print axioms FisherLab.Mechanisms.netBenefit_mono_cost
#print axioms FisherLab.Mechanisms.lossAversion_at_ref_zero
#print axioms FisherLab.Mechanisms.lossAversion_mono_lambda_loss
#print axioms FisherLab.Mechanisms.adminBurden_zero_zero
#print axioms FisherLab.Mechanisms.adminBurden_mono_learning
#print axioms FisherLab.Mechanisms.adminBurden_mono_compliance
#print axioms FisherLab.Mechanisms.adminBurden_mono_psychological
#print axioms FisherLab.Mechanisms.serviceDeskHelp_3999
#print axioms FisherLab.Mechanisms.serviceDeskHelp_4000
#print axioms FisherLab.Mechanisms.serviceDeskHelp_no_assist
#print axioms FisherLab.Mechanisms.serviceDeskHelp_bound
#print axioms FisherLab.delta_bounds
#print axioms FisherLab.checked_inputs
#print axioms FisherLab.eval_deterministic
#print axioms FisherLab.desk_checked
#print axioms FisherLab.quiet_checked
#print axioms FisherLab.quiet_low

#print axioms FisherLab.Private.fixed_invariant
#print axioms FisherLab.Private.bounded
#print axioms FisherLab.Private.no_contact
#print axioms FisherLab.Private.zero_weight
#print axioms FisherLab.Private.neutral
