import Restore

def main : IO Unit := do
  for cut in List.range 257 do
    IO.println (restore (List.range 256) cut)
