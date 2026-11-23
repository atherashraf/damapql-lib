from fastapi import HTTPException, status
from app.damapql.auth.dtypes import UserInfo
from app.damapql.auth.utils import AuthUtils


def require_dch_admin(current_user: UserInfo) -> None:
    """
    Allow DCH administration strictly to:
    - superusers (`is_superuser=True`)
    - staff admins (`is_staff=True` AND role `"admin"`)
    """
    if getattr(current_user, "is_superuser", False):
        return

    is_staff = bool(getattr(current_user, "is_staff", False))
    if is_staff and AuthUtils.has_role(current_user, "admin"):
        return

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Superuser or Staff Admin privileges required.",
    )