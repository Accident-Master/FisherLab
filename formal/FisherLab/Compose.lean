/-
  FisherLab V3.0 — Additive composition and permutation invariance theorem.
  Because `aggregateDeltas` sums all deltas per channel and clips EXACTLY ONCE,
  reordering active mechanism cards leaves every channel probability invariant.
-/
import FisherLab.Types
import FisherLab.Eval

namespace FisherLab

theorem sumDeltasFor_swap (ch : Channel) (a b : Delta) (rest : List Delta) :
    sumDeltasFor ch (a :: b :: rest) = sumDeltasFor ch (b :: a :: rest) := by
  simp only [sumDeltasFor]
  omega

theorem sumDeltasFor_perm (ch : Channel) {l1 l2 : List Delta} (hp : l1.Perm l2) :
    sumDeltasFor ch l1 = sumDeltasFor ch l2 := by
  induction hp with
  | nil => rfl
  | cons x _ ih => simp [sumDeltasFor, ih]
  | swap x y l => exact sumDeltasFor_swap ch y x l
  | trans _ _ ih1 ih2 => exact ih1.trans ih2

theorem aggregate_perm_invariant (base : ChannelProbs) {l1 l2 : List Delta} (hp : l1.Perm l2) :
    aggregateDeltas base l1 = aggregateDeltas base l2 := by
  simp only [aggregateDeltas, sumDeltasFor_perm _ hp]

end FisherLab
