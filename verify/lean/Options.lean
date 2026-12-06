def valid (flat cache era dir shadowOverride : Bool) : Bool :=
  (!(flat || cache || era) || dir) && !shadowOverride

theorem flat_requires_dir (cache era dir overrideFlag : Bool)
    (h : valid true cache era dir overrideFlag = true) :
    dir = true ∧ overrideFlag = false := by
  simpa [valid] using h

example : valid true false false true false = true := by decide
