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

/-- A restore preserves the exact history iff every ID is below the cut. -/
theorem restore_eq_self_iff (ids : List Nat) (cut : Nat) :
    restore ids cut = ids ↔ ∀ k ∈ ids, k < cut := by
  constructor
  · intro heq k hk
    have h : k ∈ restore ids cut := heq.symm ▸ hk
    exact ((retained ids cut k).mp h).2
  · induction ids with
    | nil => intro _; rfl
    | cons k ks ih =>
      intro h
      have hk : k < cut := h k (by simp)
      have tail : restore ks cut = ks := ih (fun x hx => h x (by simp [hx]))
      unfold restore at tail ⊢
      simp [hk, tail]

example : restore [4, 2, 1, 3, 2, 0, 3] 3 = [2, 1, 2, 0] := by decide

/-- Only the least cut matters for local pruning after any nonempty sequence
    of successful restores. This does not assert that a node accepts a stale ID. -/
theorem restore_trace (ids : List Nat) (first : Nat) (rest : List Nat) :
    rest.foldl restore (restore ids first) = restore ids (rest.foldl min first) := by
  induction rest generalizing first with
  | nil => rfl
  | cons cut cuts ih =>
    simp only [List.foldl_cons, nested_eq]
    exact ih (min first cut)

theorem restore_idempotent (ids : List Nat) (cut : Nat) :
    restore (restore ids cut) cut = restore ids cut := by
  simpa using nested_eq ids cut cut
