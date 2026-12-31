import Std
namespace FisherLab
namespace Private

def influence (prior trust weight same cross : Nat) : Int :=
  let n := same + cross
  let amount := (trust * weight * 600 * same / 100000000 / n : Nat)
  if 6000 < prior then amount else if prior < 4000 then -(amount : Int) else 0

def evolve (prior trust weight same cross : Nat) (base : Int) (fixed : Bool) : Nat :=
  if fixed then prior else min 10000 (Int.toNat (prior + base + influence prior trust weight same cross))

theorem fixed_invariant (p t w a b : Nat) (d : Int) :
    evolve p t w a b d true = p := by simp [evolve]

theorem bounded (p t w a b : Nat) (d : Int) (f : Bool) (h : p ≤ 10000) :
    evolve p t w a b d f ≤ 10000 := by
  cases f
  · exact Nat.min_le_left _ _
  · exact h

theorem no_contact (p t w b : Nat) : influence p t w 0 b = 0 := by
  simp [influence]

theorem zero_weight (p t a b : Nat) : influence p t 0 a b = 0 := by
  simp [influence]

theorem neutral (p t w a b : Nat) (lo : 4000 ≤ p) (hi : p ≤ 6000) :
    influence p t w a b = 0 := by
  simp [influence, Nat.not_lt.mpr lo, Nat.not_lt.mpr hi]

end Private
end FisherLab

