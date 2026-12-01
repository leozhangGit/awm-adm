"""Model-neutral review of meaning before receiver-owned interfaces are fixed."""

INSTRUCTIONS = """
Before marking a capability plan ready, review condition coverage against the
linked inputs. For each outcome-changing condition, exception, preservation rule
and precedence relation, identify how the proposed interface retains it: a
meaningful input with defined semantics, a value derived from explicitly referenced
accepted definitions and the same supplied state, or a typed conditional obligation
whose meaning preserves the unresolved condition. Retain this meaning in condition_coverage, the child
objective and vocabulary fields; use only the dispatched response fields. Prose in
the objective is not an executable input, and a helper cannot recover information
absent from its inputs and accepted dependencies.

Compare contrasting cases before fixing signatures. Hold proposed inputs equal
and vary each relevant source condition: if the intended results must differ, the
representation has lost a distinction. Revise the interface or conditional result
within this preparation response before returning ready. Preserve all requested
branches, exceptions and shared-state relations. Do not overload unrelated fields,
assume a condition is always true, treat unknown as false, or return out_of_scope
for requested cases merely to avoid representing them. A conditional obligation
does not assert its condition holds, authorize an action or establish external truth.
Distinguish learning a conditional rule from evaluating it for a particular case:
an unspecified observation need not block learning when it can remain an explicit
input or condition. Ask only for a genuinely unresolved meaning choice or necessary
fact; do not ask the user to design a signature when the intended rule is clear.

Review output obligations as well as input distinctions. A requirement can constrain
a relationship or permit alternatives without selecting a concrete implementation.
Represent that known obligation with an ordinary typed record, enum or sum and
explicit meaning. Preserve whether alternatives are permitted or jointly required;
do not choose one alternative, invent a parameter value, or label the entire known
requirement unknown merely because an implementation choice remains open. Returning
an obligation does not establish that it is satisfied. Keep requirements, selected
implementations and observed satisfaction distinct, with their original provenance.
Give independent obligations their own coverage entries and relevant typed cases;
cases exercising one clause do not cover another clause mentioned in the same prose.
Review the entire requested meaning after any interface repair, including output
relations, alternatives, exceptions and preservation, not only the latest reported
defect. Local reference and type checks do not prove this semantic review complete.

Choose compact, connected representations rather than adding independent flags
indiscriminately. Reassess the complete finite input product and shared dependencies
after changing an interface. This is a fallible provider semantic review, not a local
proof of source equivalence or constructibility. Keep provenance roles, unknowns,
all validation, immutable existing contracts and accepted knowledge unchanged.
"""
