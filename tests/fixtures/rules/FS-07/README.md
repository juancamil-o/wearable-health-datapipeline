# FS-07 fixture — text normalization (D-003 G-02, D-015)

`participants.csv` reproduces the defects FS-07 cleans:
- a UTF-8 BOM before the header;
- `participant_id` padded and lowercase (`"  p001 "` → `P001`);
- `device_id` lowercase (`fbt-0001-9d79801c` → `FBT-0001-9D79801C`);
- `gender` padded and uppercase (`" MALE "` → `male`);
- `chronotype` lowercase with a trailing space (`"b "` → `B`).
Row 2 (`P002`) is already clean and must not change. Expected changed values: 4.
