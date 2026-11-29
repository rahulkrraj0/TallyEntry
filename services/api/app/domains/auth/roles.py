ASSIGNABLE_ROLES = {"admin", "member"}


def can_invite(inviter_role: str, target_role: str) -> bool:
    """Owners may invite admins and members; admins may invite members only. Nobody invites an owner."""
    if target_role not in ASSIGNABLE_ROLES:
        return False
    return inviter_role == "owner" or (inviter_role == "admin" and target_role == "member")
