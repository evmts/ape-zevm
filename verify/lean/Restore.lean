def restore (ids : List Nat) (cut : Nat) : List Nat :=
  ids.filter fun k => decide (k < cut)

theorem retained (ids : List Nat) (cut k : Nat) :
    k ∈ restore ids cut ↔ k ∈ ids ∧ k < cut := by
  simp [restore]

theorem nested (ids : List Nat) (a b k : Nat) :
    k ∈ restore (restore ids a) b ↔ k ∈ restore ids (min a b) := by
  simp only [retained, and_assoc]
  have h : k < min a b ↔ k < a ∧ k < b := by omega
  rw [h]

example : restore [1, 2, 3] 2 = [1] := by decide
