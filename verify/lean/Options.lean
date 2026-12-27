/-- Storage denotes an explicit engine selection, either flat_lsm or legacy_disk. -/
def valid (storage cache era dir shadowOverride : Bool) : Bool :=
  (!(storage || cache || era) || dir) && !shadowOverride

theorem valid_iff (storage cache era dir shadowOverride : Bool) :
    valid storage cache era dir shadowOverride = true ↔
      (storage = true → dir = true) ∧
      (cache = true → dir = true) ∧
      (era = true → dir = true) ∧
      shadowOverride = false := by
  cases storage <;> cases cache <;> cases era <;> cases dir <;> cases shadowOverride <;> decide

theorem flat_requires_dir (cache era dir overrideFlag : Bool)
    (h : valid true cache era dir overrideFlag = true) :
    dir = true ∧ overrideFlag = false := by
  simpa [valid] using h

example : valid true false false true false = true := by decide
