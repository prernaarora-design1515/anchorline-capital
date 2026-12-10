"""M6: condition changes sent by authenticated email from the squad address.

Flow: authenticate (email.inbox.sender_check) -> strip quoted/forwarded text (quoting) -> propose a
structured change (interpret: fixed keyword rules + the LLM, which only proposes) -> validate and apply
deterministically against the policy's hard bounds (apply) -> store a new policy version and any
one-off actions, then reply to the squad address once (process).
"""
