"""Preparation field meanings; no routing inference, coercion or validation."""

INPUTS = (
    "Exact teaching input IDs linking the original request and clarifications. These retain "
    "caller intent, supplied source references and scope for acquisition and teaching-intent "
    "provenance. Referencing an input does not request scalar fact extraction or certify its truth."
)

MATERIAL = (
    "Source extraction work, not a generic citation or provenance field. Use null when this "
    "child only constructs executable behavior from linked inputs or reaffirms accepted definitions. "
    "An observed function or transition can retain observation provenance through input_ids "
    "without selecting material. Select material only when this child also needs scalar evidence "
    "extraction, with its required explicit mapping. Do not omit requested facts or fabricate "
    "a mapping just to attach provenance. Facts children require material; a capability may "
    "intentionally combine executable construction and mapped extraction."
)

SHARED_SCOPE = (
    "Required exactly when any child selects material for extraction; otherwise null. "
    "The mere presence of a material manifest, source citations or observation intent does not "
    "require an extraction catalog. All selected extraction work shares this explicit mapping."
)

INSTRUCTIONS = f"Child input_ids: {INPUTS} Child material: {MATERIAL} "
