# int-codec

Self-contained dual-build example: a zigzag varint encoder/decoder with AnTT contracts.

- `low7` ensures the payload bits stay below 128.
- `encode_u32` requires a five-byte output buffer (`5 ≤ length out.old`).
- `checksum` requires the hashed prefix to lie inside the input (`n ≤ length bytes.now`).

`proofs/Lib.antt` selects the default tactic. The harness round-trips a fixed sample set and prints a stable digest.
