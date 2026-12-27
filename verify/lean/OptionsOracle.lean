import Options

def main : IO Unit := do
  let flags := [false, true]
  for storage in flags do
    for cache in flags do
      for era in flags do
        for dir in flags do
          for shadow in flags do
            IO.println [storage, cache, era, dir, shadow, valid storage cache era dir shadow]
