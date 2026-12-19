CREATE TABLE IF NOT EXISTS pings (
  day TEXT NOT NULL,      -- UTC date
  id TEXT NOT NULL,       -- random number made on the user's PC
  version TEXT NOT NULL,
  language TEXT NOT NULL,
  PRIMARY KEY (day, id)
) WITHOUT ROWID;
