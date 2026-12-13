# Project ideas from a small fabric inventory

These are agreed assumptions **inside this exercise**. They are product rules for a prototype. They do not certify a sewing pattern.

A person tags each physical piece and its material. A source can be a pair of jeans, a shirt, or a loose remnant. A new photo can show an old piece. The same local name on a different garment can describe a different piece. Photos, measurements and saved regions stay untouched.

- Start with confirmed panels only. Ignore features and proposals entirely. Skip a row with no usable source or physical piece ID. IDs are already trimmed by the caller except that blank or whitespace-only IDs mean unlinked.
- Group by the exact pair `(sourceId, pieceId)`. A region ID identifies an observation. It cannot tell us which fabric is distinct. If any qualifying view is flagged `avoid`, has unknown material or conflicts with another qualifying label, exclude the entire physical piece. Never infer material from a photo or a filename.
- Order eligible pieces by source ID and then piece ID using JavaScript string comparison. Use the first eligible unused piece for each role in the order below. A piece can occur once in a single idea. Two alternative ideas may use the same piece. They cannot promise simultaneous use.

| Idea | First role | Second role |
|---|---|---|
| `lined-tote` | `body` from denim | `lining` from woven cotton |
| `panel-hat` | `crown` from either material | `brim` from a separate piece of either material |

Skip an idea if the first role is missing. Otherwise return the assigned roles and list any missing second role. Put ideas with both roles first, using tote before hat for ties. Each option stays at `stage: "idea"` even when both roles have a source. A material match says nothing about size, grain, damage, shrinkage or fit. A layout would need physical validation.
