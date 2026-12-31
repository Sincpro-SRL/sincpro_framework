"""What `AccessControl` does behind its facade: who is calling (`authentication`), what they may do
(`decisions`) and on which records and fields (`data_access`), the guard around a use case and before a
hook (`guard`), how it is wired onto buses and hooks (`guard_registry`,
`guarded_bounded_contexts`), what it says about itself (`description`), and what administrators
require at runtime (`policy_administration`).
"""
