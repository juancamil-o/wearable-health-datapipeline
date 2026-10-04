# DEV-03 fixture

Pair mismatch between participants.csv and device_metadata.csv (D-02). P001: metadata says X with label SN X → metadata wins, P001 takes X. P002: metadata says X2 but label SN is P002's participants device → participants wins, metadata row takes it. P003: metadata says X3, label SN neither → participants.csv wins.
