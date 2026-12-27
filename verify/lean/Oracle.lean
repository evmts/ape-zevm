import Restore

def main : IO Unit := do
  for cut in List.range 257 do
    IO.println (restore (List.range 256) cut)
  let sparse := [2 ^ 64, 9, 0, 2 ^ 64 - 1, 4]
  for cut in [0, 1, 4, 5, 9, 10, 2 ^ 64 - 1, 2 ^ 64, 2 ^ 64 + 1] do
    IO.println (restore sparse cut)
