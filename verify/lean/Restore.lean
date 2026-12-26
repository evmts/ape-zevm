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

/-- Restoring twice keeps exactly the same list, including order and duplicates. -/
theorem nested_eq (ids : List Nat) (a b : Nat) :
    restore (restore ids a) b = restore ids (min a b) := by
  induction ids with
  | nil => rfl
  | cons k ks ih =>
    unfold restore at *
    have h : k < min a b ↔ k < a ∧ k < b := by omega
    by_cases ha : k < a <;> by_cases hb : k < b <;>
      simp [h, ha, hb, ih]

example : restore [4, 2, 1, 3, 2, 0, 3] 3 = [2, 1, 2, 0] := by decide
